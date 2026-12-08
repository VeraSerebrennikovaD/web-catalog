import logging
from cryptography.fernet import InvalidToken
from django.http import HttpResponse
from django.db import connections
from django.shortcuts import redirect, render
from filelock import Timeout
from .storage import workspace_lock

logger = logging.getLogger(__name__)


class PasswordChangeMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (request.user.is_authenticated and
                getattr(getattr(request.user, "profile", None), "must_change_password", False) and
                request.path not in ("/password/change/", "/logout/") and
                not request.path.startswith("/static/")):
            response = redirect("password_change")
        else:
            response = self.get_response(request)
        if request.user.is_authenticated:
            response["Cache-Control"] = "no-store"
        return response


class WorkspaceLockMiddleware:
    """Serializes SQL/file/TinyDB writes and snapshots for the local coursework server."""
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            with workspace_lock():
                try:
                    return self.get_response(request)
                finally:
                    # Close SQLite before another request or worker can replace it.
                    connections.close_all()
        except Timeout:
            return HttpResponse("Операция с хранилищем ещё выполняется. Повторите запрос позже.", status=503)

    def process_exception(self, request, exception):
        if isinstance(exception, (OSError, InvalidToken, ValueError)):
            logger.exception("Storage operation failed")
            return render(request, "error.html", {
                "message": "Не удалось выполнить операцию. Проверьте доступность файлов и ключ шифрования.",
            }, status=503)
        return None
