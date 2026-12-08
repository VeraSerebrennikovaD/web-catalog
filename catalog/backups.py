"""Full metadata snapshots with incremental encrypted file payloads."""
import io
import json
import logging
import shutil
import sqlite3
import tempfile
import uuid
import zipfile
from datetime import timedelta
from pathlib import Path
from django.conf import settings
from django.db import connections
from django.utils import timezone
from .models import Backup, DataFile, Source
from .services import audit
from .storage import atomic_write, blob_path, cipher, digest, decode_blob, workspace_lock

logger = logging.getLogger(__name__)


def backup_path(identifier):
    return settings.DATA_DIR / "backups" / (str(identifier) + ".backup")


def read_package(backup):
    payload = backup_path(backup.pk).read_bytes()
    if digest(payload) != backup.digest:
        raise ValueError("Резервная копия повреждена. Контрольная сумма не совпадает.")
    plain = cipher().decrypt(payload)
    with zipfile.ZipFile(io.BytesIO(plain)) as package:
        manifest = json.loads(package.read("manifest.json"))
        if manifest["id"] != str(backup.pk):
            raise ValueError("Идентификатор резервной копии не совпадает.")
        names = package.namelist()
        if len(set(names)) != len(names):
            raise ValueError("Повторяющиеся записи внутри резервной копии.")
        data = {}
        for name, checksum in manifest["entries"].items():
            allowed = name in ("catalog.sqlite3", "profiles.enc")
            if name.startswith("files/"):
                try:
                    uuid.UUID(Path(name).stem)
                    allowed = name == "files/" + Path(name).name and name.endswith(".enc")
                except ValueError:
                    allowed = False
            if not allowed:
                raise ValueError("Недопустимый путь в резервной копии.")
            raw = package.read(name)
            if digest(raw) != checksum:
                raise ValueError("Нарушена целостность элемента резервной копии.")
            data[name] = raw
    return manifest, data


