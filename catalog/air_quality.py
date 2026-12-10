"""Import verified UCI fixtures through the same inventory path used by the UI."""
import json
from datetime import date, timedelta
from pathlib import Path
from django.conf import settings
from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone
from .metrics import calculate
from .models import DataFile, Profile, Snapshot, Source, Laboratory, Membership
from .retention_categories import retention_categories
from .services import audit, refresh_profile, scan_source
from .storage import atomic_write, digest, get_profile, remove_profile, workspace_lock

FOLDER = "uci_air_quality_v1"
ATTRIBUTION = "Saverio De Vito; UCI Air Quality (2008), DOI: 10.24432/C59K5F"
DESCRIPTION = ("Наблюдения за качеством воздуха из коллекции UCI Air Quality. "
               "В проекте представлены месячные наблюдения и отдельные тестовые файлы "
               "для проверки качества данных.")


def load_manifest(root=None):
    root = Path(root or settings.BASE_DIR / "data" / "air_quality")
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if manifest["fixture_version"] != "uci-air-quality-1":
        raise ValueError("Неизвестная версия комплекта UCI.")
    if digest((root / "raw" / "AirQualityUCI.csv").read_bytes()) != manifest["raw_sha256"]:
        raise ValueError("Повреждён исходник UCI.")
    seen = set()
    for item in manifest["files"]:
        relative = Path(item["path"])
        if relative.is_absolute() or ".." in relative.parts or item["path"] in seen:
            raise ValueError("Некорректный путь в манифесте UCI.")
        seen.add(item["path"])
        data = (root / "prepared" / relative).read_bytes()
        if digest(data) != item["sha256"] or len(data) != item["size"]:
            raise ValueError("Повреждён вариант UCI: " + item["path"])
    return root, manifest


def verify_profiles(source, manifest):
    result = {}
    for item in manifest["files"]:
        file = source.sourceentry_set.get(relative_path=item["path"]).file
        if file.sha256 != item["sha256"] or file.status == "deleted":
            raise ValueError("Файл отличается от контрольного комплекта: " + item["path"])
        profile = get_profile(file.pk)
        if item["expected"] is not None and profile.get("counts") != item["expected"]:
            raise ValueError("Профиль не совпадает с эталоном: " + item["path"])
        result[item["path"]] = profile.get("counts", {})
    return result


