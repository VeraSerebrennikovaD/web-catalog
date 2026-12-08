"""Labelled display examples; historical dates are simulated, never actual observations."""
from datetime import timedelta
from django.apps import apps as current_apps
from django.db import transaction
from .storage import workspace_lock


def categorize_air_quality(apps=None):
    registry = apps or current_apps
    Source = registry.get_model("catalog", "Source")
    Category = registry.get_model("catalog", "Category")
    Dataset = registry.get_model("catalog", "Dataset")
    with workspace_lock(), transaction.atomic():
        for source in Source.objects.filter(folder="uci_air_quality_v1").select_related("category"):
            base = source.category
            names = ("Экологические наблюдения", "Контрольные выборки", "Документация")
            categories = [Category.objects.get_or_create(name=name, defaults={
                "retention_days": base.retention_days})[0] for name in names]
            for entry in source.sourceentry_set.select_related("file__dataset__category"):
                dataset = entry.file.dataset
                if dataset.category.name != "UCI: научные наблюдения":
                    continue
                number = 1 if entry.relative_path.startswith("control/") else 2 if entry.relative_path == "source.txt" else 0
                dataset.category = categories[number]
                dataset.save(update_fields=["category"])
            if base.name == "UCI: научные наблюдения":
                source.category = categories[0]
                source.save(update_fields=["category"])
                if not Dataset.objects.filter(category=base).exists() and not Source.objects.filter(category=base).exists():
                    base.delete()


def seed_history():
    from .models import Snapshot, Source
    from .metrics import calculate
    with workspace_lock():
        if Snapshot.objects.filter(is_model=True).exists():
            return
        source = Source.objects.filter(folder="uci_air_quality_v1").first()
        if source is None:
            return
        entries = list(source.sourceentry_set.select_related("file__dataset").exclude(file__status="deleted"))
        if not entries:
            return
        # Reconstruct a hypothetical sequence of inventory stages from actual subsets of the UCI package.
        entries.sort(key=lambda e: (not e.relative_path.startswith("months/"), e.relative_path))
        dataset_ids = list(dict.fromkeys(e.file.dataset_id for e in entries))
        anchor = min(e.file.imported_at for e in entries)
        stages = list(zip((28, 21, 14, 7, 1), (3, 6, 9, 12, len(dataset_ids))))
        with transaction.atomic():
            for days, count in stages:
                selected = dataset_ids[:count]
                at = anchor - timedelta(days=days)
                result = calculate(datasets=selected)
                result.update(at=at.isoformat(), scenario="staged_uci_import", scope_datasets=selected)
                Snapshot.objects.create(created_at=at, result=result, is_model=True)
