import math
from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User
from .models import Category, Configuration, Dataset, Source, ROLES
from .services import source_path


class SignupForm(UserCreationForm):
    email = forms.EmailField(label="Электронная почта")

    class Meta:
        model = User
        fields = ("username", "email", "password1", "password2")


class DatasetForm(forms.ModelForm):
    class Meta:
        model = Dataset
        fields = ("title", "description", "authors", "department", "subject", "keywords",
                  "category", "start_date", "end_date")
        widgets = {"start_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
                   "end_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
                   "description": forms.Textarea(attrs={"rows": 3})}

    def clean(self):
        data = super().clean()
        start, end = data.get("start_date"), data.get("end_date")
        if start and end and end < start:
            raise forms.ValidationError("Конец наблюдений должен быть не раньше начала.")
        data["keywords"] = ", ".join(dict.fromkeys(
            x.strip().casefold() for x in data.get("keywords", "").split(",") if x.strip()))
        return data


class UploadForm(forms.Form):
    file = forms.FileField(label="Файл до 50 МБ")
    purpose = forms.ChoiceField(label="Назначение", choices=[
        ("original", "Исходные данные"), ("backup", "Резервная копия"), ("derived", "Производные данные")])

    def clean_file(self):
        item = self.cleaned_data["file"]
        if item.size > 50 * 1024 * 1024:
            raise forms.ValidationError("Размер одного файла превышает 50 МБ.")
        return item


class SourceForm(forms.ModelForm):
    class Meta:
        model = Source
        fields = ("name", "folder", "owner", "category", "department")

    def clean_folder(self):
        folder = self.cleaned_data["folder"]
        source_path(folder)
        return folder


class CategoryForm(forms.ModelForm):
    class Meta:
        model = Category
        fields = ("name", "archive_days", "retention_days", "auto_archive")

    def clean(self):
        data = super().clean()
        if data.get("archive_days", 0) < 1 or data.get("retention_days", 0) < 1:
            raise forms.ValidationError("Срок должен быть не меньше одного дня.")
        return data


class ConfigurationForm(forms.ModelForm):
    volume = forms.FloatField(label="Вес объёма", min_value=0, max_value=1)
    redundancy = forms.FloatField(label="Вес избыточности", min_value=0, max_value=1)
    freshness = forms.FloatField(label="Вес актуальности", min_value=0, max_value=1)
    quality = forms.FloatField(label="Вес качества", min_value=0, max_value=1)

    class Meta:
        model = Configuration
        fields = ("dark_days", "capacity_gb", "price", "energy", "coefficient_source")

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
        if data.get("capacity_gb", 0) <= 0 or data.get("dark_days", 0) < 1:
            raise forms.ValidationError("Ёмкость и порог неактивности должны быть положительными.")
        keys = ("volume", "redundancy", "freshness", "quality")
        if all(key in data for key in keys) and abs(sum(data[key] for key in keys) - 1) > 1e-8:
            raise forms.ValidationError("Сумма весов должна быть равна 1.")
        return data

    def save(self, commit=True):
        self.instance.weights = {key: self.cleaned_data[key]
                                 for key in ("volume", "redundancy", "freshness", "quality")}
        return super().save(commit)
