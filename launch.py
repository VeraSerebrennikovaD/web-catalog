"""Start the Windows/Linux coursework server and automatic retention worker."""
import os
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
python = sys.executable
subprocess.run([python, "manage.py", "migrate", "--noinput"], check=True)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "science_catalog.settings")
import django
django.setup()
from django.contrib.auth.models import User
from django.db import connections
from catalog.storage import workspace_lock
with workspace_lock():
    try:
        needs_demo = not User.objects.exists()
    finally:
        # Windows cannot replace SQLite while the launcher keeps its file open.
        connections.close_all()
if needs_demo:
    subprocess.run([python, "manage.py", "air_quality"], check=True)
from django.conf import settings
print("\nКаталог откроется по адресу http://127.0.0.1:8000")
print("Администратор: логин admin, пароль admin")
print("Сотрудники и временные пароли — в разделе «Сотрудники» после входа администратора.")
print("Для остановки нажмите Ctrl+C.\n")
worker = subprocess.Popen([python, "manage.py", "retention_worker"])
server = subprocess.Popen([python, "manage.py", "runserver", "127.0.0.1:8000", "--noreload"])
try:
    time.sleep(2)
    if server.poll() is not None:
        raise RuntimeError("Сервер не запустился. Проверьте, свободен ли порт 8000.")
    webbrowser.open("http://127.0.0.1:8000/catalog/")
    server.wait()
except KeyboardInterrupt:
    pass
finally:
    server.terminate()
    worker.terminate()
    server.wait()
    worker.wait()
