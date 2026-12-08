from django.contrib.auth.hashers import make_password
from django.db import migrations
from catalog.storage import workspace_lock


def set_requested_password(apps, schema_editor):
    User = apps.get_model("auth", "User")
    Profile = apps.get_model("catalog", "Profile")
    with workspace_lock():
        admin = User.objects.filter(username="admin").first()
        if admin and (admin.is_superuser or Profile.objects.filter(user=admin, role="admin").exists()):
            admin.password = make_password("admin")
            admin.save(update_fields=["password"])


class Migration(migrations.Migration):
    dependencies = [("catalog", "0001_initial")]
    operations = [migrations.RunPython(set_requested_password, migrations.RunPython.noop)]
