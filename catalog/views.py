import csv
import io
import json
import logging
import math
import sqlite3
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from cryptography.fernet import InvalidToken
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import DatabaseError, transaction
from django.db.models import Max, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_http_methods
from . import backups
from .forms import (CategoryForm, ConfigurationForm, DatasetForm, UploadForm)
from .metrics import calculate, config, is_inactive
from .models import (ActionRequest, AuditEvent, Backup, Category, DataFile, Dataset, Profile,
                     Snapshot, Source)
from .permissions import available_datasets, can_create, can_edit, can_share, can_view, require_role, role
from .services import (activate_file, add_file, audit, execute_action, refresh_profile, request_action,
                       request_dataset_deletion, retention_tick, scan_source)
from .storage import get_profile, read_file

logger = logging.getLogger(__name__)


def old_backups(days, now):
    return Backup.objects.filter(created_at__lte=now - timedelta(days=days)).order_by("-created_at")


@never_cache
def signup(request):
    return render(request, "error.html", {"message": "Учётные записи создаёт администратор организации."}, status=403)


@login_required
def dashboard(request):
    from .dashboard_examples import seed_history
    seed_history()
    if role(request.user) == "admin":
        backups.seed_demo_backup()
    owner = None if role(request.user) in ("admin", "auditor") else request.user
    scope = available_datasets(request.user)
    data = calculate(datasets=scope if owner else None)
    if owner:
        data["scope_datasets"] = list(scope.values_list("pk", flat=True))
    now = timezone.now()
    latest = Snapshot.objects.filter(owner=owner, is_model=False).order_by("-created_at").first()
    if (data["count"] or latest) and role(request.user) != "auditor":
        if latest and timezone.localdate(latest.created_at) == timezone.localdate(now):
            latest.result, latest.created_at = data, now
            latest.save(update_fields=["result", "created_at"])
        else:
            Snapshot.objects.create(result=data, owner=owner, created_at=now)
    query = Snapshot.objects.filter(Q(owner=owner) | Q(is_model=True, owner=None))
    history = list(query.order_by("-created_at")[:90])[::-1]
    if owner:
        allowed = set(scope.values_list("pk", flat=True))
        history = [s for s in history if "scope_datasets" in s.result and
                   set(s.result["scope_datasets"]).issubset(allowed)]
    points = {}
    for snapshot in history:
        day = timezone.localdate(snapshot.created_at)
        points[(day, snapshot.is_model)] = {"at": snapshot.created_at.isoformat(),
            "index": snapshot.result["index"], "bytes": snapshot.result.get("bytes"), "modeled": snapshot.is_model}
    if data["count"] or history:
        points[(timezone.localdate(now), False)] = {"at": now.isoformat(), "index": data["index"],
            "bytes": data["bytes"], "modeled": False}
    charts = {
        "history": sorted(points.values(), key=lambda p: p["at"])[-30:],
    }
    editable_ids = {str(pk) for pk in DataFile.objects.filter(dataset__in=available_datasets(request.user, edit=True)).values_list("pk", flat=True)}
    for group in data["duplicate_groups"]:
        for index, file in enumerate(group["files"]):
            file["can_delete_duplicate"] = index > 0 and file["id"] in editable_ids and role(request.user) in ("admin", "steward")
    old_copies = old_backups(data["parameters"]["dark_days"], now) if role(request.user) == "admin" else None
    categories = [{"name": str(category), "bytes": data["by_category"][category.name],
                   "share": data["by_category"][category.name] / max(data["bytes"], 1) * 100}
                  for category in Category.objects.all() if category.name in data["by_category"]]
    recommendations = []
    if data["duplicates"]:
        recommendations.append({"text": f"Сохраните по одному экземпляру одинаковых файлов. Лишних копий: {data['duplicates']}.", "href": "#duplicates"})
    if data["dark"]:
        recommendations.append({"text": f"Пересмотрите необходимость хранения давно не используемых файлов: {data['dark']}.", "href": "/catalog/?inactive=1"})
    if data["expired"]:
        recommendations.append({"text": f"Проверьте истёкшие сроки хранения перед удалением. Файлов: {data['expired']}."})
    quality_files = {r["file"] for r in data["recommendations"] if r["action"] == "quality"}
    if quality_files:
        recommendations.append({"text": f"Исправьте ошибки CSV и заполните недостающие описания. Файлов для проверки: {len(quality_files)}."})
    if old_copies is not None and old_copies.exists():
        recommendations.append({"text": "Проверьте необходимость хранения старых резервных копий.", "href": "/backups/?old=1"})
    return render(request, "dashboard.html", {"data": data, "charts": charts,
        "category_volumes": categories, "recommendations": recommendations,
        "old_backup_count": old_copies.count() if old_copies is not None else 0,
        "old_backup_bytes": sum(b.size for b in old_copies) if old_copies is not None else 0})


