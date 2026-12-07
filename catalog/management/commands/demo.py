import csv
import io
import secrets
from datetime import date, timedelta
from pathlib import Path
from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from catalog.metrics import calculate
from catalog.models import Category, Dataset, Profile, Snapshot, Source
from catalog.services import add_file, audit
from catalog.storage import atomic_write, workspace_lock


class Command(BaseCommand):
    help = "Create reproducible simulated laboratory datasets and four demo accounts."

    def handle(self, *args, **options):
        with workspace_lock():
            if Dataset.objects.exists() or User.objects.exists():
                raise CommandError("Данные уже существуют. Демо создаётся только в пустой базе.")
            credentials = []
            accounts = {}
            for role in ("admin", "owner", "steward", "auditor"):
                password = secrets.token_urlsafe(12)
                user = User.objects.create_user(role, email=role + "@example.test", password=password)
                Profile.objects.create(user=user, role=role)
                accounts[role] = user
                credentials.append(role + "  " + password)
            users_file = settings.DATA_DIR / "demo_accounts.txt"
            atomic_write(users_file, ("Учебные учётные записи, сгенерированные при первом запуске\n\n"
                         + "\n".join(credentials) + "\n").encode())
            users_file.chmod(0o600)
            observations = Category.objects.create(name="Наблюдения", archive_days=180, retention_days=730,
                                                   auto_archive=False)
            experiments = Category.objects.create(name="Эксперименты", archive_days=90, retention_days=365,
                                                   auto_archive=False)
            reports = Category.objects.create(name="Отчёты", archive_days=365, retention_days=1095,
                                               auto_archive=False)
            now = timezone.now()
            for index in range(6):
                category = [observations, experiments, reports][index % 3]
                dataset = Dataset.objects.create(
                    title=["Метеонаблюдения Москвы", "Качество городского воздуха",
                           "Микроклимат лаборатории", "Сравнение датчиков влажности",
                           "Температура исследовательской камеры", "Контрольные измерения"][index],
                    owner=accounts["owner"], category=category,
                    department=["Лаборатория климата", "Лаборатория экологии"][index % 2],
                    authors="" if index == 5 else "Исследовательская группа " + str(index + 1),
                    description="" if index == 5 else "Смоделированные ежедневные измерения датчиков.",
                    subject="Экология", keywords="наблюдения, температура, воздух",
                    start_date=date(2025, 1, 1), end_date=date(2025, 1, 31),
                )
                stream = io.StringIO()
                writer = csv.writer(stream)
                writer.writerow(["date", "temp_air", "humidity"])
                for day in range(1, 31):
                    temperature = 5 + index + day / 10
                    humidity = 140 if day in (5, 12) and index % 2 else 40 + day % 20
                    value = "" if day == 20 and index == 5 else temperature
                    observed = "2024-12-01" if index == 3 and day == 25 else f"2025-01-{day:02}"
                    writer.writerow([observed, value, humidity])
                raw = stream.getvalue().encode()
                days = 900 if index == 4 else 200 if index >= 2 else 10
                dates = {"created_at": now - timedelta(days=days + 30),
                         "modified_at": now - timedelta(days=days),
                         "source_access_at": now - timedelta(days=days), "user_access_at": None,
                         "date_origin": "Демонстрационные даты, обоснованное моделирование"}
                add_file(dataset, f"observations_{index + 1}.csv", raw, accounts["owner"], dates=dates)
                if index in (0, 2):
                    add_file(dataset, f"observations_{index + 1}_copy.csv", raw, accounts["owner"],
                             purpose="backup", dates=dates)
            inbox = settings.DATA_DIR / "inbox" / "example_lab"
            inbox.mkdir(parents=True, exist_ok=True)
            (inbox / "measurements.csv").write_text(
                "date;temp_air;humidity\n2025-01-01;12;51\n2025-01-02;13;54\n", encoding="utf-8")
            (inbox / "readme.txt").write_text("Учебные измерения для инвентаризации.", encoding="utf-8")
            Source.objects.create(name="Учебная папка лаборатории", folder="example_lab",
                                  owner=accounts["owner"], category=observations, department="Лаборатория климата")
            Snapshot.objects.create(result=calculate())
            Snapshot.objects.create(result=calculate(accounts["owner"]), owner=accounts["owner"])
            audit("system", "Демонстрационные данные созданы", detail="6 наборов, 8 CSV; синтетические данные")
            self.stdout.write(self.style.SUCCESS("Демо готово. Учётные записи находятся в runtime/demo_accounts.txt"))
