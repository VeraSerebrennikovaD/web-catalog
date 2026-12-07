import gzip
import os
from datetime import datetime, timezone as dt_timezone
from pathlib import Path
from django.conf import settings
from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from .models import AuditEvent, DataFile, Dataset, SourceEntry, ActionRequest
from .profiling import build_profile
from .storage import atomic_write, blob_path, cipher, digest, get_profile, put_profile, read_file, remove_profile


def audit(actor, action, target="", detail=""):
    username = getattr(actor, "username", None) or str(actor or "system")
    AuditEvent.objects.create(actor=username, action=action, target=str(target), detail=str(detail))


def refresh_profile(file, rules=None):
    profile = build_profile(read_file(file), file.filename, file.dataset, rules)
    put_profile(file.id, profile)
    apply_profile(file, profile)
    return profile


def apply_profile(file, profile):
    file.searchable_columns = " ".join(
        " ".join(str(c.get(key, "") or "") for key in ("name", "description", "unit"))
        for c in profile.get("columns", [])
    )
    counts = profile.get("counts", {})
    file.error_fraction = counts.get("affected", 0) / max(counts.get("rows", 0), 1)
    file.save(update_fields=["searchable_columns", "error_fraction"])


def add_file(dataset, filename, data, actor, purpose="original", dates=None):
    if len(data) > settings.MAX_FILE_BYTES:
        raise ValueError("Размер одного файла превышает 50 МБ.")
    filename = Path(filename.replace("\\", "/")).name
    if not filename or len(filename) > 255:
        raise ValueError("Недопустимое имя файла.")
    profile = build_profile(data, filename, dataset)
    file = DataFile(
        dataset=dataset, filename=filename, kind=Path(filename).suffix.lower().lstrip(".") or "other",
        size=len(data), compressed_size=len(gzip.compress(data, mtime=0)), sha256=digest(data),
        purpose=purpose, created_at=timezone.now(), modified_at=timezone.now(),
        user_access_at=timezone.now(),
        version=(dataset.files.aggregate(last=Max("version"))["last"] or 0) + 1,
    )
    for key, value in (dates or {}).items():
        setattr(file, key, value)
    path = blob_path(file.id)
    try:
        atomic_write(path, cipher().encrypt(b"SCAT1\0plain\0" + data))
        put_profile(file.id, profile)
        with transaction.atomic():
            file.save()
            apply_profile(file, profile)
            audit(actor, "Файл добавлен", file.id, f"{filename}; SHA-256 {file.sha256}")
    except Exception:
        path.unlink(missing_ok=True)
        remove_profile(file.id)
        raise
    return file


def source_path(folder):
    root = (settings.DATA_DIR / "inbox").resolve()
    selected = (root / folder).resolve()
    if not selected.is_relative_to(root):
        raise ValueError("Папка источника должна находиться внутри runtime/inbox.")
    if not selected.is_dir():
        raise ValueError("Папка источника недоступна. Создайте её в runtime/inbox.")
    return selected


def timestamp(value):
    return datetime.fromtimestamp(value, dt_timezone.utc)


def scan_source(source, actor):
    root = source_path(source.folder)
    report = {"added": 0, "unchanged": 0, "errors": []}
    seen = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        if not path.resolve().is_relative_to(root):
            continue
        relative = path.relative_to(root).as_posix()
        seen.append(relative)
        try:
            before = path.stat()
            if before.st_size > settings.MAX_FILE_BYTES:
                raise ValueError("Размер превышает 50 МБ.")
            raw = path.read_bytes()
            after = path.stat()
            if before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns:
                raise ValueError("Файл изменился во время сканирования. Повторите операцию.")
            checksum = digest(raw)
            entry = SourceEntry.objects.filter(source=source, relative_path=relative).first()
            if entry and entry.sha256 == checksum:
                entry.missing = False
                entry.save(update_fields=["missing"])
                report["unchanged"] += 1
                continue
            created = getattr(before, "st_birthtime", None)
            if created is None and os.name == "nt":
                created = before.st_ctime
            try:
                owner = path.owner()
            except (OSError, NotImplementedError, KeyError):
                owner = str(getattr(before, "st_uid", ""))

            # Capture access before hashing. Never refresh it from the scanner's own later reads.
            dates = {
                "created_at": timestamp(created) if created else None,
                "modified_at": timestamp(before.st_mtime),
                "source_access_at": entry.file.source_access_at if entry else timestamp(before.st_atime),
                "user_access_at": None, "source_owner": owner,
                "date_origin": "Файловая система; создание недоступно" if not created else "Файловая система",
            }
            with transaction.atomic():
                dataset = entry.file.dataset if entry else Dataset.objects.create(
                    title=path.stem, category=source.category, owner=source.owner,
                    department=source.department, description=f"Источник {source.name}, файл {relative}",
                )
                file = add_file(dataset, path.name, raw, actor, dates=dates)
                SourceEntry.objects.update_or_create(source=source, relative_path=relative,
                    defaults={"sha256": checksum, "file": file, "missing": False})
            report["added"] += 1
        except (OSError, ValueError) as error:
            report["errors"].append(f"{relative} — {error}")
    SourceEntry.objects.filter(source=source).exclude(relative_path__in=seen).update(missing=True)
    source.scanned_at = timezone.now()
    source.save(update_fields=["scanned_at"])
    audit(actor, "Инвентаризация", source.name, report)
    return report


