from django.db import migrations
from catalog.storage import workspace_lock


def link_existing(apps, schema_editor):
    Lab = apps.get_model("catalog", "Laboratory")
    Membership = apps.get_model("catalog", "Membership")
    Position = apps.get_model("catalog", "Position")
    Profile = apps.get_model("catalog", "Profile")
    User = apps.get_model("auth", "User")
    with workspace_lock():
        for name in ("Научный сотрудник", "Инженер-исследователь", "Заведующий лабораторией",
                     "Специалист по данным", "Администратор", "Аудитор"):
            Position.objects.get_or_create(name=name)
        for user in User.objects.all():
            Profile.objects.get_or_create(user=user, defaults={"role": "admin" if user.is_superuser else "owner"})
        Profile.objects.filter(role="auditor").update(can_create_data=False)
        for model in ("Dataset", "Source"):
            for item in apps.get_model("catalog", model).objects.exclude(department=""):
                if not item.department.strip():
                    continue
                lab, _ = Lab.objects.get_or_create(name=item.department.strip())
                item.laboratory = lab
                item.save(update_fields=["laboratory"])
                Membership.objects.get_or_create(user_id=item.owner_id, laboratory=lab)
        for profile in Profile.objects.filter(role="steward"):
            for lab in Lab.objects.all():
                Membership.objects.get_or_create(user_id=profile.user_id, laboratory=lab)
        # Preserve owners and measured data; delegation is assigned explicitly by an administrator.


class Migration(migrations.Migration):
    dependencies = [("catalog", "0004_organization_access")]
    operations = [migrations.RunPython(link_existing, migrations.RunPython.noop)]