@login_required
@require_POST
def measure(request):
    if role(request.user) == "auditor":
        raise PermissionDenied
    return redirect("dashboard")


@login_required
def catalog(request):
    if role(request.user) in ("admin", "steward"):
        refresh_sources(request)
    if role(request.user) == "admin":
        from .archive_examples import seed_archive_example
        seed_archive_example(request.user)
        from .request_examples import seed_request_examples
        seed_request_examples()
    scope = available_datasets(request.user)
    files = list(DataFile.objects.select_related("dataset__category", "dataset__owner").filter(dataset__in=scope).exclude(status="deleted"))
    q = request.GET.get("q", "").strip().casefold()
    category = request.GET.get("category", "")
    inactive = request.GET.get("inactive") == "1"
    # The inactive screen reviews all stored files; the regular catalog opens active files only.
    status = "" if inactive else ("archived" if request.GET.get("status") == "archived" else "active")
    kind = request.GET.get("kind", "")
    department = request.GET.get("department", "")
    dark_days, now = config().dark_days, timezone.now()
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
        if status and file.status != status:
            continue
        if kind and file.kind != kind:
            continue
        if department and dataset.department != department:
            continue
        if inactive and not is_inactive(file, dark_days, now):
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
    editable_ids = set(available_datasets(request.user, edit=True).values_list("pk", flat=True))
    for file in page:
        profile = get_profile(file.pk)
        file.quality_checked = profile.get("verified", False) and profile.get("counts", {}).get("rows", 0) > 0
        file.problems_pct = round(file.error_fraction * 100, 1)
        file.can_delete_inactive = inactive and file.dataset_id in editable_ids
    query = request.GET.copy()
    query.pop("page", None)
    if inactive:
        query.pop("status", None)
    else:
        query["status"] = status
    tabs = []
    for value, label in (("active", "Активные"), ("archived", "Архив")):
        tab_query = query.copy()
        tab_query["status"] = value
        tab_query.pop("inactive", None)
        tabs.append({"value": value, "label": label, "query": tab_query.urlencode(),
                     "count": sum(f.status == value for f in files)})
    reset_query = "inactive=1" if inactive else "status=" + status
    return render(request, "catalog.html", {"page": page, "dataset_count": scope.count(),
        "file_count": len(files), "categories": Category.objects.all(),
        "kinds": all_kinds, "departments": departments, "params": query.urlencode(),
        "inactive": inactive, "dark_days": dark_days, "status": status,
        "catalog_tabs": tabs, "reset_query": reset_query,
        "can_delete_files": inactive and bool(editable_ids),
        "datasets": scope.filter(files__isnull=True) if status == "active" and not q and not category else scope.none()})


@login_required
def dataset_form(request, pk=None):
    item = get_object_or_404(Dataset, pk=pk) if pk else None
    if (item and not can_edit(request.user, item)) or (not item and not can_create(request.user)):
        raise PermissionDenied
    form = DatasetForm(request.POST or None, instance=item, user=request.user)
    upload_form = UploadForm(request.POST or None, request.FILES or None, prefix="upload") if not pk else None
    if request.method == "POST":
        valid = form.is_valid()
        upload_valid = upload_form.is_valid() if upload_form else True
        if valid and upload_valid:
            try:
                with transaction.atomic():
                    result = form.save(commit=False)
                    if not pk:
                        result.owner = request.user
                    result.save()
                    audit(request.user, "Карточка изменена" if pk else "Карточка создана", result.pk)
                    if upload_form:
                        item_file = upload_form.cleaned_data["file"]
                        add_file(result, item_file.name, item_file.read(), request.user, upload_form.cleaned_data["purpose"])
                    else:
                        for file in result.files.exclude(status="deleted"):
                            old = get_profile(file.pk)
                            refresh_profile(file, {c["name"]: c for c in old.get("columns", [])})
                return redirect("detail", pk=result.pk)
            except ValueError as error:
                (upload_form or form).add_error(None, str(error))
    editable_files = [f for f in item.files.exclude(status="deleted") if get_profile(f.pk).get("verified")] if item else []
    return render(request, "dataset_form.html", {"title": "Редактирование набора" if pk else "Новый набор",
        "form": form, "upload_form": upload_form, "editable_files": editable_files, "dataset": item})


