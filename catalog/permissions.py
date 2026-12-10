from django.core.exceptions import PermissionDenied
from django.db.models import Q
from .models import ActionRequest, Dataset, Membership


def role(user):
    if not user.is_authenticated or not user.is_active:
        return ""
    if user.is_superuser:
        return "admin"
    return getattr(getattr(user, "profile", None), "role", "owner")


def require_role(user, *allowed):
    if role(user) not in allowed:
        raise PermissionDenied("Эта операция недоступна вашей роли.")


def managed_labs(user):
    return Membership.objects.filter(user=user, can_manage_access=True).values_list("laboratory_id", flat=True)


def available_datasets(user, edit=False):
    value = role(user)
    live = Dataset.objects.filter(deleted_at__isnull=True)
    if value == "admin" or (value == "auditor" and not edit):
        return live
    if not value or value == "auditor":
        return Dataset.objects.none()
    grants = Q(access_grants__user=user)
    if edit:
        grants &= Q(access_grants__level="edit")
    scope = Q(owner=user) | grants | Q(laboratory_id__in=managed_labs(user))
    if value == "steward":
        scope |= Q(laboratory__memberships__user=user)
    return live.filter(scope).distinct()


def can_view(user, dataset):
    return available_datasets(user).filter(pk=dataset.pk).exists()


def can_edit(user, dataset):
    return available_datasets(user, edit=True).filter(pk=dataset.pk).exists()


def can_create(user):
    return role(user) == "admin" or (role(user) in ("owner", "steward") and
                                    getattr(getattr(user, "profile", None), "can_create_data", False))


def can_share(user, dataset):
    if dataset.deleted_at:
        return False
    return role(user) == "admin" or (role(user) in ("owner", "steward") and
        dataset.laboratory_id is not None and dataset.laboratory_id in managed_labs(user))


def navigation(request):
    value = role(request.user)
    context = {"role": value, "can_manage": value in ("admin", "steward"),
            "can_admin": value == "admin", "can_audit": value in ("admin", "auditor"),
            "can_create_data": can_create(request.user),
            "password_change_required": getattr(getattr(request.user, "profile", None), "must_change_password", False)}
    if value and not context["password_change_required"]:
        pending = ActionRequest.objects.filter(state="pending")
        if value not in ("admin", "auditor"):
            pending = pending.filter(requested_by=request.user)
        context["pending_request_count"] = pending.count()
        if value == "admin":
            seen = getattr(getattr(request.user, "profile", None), "requests_seen_through", 0)
            new = pending.filter(pk__gt=seen, requested_by__isnull=False).exclude(requested_by=request.user)
            context["new_request_count"] = new.count()
            context["notification_through"] = new.order_by("-pk").values_list("pk", flat=True).first()
    return context
