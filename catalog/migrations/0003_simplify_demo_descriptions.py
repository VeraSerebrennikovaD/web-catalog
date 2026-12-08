from django.db import migrations
from catalog.storage import workspace_lock


def simplify_descriptions(apps, schema_editor):
    old = (
        "Реальные наблюдения UCI. https://doi.org/10.24432/C59K5F\n"
        "Нормализация: −200 → пропуск; исходные значения не интерполировались. "
        "Подразделение и служебные даты — модельные. "
        "В контрольной карточке версия errors содержит 50 намеренно повреждённых строк. "
        "Реестр изменений: data/air_quality/manifest.json."
    )
    new = ("Наблюдения за качеством воздуха из коллекции UCI Air Quality. "
           "В проекте представлены месячные наблюдения и отдельные тестовые файлы "
           "для проверки качества данных.")
    with workspace_lock():
        apps.get_model("catalog", "Dataset").objects.filter(description=old).update(description=new)


class Migration(migrations.Migration):
    dependencies = [("catalog", "0002_admin_password")]
    operations = [migrations.RunPython(simplify_descriptions, migrations.RunPython.noop)]