@login_required
def detail(request, pk):
    dataset = get_object_or_404(available_datasets(request.user), pk=pk)
    files = list(dataset.files.exclude(status="deleted").order_by("-version"))
    pending = ActionRequest.objects.filter(file__dataset=dataset, state="pending")
    if role(request.user) != "admin":
        pending = pending.filter(requested_by=request.user)
    pending_pairs = set(pending.values_list("file_id", "action"))
    for file in files:
        file.archive_pending = (file.pk, "archive") in pending_pairs
        file.delete_pending = (file.pk, "delete") in pending_pairs
        copies = list(DataFile.objects.filter(dataset__in=available_datasets(request.user), sha256=file.sha256)
            .exclude(status="deleted").order_by("imported_at", "id").values_list("pk", flat=True))
        file.is_duplicate = len(copies) > 1
        file.can_delete_duplicate = can_edit(request.user, dataset) and role(request.user) in ("admin", "steward") and len(copies) > 1 and copies[0] != file.pk
        file.profile = get_profile(file.pk)
        file.problems_pct = round(file.error_fraction * 100, 1)
        labels = {"missing": "Пропуск", "invalid": "Неверный формат",
                  "anomaly": "Выход за границы", "contradiction": "Дата вне периода"}
        for example in file.profile.get("examples", []):
            example["label"] = ", ".join(labels.get(key.strip(), key.strip())
                                         for key in example["problems"].split(","))
    audit(request.user, "Просмотр карточки", dataset.pk)
    return render(request, "detail.html", {
        "dataset": dataset, "files": files, "editable": can_edit(request.user, dataset),
        "can_share": can_share(request.user, dataset),
    })


@login_required
def duplicate_delete(request, file_id):
    require_role(request.user, "admin", "steward")
    file = get_object_or_404(DataFile.objects.exclude(status="deleted"), pk=file_id)
    if not can_edit(request.user, file.dataset):
        raise PermissionDenied
    copies = list(DataFile.objects.filter(sha256=file.sha256, dataset__in=available_datasets(request.user))
                  .exclude(status="deleted").order_by("imported_at", "id"))
    if len(copies) < 2 or copies[0].pk == file.pk:
        messages.error(request, "Этот файл нельзя удалить как дубликат: другая оставляемая копия отсутствует.")
        return redirect("detail", pk=file.dataset_id)
    keeper = copies[0]
    if request.method == "POST":
        if request.POST.get("confirm") != "yes":
            messages.error(request, "Подтвердите удаление дубликата.")
        else:
            try:
                read_file(file)
                read_file(keeper)
                file.duplicate_confirmed = True
                file.save(update_fields=["duplicate_confirmed"])
                item = request_action(file, "delete", request.user, "Подтверждённая полная копия")
                if role(request.user) == "admin":
                    execute_action(item, request.user, True)
                    messages.success(request, "Дубликат удалён.")
                else:
                    messages.success(request, "Запрос на удаление отправлен администратору.")
                return redirect("detail", pk=file.dataset_id)
            except ValueError as error:
                messages.error(request, str(error))
    return render(request, "duplicate_delete.html", {"file": file, "keeper": keeper})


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
            messages.success(request, "Файл сохранён.")
        except ValueError as error:
            messages.error(request, str(error))
    else:
        messages.error(request, form.errors.as_text())
    return redirect("detail", pk=pk)


@login_required
def download(request, file_id):
    file = get_object_or_404(DataFile.objects.filter(dataset__in=available_datasets(request.user)).exclude(status="deleted"), pk=file_id)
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
            others = DataFile.objects.filter(sha256=file.sha256, dataset__in=available_datasets(request.user)).exclude(pk=file.pk).exclude(status="deleted")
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
            target = get_object_or_404(available_datasets(request.user, edit=True), pk=request.POST.get("dataset"))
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
        messages.success(request, {
            "verify": "Проверка завершена.",
            "duplicate": "Дубликат подтверждён. Запрос на удаление создан.",
            "link": "Файл перенесён в выбранный набор.",
            "delete": "Запрос на удаление создан.",
            "archive": "Запрос на архивирование создан.",
        }[action])
    except ValueError as error:
        messages.error(request, str(error))
    return redirect("detail", pk=file.dataset_id)


