"""One archived CSV for the coursework demonstration, without changing user files."""
from datetime import date, timedelta
from django.db import transaction
from django.utils import timezone
from .models import AuditEvent, Category, DataFile, Dataset, Source
from .services import add_file, archive_file, audit
from .storage import blob_path, remove_profile, workspace_lock

MARKER = "Пример архива подготовлен"
CONTENT = (b"date,temperature_c,relative_humidity_pct\n"
           b"2025-01-15,20.1,45\n2025-01-16,20.4,46\n2025-01-17,20.2,44\n")


def seed_archive_example(actor=None):
    with workspace_lock():
        if (AuditEvent.objects.filter(action=MARKER).exists() or
                DataFile.objects.filter(status="archived", dataset__deleted_at__isnull=True).exists()):
            return None
        source = Source.objects.filter(folder="uci_air_quality_v1").select_related("category").first()
        if source is None:
            return None
        category = Category.objects.filter(name="Долгосрочные").first() or source.category
        now = timezone.now()
        # Dates are explicitly simulated; respect a shortened custom retention period.
        age = min(450, max(category.retention_days - 1, 0))
        inactive_days = min(400, age)
        file = None
        try:
            with transaction.atomic():
                dataset = Dataset.objects.create(
                    title="Пример архивированных наблюдений",
                    description="Искусственные данные: три наблюдения температуры и влажности. "
                                "Набор создан для демонстрации просмотра архивированных файлов.",
                    authors="Учебный пример", subject="Температура и влажность",
                    keywords="архив, пример, температура, влажность",
                    category=category, owner_id=source.owner_id,
                    laboratory_id=source.laboratory_id, department=source.department,
                    start_date=date(2025, 1, 15), end_date=date(2025, 1, 17),
                )
                file = add_file(dataset, "archived_observations.csv", CONTENT, actor, dates={
                    "created_at": now - timedelta(days=age),
                    "modified_at": now - timedelta(days=inactive_days),
                    "source_access_at": None,
                    "user_access_at": now - timedelta(days=inactive_days),
                    "date_origin": "Учебный пример; даты хранения условные",
                })
                archive_file(file, actor)
                audit(actor, MARKER, dataset.pk, "Один искусственный CSV; даты хранения условные")
            return file
        except Exception:
            if file is not None:
                blob_path(file.pk).unlink(missing_ok=True)
                remove_profile(file.pk)
            raise