def create_backup(kind, actor, *, demo_at=None):
    if kind not in ("full", "incremental"):
        raise ValueError("Выберите полную или инкрементальную копию.")
    parent = Backup.objects.filter(is_demo=False).order_by("-created_at").first() if kind == "incremental" else None
    if kind == "incremental" and not parent:
        raise ValueError("Сначала создайте полную резервную копию.")
    previous = {}
    if parent:
        previous, _ = read_package(parent)
    identifier = uuid.uuid4()
    current = {}
    for file in DataFile.objects.exclude(status="deleted"):
        path = blob_path(file.id)
        if not path.exists():
            raise ValueError(f"Файл {file.filename} отсутствует. Создание копии остановлено.")
        current[str(file.id)] = digest(path.read_bytes())
    payload = {}
    for file_id, checksum in current.items():
        if previous.get("files", {}).get(file_id) != checksum:
            payload[f"files/{file_id}.enc"] = blob_path(file_id).read_bytes()
    # SQLite backup API captures a consistent database while the workspace lock prevents writes.
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "catalog.sqlite3"
        source = sqlite3.connect(settings.DATABASES["default"]["NAME"])
        target = sqlite3.connect(path)
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()
        payload["catalog.sqlite3"] = path.read_bytes()
    profile_path = settings.DATA_DIR / "profiles.enc"
    payload["profiles.enc"] = profile_path.read_bytes() if profile_path.exists() else cipher().encrypt(b"{}")
    created_at = demo_at or timezone.now()
    manifest = {
        "format": 1, "id": str(identifier), "kind": kind, "parent": str(parent.pk) if parent else None,
        "parent_sha256": parent.digest if parent else None, "created_at": created_at.isoformat(),
        "is_demo": demo_at is not None, "captured_at": timezone.now().isoformat(),
        "files": current, "deleted": sorted(set(previous.get("files", {})) - set(current)),
        "entries": {name: digest(raw) for name, raw in payload.items()},
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as package:
        package.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        for name, raw in payload.items():
            package.writestr(name, raw)
    encrypted = cipher().encrypt(buffer.getvalue())
    atomic_write(backup_path(identifier), encrypted)
    item = Backup.objects.create(id=identifier, kind=kind, parent=parent, digest=digest(encrypted),
                                 size=len(encrypted), created_at=created_at, is_demo=demo_at is not None)
    audit(actor, "Резервное копирование", item.id,
          f"{kind}; добавлено файлов {len(payload) - 2}; удалено {len(manifest['deleted'])}")
    return item


def seed_demo_backup():
    """One restorable example with an explicitly simulated age for the supplied UCI collection."""
    from .metrics import config
    with workspace_lock():
        if Backup.objects.filter(is_demo=True).exists() or not Source.objects.filter(folder="uci_air_quality_v1").exists():
            return
        at = timezone.now() - timedelta(days=max(210, config().dark_days + 30))
        return create_backup("full", "system", demo_at=at)


def restore_to_directory(backup, destination):
    destination = Path(destination)
    if destination.exists():
        raise ValueError("Папка восстановления уже существует. Выберите новую папку.")
    chain, seen = [], set()
    current = backup
    while current:
        if current.pk in seen:
            raise ValueError("Цикл в цепочке копий.")
        seen.add(current.pk)
        manifest, data = read_package(current)
        if manifest["parent"] != (str(current.parent_id) if current.parent_id else None):
            raise ValueError("Нарушена цепочка резервных копий.")
        if current.parent and manifest["parent_sha256"] != current.parent.digest:
            raise ValueError("Контрольная сумма родительской копии не совпадает.")
        chain.append((manifest, data))
        current = current.parent
    if chain[-1][0]["kind"] != "full":
        raise ValueError("В цепочке отсутствует полная копия.")
    stage = destination.with_name(destination.name + ".staging")
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    try:
        for manifest, payload in reversed(chain):
            for file_id in manifest["deleted"]:
                uuid.UUID(file_id)
                (stage / "files" / (file_id + ".enc")).unlink(missing_ok=True)
            for name, raw in payload.items():
                atomic_write(stage / name, raw)
        connection = sqlite3.connect(stage / "catalog.sqlite3")
        try:
            if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Восстановленная SQL-база не прошла проверку.")
            rows = connection.execute(
                "SELECT id, sha256 FROM catalog_datafile WHERE status != 'deleted'"
            ).fetchall()
            missing_relations = connection.execute("PRAGMA foreign_key_check").fetchall()
            if missing_relations:
                raise ValueError("В восстановленной базе нарушены внешние ключи.")
            users = connection.execute("SELECT COUNT(*) FROM auth_user").fetchone()[0]
            connection.execute("DELETE FROM django_session")
            connection.commit()
        finally:
            connection.close()
        profiles = json.loads(cipher().decrypt((stage / "profiles.enc").read_bytes()))
        profile_ids = {d["file_id"] for d in profiles.get("_default", {}).values()}
        for file_id, checksum in rows:
            normalized = str(uuid.UUID(file_id))
            encrypted = (stage / "files" / (normalized + ".enc")).read_bytes()
            if digest(decode_blob(encrypted)) != checksum or normalized not in profile_ids:
                raise ValueError("Нарушена целостность файла или его профиля.")
        expected = set(chain[0][0]["files"])
        actual = {p.stem for p in (stage / "files").glob("*.enc")}
        if expected != actual:
            raise ValueError("Состав восстановленных файлов не совпадает с манифестом.")
        # A recovered workspace can be launched independently with these original keys.
        shutil.copy2(settings.DATA_DIR / "encryption.key", stage / "encryption.key")
        shutil.copy2(settings.DATA_DIR / "django.key", stage / "django.key")
        stage.rename(destination)
        return {"files_verified": len(rows), "users_restored": users, "chain_length": len(chain),
                "database_integrity": "ok", "foreign_keys": "ok", "profiles": "ok",
                "destination": str(destination)}
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def verify_backup(backup, actor):
    directory = settings.DATA_DIR / "restores" / (str(backup.pk) + "-" + uuid.uuid4().hex[:8])
    report = restore_to_directory(backup, directory)
    backup.verified_at = timezone.now()
    backup.report = report
    backup.save(update_fields=["verified_at", "report"])
    audit(actor, "Восстановление проверено", backup.id, report)
    return report


def apply_backup(backup, actor):
    """Replace live state under the workspace lock; retain rollback files on interruption."""
    report = verify_backup(backup, actor)
    recovered = Path(report["destination"])
    old = settings.DATA_DIR / "restore_previous"
    if old.exists():
        raise ValueError("Предыдущее восстановление не завершено. Перезапустите приложение.")
    names = ("catalog.sqlite3", "profiles.enc", "files")
    registry = list(Backup.objects.order_by("created_at").values())
    marker = settings.DATA_DIR / "restore_pending.json"
    original = [name for name in names if (settings.DATA_DIR / name).exists()]
    atomic_write(marker, json.dumps({"names": names, "original": original}).encode())
    connections.close_all()
    try:
        old.mkdir()
        for name in names:
            target = settings.DATA_DIR / name
            if target.exists():
                target.rename(old / name)
            incoming = recovered / name
            if incoming.exists():
                incoming.rename(target)
        # Keep the backup registry outside the restored timeline.
        from django.core.management import call_command
        call_command("migrate", interactive=False, verbosity=0)
        for record in registry:
            identifier = record.pop("id")
            Backup.objects.update_or_create(pk=identifier, defaults=record)
        audit(actor, "База восстановлена", backup.pk, report)
        connections.close_all()
        marker.unlink()
    except Exception:
        connections.close_all()
        recover_interrupted_restore()
        raise
    # Once committed, a cleanup failure must not turn a successful restore into an error.
    shutil.rmtree(old, ignore_errors=True)
    if old.exists():
        logger.warning("Restored successfully; previous workspace cleanup deferred until restart")
    return report


def recover_interrupted_restore():
    marker = settings.DATA_DIR / "restore_pending.json"
    if not marker.exists():
        shutil.rmtree(settings.DATA_DIR / "restore_previous", ignore_errors=True)
        return
    old = settings.DATA_DIR / "restore_previous"
    original = json.loads(marker.read_text()).get("original")
    for name in ("catalog.sqlite3", "profiles.enc", "files"):
        previous = old / name
        target = settings.DATA_DIR / name
        if previous.exists():
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink(missing_ok=True)
            previous.rename(target)
        elif original is not None and name not in original:
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink(missing_ok=True)
    marker.unlink()
    shutil.rmtree(old, ignore_errors=True)