@login_required
def delete_dataset(request, pk):
    dataset = get_object_or_404(Dataset.objects.filter(deleted_at__isnull=True), pk=pk)
    if not can_edit(request.user, dataset):
        raise PermissionDenied
    if request.method == "POST":
        if request.POST.get("confirm") != "yes":
            messages.error(request, "Подтвердите удаление набора и его файлов.")
        else:
            try:
                item = request_dataset_deletion(dataset, request.user)
                if role(request.user) == "admin":
                    execute_action(item, request.user, True)
                    messages.success(request, "Набор и его файлы удалены.")
                    return redirect("catalog")
                messages.success(request, "Запрос на удаление набора отправлен администратору.")
                return redirect("dataset_edit", pk=pk)
            except ValueError as error:
                messages.error(request, str(error))
    return render(request, "dataset_delete.html", {"dataset": dataset,
        "files": dataset.files.exclude(status="deleted")})


@login_required
def inactive_delete(request, file_id):
    file = get_object_or_404(DataFile.objects.exclude(status="deleted"), pk=file_id)
    if not can_edit(request.user, file.dataset):
        raise PermissionDenied
    if not is_inactive(file, config().dark_days, timezone.now()):
        messages.error(request, "Файл больше не относится к давно не используемым. Обновите список.")
        return redirect("/catalog/?inactive=1")
    if request.method == "POST":
        if request.POST.get("confirm") != "yes":
            messages.error(request, "Подтвердите удаление файла.")
        else:
            try:
                item = request_action(file, "delete", request.user, "Удаление давно не используемого файла")
                if role(request.user) == "admin":
                    execute_action(item, request.user, True)
                    messages.success(request, "Файл удалён.")
                else:
                    messages.success(request, "Запрос на удаление отправлен администратору.")
                return redirect("/catalog/?inactive=1")
            except ValueError as error:
                messages.error(request, str(error))
    return render(request, "inactive_delete.html", {"file": file})


def refresh_sources(request):
    """Inventory connected laboratory folders when an authorized user opens the catalog."""
    items = Source.objects.select_related("owner")
    if role(request.user) != "admin":
        items = items.filter(laboratory__memberships__user=request.user).distinct()
    for source in items:
        try:
            result = scan_source(source, request.user)
            for error in result["errors"][:5]:
                messages.warning(request, error)
        except ValueError as error:
            messages.error(request, str(error))


@login_required
def sources(request):
    return redirect("catalog")


@login_required
@require_POST
def scan(request, pk):
    require_role(request.user, "steward", "admin")
    source = get_object_or_404(Source, pk=pk)
    if role(request.user) != "admin" and not request.user.memberships.filter(laboratory_id=source.laboratory_id).exists():
        raise PermissionDenied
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
    return redirect("staff_requests")


def mark_requests_seen(user, through):
    profile = getattr(user, "profile", None)
    if profile is None:
        profile = Profile.objects.create(user=user, role=role(user))
    if through > profile.requests_seen_through:
        profile.requests_seen_through = through
        profile.save(update_fields=["requests_seen_through"])


@login_required
def staff_requests(request):
    require_role(request.user, "admin", "owner", "steward", "auditor")
    if role(request.user) == "admin":
        from .request_examples import seed_request_examples
        seed_request_examples()
    items = ActionRequest.objects.select_related("file__dataset", "dataset", "requested_by__profile")
    if role(request.user) not in ("admin", "auditor"):
        items = items.filter(requested_by=request.user)
    history = request.GET.get("state") == "history"
    items = items.exclude(state="pending") if history else items.filter(state="pending")
    if role(request.user) == "admin" and not history:
        mark_requests_seen(request.user, items.aggregate(last=Max("pk"))["last"] or 0)
    page = Paginator(items.order_by("-created_at", "-pk"), 15).get_page(request.GET.get("page"))
    visible = set(available_datasets(request.user).values_list("pk", flat=True))
    for item in page:
        target = item.dataset if item.dataset_id else item.file.dataset
        item.target_dataset = target
        item.can_open_target = target.pk in visible and (item.dataset_id or item.file.status != "deleted")
    return render(request, "requests.html", {"page": page, "history": history,
        "params": "state=history" if history else ""})


