from django.contrib.auth import views as auth
from django.contrib.staticfiles.views import serve
from django.urls import path
from catalog import views as v

urlpatterns = [
    path("", v.dashboard, name="dashboard"),
    path("login/", auth.LoginView.as_view(), name="login"),
    path("logout/", auth.LogoutView.as_view(), name="logout"),
    path("signup/", v.signup, name="signup"),
    path("catalog/", v.catalog, name="catalog"),
    path("datasets/new/", v.dataset_form, name="dataset_new"),
    path("datasets/<int:pk>/", v.detail, name="detail"),
    path("datasets/<int:pk>/edit/", v.dataset_form, name="dataset_edit"),
    path("datasets/<int:pk>/delete/", v.delete_dataset, name="dataset_delete"),
    path("datasets/<int:pk>/upload/", v.upload, name="upload"),
    path("files/<uuid:file_id>/download/", v.download, name="download"),
    path("files/<uuid:file_id>/rules/", v.rules, name="rules"),
    path("files/<uuid:file_id>/action/", v.file_action, name="file_action"),
    path("sources/", v.sources, name="sources"),
    path("sources/<int:pk>/scan/", v.scan, name="scan"),
    path("lifecycle/", v.lifecycle, name="lifecycle"),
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
