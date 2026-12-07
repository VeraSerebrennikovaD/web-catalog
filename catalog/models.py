import uuid
from django.conf import settings
from django.db import models
from django.utils import timezone

ROLES = [("owner", "Владелец данных"), ("steward", "Специалист по данным"),
         ("admin", "Администратор"), ("auditor", "Аудитор")]


class Profile(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    role = models.CharField(max_length=12, choices=ROLES, default="owner")


class Category(models.Model):
    name = models.CharField("Название", max_length=120, unique=True)
    archive_days = models.PositiveIntegerField("Архивирование после дней неактивности", default=180)
    retention_days = models.PositiveIntegerField("Срок хранения с даты создания, дней", default=365)
    auto_archive = models.BooleanField("Автоматически архивировать", default=True)

    def __str__(self):
        return self.name


class Dataset(models.Model):
    title = models.CharField("Название набора", max_length=220)
    description = models.TextField("Описание и метод получения", blank=True)
    authors = models.CharField("Авторы исследования", max_length=240, blank=True)
    department = models.CharField("Лаборатория", max_length=120, blank=True)
    subject = models.CharField("Научное направление", max_length=120, blank=True)
    keywords = models.CharField("Ключевые слова", max_length=300, blank=True)
    category = models.ForeignKey(Category, verbose_name="Категория", on_delete=models.PROTECT)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    start_date = models.DateField("Начало наблюдений", null=True, blank=True)
    end_date = models.DateField("Конец наблюдений", null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return self.title


class DataFile(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    dataset = models.ForeignKey(Dataset, on_delete=models.CASCADE, related_name="files")
    filename = models.CharField(max_length=255)
    kind = models.CharField(max_length=30)
    size = models.PositiveBigIntegerField()
    compressed_size = models.PositiveBigIntegerField()
    sha256 = models.CharField(max_length=64, db_index=True)
    version = models.PositiveIntegerField(default=1)
    purpose = models.CharField(max_length=16, default="original", choices=[
        ("original", "Исходные данные"), ("backup", "Резервная копия"), ("derived", "Производные данные")])
    status = models.CharField(max_length=16, default="active", choices=[
        ("active", "Активный"), ("archived", "В архиве"), ("deleted", "Удалён")])
    created_at = models.DateTimeField(null=True, blank=True)
    modified_at = models.DateTimeField()
    source_access_at = models.DateTimeField(null=True, blank=True)
    user_access_at = models.DateTimeField(null=True, blank=True)
    imported_at = models.DateTimeField(default=timezone.now)
    date_origin = models.CharField(max_length=100, default="Загрузка пользователем")
    source_owner = models.CharField(max_length=150, blank=True)
    searchable_columns = models.TextField(blank=True)
    error_fraction = models.FloatField(default=0)
    duplicate_confirmed = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["dataset", "version"], name="dataset_version_unique")]

    @property
    def last_access(self):
        dates = [d for d in (self.source_access_at, self.user_access_at) if d]
        return max(dates) if dates else None


class Source(models.Model):
    name = models.CharField("Название", max_length=120)
    folder = models.CharField("Папка внутри runtime/inbox", max_length=240)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="Владелец", on_delete=models.PROTECT)
    category = models.ForeignKey(Category, verbose_name="Категория", on_delete=models.PROTECT)
    department = models.CharField("Лаборатория", max_length=120)
    scanned_at = models.DateTimeField(null=True, blank=True)


class SourceEntry(models.Model):
    source = models.ForeignKey(Source, on_delete=models.CASCADE)
    relative_path = models.CharField(max_length=800)
    sha256 = models.CharField(max_length=64)
    file = models.ForeignKey(DataFile, on_delete=models.PROTECT)
    missing = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["source", "relative_path"], name="source_path_unique")]


class AuditEvent(models.Model):
    at = models.DateTimeField(default=timezone.now)
    actor = models.CharField(max_length=150)
    action = models.CharField(max_length=100)
    target = models.CharField(max_length=250, blank=True)
    detail = models.TextField(blank=True)

    class Meta:
        ordering = ["-at", "-id"]


class ActionRequest(models.Model):
    file = models.ForeignKey(DataFile, on_delete=models.PROTECT)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=12, choices=[("archive", "Архивировать"), ("delete", "Удалить")])
    reason = models.TextField()
    state = models.CharField(max_length=15, default="pending", choices=[
        ("pending", "Ожидает подтверждения"), ("done", "Выполнено"), ("rejected", "Отклонено")])
    created_at = models.DateTimeField(default=timezone.now)
    completed_at = models.DateTimeField(null=True, blank=True)


class Configuration(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    dark_days = models.PositiveIntegerField("Порог неактивности, дней", default=180)
    capacity_gb = models.FloatField("Плановая ёмкость активных данных, ГБ", default=1)
    price = models.FloatField("Стоимость, ₽ / ГБ / месяц", default=3)
    energy = models.FloatField("Энергопотребление, кВт·ч / ГБ / месяц", default=0.02)
    coefficient_source = models.CharField("Источник коэффициентов", max_length=300,
        default="Учебные допущения для демонстрации, заменить показателями выбранного хранилища")
    weights = models.JSONField(default=dict)


class Snapshot(models.Model):
    created_at = models.DateTimeField(default=timezone.now)
    result = models.JSONField()
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)


class Backup(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(default=timezone.now)
    kind = models.CharField(max_length=12)
    parent = models.ForeignKey("self", null=True, on_delete=models.PROTECT)
    digest = models.CharField(max_length=64)
    size = models.PositiveBigIntegerField()
    verified_at = models.DateTimeField(null=True)
    report = models.JSONField(default=dict)
