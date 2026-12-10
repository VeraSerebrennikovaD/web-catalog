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
            if entry and entry.file.dataset.deleted_at:
                # Retain this link as a tombstone: automatic inventory must not recreate deleted data.
                report["unchanged"] += 1
                continue
            if entry:
                from .permissions import can_edit
                if not can_edit(actor, entry.file.dataset):
                    raise ValueError("Нет права изменять набор, связанный с этим файлом.")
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
                    department=source.department, laboratory=source.laboratory,
                    description=f"Источник {source.name}, файл {relative}",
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
    if file.status == "deleted" or file.dataset.deleted_at:
        raise ValueError("Файл уже удалён.")
    if action == "archive" and file.status == "archived":
        raise ValueError("Файл уже находится в архиве.")
    requester = actor if getattr(actor, "pk", None) else None
    pending = ActionRequest.objects.filter(file=file, action=action, state="pending", requested_by=requester).first()
    if pending:
        return pending
    item = ActionRequest.objects.create(file=file, action=action,
        requested_by=requester, reason=reason)
    audit(actor, "Запрос операции", file.id, action + " — " + reason)
    return item


def request_dataset_deletion(dataset, actor):
    if dataset.deleted_at:
        raise ValueError("Набор уже удалён.")
    item = ActionRequest.objects.filter(dataset=dataset, action="delete", state="pending", requested_by=actor).first()
    if item:
        return item
    item = ActionRequest.objects.create(dataset=dataset, action="delete", requested_by=actor,
        reason="Удалить набор вместе со всеми его файлами")
    audit(actor, "Запрошено удаление набора", dataset.pk, dataset.title)
    return item


def delete_dataset_contents(dataset, actor):
    files = list(dataset.files.all())
    for file in files:
        if file.status != "deleted":
            read_file(file)
    if not dataset.deleted_at:
        # Record the entire deletion before touching payloads, so interrupted cleanup can resume.
        with transaction.atomic():
            dataset.deleted_at = timezone.now()
            dataset.save(update_fields=["deleted_at"])
            dataset.files.update(status="deleted")
            audit(actor, "Набор удалён", dataset.pk, {"title": dataset.title,
                "files": [file.filename for file in files]})
    for file in files:
        blob_path(file.pk).unlink(missing_ok=True)
        remove_profile(file.pk)
    ActionRequest.objects.filter(file__dataset=dataset, state="pending", action="delete").update(
        state="done", completed_at=timezone.now())
    ActionRequest.objects.filter(file__dataset=dataset, state="pending", action="archive").update(
        state="rejected", completed_at=timezone.now())
    ActionRequest.objects.filter(dataset=dataset, state="pending", action="delete").update(
        state="done", completed_at=timezone.now())


def execute_action(item, actor, accept):
    if item.state != "pending":
        raise ValueError("Этот запрос уже обработан.")
    if item.action not in ("archive", "delete") or (item.dataset_id and item.action != "delete"):
        raise ValueError("Эта операция больше не поддерживается.")
    if item.dataset_id:
        if accept:
            delete_dataset_contents(item.dataset, actor)
        target = item.dataset_id
    elif accept and item.action == "archive":
        if item.file.status == "deleted" or item.file.dataset.deleted_at:
            raise ValueError("Файл уже удалён. Отклоните этот запрос.")
        archive_file(item.file, actor)
        target = item.file_id
    elif accept:
        file = item.file
        if file.status != "deleted" and item.reason == "Удаление давно не используемого файла":
            from .metrics import config, is_inactive
            if not is_inactive(file, config().dark_days, timezone.now()):
                raise ValueError("Файл снова использовался. Отклоните запрос и пересмотрите необходимость удаления.")
        if file.status != "deleted":
            read_file(file)  # Verify bytes before changing the recorded state.
        if item.reason == "Подтверждённая полная копия" and file.duplicate_confirmed and file.status != "deleted":
            if not DataFile.objects.filter(sha256=file.sha256).exclude(pk=file.pk).exclude(status="deleted").exists():
                raise ValueError("Оставляемая копия отсутствует. Повторите анализ дубликатов.")
        file.status = "deleted"
        file.save(update_fields=["status"])
        blob_path(file.id).unlink(missing_ok=True)
        remove_profile(file.id)
        ActionRequest.objects.filter(file=file, state="pending", action="archive").update(
            state="rejected", completed_at=timezone.now())
        ActionRequest.objects.filter(file=file, state="pending", action="delete").exclude(pk=item.pk).update(
            state="done", completed_at=timezone.now())
        target = file.id
    else:
        target = item.file_id
    item.state = "done" if accept else "rejected"
    item.completed_at = timezone.now()
    item.save()
    audit(actor, "Операция выполнена" if accept else "Запрос отклонён", target, item.action)


def archive_file(file, actor=None):
    """Keep a readable encrypted payload; callers hold workspace_lock during the transition."""
    if file.status != "active":
        return False
    raw = read_file(file)
    path = blob_path(file.pk)
    before = path.read_bytes()
    compressed = cipher().encrypt(b"SCAT1\0gzip\0" + gzip.compress(raw, mtime=0))
    # Never increase stored size. Repeating after an interrupted DB write is safe.
    stored = compressed if len(compressed) < len(before) else before
    if len(stored) < len(before):
        atomic_write(path, stored)
    with transaction.atomic():
        file.status = "archived"
        file.save(update_fields=["status"])
        audit(actor, "Перевод в архив", file.pk, {
            "category": file.dataset.category.name,
            "before_bytes": len(before), "after_bytes": len(stored),
        })
    return True


def activate_file(file, actor):
    """Return a readable file to work without changing its retention age."""
    if file.status != "archived" or file.dataset.deleted_at:
        raise ValueError("Вернуть в активные можно только файл из архива.")
    read_file(file)
    with transaction.atomic():
        file.status = "active"
        file.user_access_at = timezone.now()
        file.save(update_fields=["status", "user_access_at"])
        ActionRequest.objects.filter(file=file, action="archive", state="pending").update(
            state="rejected", completed_at=timezone.now())
        audit(actor, "Возврат из архива", file.pk, file.filename)


def retention_tick(actor=None, datasets=None):
    now = timezone.now()
    requested = archived = 0
    scope = DataFile.objects.all()
    if datasets is not None:
        scope = scope.filter(dataset__in=datasets)
    for file in scope.select_related("dataset__category").exclude(status="deleted"):
        category = file.dataset.category
        if file.created_at and (now - file.created_at).total_seconds() >= category.retention_days * 86400:
            existed = ActionRequest.objects.filter(file=file, action="delete",
                                                    state__in=["pending", "rejected"]).exists()
            if not existed:
                request_action(file, "delete", actor, "Истёк срок хранения по категории")
                requested += 1
        elif category.auto_archive and file.status == "active" and file.last_access and (
                now - file.last_access).total_seconds() >= category.archive_days * 86400:
            archived += archive_file(file, actor)
    # Retrying interrupted physical deletion is idempotent.
    for file in scope.filter(status="deleted"):
        blob_path(file.id).unlink(missing_ok=True)
        remove_profile(file.id)
    return {"requested": requested, "archived": archived}
