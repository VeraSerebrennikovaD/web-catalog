"""One-time credentials and labels for the fictional coursework accounts."""
from django.apps import apps as current_apps
from django.contrib.auth.hashers import make_password

DEMO_EMPLOYEES = {
    "owner": "Морозова Анна Сергеевна",
    "steward": "Кузнецов Дмитрий Олегович",
    "auditor": "Лебедева Елена Викторовна",
    "demo_orlov": "Орлов Михаил Андреевич",
    "demo_volkova": "Волкова Мария Игоревна",
    "demo_fedorov": "Фёдоров Павел Николаевич",
    "demo_belova": "Белова Ирина Алексеевна",
    "demo_novikov": "Новиков Артём Сергеевич",
    "demo_egorova": "Егорова Ольга Дмитриевна",
    "demo_pavlov": "Павлов Кирилл Романович",
    "demo_zaitseva": "Зайцева Наталья Петровна",
    "demo_vasiliev": "Васильев Андрей Ильич",
    "demo_smirnova": "Смирнова Дарья Максимовна",
    "demo_nikitin": "Никитин Сергей Владимирович",
}


def update_demo_access(apps=None):
    registry = apps or current_apps
    Source = registry.get_model("catalog", "Source")
    if not Source.objects.filter(folder="uci_air_quality_v1").exists():
        return
    User = registry.get_model("auth", "User")
    Profile = registry.get_model("catalog", "Profile")
    for login, full_name in DEMO_EMPLOYEES.items():
        user = User.objects.filter(username=login).first()
        profile = Profile.objects.filter(user=user).first() if user else None
        if not profile or (profile.full_name != full_name and user.email != login + "@example.test"):
            continue
        user.password = make_password("1234")
        user.save(update_fields=["password"])
        profile.must_change_password = False
        profile.save(update_fields=["must_change_password"])


def rename_demo_department(apps):
    Department = apps.get_model("catalog", "Department")
    old = Department.objects.filter(name="Научная инфраструктура").first()
    if old:
        name = "Техническое обеспечение"
        if Department.objects.exclude(pk=old.pk).filter(name=name).exists():
            name = "Техническое обеспечение исследований"
        if not Department.objects.exclude(pk=old.pk).filter(name=name).exists():
            old.name = name
            old.save(update_fields=["name"])
