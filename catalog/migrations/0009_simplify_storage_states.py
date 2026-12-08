from django.db import migrations, models
from django.utils import timezone


def simplify_states(apps, schema_editor):
    # Earlier releases used a separate storage state; the encoded payload stays readable.
    apps.get_model("catalog", "DataFile").objects.filter(status="archived").update(status="active")
    apps.get_model("catalog", "ActionRequest").objects.exclude(action="delete").filter(
        state="pending").update(state="rejected", completed_at=timezone.now())


class Migration(migrations.Migration):
    dependencies = [("catalog", "0008_demo_organization")]
    operations = [
        migrations.RunPython(simplify_states, migrations.RunPython.noop),
        migrations.RemoveField(model_name="category", name="archive_days"),
        migrations.RemoveField(model_name="category", name="auto_archive"),
        migrations.AlterField(model_name="datafile", name="status", field=models.CharField(
            max_length=16, default="active", choices=[("active", "Доступен"), ("deleted", "Удалён")])),
        migrations.AlterField(model_name="actionrequest", name="action", field=models.CharField(
            max_length=12, choices=[("delete", "Удалить")])),
    ]
