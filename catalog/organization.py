import secrets
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib.sessions.models import Session
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponseBadRequest, JsonResponse
from urllib.parse import urlencode
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST
from .models import Department, Laboratory, Membership, Position, Profile, Dataset, DatasetAccess, Snapshot, Source
from .organization_forms import (ROLE_HELP, DepartmentForm, EmployeeForm, FirstPasswordForm, LaboratoryForm, PositionForm)
from .permissions import can_share, managed_labs, require_role, role
from .services import audit


def visible_laboratories(user):
    if role(user) in ("admin", "auditor"):
        return Laboratory.objects.all()
    return Laboratory.objects.filter(Q(memberships__user=user) |
        Q(department_id=getattr(user.profile, "department_id", None), department__isnull=False)).distinct()


def visible_people(user):
    query = User.objects.select_related("profile__department", "profile__position").prefetch_related(
        "memberships__laboratory__department", "memberships__position")
    if role(user) in ("admin", "auditor"):
        return query
    return query.filter(Q(pk=user.pk) | Q(memberships__laboratory__in=visible_laboratories(user)) |
        Q(profile__department_id=user.profile.department_id, profile__department__isnull=False)).distinct()


def name(user):
    return user.profile.display_name


def match_people(query, text):
    words = text.strip().casefold().split()
    return sorted((u for u in query if all(word in (name(u) + " " + u.username + " " + u.email + " " +
                  str(u.profile.position or "") + " " + str(u.profile.department or "")).casefold()
                  for word in words)), key=lambda u: name(u).casefold())


@login_required
def organization(request):
    labs = list(visible_laboratories(request.user).select_related("department"))
    people = match_people(visible_people(request.user), request.GET.get("q", ""))
    mode = request.GET.get("view", "map")
    if mode not in ("map", "tree"):
        mode = "map"
    allowed_labs = {lab.pk for lab in labs}
    departments = list(Department.objects.all() if role(request.user) in ("admin", "auditor") else
        Department.objects.filter(Q(laboratories__in=labs) | Q(pk=request.user.profile.department_id)).distinct())
    groups = [{"id": d.pk, "name": d.name, "labs": [], "people": []} for d in departments]
    unassigned = {"id": None, "name": "Без подразделения", "labs": [], "people": []}
    groups.append(unassigned)
    by_id = {group["id"]: group for group in groups}
    lab_nodes = {}
    for lab in labs:
        node = {"id": lab.pk, "name": lab.name, "people": []}
        lab_nodes[lab.pk] = node
        by_id.get(lab.department_id, unassigned)["labs"].append(node)
    for employee in people:
        p = employee.profile
        node = {"id": employee.pk, "name": name(employee), "login": employee.username,
                "position": str(p.position or ""), "active": employee.is_active,
                "initials": "".join(part[0] for part in name(employee).split()[:2]).upper(),
                "manager": role(employee) == "admin"}
        memberships = [m for m in employee.memberships.all() if m.laboratory_id in allowed_labs]
        employee.visible_memberships = memberships
        if memberships:
            for membership in memberships:
                lab_nodes[membership.laboratory_id]["people"].append({**node,
                    "position": str(membership.position or p.position or ""),
                    "manager": node["manager"] or (membership.can_manage_access and role(employee) in ("owner", "steward"))})
        else:
            by_id.get(p.department_id, unassigned)["people"].append(node)
    groups = [g for g in groups if g["id"] is not None or g["labs"] or g["people"]]
    selected = None
    unit, unit_kind, unit_people = None, None, []
    if request.GET.get("laboratory"):
        unit = get_object_or_404(visible_laboratories(request.user), pk=request.GET["laboratory"])
        unit_kind = "laboratory"
        unit_people = visible_people(request.user).filter(memberships__laboratory=unit).distinct()
    elif request.GET.get("department"):
        department_id = request.GET["department"]
        unit_kind = "department"
        if department_id == "unassigned":
            unit = {"name": "Без подразделения", "description": "Сотрудники и лаборатории без назначенного подразделения."}
            ids = {p["id"] for p in unassigned["people"]}
            ids.update(p["id"] for lab in unassigned["labs"] for p in lab["people"])
            unit_people = visible_people(request.user).filter(pk__in=ids)
        else:
            unit = get_object_or_404(Department.objects.filter(pk__in=[d.pk for d in departments]), pk=department_id)
            unit_people = visible_people(request.user).filter(Q(profile__department=unit) | Q(memberships__laboratory__department=unit)).distinct()
        unit_people = match_people(unit_people, "")
    if request.GET.get("person"):
        selected = get_object_or_404(visible_people(request.user), pk=request.GET["person"])
        selected.visible_memberships = list(selected.memberships.filter(laboratory_id__in=allowed_labs))
    manageable = Dataset.objects.all() if role(request.user) == "admin" else Dataset.objects.filter(
        laboratory_id__in=managed_labs(request.user)) if role(request.user) != "auditor" else Dataset.objects.none()
    manageable = manageable.filter(deleted_at__isnull=True)
    grants = DatasetAccess.objects.filter(user=selected, dataset__in=manageable).select_related("dataset") if selected else []
    return render(request, "organization.html", {"groups": groups, "people": people, "mode": mode,
        "selected": selected, "person_grants": grants, "selected_unit": unit, "unit_kind": unit_kind,
        "unit_people": unit_people})


