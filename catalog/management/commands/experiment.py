"""Repeat the measured demonstration only in a freshly seeded isolated workspace."""
import json
from pathlib import Path
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from catalog.backups import apply_backup, create_backup, verify_backup
from catalog.metrics import calculate
from catalog.models import DataFile, Dataset, Profile, Snapshot
from catalog.services import add_file, archive_file, execute_action, request_action
from catalog.storage import blob_path, read_file, workspace_lock


class Command(BaseCommand):
    help = "Measure duplicate removal, metadata repair, compression, and full/incremental recovery."

    def add_arguments(self, parser):
        parser.add_argument("--confirm-demo", action="store_true")
        parser.add_argument("--output", required=True)

    def handle(self, *args, **options):
        if not options["confirm_demo"]:
            raise CommandError("Используйте --confirm-demo только на отдельной учебной базе.")
        if Dataset.objects.count() != 6 or DataFile.objects.count() != 8:
            raise CommandError("Эксперимент рассчитан на свежую базу команды demo.")
        with workspace_lock():
            actor = Profile.objects.get(role="admin").user
            before = calculate()
            full = create_backup("full", actor)
            duplicates = [group["files"][1]["id"] for group in before["duplicate_groups"]]
            expected_raw = expected_physical = 0
            for identifier in duplicates:
                file = DataFile.objects.get(pk=identifier)
                expected_raw += file.size
                expected_physical += blob_path(file.pk).stat().st_size
                file.duplicate_confirmed = True
                file.save(update_fields=["duplicate_confirmed"])
                item = request_action(file, "delete", actor, "Эксперимент с контролируемыми копиями")
                execute_action(item, actor, True)
            after_dedup = calculate()
            assert before["bytes"] - after_dedup["bytes"] == expected_raw
            assert before["physical_bytes"] - after_dedup["physical_bytes"] == expected_physical
            incomplete = Dataset.objects.get(authors="")
            incomplete.authors = "Исследовательская группа 6"
            incomplete.description = "Смоделированные ежедневные измерения для контрольного опыта."
            incomplete.save()
            after_metadata = calculate()
            archived = DataFile.objects.exclude(status="deleted").first()
            original = read_file(archived)
            size_before = blob_path(archived.pk).stat().st_size
            archive_file(archived)
            assert read_file(archived) == original
            size_after = blob_path(archived.pk).stat().st_size
            added = add_file(archived.dataset, "additional.csv",
                             b"date,temp_air,humidity\n2025-01-03,12,52\n", actor)
            target = calculate()
            incremental = create_backup("incremental", actor)
            full_report = verify_backup(full, actor)
            incremental_report = verify_backup(incremental, actor)
            assert full_report["files_verified"] == 8
            assert incremental_report["files_verified"] == 7
            apply_backup(full, actor)
            assert DataFile.objects.exclude(status="deleted").count() == 8
            assert calculate()["bytes"] == before["bytes"]
            apply_backup(incremental, "admin")
            assert DataFile.objects.exclude(status="deleted").count() == 7
            assert calculate()["bytes"] == target["bytes"]
            restored = DataFile.objects.get(pk=added.pk)
            assert read_file(restored) == b"date,temp_air,humidity\n2025-01-03,12,52\n"
            result = {
                "data": "Синтетические наблюдения команды demo, 6 наборов, 8 исходных файлов",
                "before": before, "after_deduplication": after_dedup, "after_metadata": after_metadata,
                "expected_raw_saving": expected_raw, "actual_raw_saving": before["bytes"] - after_dedup["bytes"],
                "expected_physical_saving": expected_physical,
                "actual_physical_saving": before["physical_bytes"] - after_dedup["physical_bytes"],
                "archive_before": size_before, "archive_after": size_after,
                "full_restore": full_report, "incremental_restore": incremental_report,
                "live_full_restore": "passed", "live_incremental_restore": "passed",
                "download_after_restore": "passed",
            }
            Path(options["output"]).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            self.stdout.write(self.style.SUCCESS(
                f"Эксперимент пройден. Индекс {before['index']} → {after_metadata['index']}; "
                f"освобождено {expected_physical} байт; восстановлены полная и инкрементальная копии."
            ))
