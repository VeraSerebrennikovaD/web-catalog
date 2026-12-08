from django.db import migrations


def categorize(apps, schema_editor):
    from catalog.dashboard_examples import categorize_air_quality
    categorize_air_quality(apps)


class Migration(migrations.Migration):
    dependencies = [("catalog", "0006_dashboard_and_structure")]
    operations = [migrations.RunPython(categorize, migrations.RunPython.noop)]
