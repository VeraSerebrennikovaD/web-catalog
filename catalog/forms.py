import math
from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.models import User
from .models import Category, Configuration, Dataset, Source, Laboratory, ROLES
from .permissions import role
from .services import source_path


class LoginForm(AuthenticationForm):
    error_messages = {
        "invalid_login": "Неверное имя пользователя или пароль. Регистр символов учитывается в обоих полях.",
        "inactive": "Учётная запись отключена.",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["password"].widget.render_value = True


class DatasetForm(forms.ModelForm):
    class Meta:
        model = Dataset
        fields = ("title", "description", "authors", "laboratory", "subject", "keywords",
                  "category", "start_date", "end_date")
        help_texts = {"category": "Определяет срок хранения файлов и перевод в архив. Срок хранения отсчитывается от создания файла, архивирование — от последнего обращения."}
        widgets = {"start_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
                   "end_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
                   "description": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None and role(user) != "admin":
            if self.instance.pk:
                self.fields["laboratory"].disabled = True
            else:
                self.fields["laboratory"].queryset = Laboratory.objects.filter(memberships__user=user)

    def save(self, commit=True):
        item = super().save(commit=False)
        item.department = item.laboratory.name if item.laboratory else ""
        if commit:
            item.save()
        return item

    def clean(self):
        data = super().clean()
        start, end = data.get("start_date"), data.get("end_date")
        if start and end and end < start:
            raise forms.ValidationError("Конец наблюдений должен быть не раньше начала.")
        data["keywords"] = ", ".join(dict.fromkeys(
            x.strip().casefold() for x in data.get("keywords", "").split(",") if x.strip()))
        return data


class UploadForm(forms.Form):
    file = forms.FileField(label="Файл")
    purpose = forms.ChoiceField(label="Тип файла", choices=[
        ("original", "Обычный файл"), ("backup", "Резервная копия"), ("derived", "Результат обработки")])

    def clean_file(self):
        item = self.cleaned_data["file"]
        if item.size > 50 * 1024 * 1024:
            raise forms.ValidationError("Размер одного файла превышает 50 МБ.")
        return item


class SourceForm(forms.ModelForm):
    class Meta:
        model = Source
        fields = ("name", "folder", "owner", "category", "laboratory")
        labels = {"folder": "Название папки", "owner": "Ответственный"}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None and role(user) != "admin":
            self.fields["laboratory"].queryset = Laboratory.objects.filter(memberships__user=user)
            self.fields["laboratory"].required = True
            self.fields["owner"].queryset = User.objects.filter(
                memberships__laboratory__memberships__user=user).distinct()

    def save(self, commit=True):
        item = super().save(commit=False)
        item.department = item.laboratory.name if item.laboratory else ""
        if commit:
            item.save()
        return item

    def clean_folder(self):
        folder = self.cleaned_data["folder"]
        source_path(folder)
        return folder


class CategoryForm(forms.ModelForm):
    class Meta:
        model = Category
        fields = ("name", "archive_days", "auto_archive", "retention_days")
        help_texts = {
            "archive_days": "Дни отсчитываются от последнего обращения к файлу. Файлы с неизвестной датой не архивируются автоматически.",
            "auto_archive": "Архивные файлы остаются в каталоге и доступны для скачивания. Сжатие применяется, только если уменьшает размер.",
            "retention_days": "Дни отсчитываются от даты создания. По истечении срока формируется запрос на удаление, который подтверждает администратор.",
        }

    def clean(self):
        data = super().clean()
        for field in ("archive_days", "retention_days"):
            if data.get(field) is not None and data[field] < 1:
                self.add_error(field, "Срок должен быть не меньше одного дня.")
        return data


class ConfigurationForm(forms.ModelForm):
    volume = forms.FloatField(label="Влияние объёма на индекс", min_value=0, max_value=1,
        help_text="Вес превышения планового объёма активных данных. Пока объём не превышен, эта часть не снижает индекс.")
    redundancy = forms.FloatField(label="Влияние избыточности на индекс", min_value=0, max_value=1,
        help_text="Вес доли объёма дубликатов, резервных и производных файлов в коллекции. Чем выше вес, тем сильнее эта доля снижает индекс; удалять все такие файлы не требуется.")
    freshness = forms.FloatField(label="Влияние неактуальных данных на индекс", min_value=0, max_value=1,
        help_text="Вес оценки давно не используемых файлов и файлов с истёкшим сроком хранения. Чем выше вес, тем сильнее они снижают индекс.")
    quality = forms.FloatField(label="Влияние ошибок в данных на индекс", min_value=0, max_value=1,
        help_text="Вес оценки неполных описаний файлов и ошибок в строках: пропусков, неверных форматов и недопустимых значений. Чем выше вес, тем сильнее эти проблемы снижают индекс. Вес 0,25 означает 25% общей оценки; сумма четырёх весов должна быть равна 1.")

    class Meta:
        model = Configuration
        fields = ("dark_days", "capacity_gb", "price", "energy")
        labels = {"capacity_gb": "Плановый объём активных данных, ГБ",
                  "price": "Стоимость хранения 1 ГБ за месяц, ₽",
                  "energy": "Энергия на хранение 1 ГБ за месяц, кВт ч"}
        help_texts = {
            "dark_days": "Если файл не открывали указанное число дней, он считается неиспользуемым.",
            "capacity_gb": "Порог, после которого объём начинает снижать индекс. При плане 1 ГБ и объёме 1,5 ГБ превышение составляет 50%. Загрузку файлов этот параметр не ограничивает.",
            "price": "Тариф для оценки расходов: объём хранилища в ГБ × это значение. Также используется для расчёта возможной экономии.",
            "energy": "Удельный расход энергии для оценки потребления: объём хранилища в ГБ × это значение. Это расчётная оценка, а не показание электросчётчика.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for key in ("volume", "redundancy", "freshness", "quality"):
            self.fields[key].initial = (self.instance.weights or {}).get(key, 0.25)

    def clean(self):
        data = super().clean()
        for key in ("capacity_gb", "price", "energy", "volume", "redundancy", "freshness", "quality"):
            value = data.get(key)
            if value is not None and (not math.isfinite(value) or value < 0):
                self.add_error(key, "Введите конечное неотрицательное число.")
        if data.get("capacity_gb") is not None and data["capacity_gb"] <= 0:
            self.add_error("capacity_gb", "Введите значение больше нуля.")
        if data.get("dark_days") is not None and data["dark_days"] < 1:
            self.add_error("dark_days", "Введите число дней не меньше 1.")
        keys = ("volume", "redundancy", "freshness", "quality")
        if all(key in data for key in keys) and abs(sum(data[key] for key in keys) - 1) > 1e-8:
            raise forms.ValidationError("Сумма весов должна быть равна 1.")
        return data

    def save(self, commit=True):
        self.instance.weights = {key: self.cleaned_data[key]
                                 for key in ("volume", "redundancy", "freshness", "quality")}
        return super().save(commit)
