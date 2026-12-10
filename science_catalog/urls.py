from django.contrib.auth import views as auth
from django.contrib.staticfiles.views import serve
from django.urls import path
from catalog import views as v
from catalog import organization as org
from catalog.forms import LoginForm

urlpatterns = [
    path("", v.dashboard, name="dashboard"),
    path("login/", auth.LoginView.as_view(authentication_form=LoginForm), name="login"),
    path("logout/", auth.LogoutView.as_view(), name="logout"),
    path("signup/", v.signup, name="signup"),
    path("password/change/", org.password_change, name="password_change"),
    path("organization/", org.organization, name="organization"),
    path("organization/suggestions/", org.employee_suggestions, name="employee_suggestions"),
    path("organization/employees/new/", org.employee_form, name="employee_new"),
    path("organization/employees/<int:pk>/", org.employee_form, name="employee_edit"),
    path("organization/employees/<int:pk>/delete/", org.employee_delete, name="employee_delete"),
    path("organization/employees/<int:pk>/password/", org.reset_password, name="employee_password"),
    path("organization/structure/<str:kind>/", org.structure_form, name="structure_new"),
    path("organization/structure/<str:kind>/<int:pk>/", org.structure_form, name="structure_edit"),
    path("catalog/", v.catalog, name="catalog"),
    path("datasets/new/", v.dataset_form, name="dataset_new"),
    path("datasets/<int:pk>/", v.detail, name="detail"),
    path("datasets/<int:pk>/edit/", v.dataset_form, name="dataset_edit"),
    path("datasets/<int:pk>/delete/", v.delete_dataset, name="dataset_delete"),
    path("datasets/<int:pk>/upload/", v.upload, name="upload"),
    path("datasets/<int:pk>/access/", org.dataset_access, name="dataset_access"),
    path("files/<uuid:file_id>/download/", v.download, name="download"),
    path("files/<uuid:file_id>/rules/", v.rules, name="rules"),
    path("files/<uuid:file_id>/action/", v.file_action, name="file_action"),
    path("files/<uuid:file_id>/requests/<str:action>/", v.file_request, name="file_request"),
    path("files/<uuid:file_id>/activate/", v.file_activate, name="file_activate"),
    path("files/<uuid:file_id>/duplicate/delete/", v.duplicate_delete, name="duplicate_delete"),
    path("files/<uuid:file_id>/inactive/delete/", v.inactive_delete, name="inactive_delete"),
    path("sources/", v.sources, name="sources"),
    path("sources/<int:pk>/scan/", v.scan, name="scan"),
    path("lifecycle/", v.lifecycle, name="lifecycle"),
    path("requests/", v.staff_requests, name="staff_requests"),
    path("requests/dismiss/", v.dismiss_requests, name="dismiss_requests"),
    path("lifecycle/<int:pk>/", v.decision, name="decision"),
    path("retention/", v.retention, name="retention"),
    path("measure/", v.measure, name="measure"),
    path("preferences/", v.preferences, name="preferences"),
    path("categories/", v.categories, name="categories"),
    path("categories/<int:pk>/", v.categories, name="category_edit"),
    path("backups/", v.backup_list, name="backups"),
    path("backups/create/", v.backup_create, name="backup_create"),
    path("backups/<uuid:identifier>/restore/", v.backup_restore, name="backup_restore"),
    path("users/", v.users, name="users"),
    path("journal/", v.journal, name="journal"),
    path("report/", v.report, name="report"),
    path("about/", v.about, name="about"),
    path("static/<path:path>", serve, {"insecure": True}),
]
handler403 = v.error403
handler404 = v.error404
handler500 = v.error500
