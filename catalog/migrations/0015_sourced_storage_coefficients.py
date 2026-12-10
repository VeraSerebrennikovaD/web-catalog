from django.db import migrations, models


SOURCE = "Yandex Object Storage, 10.12.2026; Cloud Carbon Footprint, HDD. 30 суток, десятичный ГБ; без бесплатной квоты, репликации и охлаждения."


def update_demo_defaults(apps, schema_editor):
    Configuration = apps.get_model("catalog", "Configuration")
    Configuration.objects.using(schema_editor.connection.alias).filter(
        price=3,
        energy=0.02,
        coefficient_source="Учебные допущения для демонстрации, заменить показателями выбранного хранилища",
    ).update(price=2.212822, energy=0.000468, coefficient_source=SOURCE)


class Migration(migrations.Migration):
    dependencies = [("catalog", "0014_staff_requests")]

    operations = [
        migrations.AlterField(
            model_name="configuration", name="price",
            field=models.FloatField(default=2.212822, verbose_name="Стоимость, ₽ / ГБ / месяц"),
        ),
        migrations.AlterField(
            model_name="configuration", name="energy",
            field=models.FloatField(default=0.000468, verbose_name="Энергопотребление, кВт ч / ГБ / месяц"),
        ),
        migrations.AlterField(
            model_name="configuration", name="coefficient_source",
            field=models.CharField(default=SOURCE, max_length=300, verbose_name="Источник коэффициентов"),
        ),
        migrations.RunPython(update_demo_defaults, migrations.RunPython.noop),
    ]
