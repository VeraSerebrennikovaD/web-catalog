import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("CATALOG_DATA_DIR", BASE_DIR / "runtime")).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
SECRET_FILE = DATA_DIR / "django.key"
if not SECRET_FILE.exists():
    import secrets
    try:
        with SECRET_FILE.open("x") as stream:
            stream.write(secrets.token_urlsafe(48))
        SECRET_FILE.chmod(0o600)
    except FileExistsError:
        pass
SECRET_KEY = SECRET_FILE.read_text().strip()
DEBUG = False
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "testserver"] + os.environ.get("CATALOG_HOSTS", "").split(",")
INSTALLED_APPS = [
    "django.contrib.auth", "django.contrib.contenttypes", "django.contrib.sessions",
    "django.contrib.messages", "django.contrib.staticfiles", "catalog",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "catalog.middleware.WorkspaceLockMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "science_catalog.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"], "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "catalog.permissions.navigation",
    ]},
}]
WSGI_APPLICATION = "science_catalog.wsgi.application"
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3",
                         "NAME": DATA_DIR / "catalog.sqlite3", "OPTIONS": {"timeout": 30},
                         "TEST": {"NAME": DATA_DIR / "test.sqlite3"}}}
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LANGUAGE_CODE = "ru"
TIME_ZONE = "Europe/Moscow"
USE_TZ = True
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/login/"
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = True
X_FRAME_OPTIONS = "DENY"
DATA_UPLOAD_MAX_MEMORY_SIZE = 55 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 1024 * 1024
MAX_FILE_BYTES = 50 * 1024 * 1024
AUTHOR_CONTACT = os.environ.get("CATALOG_AUTHOR_CONTACT", "")
PROJECT_FINISHED = os.environ.get("CATALOG_FINISHED", "")
