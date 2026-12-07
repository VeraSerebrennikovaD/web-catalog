from django.core.exceptions import PermissionDenied


def role(user):
    if not user.is_authenticated:
        return ""
    if user.is_superuser:
        return "admin"
    return getattr(getattr(user, "profile", None), "role", "owner")


def require_role(user, *allowed):
    if role(user) not in allowed:
        raise PermissionDenied("Эта операция недоступна вашей роли.")


def can_edit(user, dataset):
    return role(user) in ("admin", "steward") or (role(user) == "owner" and dataset.owner_id == user.id)


def navigation(request):
    value = role(request.user)
    return {"role": value, "can_manage": value in ("admin", "steward"),
            "can_admin": value == "admin", "can_audit": value in ("admin", "auditor")}
