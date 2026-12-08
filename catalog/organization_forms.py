from django import forms
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.models import User
from .models import Department, Laboratory, Position, Membership, Profile, ROLES

ROLE_HELP = {
    "owner": "Работает со своими наборами и с теми, к которым ему выдали доступ. Создание наборов и выдача доступа разрешаются отдельно.",
    "steward": "Работает со всеми наборами своих лабораторий: редактирует данные и правила проверки. Создание наборов и выдача доступа разрешаются отдельно.",
    "auditor": "Просматривает каталог, показатели и журнал. Создание и изменение данных, выдача доступа недоступны.",
    "admin": "Полный доступ ко всем данным, сотрудникам и настройкам. Отдельные разрешения не требуются.",
}


class FirstPasswordForm(SetPasswordForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.help_text = ""
            field.widget.render_value = True

    def clean_new_password1(self):
        password = self.cleaned_data["new_password1"]
        if self.user.check_password(password):
            raise forms.ValidationError("Новый пароль должен отличаться от временного.")
        return password


class LaboratoryChoices(forms.CheckboxSelectMultiple):
    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        if hasattr(value, "instance"):
            option["attrs"]["data-department"] = str(value.instance.department_id or "")
        return option


class EmployeeForm(forms.Form):
    full_name = forms.CharField(label="ФИО", max_length=240)
    email = forms.EmailField(label="Электронная почта", required=False,
        error_messages={"invalid": "Введите адрес электронной почты в формате name@example.com."})
    department = forms.ModelChoiceField(label="Подразделение", queryset=Department.objects.all(), required=False)
    position = forms.ModelChoiceField(label="Должность", queryset=Position.objects.all(), required=False)
    laboratories = forms.ModelMultipleChoiceField(label="Лаборатории", queryset=Laboratory.objects.all(),
                                                  widget=LaboratoryChoices, required=False)
    managed_laboratories = forms.ModelMultipleChoiceField(label="Может выдавать доступ к данным лабораторий",
        queryset=Laboratory.objects.all(), widget=LaboratoryChoices, required=False)
    can_create_data = forms.BooleanField(label="Может создавать наборы данных", required=False, initial=True)
    is_active = forms.BooleanField(label="Учётная запись активна", required=False, initial=True)
    role = forms.ChoiceField(label="Системная роль", choices=ROLES, initial="owner")

    def __init__(self, *args, employee=None, actor=None, **kwargs):
        self.employee, self.actor = employee, actor
        super().__init__(*args, **kwargs)
        for field in ("laboratories", "managed_laboratories"):
            self.fields[field].queryset = Laboratory.objects.select_related("department").all()
        if employee:
            p = employee.profile
            self.initial.update(full_name=p.display_name, email=employee.email, department=p.department_id,
                position=p.position_id, can_create_data=p.can_create_data, is_active=employee.is_active,
                role=p.role, laboratories=list(employee.memberships.values_list("laboratory_id", flat=True)),
                managed_laboratories=list(employee.memberships.filter(can_manage_access=True).values_list("laboratory_id", flat=True)))
            if employee == actor or employee.is_superuser:
                self.fields["role"].disabled = True
                self.fields["is_active"].disabled = True
        self.order_fields(("full_name", "email", "role", "department", "position", "laboratories",
                           "can_create_data", "managed_laboratories", "is_active"))
        selected_role = (self.data.get(self.add_prefix("role"))
            if self.is_bound and not self.fields["role"].disabled
            else self.initial.get("role", self.fields["role"].initial))
        self.fields["role"].help_text = ROLE_HELP.get(selected_role, "Выберите системную роль.")
        if selected_role in ("admin", "auditor"):
            self.fields["can_create_data"].widget.attrs["disabled"] = True
            if not self.is_bound:
                self.initial["can_create_data"] = selected_role == "admin"

    def clean(self):
        data = super().clean()
        labs = {lab.pk for lab in data.get("laboratories", [])}
        managed = {lab.pk for lab in data.get("managed_laboratories", [])}
        department = data.get("department")
        for field in ("laboratories", "managed_laboratories"):
            if any(not department or lab.department_id != department.pk for lab in data.get(field, [])):
                self.add_error(field, "Выберите лаборатории выбранного подразделения.")
        if not managed.issubset(labs):
            self.add_error("managed_laboratories", "Выберите только лаборатории, в которых работает сотрудник.")
        if data.get("role") == "auditor" and (managed or data.get("can_create_data")):
            self.add_error("role", "Аудитор может только просматривать данные. Снимите разрешения на создание и выдачу доступа.")
        if data.get("role") == "admin":
            data["can_create_data"] = True
            data["managed_laboratories"] = Laboratory.objects.none()
        return data

    def save(self, employee):
        data = self.cleaned_data
        employee.email, employee.is_active = data["email"], data["is_active"]
        employee.save(update_fields=["email", "is_active"])
        Profile.objects.update_or_create(user=employee, defaults={key: data[key] for key in
            ("full_name", "department", "position", "can_create_data", "role")})
        ids = [lab.pk for lab in data["laboratories"]]
        employee.memberships.exclude(laboratory_id__in=ids).delete()
        managed = {lab.pk for lab in data["managed_laboratories"]}
        for lab in data["laboratories"]:
            Membership.objects.update_or_create(user=employee, laboratory=lab, defaults={
                "can_manage_access": lab.pk in managed, "position": data["position"]})
        return employee


class DepartmentForm(forms.ModelForm):
    class Meta:
        model = Department
        fields = ("name", "description")
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}


class LaboratoryForm(forms.ModelForm):
    class Meta:
        model = Laboratory
        fields = ("name", "department", "description")
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}


class PositionForm(forms.ModelForm):
    class Meta:
        model = Position
        fields = ("name",)
