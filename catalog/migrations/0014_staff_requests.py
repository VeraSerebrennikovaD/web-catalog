from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("catalog", "0013_retention_categories")]

    operations = [
        migrations.AddField(
            model_name="profile", name="requests_seen_through",
            field=models.PositiveBigIntegerField(default=0),
        ),
        migrations.AlterField(
            model_name="actionrequest", name="action",
            field=models.CharField(max_length=12, choices=[("archive", "Архивировать"), ("delete", "Удалить")]),
        ),
    ]
