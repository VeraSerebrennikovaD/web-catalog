from django.db import migrations


def update_examples(apps, schema_editor):
    from catalog.demo_setup import rename_demo_department, update_demo_access
    rename_demo_department(apps)
    update_demo_access(apps)


class Migration(migrations.Migration):
    dependencies = [("catalog", "0010_deletion_and_demo_backups")]
    operations = [migrations.RunPython(update_examples, migrations.RunPython.noop)]
