"""Default storage policies for new installations and demonstration imports."""
from .models import Category


def retention_categories():
    # Existing settings are kept: editing a policy must survive later imports.
    result = {}
    for name, retention_days, archive_days in (
        ("Краткосрочные", 90, 30),
        ("Среднесрочные", 365, 90),
        ("Долгосрочные", 1825, 365),
    ):
        result[name], _ = Category.objects.get_or_create(name=name, defaults={
            "retention_days": retention_days,
            "archive_days": archive_days,
            "auto_archive": True,
        })
    return result
