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
if not User.objects.exists():
    subprocess.run([python, "manage.py", "demo"], check=True)
from django.conf import settings
print("\nКаталог откроется по адресу http://127.0.0.1:8000")
print("Учебные учётные записи —", settings.DATA_DIR / "demo_accounts.txt")
print("Для остановки нажмите Ctrl+C.\n")
worker = subprocess.Popen([python, "manage.py", "retention_worker"])
server = subprocess.Popen([python, "manage.py", "runserver", "127.0.0.1:8000", "--noreload"])
try:
    time.sleep(2)
    if server.poll() is not None:
        raise RuntimeError("Сервер не запустился. Проверьте, свободен ли порт 8000.")
    webbrowser.open("http://127.0.0.1:8000")
    server.wait()
except KeyboardInterrupt:
    pass
finally:
    server.terminate()
    worker.terminate()
    server.wait()
    worker.wait()
