import csv
import io
import json
import math
from datetime import datetime
from pathlib import Path
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Max
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from . import backups
from .forms import (CategoryForm, ConfigurationForm, DatasetForm, SignupForm, SourceForm, UploadForm)
from .metrics import calculate, config
from .models import (ActionRequest, AuditEvent, Backup, Category, DataFile, Dataset, Profile,
                     ROLES, Snapshot, Source)
from .permissions import can_edit, require_role, role
from .services import (add_file, audit, execute_action, refresh_profile, request_action,
                       retention_tick, scan_source)
from .storage import get_profile, read_file


def signup(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    form = SignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            user = form.save()
            Profile.objects.create(user=user)
            audit(user, "Регистрация")
        login(request, user)
        return redirect("dashboard")
    return render(request, "form.html", {"title": "Регистрация", "form": form, "button": "Создать аккаунт"})


@login_required
def dashboard(request):
    owner = request.user if role(request.user) == "owner" else None
    data = calculate(owner)
    history = list(Snapshot.objects.filter(owner=owner).order_by("-created_at")[:30])[::-1]
    charts = {
        "categories": list(data["by_category"].items()),
        "types": list(data["by_type"].items()),
        "departments": list(data["by_department"].items()),
        "history": [{"at": s.created_at.isoformat(), "index": s.result["index"],
                     "bytes": s.result["bytes"], "scores": s.result["scores"]} for s in history],
    }
    return render(request, "dashboard.html", {"data": data, "charts": charts, "history": history})


@login_required
@require_POST
def measure(request):
    if role(request.user) == "auditor":
        raise PermissionDenied
    owner = request.user if role(request.user) == "owner" else None
    snapshot = Snapshot.objects.create(result=calculate(owner), owner=owner)
    audit(request.user, "Измерение экологичности", snapshot.id)
    messages.success(request, "Измерение сохранено. График истории обновлён.")
    return redirect("dashboard")


@login_required
def catalog(request):
    files = list(DataFile.objects.select_related("dataset__category", "dataset__owner").exclude(status="deleted"))
    q = request.GET.get("q", "").strip().casefold()
    category = request.GET.get("category", "")
    kind = request.GET.get("kind", "")
    department = request.GET.get("department", "")
    status = request.GET.get("status", "")
    all_kinds = sorted({f.kind for f in files})
    departments = sorted({f.dataset.department for f in files if f.dataset.department})
    try:
        minimum = int(request.GET["min"]) if request.GET.get("min") else 0
        maximum = int(request.GET["max"]) if request.GET.get("max") else None
        before = datetime.strptime(request.GET["before"], "%Y-%m-%d").date() if request.GET.get("before") else None
        if minimum < 0 or (maximum is not None and maximum < minimum):
            raise ValueError
    except ValueError:
        messages.error(request, "Проверьте диапазон размеров в байтах и дату последнего обращения.")
        minimum, maximum, before = 0, None, None
    result = []
    for file in files:
        dataset = file.dataset
        search = " ".join([dataset.title, dataset.description, dataset.subject, dataset.keywords,
                           dataset.authors, file.filename, file.searchable_columns]).casefold()
        if q and not all(token in search for token in q.split()):
            continue
        if category and str(dataset.category_id) != category:
            continue
        if kind and file.kind != kind:
            continue
        if department and dataset.department != department:
            continue
        if status and file.status != status:
            continue
        if file.size < minimum or (maximum is not None and file.size > maximum):
            continue
        if before and (not file.last_access or file.last_access.date() > before):
            continue
        result.append(file)
    sorting = request.GET.get("sort", "new")
    sort_keys = {
        "name": lambda f: f.filename.casefold(),
        "size": lambda f: f.size,
        "quality": lambda f: f.error_fraction,
        "new": lambda f: f.imported_at.timestamp(),
        "access": lambda f: f.last_access.timestamp() if f.last_access else 0,
    }
    result.sort(key=sort_keys.get(sorting, sort_keys["new"]), reverse=sorting != "name")
    page = Paginator(result, 15).get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    return render(request, "catalog.html", {"page": page, "categories": Category.objects.all(),
        "kinds": all_kinds, "departments": departments, "params": query.urlencode(),
        "datasets": Dataset.objects.filter(files__isnull=True)})


@login_required
def dataset_form(request, pk=None):
    item = get_object_or_404(Dataset, pk=pk) if pk else None
    if role(request.user) == "auditor" or (item and not can_edit(request.user, item)):
        raise PermissionDenied
    form = DatasetForm(request.POST or None, instance=item)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            result = form.save(commit=False)
            if not pk:
                result.owner = request.user
            result.save()
            audit(request.user, "Карточка изменена" if pk else "Карточка создана", result.pk)
            # Changing the observation period must update date-consistency checks.
            for file in result.files.exclude(status="deleted"):
                old = get_profile(file.pk)
                rules = {c["name"]: c for c in old.get("columns", [])}
                refresh_profile(file, rules)
        return redirect("detail", pk=result.pk)
    return render(request, "form.html", {"title": "Редактирование набора" if pk else "Новый набор",
                                        "form": form, "button": "Сохранить"})


@login_required
def detail(request, pk):
    dataset = get_object_or_404(Dataset, pk=pk)
    files = list(dataset.files.exclude(status="deleted").order_by("-version"))
    for file in files:
        file.profile = get_profile(file.pk)
        file.problems_pct = round(file.error_fraction * 100, 1)
    audit(request.user, "Просмотр карточки", dataset.pk)
    return render(request, "detail.html", {
        "dataset": dataset, "files": files, "editable": can_edit(request.user, dataset),
        "upload": UploadForm(), "destinations": Dataset.objects.exclude(pk=pk),
    })


@login_required
@require_POST
def upload(request, pk):
    dataset = get_object_or_404(Dataset, pk=pk)
    if not can_edit(request.user, dataset):
        raise PermissionDenied
    form = UploadForm(request.POST, request.FILES)
    if form.is_valid():
        try:
            item = form.cleaned_data["file"]
            add_file(dataset, item.name, item.read(), request.user, form.cleaned_data["purpose"])
            messages.success(request, "Файл сохранён. Профиль и проверки качества готовы.")
        except ValueError as error:
            messages.error(request, str(error))
    else:
        messages.error(request, form.errors.as_text())
    return redirect("detail", pk=pk)


@login_required
def download(request, file_id):
    file = get_object_or_404(DataFile.objects.exclude(status="deleted"), pk=file_id)
    data = read_file(file)
    file.user_access_at = timezone.now()
    file.save(update_fields=["user_access_at"])
    audit(request.user, "Скачивание", file.pk)
    from django.utils.http import content_disposition_header
    response = HttpResponse(data, content_type="application/octet-stream")
    response["Content-Disposition"] = content_disposition_header(True, file.filename)
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
def rules(request, file_id):
    file = get_object_or_404(DataFile.objects.exclude(status="deleted"), pk=file_id)
    if not can_edit(request.user, file.dataset):
        raise PermissionDenied
    profile = get_profile(file.pk)
    if not profile.get("verified"):
        messages.error(request, "Правила столбцов доступны для CSV.")
        return redirect("detail", pk=file.dataset_id)
    if request.method == "POST":
        try:
            updated = {}
            for index, column in enumerate(profile["columns"]):
                rule = {"description": request.POST.get(f"description_{index}", "")[:300],
                        "unit": request.POST.get(f"unit_{index}", "")[:60],
                        "required": f"required_{index}" in request.POST}
                for key in ("min", "max"):
                    raw = request.POST.get(f"{key}_{index}", "").strip()
                    rule[key] = float(raw.replace(",", ".")) if raw else None
                    if rule[key] is not None and not math.isfinite(rule[key]):
                        raise ValueError("Границы должны быть конечными числами.")
                if rule["min"] is not None and rule["max"] is not None and rule["min"] > rule["max"]:
                    raise ValueError("Нижняя граница не может превышать верхнюю.")
                updated[column["name"]] = rule
            refresh_profile(file, updated)
            audit(request.user, "Правила качества изменены", file.pk)
            messages.success(request, "Описания столбцов и результаты проверок обновлены.")
            return redirect("detail", pk=file.dataset_id)
        except ValueError as error:
            messages.error(request, str(error))
    return render(request, "rules.html", {"file": file, "columns": profile["columns"]})


@login_required
@require_POST
def file_action(request, file_id):
    file = get_object_or_404(DataFile, pk=file_id)
    if not can_edit(request.user, file.dataset):
        raise PermissionDenied
    action = request.POST.get("action")
    try:
        if action == "verify":
            require_role(request.user, "steward", "admin")
            profile = get_profile(file.pk)
            refresh_profile(file, {c["name"]: c for c in profile.get("columns", [])})
            audit(request.user, "Проверка качества", file.pk)
        elif action == "duplicate":
            require_role(request.user, "steward", "admin")
            others = DataFile.objects.filter(sha256=file.sha256).exclude(pk=file.pk).exclude(status="deleted")
            if not others.exists() or file.status == "deleted":
                raise ValueError("Другой актуальной копии нет.")
            read_file(file)
            read_file(others.first())
            file.duplicate_confirmed = True
            file.save(update_fields=["duplicate_confirmed"])
            audit(request.user, "Дубликат подтверждён", file.pk)
            request_action(file, "delete", request.user, "Подтверждённая полная копия")
        elif action == "link":
            require_role(request.user, "steward", "admin")
            target = get_object_or_404(Dataset, pk=request.POST.get("dataset"))
            if target.pk == file.dataset_id:
                raise ValueError("Файл уже связан с этим набором.")
            file.dataset = target
            file.version = (target.files.aggregate(last=Max("version"))["last"] or 0) + 1
            file.save(update_fields=["dataset", "version"])
            profile = get_profile(file.pk)
            refresh_profile(file, {c["name"]: c for c in profile.get("columns", [])})
            audit(request.user, "Версия связана с набором", file.pk, target.pk)
        else:
            request_action(file, action, request.user,
                           request.POST.get("reason", "").strip() or "Запрос владельца или специалиста")
        messages.success(request, "Операция записана в журнал.")
    except ValueError as error:
        messages.error(request, str(error))
    return redirect("detail", pk=file.dataset_id)


@login_required
@require_POST
def delete_dataset(request, pk):
    dataset = get_object_or_404(Dataset, pk=pk)
    if not can_edit(request.user, dataset):
        raise PermissionDenied
    if dataset.files.exists():
        messages.error(request, "Карточка связана с версиями файлов. Сначала обработайте файлы через запросы.")
    elif request.POST.get("confirm") == "yes":
        audit(request.user, "Пустая карточка удалена", dataset.pk, dataset.title)
        dataset.delete()
        return redirect("catalog")
    return redirect("detail", pk=pk)


@login_required
def sources(request):
    require_role(request.user, "steward", "admin")
    form = SourceForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        source = form.save()
        audit(request.user, "Источник подключён", source.pk, source.folder)
        messages.success(request, "Источник подключён. Можно запустить инвентаризацию.")
        return redirect("sources")
    return render(request, "sources.html", {"sources": Source.objects.select_related("owner"),
        "form": form, "inbox": str(settings.DATA_DIR / "inbox")})


@login_required
@require_POST
def scan(request, pk):
    require_role(request.user, "steward", "admin")
    source = get_object_or_404(Source, pk=pk)
    try:
        report = scan_source(source, request.user)
        messages.success(request, f"Добавлено {report['added']}, без изменений {report['unchanged']}.")
        for error in report["errors"][:10]:
            messages.warning(request, error)
    except ValueError as error:
        messages.error(request, str(error))
    return redirect("sources")


@login_required
def lifecycle(request):
    requests = ActionRequest.objects.select_related("file__dataset", "requested_by").order_by("-created_at")
    if role(request.user) == "owner":
        requests = requests.filter(file__dataset__owner=request.user)
    return render(request, "lifecycle.html", {"items": Paginator(requests, 30).get_page(request.GET.get("page"))})


@login_required
@require_POST
def decision(request, pk):
    require_role(request.user, "admin")
    if request.POST.get("confirm") != "yes":
        messages.error(request, "Подтвердите выбранную операцию флажком.")
        return redirect("lifecycle")
    item = get_object_or_404(ActionRequest, pk=pk)
    try:
        execute_action(item, request.user, request.POST.get("decision") == "accept")
        messages.success(request, "Решение сохранено.")
    except ValueError as error:
        messages.error(request, str(error))
    return redirect("lifecycle")


@login_required
@require_POST
def retention(request):
    require_role(request.user, "admin", "steward")
    result = retention_tick(request.user)
    messages.success(request, f"Архивировано {result['archived']}, запросов на удаление {result['requested']}.")
    return redirect("lifecycle")


@login_required
def preferences(request):
    require_role(request.user, "admin", "steward")
    form = ConfigurationForm(request.POST or None, instance=config())
    if request.method == "POST" and form.is_valid():
        form.save()
        audit(request.user, "Параметры расчёта изменены", detail=form.cleaned_data)
        messages.success(request, "Параметры сохранены. Новые измерения используют обновлённую методику.")
        return redirect("preferences")
    return render(request, "form.html", {"title": "Параметры расчёта", "form": form, "button": "Сохранить"})


@login_required
def categories(request, pk=None):
    require_role(request.user, "admin", "steward")
    item = get_object_or_404(Category, pk=pk) if pk else None
    form = CategoryForm(request.POST or None, instance=item)
    if request.method == "POST" and form.is_valid():
        obj = form.save()
        audit(request.user, "Категория и правила хранения сохранены", obj.pk, form.cleaned_data)
        return redirect("categories")
    return render(request, "categories.html", {"form": form, "categories": Category.objects.all()})


@login_required
def backup_list(request):
    require_role(request.user, "admin")
    return render(request, "backups.html", {"items": Backup.objects.order_by("-created_at"),
        "storage_bytes": sum(p.stat().st_size for p in (settings.DATA_DIR / "backups").glob("*.backup"))})


@login_required
@require_POST
def backup_create(request):
    require_role(request.user, "admin")
    try:
        item = backups.create_backup(request.POST.get("kind"), request.user)
        messages.success(request, f"Копия создана, размер {item.size} байт.")
    except ValueError as error:
        messages.error(request, str(error))
    return redirect("backups")


@login_required
@require_POST
def backup_restore(request, identifier):
    require_role(request.user, "admin")
    item = get_object_or_404(Backup, pk=identifier)
    try:
        if request.POST.get("mode") == "apply":
            if request.POST.get("confirm") != "yes":
                raise ValueError("Подтвердите замену текущих данных.")
            username = request.user.username
            report = backups.apply_backup(item, username)
            logout(request)
            return render(request, "restored.html", {"report": report})
        report = backups.verify_backup(item, request.user)
        messages.success(request, f"Восстановление проверено. Файлов {report['files_verified']}, "
                                  f"звеньев цепочки {report['chain_length']}.")
    except (ValueError, KeyError) as error:
        messages.error(request, str(error))
    return redirect("backups")


@login_required
def users(request):
    require_role(request.user, "admin")
    if request.method == "POST":
        target = get_object_or_404(User, pk=request.POST.get("user"))
        selected = request.POST.get("role")
        if selected not in dict(ROLES):
            messages.error(request, "Выберите роль из списка.")
        elif target.pk == request.user.pk or target.is_superuser:
            messages.error(request, "Изменение роли текущего администратора недоступно.")
        else:
            Profile.objects.update_or_create(user=target, defaults={"role": selected})
            audit(request.user, "Роль изменена", target.username, selected)
            messages.success(request, "Роль обновлена.")
        return redirect("users")
    rows = [{"user": user, "role": role(user)} for user in User.objects.all()]
    return render(request, "users.html", {"rows": rows, "roles": ROLES})


@login_required
def journal(request):
    require_role(request.user, "admin", "auditor")
    events = AuditEvent.objects.all()
    if request.GET.get("q"):
        events = events.filter(action__icontains=request.GET["q"])
    return render(request, "journal.html", {"page": Paginator(events, 40).get_page(request.GET.get("page"))})


@login_required
def report(request):
    require_role(request.user, "admin", "auditor")
    data = calculate()
    audit(request.user, "Отчёт выгружен")
    if request.GET.get("format") == "json":
        response = HttpResponse(json.dumps(data, ensure_ascii=False, indent=2), content_type="application/json")
        response["Content-Disposition"] = 'attachment; filename="ecology_report.json"'
        return response
    stream = io.StringIO()
    writer = csv.writer(stream, delimiter=";")
    writer.writerow(["Показатель", "Значение"])
    for key in ("at", "count", "users", "bytes", "physical_bytes", "index", "duplicates", "dark", "expired",
                "average_age_days", "max_age_days", "compression_ratio", "saving_bytes", "cost_month",
                "energy_month", "saving_cost", "saving_energy", "problem_cost", "problem_energy"):
        writer.writerow([key, data[key]])
    for key, value in data["quality"].items():
        writer.writerow(["quality_" + key, value])
    response = HttpResponse("\ufeff" + stream.getvalue(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="ecology_report.csv"'
    return response


@login_required
def about(request):
    return render(request, "about.html", {"contact": settings.AUTHOR_CONTACT, "finished": settings.PROJECT_FINISHED})


def error403(request, exception=None):
    return render(request, "error.html", {"message": "Доступ запрещён для вашей роли."}, status=403)


def error404(request, exception=None):
    return render(request, "error.html", {"message": "Запись или страница не найдена."}, status=404)


def error500(request):
    return render(request, "error.html", {"message": "Операция завершилась с ошибкой. Проверьте журнал сервера."}, status=500)
