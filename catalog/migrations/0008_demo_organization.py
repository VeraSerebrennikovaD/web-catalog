from django.db import migrations


def add_example(apps, schema_editor):
    from catalog.organization_examples import seed_organization
    seed_organization(apps)


class Migration(migrations.Migration):
    dependencies = [("catalog", "0007_dashboard_categories")]
    operations = [migrations.RunPython(add_example, migrations.RunPython.noop)]