def import_air_quality(owner_name=None):
    root, manifest = load_manifest()  # Validate the entire package before any database writes.
    with workspace_lock():
        if Source.objects.filter(folder=FOLDER).exists():
            return {"already_loaded": True}
        owner = None
        if User.objects.exists():
            owner = User.objects.filter(username=owner_name or "owner", profile__role="owner").first()
            if owner is None:
                raise ValueError("Укажите --owner с логином существующего владельца данных.")
        elif owner_name:
            raise ValueError("Указанный владелец не существует.")
        inbox = settings.DATA_DIR / "inbox" / FOLDER
        for item in manifest["files"]:
            target = inbox / item["path"]
            if target.exists() and digest(target.read_bytes()) != item["sha256"]:
                raise ValueError("В папке источника есть изменённый файл: " + item["path"])
        for item in manifest["files"]:
            atomic_write(inbox / item["path"], (root / "prepared" / item["path"]).read_bytes())
        existing_blobs = set((settings.DATA_DIR / "files").glob("*.enc"))
        try:
            with transaction.atomic():
                if owner is None:
                    for role in ("admin", "owner", "steward", "auditor"):
                        password = "admin" if role == "admin" else None
                        user = User.objects.create_user(role, email=role + "@example.test", password=password)
                        Profile.objects.create(user=user, role=role, can_create_data=role != "auditor",
                                               must_change_password=role != "admin")
                        if role == "owner":
                            owner = user
                categories = retention_categories()
                category = categories["Долгосрочные"]
                lab, _ = Laboratory.objects.get_or_create(name="Учебная группа мониторинга воздуха")
                Membership.objects.get_or_create(user=owner, laboratory=lab)
                steward = User.objects.filter(username="steward", profile__role="steward").first()
                if steward:
                    Membership.objects.get_or_create(user=steward, laboratory=lab)
                source = Source.objects.create(name="UCI Air Quality — учебный эксперимент", folder=FOLDER,
                    owner=owner, category=category, department=lab.name, laboratory=lab)
                scan = scan_source(source, owner)
                if scan["errors"] or scan["added"] != len(manifest["files"]):
                    raise ValueError("Инвентаризация UCI не завершена: " + str(scan))
                entries = {e.relative_path: e for e in source.sourceentry_set.select_related("file__dataset")}
                # The reference, intentionally broken version and exact copy belong to one object.
                reference_path = "control/air_quality_reference.csv"
                relations = [(reference_path, "control/air_quality_errors.csv")]
                relations.extend(manifest["duplicates"])
                for original, variant in relations:
                    file = entries[variant].file
                    old_dataset = file.dataset
                    target = entries[original].file.dataset
                    file.dataset = target
                    file.version = max(target.files.values_list("version", flat=True), default=0) + 1
                    file.save(update_fields=["dataset", "version"])
                    if not old_dataset.files.exists():
                        old_dataset.delete()
                now = timezone.now()
                for item in manifest["files"]:
                    file = DataFile.objects.select_related("dataset").get(pk=entries[item["path"]].file_id)
                    dataset = file.dataset
                    role = item["role"]
                    if role not in ("duplicate", "errors"):
                        dataset.category = categories["Краткосрочные" if role == "reference" else
                                                      "Долгосрочные" if role == "monthly" else "Среднесрочные"]
                        dataset.title = ("UCI Air Quality — " + item["month"] if role == "monthly" else
                                         "UCI Air Quality — контрольные версии" if role == "reference" else
                                         "UCI Air Quality — источник и происхождение")
                        dataset.authors = "" if item["path"] == manifest["incomplete_metadata"] else ATTRIBUTION
                        dataset.description = DESCRIPTION
                        dataset.subject = "Мониторинг качества воздуха"
                        dataset.keywords = "UCI, Air Quality, CO, бензол, влажность, температура"
                        if item["period"]:
                            dataset.start_date, dataset.end_date = map(date.fromisoformat, item["period"])
                        dataset.save()
                    month = item.get("month", "2004-03" if "2004-03_copy" in item["path"] else "")
                    inactive = 210 if month in ("2004-03", "2004-06", "2004-09", "2004-12") else 10
                    age = 800 if month == "2004-05" else max(60, inactive + 30)
                    file.created_at = now - timedelta(days=age)
                    file.modified_at = now - timedelta(days=inactive)
                    file.source_access_at = now - timedelta(days=inactive)
                    file.user_access_at = None
                    file.source_owner = "UCI; импорт учебного сценария"
                    file.date_origin = "Смоделировано относительно импорта; не история использования UCI"
                    file.purpose = "backup" if role == "duplicate" else "derived" if role == "errors" else "original"
                    file.save()
                # Refresh after all date ranges and version relations have been established.
                for entry in source.sourceentry_set.select_related("file__dataset"):
                    refresh_profile(entry.file)
                verify_profiles(source, manifest)
                from .organization_examples import seed_organization
                seed_organization()
                from .demo_setup import update_demo_access
                update_demo_access()
                from .archive_examples import seed_archive_example
                seed_archive_example()
                from .request_examples import seed_request_examples
                seed_request_examples()
                Snapshot.objects.create(result=calculate())
                Snapshot.objects.create(result=calculate(owner), owner=owner)
                audit(owner, "UCI Air Quality импортирован", source.pk,
                      "9357 реальных наблюдений; искусственные дефекты и история описаны в манифесте")
        except Exception:
            # SQL rolls back; remove only blobs/profiles created by this import under the lock.
            for path in set((settings.DATA_DIR / "files").glob("*.enc")) - existing_blobs:
                path.unlink(missing_ok=True)
                remove_profile(path.stem)
            raise
        return {"already_loaded": False, "files": len(manifest["files"]), "observations": 9357}
