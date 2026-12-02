from django.urls import path

from . import views

app_name = "backups"
urlpatterns = [
    path("settings/backups/", views.settings_page, name="settings"),
    path("settings/backups/password/", views.edit_password, name="password"),
    path("settings/backups/google-drive/", views.edit_drive, name="drive"),
    path("settings/backups/google-drive/test/", views.test_drive, name="drive-test"),
    path("settings/backups/now/", views.backup_now, name="now"),
    path("settings/backups/<int:pk>/download/", views.download, name="download"),
]