def request_action(file, action, actor, reason):
    if action not in ("archive", "delete"):
        raise ValueError("Неизвестная операция.")
    if file.status == "deleted":
        raise ValueError("Файл уже удалён.")
    if action == "archive" and file.status == "archived":
        raise ValueError("Файл уже в архиве.")
    pending = ActionRequest.objects.filter(file=file, action=action, state="pending").first()
    if pending:
        return pending
    item = ActionRequest.objects.create(file=file, action=action,
        requested_by=actor if getattr(actor, "pk", None) else None, reason=reason)
    audit(actor, "Запрос операции", file.id, action + " — " + reason)
    return item


def archive_file(file):
    # The encrypted payload records its format, so recovery can always identify compression.
    raw = read_file(file)
    atomic_write(blob_path(file.id), cipher().encrypt(b"SCAT1\0gzip\0" + gzip.compress(raw, mtime=0)))
    file.status = "archived"
    file.save(update_fields=["status"])


def execute_action(item, actor, accept):
    if item.state != "pending":
        raise ValueError("Этот запрос уже обработан.")
    file = item.file
    if accept:
        if file.status == "deleted" and item.action != "delete":
            raise ValueError("Файл уже удалён.")
        if file.status != "deleted":
            read_file(file)  # Verify bytes before changing the recorded state.
        if item.action == "delete" and file.duplicate_confirmed and file.status != "deleted":
            if not DataFile.objects.filter(sha256=file.sha256).exclude(pk=file.pk).exclude(status="deleted").exists():
                raise ValueError("Оставляемая копия отсутствует. Повторите анализ дубликатов.")
        if item.action == "archive":
            archive_file(file)
        else:
            file.status = "deleted"
            file.save(update_fields=["status"])
        if item.action == "delete":
            # A tombstone is durable before unlinking, allowing cleanup after interrupted deletion.
            blob_path(file.id).unlink(missing_ok=True)
            remove_profile(file.id)
    item.state = "done" if accept else "rejected"
    item.completed_at = timezone.now()
    item.save()
    audit(actor, "Операция выполнена" if accept else "Запрос отклонён", file.id, item.action)


def retention_tick(actor=None):
    now = timezone.now()
    archived = requested = 0
    for file in DataFile.objects.select_related("dataset__category").exclude(status="deleted"):
        category = file.dataset.category
        if (file.status == "active" and category.auto_archive and file.last_access
                and (now - file.last_access).total_seconds() >= category.archive_days * 86400):
            archive_file(file)
            archived += 1
            audit(actor, "Автоархивирование", file.id, f"Неактивность {category.archive_days} дней")
        if file.created_at and (now - file.created_at).total_seconds() >= category.retention_days * 86400:
            existed = ActionRequest.objects.filter(file=file, action="delete",
                                                    state__in=["pending", "rejected"]).exists()
            if not existed:
                request_action(file, "delete", actor, "Истёк срок хранения по категории")
                requested += 1
    # Retrying interrupted physical deletion is idempotent.
    for file in DataFile.objects.filter(status="deleted"):
        blob_path(file.id).unlink(missing_ok=True)
        remove_profile(file.id)
    return {"archived": archived, "requested": requested}