@login_required
@require_GET
def employee_suggestions(request):
    q = request.GET.get("q", "").strip()[:100]
    if not q:
        return JsonResponse({"items": []})
    scope = request.GET.get("scope", "organization")
    items = []
    if scope == "access":
        dataset = get_object_or_404(Dataset, pk=request.GET.get("dataset"))
        if not can_share(request.user, dataset):
            raise PermissionDenied
        people = User.objects.filter(is_active=True).select_related("profile__department", "profile__position")
    else:
        people = visible_people(request.user)
        labs = visible_laboratories(request.user)
        departments = Department.objects.all() if role(request.user) in ("admin", "auditor") else Department.objects.filter(
            Q(laboratories__in=labs) | Q(pk=request.user.profile.department_id)).distinct()
        for kind, collection, label in (("department", departments, "Подразделение"), ("laboratory", labs, "Лаборатория")):
            for unit in collection:
                if all(word in unit.name.casefold() for word in q.casefold().split()):
                    items.append({"value": unit.name, "label": unit.name, "detail": label,
                        "href": "/organization/?" + urlencode({kind: unit.pk, "view": request.GET.get("view", "map")})})
    for employee in match_people(people, q)[:8]:
        item = {"value": name(employee), "label": name(employee), "detail": employee.username}
        if scope != "access":
            item["href"] = "/organization/?" + urlencode({"person": employee.pk, "view": request.GET.get("view", "map")})
        items.append(item)
    return JsonResponse({"items": items[:10]})


@login_required
@never_cache
def employee_form(request, pk=None):
    require_role(request.user, "admin")
    employee = get_object_or_404(User, pk=pk) if pk else None
    if employee:
        Profile.objects.get_or_create(user=employee)
    form = EmployeeForm(request.POST or None, employee=employee, actor=request.user)
    if not employee and request.method == "GET":
        request.session["employee_creation_nonce"] = secrets.token_urlsafe(24)
    if request.method == "POST" and form.is_valid():
        if not employee and (not request.session.get("employee_creation_nonce") or
                request.POST.get("creation_nonce") != request.session.get("employee_creation_nonce")):
            return HttpResponseBadRequest("Форма уже отправлена. Откройте создание сотрудника заново.")
        with transaction.atomic():
            created = employee is None
            if created:
                number = (User.objects.order_by("-id").values_list("id", flat=True).first() or 0) + 1
                username = f"employee{number:03d}"
                while User.objects.filter(username=username).exists():
                    number += 1
                    username = f"employee{number:03d}"
                temporary_password = secrets.token_urlsafe(10)
                employee = User.objects.create_user(username=username, password=temporary_password)
                Profile.objects.create(user=employee, must_change_password=True)
            form.save(employee)
            audit(request.user, "Сотрудник создан" if created else "Сотрудник изменён", employee.pk,
                  {key: str(value) for key, value in form.cleaned_data.items()})
        if created:
            request.session.pop("employee_creation_nonce", None)
            return render(request, "employee_credentials.html", {"employee": employee,
                "temporary_password": temporary_password})
        messages.success(request, "Карточка сотрудника сохранена.")
        return redirect(f"/organization/?person={employee.pk}")
    return render(request, "employee_form.html", {"form": form, "employee": employee,
        "creation_nonce": request.session.get("employee_creation_nonce", ""), "role_help": ROLE_HELP})


