import json
import shutil
import sqlite3
import tempfile
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch
from django.conf import settings
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client, TransactionTestCase, override_settings
from django.utils import timezone
from .backups import apply_backup, backup_path, create_backup, read_package, verify_backup
from .forms import ConfigurationForm, DatasetForm
from .metrics import calculate
from .models import ActionRequest, AuditEvent, Category, DataFile, Dataset, Profile, Source
from .services import add_file, execute_action, request_action, retention_tick, scan_source
from .storage import blob_path, get_profile, read_file, workspace_lock


class CatalogTests(TransactionTestCase):
    """Regression cases cover decisions, permissions, restore chains and repeated operations."""
    reset_sequences = True

    def setUp(self):
        self.temporary = Path(tempfile.mkdtemp())
        self.override = override_settings(DATA_DIR=self.temporary)
        self.override.enable()
        (self.temporary / "django.key").write_text(settings.SECRET_KEY)
        self.users = {}
        for role in ("owner", "admin", "steward", "auditor"):
            user = User.objects.create_user(role, password="Control-password-812")
            Profile.objects.create(user=user, role=role)
            self.users[role] = user
        self.category = Category.objects.create(name="Наблюдения")
        self.dataset = Dataset.objects.create(title="Метеостанция", owner=self.users["owner"],
            category=self.category, description="Измерения", authors="Лаборатория",
            subject="Экология", department="Климат", start_date=date(2025, 1, 1), end_date=date(2025, 1, 31))
        self.raw = b"date,temp_air,humidity\n2025-01-01,10,50\n2025-01-02,11,140\n"
        self.file = add_file(self.dataset, "weather.csv", self.raw, self.users["owner"])
        self.client.force_login(self.users["admin"])

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.temporary)

    def test_file_and_document_profiles_are_encrypted(self):
        self.assertNotIn(self.raw, blob_path(self.file.pk).read_bytes())
        self.assertNotIn(b"temp_air", (self.temporary / "profiles.enc").read_bytes())
        self.assertEqual(read_file(self.file), self.raw)
        self.assertEqual(get_profile(self.file.pk)["counts"]["anomaly"], 1)

    def test_salted_password(self):
        user = self.users["owner"]
        self.assertNotEqual(user.password, "Control-password-812")
        self.assertTrue(user.check_password("Control-password-812"))
        other = self.users["auditor"]
        self.assertNotEqual(user.password, other.password)

    def test_anonymous_cannot_open_or_download(self):
        self.client.logout()
        for url in ("/", "/catalog/", f"/files/{self.file.pk}/download/", "/sources/", "/backups/"):
            self.assertEqual(self.client.get(url).status_code, 302)

    def test_every_working_screen_renders(self):
        for url in ("/", "/catalog/", f"/datasets/{self.dataset.pk}/", "/datasets/new/",
                    "/sources/", "/lifecycle/", "/preferences/", "/categories/",
                    "/backups/", "/users/", "/journal/", "/report/", "/about/"):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_auditor_cannot_mutate(self):
        self.client.force_login(self.users["auditor"])
        for url, data in [("/datasets/new/", {"title": "Changed"}),
                          ("/measure/", {}), ("/retention/", {}),
                          ("/users/", {"user": self.users["owner"].pk, "role": "admin"}),
                          (f"/files/{self.file.pk}/action/", {"action": "delete"})]:
            self.assertEqual(self.client.post(url, data).status_code, 403, url)
        self.assertEqual(self.client.get("/report/").status_code, 200)

    def test_owner_cannot_edit_other_owner(self):
        stranger = User.objects.create_user("stranger", password="Another-pass-812")
        Profile.objects.create(user=stranger)
        self.client.force_login(stranger)
        self.assertEqual(self.client.get(f"/datasets/{self.dataset.pk}/edit/").status_code, 403)
        self.assertEqual(self.client.post(f"/datasets/{self.dataset.pk}/upload/").status_code, 403)

    def test_user_cannot_escalate_at_registration(self):
        self.client.logout()
        response = self.client.post("/signup/", {"username": "new_researcher", "email": "new@example.test",
            "password1": "Control-secure-new812", "password2": "Control-secure-new812", "role": "admin"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(User.objects.get(username="new_researcher").profile.role, "owner")

    def test_csrf_required_for_mutation(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.users["admin"])
        self.assertEqual(client.post("/measure/").status_code, 403)

    def test_html_in_metadata_is_escaped(self):
        self.dataset.description = '<script>alert("x")</script>'
        self.dataset.save()
        response = self.client.get(f"/datasets/{self.dataset.pk}/")
        self.assertContains(response, "&lt;script&gt;")
        self.assertNotContains(response, '<script>alert')

    def test_search_cyrillic_column_description_casefold(self):
        response = self.client.get("/catalog/", {"q": "ТЕМПЕРАТУРА"})
        self.assertContains(response, "weather.csv")
        self.assertNotContains(self.client.get("/catalog/", {"q": "' OR 1=1 --"}), "weather.csv")

    def test_search_size_and_unknown_date(self):
        response = self.client.get("/catalog/", {"min": self.file.size + 1})
        self.assertNotContains(response, "weather.csv")
        response = self.client.get("/catalog/", {"before": "not-a-date"})
        self.assertContains(response, "Проверьте диапазон")

    def test_invalid_csv_does_not_create_file(self):
        before = DataFile.objects.count()
        with self.assertRaises(ValueError):
            add_file(self.dataset, "bad.csv", b"a,,c\n1,2,3", self.users["owner"])
        self.assertEqual(DataFile.objects.count(), before)

    def test_profile_counts_overlapping_row_errors_once(self):
        raw = b"date,temp_air,humidity\n2024-12-01,,140\n"
        item = add_file(self.dataset, "bad-values.csv", raw, self.users["owner"])
        counts = get_profile(item.pk)["counts"]
        self.assertEqual((counts["affected"], counts["missing"], counts["anomaly"], counts["contradiction"]),
                         (1, 1, 1, 1))

    def test_nan_values_fail_verification(self):
        item = add_file(self.dataset, "nan.csv", b"temp_air,humidity\nnan,50\n", self.users["owner"])
        self.assertEqual(get_profile(item.pk)["counts"]["invalid"], 1)

    def test_metadata_date_order_validated(self):
        form = DatasetForm(data={"title": "X", "category": self.category.pk,
                                 "start_date": "2025-02-01", "end_date": "2025-01-01"})
        self.assertFalse(form.is_valid())

    def test_rule_changes_update_search_and_quality(self):
        response = self.client.post(f"/files/{self.file.pk}/rules/", {
            "description_0": "Дата", "required_0": "on",
            "description_1": "Нагрев камеры", "unit_1": "C", "required_1": "on", "max_1": "10",
            "description_2": "Влажность", "min_2": "0", "max_2": "100", "required_2": "on"})
        self.assertEqual(response.status_code, 302)
        self.file.refresh_from_db()
        self.assertIn("Нагрев камеры", self.file.searchable_columns)
        self.assertEqual(get_profile(self.file.pk)["counts"]["affected"], 1)

    def test_download_updates_real_access(self):
        self.file.user_access_at = timezone.now() - timedelta(days=500)
        self.file.save()
        self.assertEqual(calculate()["dark"], 1)
        response = self.client.get(f"/files/{self.file.pk}/download/")
        self.assertEqual(response.content, self.raw)
        self.assertEqual(calculate()["dark"], 0)

    def test_duplicate_saving_counts_only_surplus(self):
        add_file(self.dataset, "copy.csv", self.raw, self.users["owner"])
        result = calculate()
        self.assertEqual(result["duplicates"], 1)
        self.assertEqual(result["saving_bytes"], len(self.raw))

    def test_overlapping_candidates_counted_once(self):
        copy = add_file(self.dataset, "copy.csv", self.raw, self.users["owner"])
        copy.created_at = timezone.now() - timedelta(days=500)
        copy.save()
        result = calculate()
        self.assertEqual(result["saving_bytes"], len(self.raw))

    def test_last_duplicate_preserved_in_forecast(self):
        add_file(self.dataset, "copy.csv", self.raw, self.users["owner"])
        DataFile.objects.update(created_at=timezone.now() - timedelta(days=500))
        self.assertEqual(calculate()["saving_bytes"], len(self.raw))

    def test_dark_unknown_is_not_inferred(self):
        self.file.user_access_at = self.file.source_access_at = None
        self.file.created_at = None
        self.file.save()
        result = calculate()
        self.assertEqual(result["dark"], 0)
        self.assertEqual(result["unknown_access"], 1)
        self.assertIsNone(result["average_age_days"])

    def test_invalid_weights_are_rejected(self):
        form = ConfigurationForm(data={"dark_days": 180, "capacity_gb": 1, "price": 3, "energy": .02,
            "coefficient_source": "Учебные", "volume": .5, "redundancy": .5, "freshness": .5, "quality": .5})
        self.assertFalse(form.is_valid())

    def test_scanner_idempotency_versions_and_access(self):
        directory = self.temporary / "inbox" / "lab"
        directory.mkdir(parents=True)
        path = directory / "measurements.csv"
        path.write_bytes(self.raw)
        source = Source.objects.create(name="Lab", folder="lab", owner=self.users["owner"],
                                       category=self.category, department="Климат")
        first = scan_source(source, self.users["admin"])
        entry = source.sourceentry_set.get()
        access = entry.file.source_access_at
        self.assertEqual(first["added"], 1)
        self.assertEqual(scan_source(source, self.users["admin"])["unchanged"], 1)
        path.write_bytes(self.raw + b"2025-01-03,12,52\n")
        self.assertEqual(scan_source(source, self.users["admin"])["added"], 1)
        entry.refresh_from_db()
        self.assertEqual(entry.file.version, 2)
        self.assertEqual(entry.file.source_access_at, access)
        path.unlink()
        scan_source(source, self.users["admin"])
        entry.refresh_from_db()
        self.assertTrue(entry.missing)

    def test_scanner_rejects_escape_and_missing_source(self):
        source = Source.objects.create(name="Invalid", folder="../../", owner=self.users["owner"],
                                       category=self.category, department="Климат")
        with self.assertRaises(ValueError):
            scan_source(source, self.users["admin"])
        source.folder = "missing"
        with self.assertRaises(ValueError):
            scan_source(source, self.users["admin"])

    def test_retention_repeated_without_duplicate_requests(self):
        self.file.user_access_at = timezone.now() - timedelta(days=500)
        self.file.created_at = timezone.now() - timedelta(days=500)
        self.file.save()
        first = retention_tick()
        second = retention_tick()
        self.assertEqual(first, {"archived": 1, "requested": 1})
        self.assertEqual(second, {"archived": 0, "requested": 0})
        self.file.refresh_from_db()
        self.assertEqual(self.file.status, "archived")
        self.assertTrue(blob_path(self.file.pk).exists())

    def test_delete_requires_confirmation_and_preserves_audit(self):
        item = request_action(self.file, "delete", self.users["owner"], "Контроль")
        response = self.client.post(f"/lifecycle/{item.pk}/", {"decision": "accept"})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(blob_path(self.file.pk).exists())
        self.client.post(f"/lifecycle/{item.pk}/", {"confirm": "yes", "decision": "accept"})
        self.file.refresh_from_db()
        self.assertEqual(self.file.status, "deleted")
        self.assertFalse(blob_path(self.file.pk).exists())
        self.assertTrue(AuditEvent.objects.filter(action="Операция выполнена").exists())
        self.assertEqual(self.client.get(f"/files/{self.file.pk}/download/").status_code, 404)

    def test_full_incremental_restore_chain_contains_changes_and_deletes(self):
        full = create_backup("full", self.users["admin"])
        added = add_file(self.dataset, "new.csv", b"temperature\n5\n", self.users["owner"])
        request = request_action(self.file, "delete", self.users["owner"], "Контроль")
        execute_action(request, self.users["admin"], True)
        incremental = create_backup("incremental", self.users["admin"])
        manifest, payload = read_package(incremental)
        self.assertEqual(manifest["deleted"], [str(self.file.pk)])
        self.assertIn(f"files/{added.pk}.enc", payload)
        report = verify_backup(incremental, self.users["admin"])
        self.assertEqual(report["files_verified"], 1)
        self.assertEqual(report["chain_length"], 2)
        db = sqlite3.connect(Path(report["destination"]) / "catalog.sqlite3")
        self.assertEqual(db.execute("SELECT COUNT(*) FROM auth_user").fetchone()[0], 4)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM catalog_datafile WHERE status='deleted'").fetchone()[0], 1)
        db.close()

    def test_incremental_unchanged_omits_file_payloads(self):
        create_backup("full", self.users["admin"])
        incremental = create_backup("incremental", self.users["admin"])
        _, payload = read_package(incremental)
        self.assertEqual(set(payload), {"catalog.sqlite3", "profiles.enc"})

    def test_corrupted_backup_is_rejected(self):
        full = create_backup("full", self.users["admin"])
        path = backup_path(full.pk)
        path.write_bytes(path.read_bytes()[:-10])
        with self.assertRaises(ValueError):
            verify_backup(full, self.users["admin"])

    def test_incremental_requires_base(self):
        with self.assertRaises(ValueError):
            create_backup("incremental", self.users["admin"])

    def test_empty_collection_has_no_index(self):
        self.file.status = "deleted"
        self.file.save()
        result = calculate()
        self.assertIsNone(result["index"])
        self.assertEqual(result["cost_month"], 0)

    def test_owner_metrics_scope(self):
        self.assertEqual(calculate(self.users["owner"])["count"], 1)
        self.assertEqual(calculate(self.users["auditor"])["count"], 0)

    def test_role_change_requires_admin(self):
        self.client.force_login(self.users["steward"])
        response = self.client.post("/users/", {"user": self.users["owner"].pk, "role": "admin"})
        self.assertEqual(response.status_code, 403)
        self.users["owner"].profile.refresh_from_db()
        self.assertEqual(self.users["owner"].profile.role, "owner")

    def test_compressed_archive_download_and_backup(self):
        from .services import archive_file
        archive_file(self.file)
        self.file.refresh_from_db()
        self.assertEqual(self.file.status, "archived")
        self.assertEqual(read_file(self.file), self.raw)
        full = create_backup("full", self.users["admin"])
        self.assertEqual(verify_backup(full, self.users["admin"])["files_verified"], 1)

    def test_delete_retry_completes_after_interruption(self):
        item = request_action(self.file, "delete", self.users["owner"], "Контроль сбоя")
        with patch("catalog.services.remove_profile", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                execute_action(item, self.users["admin"], True)
        item.refresh_from_db()
        self.assertEqual(item.state, "pending")
        execute_action(item, self.users["admin"], True)
        item.refresh_from_db()
        self.assertEqual(item.state, "done")
        self.assertFalse(blob_path(self.file.pk).exists())

    def test_retention_rejection_is_not_recreated(self):
        self.file.created_at = timezone.now() - timedelta(days=500)
        self.file.save()
        retention_tick()
        item = ActionRequest.objects.get(file=self.file, action="delete")
        execute_action(item, self.users["admin"], False)
        self.assertEqual(retention_tick()["requested"], 0)

    def test_index_matches_manual_weighted_result(self):
        # One file, complete metadata, 1 anomalous row out of 2. Quality score = (0 + .5)/2.
        result = calculate()
        self.assertEqual(result["index"], 93.75)
        self.assertEqual(result["quality_fractions"]["anomaly"], .5)
