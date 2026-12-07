import logging
from cryptography.fernet import InvalidToken
from django.http import HttpResponse
from django.shortcuts import render
from filelock import Timeout
from .storage import workspace_lock

logger = logging.getLogger(__name__)


class WorkspaceLockMiddleware:
    """Serializes SQL/file/TinyDB writes and snapshots for the local coursework server."""
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            with workspace_lock():
                return self.get_response(request)
        except Timeout:
            return HttpResponse("Операция с хранилищем ещё выполняется. Повторите запрос позже.", status=503)

    def process_exception(self, request, exception):
        if isinstance(exception, (OSError, InvalidToken, ValueError)):
            logger.exception("Storage operation failed")
            return render(request, "error.html", {
                "message": "Не удалось выполнить операцию. Проверьте доступность файлов и ключ шифрования.",
            }, status=503)
        return None
