"""Fictional staff for the supplied coursework example, installed once on upgrade/import."""
from django.apps import apps as current_apps
from django.contrib.auth.hashers import make_password
from django.db import transaction
from .storage import workspace_lock


def seed_organization(apps=None):
    registry = apps or current_apps
    models = {n: registry.get_model("catalog", n) for n in
              ("Source", "Department", "Laboratory", "Position", "Profile", "Membership", "Dataset")}
    User = registry.get_model("auth", "User")
    if not models["Source"].objects.filter(folder="uci_air_quality_v1").exists():
        return
    units = [
        ("Мониторинг окружающей среды", "Наблюдения за состоянием воздуха и водных экосистем, обработка результатов измерений.", [
            ("Лаборатория качества воздуха", "Измерение концентраций загрязняющих веществ и анализ данных атмосферного мониторинга."),
            ("Лаборатория водных экосистем", "Исследование состава воды и изменений состояния водоёмов.")]),
        ("Вычислительные исследования", "Обработка научных данных, разработка моделей и проверка результатов вычислений.", [
            ("Лаборатория анализа данных", "Подготовка выборок, статистический анализ и проверка качества данных."),
            ("Лаборатория моделирования", "Вычислительные эксперименты и прогнозирование исследуемых процессов.")]),
        ("Техническое обеспечение", "Сопровождение хранилищ, приборов и информационных систем научной организации.", [
            ("Лаборатория хранения данных", "Организация хранения, резервного копирования и восстановления научных данных."),
            ("Лаборатория научных приборов", "Сопровождение измерительного оборудования и контроль результатов измерений.")]),
    ]
    with workspace_lock(), transaction.atomic():
        departments, labs = [], []
        for title, description, children in units:
            department, _ = models["Department"].objects.get_or_create(name=title, defaults={"description": description})
            departments.append(department)
            for lab_title, lab_description in children:
                # Upgrade only the original, otherwise unassigned, demonstration laboratory.
                old = models["Laboratory"].objects.filter(name="Учебная группа мониторинга воздуха", department__isnull=True).first()
                if lab_title == "Лаборатория качества воздуха" and old and not models["Laboratory"].objects.filter(name=lab_title).exists():
                    old.name, old.department = lab_title, department
                    old.description = old.description or lab_description
                    old.save()
                    models["Dataset"].objects.filter(laboratory=old).update(department=lab_title)
                    models["Source"].objects.filter(laboratory=old).update(department=lab_title)
                lab, _ = models["Laboratory"].objects.get_or_create(name=lab_title,
                    defaults={"department": department, "description": lab_description})
                labs.append(lab)
        positions = {title: models["Position"].objects.get_or_create(name=title)[0] for title in
            ("Руководитель лаборатории", "Научный сотрудник", "Инженер-исследователь", "Системный администратор", "Специалист по качеству данных")}
        defaults = [
            ("admin", "Соколов Алексей Михайлович", 2, "Системный администратор"),
            ("owner", "Морозова Анна Сергеевна", 0, "Научный сотрудник"),
            ("steward", "Кузнецов Дмитрий Олегович", 0, "Специалист по качеству данных"),
            ("auditor", "Лебедева Елена Викторовна", 2, "Специалист по качеству данных"),
        ]
        for login, full_name, unit, position in defaults:
            user = User.objects.filter(username=login, email=login + "@example.test").first()
            if not user:
                continue
            profile = models["Profile"].objects.filter(user=user).first()
            if profile and not profile.full_name:
                profile.full_name = full_name
                if not profile.department_id:
                    profile.department = departments[unit]
                if not profile.position_id:
                    profile.position = positions[position]
                profile.save()
        # These identities and names are fictional; no personal contacts are seeded.
        examples = [
            ("orlov", "Орлов Михаил Андреевич", 0, True),
            ("volkova", "Волкова Мария Игоревна", 1, True),
            ("fedorov", "Фёдоров Павел Николаевич", 1, False),
            ("belova", "Белова Ирина Алексеевна", 2, True),
            ("novikov", "Новиков Артём Сергеевич", 2, False),
            ("egorova", "Егорова Ольга Дмитриевна", 3, True),
            ("pavlov", "Павлов Кирилл Романович", 3, False),
            ("zaitseva", "Зайцева Наталья Петровна", 4, True),
            ("vasiliev", "Васильев Андрей Ильич", 4, False),
            ("smirnova", "Смирнова Дарья Максимовна", 5, True),
            ("nikitin", "Никитин Сергей Владимирович", 5, False),
        ]
        for login, full_name, lab_index, manager in examples:
            user, created = User.objects.get_or_create(username="demo_" + login, defaults={
                "password": make_password(None), "email": "", "is_active": True})
            if not created:
                continue
            position = positions["Руководитель лаборатории" if manager else "Инженер-исследователь"]
            lab = labs[lab_index]
            models["Profile"].objects.create(user=user, full_name=full_name, role="owner",
                department=lab.department, position=position, can_create_data=True, must_change_password=True)
            models["Membership"].objects.create(user=user, laboratory=lab, position=position, can_manage_access=manager)
            if login == "novikov":
                models["Membership"].objects.create(user=user, laboratory=labs[3], position=position)