@login_required
@never_cache
def employee_delete(request, pk):
    require_role(request.user, "admin")
    employee = get_object_or_404(User, pk=pk)
    if employee.pk == request.user.pk:
        raise PermissionDenied("Удаление собственной учётной записи недоступно.")
    other_admins = User.objects.filter(is_active=True).exclude(pk=pk).filter(
        Q(is_superuser=True) | Q(profile__role="admin"))
    if role(employee) == "admin" and not other_admins.exists():
        raise PermissionDenied("Нельзя удалить последнего администратора.")
    datasets = Dataset.objects.filter(owner=employee)
    sources = Source.objects.filter(owner=employee)
    needs_transfer = datasets.exists() or sources.exists()
    successors = User.objects.filter(is_active=True).exclude(pk=pk).exclude(profile__role="auditor").select_related("profile")
    if request.method == "POST":
        successor_id = request.POST.get("successor", "")
        successor = successors.filter(pk=int(successor_id)).first() if successor_id.isdecimal() and len(successor_id) < 19 else None
        if request.POST.get("confirm") != "yes":
            messages.error(request, "Подтвердите удаление учётной записи.")
        elif needs_transfer and successor is None:
            messages.error(request, "Выберите сотрудника, которому будут переданы данные.")
        else:
            with transaction.atomic():
                if needs_transfer:
                    datasets.update(owner=successor)
                    sources.update(owner=successor)
                # Private snapshots must not become global through SET_NULL.
                Snapshot.objects.filter(owner=employee).delete()
                for session in Session.objects.iterator():
                    if session.get_decoded().get("_auth_user_id") == str(employee.pk):
                        session.delete()
                audit(request.user, "Сотрудник удалён", employee.pk,
                      f"{name(employee)} / {employee.username}" +
                      (f" / данные переданы: {successor.username}" if needs_transfer else ""))
                employee.delete()
            messages.success(request, "Учётная запись удалена.")
            return redirect("organization")
    return render(request, "employee_delete.html", {"employee": employee,
        "needs_transfer": needs_transfer, "successors": successors,
        "dataset_count": datasets.count(), "source_count": sources.count()})


@login_required
@require_POST
@never_cache
def reset_password(request, pk):
    require_role(request.user, "admin")
    employee = get_object_or_404(User, pk=pk)
    if employee == request.user:
        raise PermissionDenied("Сброс собственного пароля здесь недоступен.")
    password = secrets.token_urlsafe(10)
    with transaction.atomic():
        employee.set_password(password)
        employee.save(update_fields=["password"])
        Profile.objects.update_or_create(user=employee, defaults={"must_change_password": True})
        audit(request.user, "Временный пароль выдан", employee.pk)
    return render(request, "employee_credentials.html", {"employee": employee, "temporary_password": password})


@login_required
@never_cache
def password_change(request):
    if not request.user.profile.must_change_password:
        return redirect("catalog")
    form = FirstPasswordForm(request.user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            user = form.save()
            user.profile.must_change_password = False
            user.profile.save(update_fields=["must_change_password"])
            audit(user, "Временный пароль заменён")
        update_session_auth_hash(request, user)
        return redirect("catalog")
    return render(request, "form.html", {"form": form, "title": "Установите свой пароль", "button": "Сохранить пароль"})


@login_required
def structure_form(request, kind, pk=None):
    require_role(request.user, "admin")
    choices = {"department": (Department, DepartmentForm, "Подразделение"),
               "laboratory": (Laboratory, LaboratoryForm, "Лаборатория"),
               "position": (Position, PositionForm, "Должность")}
    if kind not in choices:
        from django.http import Http404
        raise Http404
    model, form_class, title = choices[kind]
    item = get_object_or_404(model, pk=pk) if pk else None
    form = form_class(request.POST or None, instance=item)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            item = form.save()
            if kind == "laboratory":
                item.datasets.update(department=item.name)
                item.source_set.update(department=item.name)
            audit(request.user, title + " сохранено", item.pk, item.name)
        return redirect("organization")
    return render(request, "structure_form.html", {"form": form, "title": title, "kind": kind,
        "items": model.objects.all(), "item": item})


@login_required
def dataset_access(request, pk):
    dataset = get_object_or_404(Dataset, pk=pk)
    if not can_share(request.user, dataset):
        raise PermissionDenied
    if request.method == "POST":
        employee = get_object_or_404(User, pk=request.POST.get("employee"))
        level = request.POST.get("level")
        if level not in ("view", "edit", "remove"):
            return HttpResponseBadRequest("Выберите право доступа.")
        if level != "remove" and not employee.is_active:
            messages.error(request, "Учётная запись сотрудника отключена.")
        elif level != "remove" and (role(employee) == "admin" or employee.pk == dataset.owner_id or
                (role(employee) != "auditor" and dataset.laboratory_id in managed_labs(employee))):
            messages.error(request, "У сотрудника уже есть доступ по его полномочиям.")
        elif level == "edit" and role(employee) == "auditor":
            messages.error(request, "Аудитору доступен только просмотр.")
        else:
            with transaction.atomic():
                if level == "remove":
                    DatasetAccess.objects.filter(dataset=dataset, user=employee).delete()
                else:
                    DatasetAccess.objects.update_or_create(dataset=dataset, user=employee,
                        defaults={"level": level, "granted_by": request.user})
                audit(request.user, "Доступ к набору изменён", dataset.pk,
                      f"Сотрудник {employee.pk}: {level}")
            messages.success(request, "Доступ отозван." if level == "remove" else "Права сохранены.")
        return redirect("dataset_access", pk=pk)
    q = request.GET.get("q", "").strip()
    matches = match_people(User.objects.filter(is_active=True).select_related("profile__department", "profile__position"), q)[:30] if q else []
    return render(request, "dataset_access.html", {"dataset": dataset, "q": q, "matches": matches,
        "grants": dataset.access_grants.select_related("user__profile")})