@login_required
@require_POST
def dismiss_requests(request):
    require_role(request.user, "admin")
    try:
        through = int(request.POST.get("through", "0"))
    except ValueError:
        return HttpResponse(status=400)
    latest = ActionRequest.objects.aggregate(last=Max("pk"))["last"] or 0
    mark_requests_seen(request.user, max(0, min(through, latest)))
    if request.headers.get("Accept") == "application/json":
        return JsonResponse({"ok": True})
    return redirect("staff_requests")


@login_required
@require_http_methods(["GET", "POST"])
def file_request(request, file_id, action):
    if action not in ("archive", "delete"):
        raise Http404
    file = get_object_or_404(DataFile.objects.exclude(status="deleted"), pk=file_id)
    if not can_edit(request.user, file.dataset):
        raise PermissionDenied
    if action == "archive" and file.status == "archived":
        messages.info(request, "Файл уже находится в архиве.")
        return redirect("detail", pk=file.dataset_id)
    if request.method == "POST":
        if request.POST.get("confirm") != "yes":
            messages.error(request, "Подтвердите выбранную операцию.")
        else:
            try:
                reason = request.POST.get("reason", "").strip()
                if len(reason) > 1000:
                    raise ValueError("Причина должна содержать не более 1000 символов.")
                item = request_action(file, action, request.user, reason or "Запрос сотрудника")
                if role(request.user) == "admin":
                    execute_action(item, request.user, True)
                    messages.success(request, "Файл переведён в архив." if action == "archive" else "Файл удалён.")
                    return redirect("detail", pk=file.dataset_id)
                messages.success(request, "Запрос отправлен администратору.")
                return redirect("staff_requests")
            except ValueError as error:
                messages.error(request, str(error))
    return render(request, "file_request.html", {"file": file, "action": action})


@login_required
@require_POST
def file_activate(request, file_id):
    file = get_object_or_404(DataFile.objects.exclude(status="deleted"), pk=file_id)
    if not can_edit(request.user, file.dataset):
        raise PermissionDenied
    try:
        activate_file(file, request.user)
        messages.success(request, "Файл возвращён в активные. Дата обращения обновлена.")
    except ValueError as error:
        messages.error(request, str(error))
    return redirect("detail", pk=file.dataset_id)


@login_required
@require_POST
def decision(request, pk):
    require_role(request.user, "admin")
    choice = request.POST.get("decision")
    if choice not in ("accept", "reject"):
        return HttpResponse(status=400)
    if request.POST.get("confirm") != "yes":
        messages.error(request, "Подтвердите выбранную операцию во всплывающем окне.")
        return redirect("staff_requests")
    item = get_object_or_404(ActionRequest, pk=pk)
    try:
        execute_action(item, request.user, choice == "accept")
        messages.success(request, "Решение сохранено.")
    except ValueError as error:
        messages.error(request, str(error))
    return redirect("staff_requests")


@login_required
@require_POST
def retention(request):
    require_role(request.user, "admin", "steward")
    result = retention_tick(request.user, datasets=available_datasets(request.user, edit=True))
    messages.success(request, f"Переведено в архив: {result['archived']}. Запросов на удаление: {result['requested']}.")
    return redirect("/preferences/#retention")


def calculation_context(request, form, category_form=None, category=None):
    return {"form": form, "category_form": category_form or CategoryForm(instance=category),
            "category_item": category, "categories": Category.objects.all(),
            "open_retention": "category" in request.GET or category is not None or bool(category_form and category_form.is_bound)}


@login_required
def preferences(request):
    require_role(request.user, "admin", "steward")
    form = ConfigurationForm(request.POST or None, instance=config())
    if request.method == "POST" and form.is_valid():
        form.save()
        audit(request.user, "Параметры расчёта изменены", detail=form.cleaned_data)
        messages.success(request, "Параметры сохранены.")
        return redirect("preferences")
    category = None
    if request.GET.get("category") and request.GET["category"] != "new":
        identifier = request.GET["category"]
        if not identifier.isdecimal() or len(identifier) > 18:
            from django.http import Http404
            raise Http404
        category = get_object_or_404(Category, pk=int(identifier))
    return render(request, "preferences.html", calculation_context(request, form, category=category))


@login_required
def categories(request, pk=None):
    require_role(request.user, "admin", "steward")
    if request.method != "POST":
        return redirect(f"/preferences/?category={pk}#retention" if pk else "/preferences/#retention")
    item = get_object_or_404(Category, pk=pk) if pk else None
    form = CategoryForm(request.POST or None, instance=item)
    if request.method == "POST" and form.is_valid():
        obj = form.save()
        audit(request.user, "Категория и правила хранения сохранены", obj.pk, form.cleaned_data)
        return redirect("/preferences/#retention")
    return render(request, "preferences.html", calculation_context(request,
        ConfigurationForm(instance=config()), category_form=form, category=item))


