"""Check the selected global Python and install only when the application needs it."""
import hashlib
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import sysconfig
import tempfile

ROOT = Path(__file__).resolve().parent
WHEELS = ROOT / "wheelhouse"


def check_dependencies():
    problems = []
    for line in (ROOT / "requirements.txt").read_text().splitlines():
        line = line.partition("#")[0].strip()
        if not line:
            continue
        name, expected = line.split("==")
        try:
            actual = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            actual = "не установлен"
        if actual != expected:
            problems.append(f"{name}: {actual}; требуется {expected}")
    if problems:
        print("\n".join(problems))
        return 1
    try:
        # Also load transitive and binary dependencies, without opening project data.
        import django
        import asgiref.sync
        import sqlparse
        import cffi
        from cryptography.fernet import Fernet
        from filelock import FileLock
        from tinydb import TinyDB
        from tinydb.storages import MemoryStorage
        from zoneinfo import ZoneInfo
        ZoneInfo("Europe/Moscow")
        token = Fernet(Fernet.generate_key())
        if token.decrypt(token.encrypt(b"catalog")) != b"catalog":
            raise RuntimeError("Не работает шифрование")
        with TinyDB(storage=MemoryStorage) as database:
            database.insert({"check": True})
        with tempfile.TemporaryDirectory() as temporary:
            with FileLock(str(Path(temporary) / "check.lock"), timeout=1):
                pass
    except Exception as error:
        print(f"Библиотеки установлены, но проверка не прошла: {error}")
        return 1
    return 0


def has_windows_bundle():
    return (sysconfig.get_platform() == "win-amd64" and
            sys.implementation.name == "cpython" and
            (3, 11) <= sys.version_info[:2] <= (3, 14) and
            not sysconfig.get_config_var("Py_GIL_DISABLED") and
            (WHEELS / "manifest.json").is_file() and any(WHEELS.glob("*.whl")))


def verify_bundle():
    manifest = json.loads((WHEELS / "manifest.json").read_text(encoding="utf-8"))
    for item in manifest["files"]:
        name = item["filename"]
        if Path(name).name != name or not name.endswith(".whl"):
            raise ValueError("Неверное имя файла библиотеки")
        file = WHEELS / name
        if not file.is_file() or hashlib.sha256(file.read_bytes()).hexdigest() != item["sha256"]:
            raise ValueError(f"Нет файла библиотеки или он повреждён: {name}")


def probe():
    # A fresh process prevents stale imported modules after installation.
    return subprocess.run([sys.executable, str(Path(__file__).resolve()), "--check"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
        env=dict(os.environ, PYTHONIOENCODING="utf-8"))


def main():
    if sys.version_info < (3, 11):
        print("Нужен Python 3.11 или новее.")
        return 1
    if "--check" in sys.argv:
        return check_dependencies()
    if sys.prefix != sys.base_prefix:
        return subprocess.call([sys._base_executable, str(Path(__file__).resolve())], cwd=ROOT)
    result = probe()
    if result.returncode == 0:
        print("Библиотеки готовы. Установка не требуется.")
        return 0
    print(result.stdout or result.stderr, end="", flush=True)
    offline = has_windows_bundle()
    if offline:
        try:
            verify_bundle()
        except (OSError, ValueError, KeyError) as error:
            print(f"{error}\nРаспакуйте комплект проекта полностью и повторите запуск.")
            return 1
    if importlib.util.find_spec("pip") is None:
        if subprocess.call([sys.executable, "-m", "ensurepip"]) != 0:
            print("Не удалось подготовить pip. Восстановите установку Python с компонентом pip.")
            return 1
    command = [sys.executable, "-m", "pip", "--disable-pip-version-check", "install"]
    if offline:
        print("Устанавливаю библиотеки из комплекта проекта, без обращения к интернету.", flush=True)
        command += ["--no-index", "--find-links", str(WHEELS), "--only-binary=:all:"]
    else:
        print("Устанавливаю библиотеки из PyPI в выбранную глобальную среду Python.", flush=True)
        command += ["--index-url", "https://pypi.org/simple", "--timeout", "60", "--retries", "2"]
    command += ["-r", str(ROOT / "requirements.txt")]
    if subprocess.call(command, cwd=ROOT) != 0:
        if offline:
            print("Установка не завершена. Подробности приведены выше; доступ к PyPI для этого комплекта не нужен.")
        else:
            print("Установка не завершена. При тайм-ауте или ошибке SSL проверьте соединение с PyPI. "
                  "Для Windows x64 с Python 3.11–3.14 используйте полный ZIP с папкой wheelhouse.")
        return 1
    result = probe()
    if result.returncode:
        print(result.stdout or result.stderr, end="")
        return 1
    print("Библиотеки готовы.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