@login_required
def backup_list(request):
    require_role(request.user, "admin")
    backups.seed_demo_backup()
    days = config().dark_days
    only_old = request.GET.get("old") == "1"
    items = old_backups(days, timezone.now()) if only_old else Backup.objects.order_by("-created_at")
    return render(request, "backups.html", {"items": items, "only_old": only_old, "dark_days": days,
        "storage_bytes": sum(b.size for b in items) if only_old else
            sum(p.stat().st_size for p in (settings.DATA_DIR / "backups").glob("*.backup"))})


@login_required
@require_POST
def backup_create(request):
    require_role(request.user, "admin")
    try:
        item = backups.create_backup(request.POST.get("kind"), request.user)
        messages.success(request, "Резервная копия создана.")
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
        messages.success(request, f"Восстановление проверено. Файлов: {report['files_verified']}.")
    except (ValueError, KeyError, OSError, InvalidToken, sqlite3.Error, DatabaseError, zipfile.BadZipFile) as error:
        logger.exception("Backup restoration failed")
        if (settings.DATA_DIR / "restore_pending.json").exists():
            return render(request, "error.html", {"message":
                "Восстановление прервано. Закройте приложение и запустите его снова: "
                "оно вернёт предыдущие данные. Не удаляйте папку runtime."}, status=503)
        if isinstance(error, PermissionError):
            message = ("Не удалось заменить файлы: база или папка данных открыта другой программой. "
                       "Закройте другие окна приложения и программы, работающие с базой, затем перезапустите каталог.")
        elif isinstance(error, FileNotFoundError):
            message = "Не найден файл резервной копии или её цепочки. Верните недостающие файлы в папку runtime и повторите попытку."
        elif isinstance(error, InvalidToken):
            message = "Ключ не подходит к этой резервной копии. Для восстановления нужен файл encryption.key, с которым она была создана."
        elif isinstance(error, ValueError):
            message = str(error)
        elif isinstance(error, (DatabaseError, sqlite3.Error)):
            message = "Не удалось восстановить базу данных. Закройте другие программы, работающие с ней, и повторите попытку. Подробности записаны в окно запуска."
        elif isinstance(error, OSError):
            message = "Не удалось записать данные. Проверьте свободное место и права доступа к папке runtime."
        else:
            message = "Содержимое резервной копии повреждено или имеет неподдерживаемый формат. Выберите другую копию."
        messages.error(request, message)
    return redirect("backups")


@login_required
def users(request):
    require_role(request.user, "admin")
    return redirect("organization")


@login_required
def journal(request):
    require_role(request.user, "admin", "auditor")
    events = AuditEvent.objects.all()
    if request.GET.get("q"):
        events = events.filter(action__icontains=request.GET["q"])
    page = Paginator(events, 40).get_page(request.GET.get("page"))
    for event in page:
        event.display_action = event.action
    return render(request, "journal.html", {"page": page})


@login_required
def report(request):
    require_role(request.user, "admin", "auditor")
    data = calculate()
    # Keep volume dynamics available in the report without the removed history table.
    history = [{"at": s.created_at.isoformat(), "index": s.result.get("index"),
                "bytes": s.result.get("bytes"), "modeled": s.is_model}
               for s in Snapshot.objects.filter(owner=None).order_by("created_at")]
    data["history"] = history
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
    writer.writerow([])
    writer.writerow(["Дата", "Индекс", "Объём данных, байт", "Тип точки"])
    for point in history:
        writer.writerow([point["at"], point["index"], point["bytes"],
                         "Модель" if point["modeled"] else "Измерение"])
    response = HttpResponse("\ufeff" + stream.getvalue(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="ecology_report.csv"'
    return response


@login_required
def about(request):
    return render(request, "about.html", {"contact": settings.AUTHOR_CONTACT, "finished": settings.PROJECT_FINISHED})


def error403(request, exception=None):
    return render(request, "error.html", {"message": "У вас нет доступа к этой операции."}, status=403)


def error404(request, exception=None):
    return render(request, "error.html", {"message": "Запись или страница не найдена."}, status=404)


def error500(request):
    return render(request, "error.html", {"message": "Операция завершилась с ошибкой. Проверьте журнал сервера."}, status=500)
