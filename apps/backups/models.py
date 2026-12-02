"""Backups: nightly copies of all app data to Google Drive, plus downloads for a hard-drive copy."""
from django.conf import settings
from django.db import models


class BackupSetup(models.Model):
    """One row: the backup password and the Google Drive connection."""
    password_encrypted = models.TextField(blank=True)
    password_set_at = models.DateTimeField(null=True, blank=True)
    password_set_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    drive_key_encrypted = models.TextField(blank=True, help_text="Google service account key (JSON), encrypted.")
    drive_account = models.CharField(max_length=200, blank=True)
    drive_folder_id = models.CharField(max_length=200, blank=True)
    drive_folder_name = models.CharField(max_length=200, blank=True)
    drive_set_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    drive_set_at = models.DateTimeField(null=True, blank=True)
    drive_test_ok = models.BooleanField(null=True, blank=True)
    drive_test_at = models.DateTimeField(null=True, blank=True)
    drive_test_detail = models.CharField(max_length=300, blank=True)

    class Meta:
        default_permissions = ()

    @classmethod
    def current(cls):
        row, _ = cls.objects.get_or_create(pk=1)
        return row

    @property
    def has_password(self):
        return bool(self.password_encrypted)

    @property
    def has_drive(self):
        return bool(self.drive_key_encrypted and self.drive_folder_id)


class BackupRun(models.Model):
    class Kind(models.TextChoices):
        NIGHTLY = "nightly", "Nightly"
        MANUAL = "manual", "Made by hand"

    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        OK = "ok", "Done"
        FAILED = "failed", "Failed"

    class Drive(models.TextChoices):
        WAITING = "", "—"
        UPLOADED = "uploaded", "Saved to Drive"
        FAILED = "failed", "Didn't reach Drive"
        NOT_SET_UP = "not_set_up", "Drive not set up"

    kind = models.CharField(max_length=10, choices=Kind.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.RUNNING)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    started_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    filename = models.CharField(max_length=120, blank=True)
    size_bytes = models.BigIntegerField(default=0)
    record_count = models.PositiveIntegerField(default=0)
    file_count = models.PositiveIntegerField(default=0)
    sha256 = models.CharField(max_length=64, blank=True)
    drive = models.CharField(max_length=12, choices=Drive.choices, blank=True, default="")
    drive_file_id = models.CharField(max_length=200, blank=True)
    detail = models.CharField(max_length=500, blank=True)
    kept_on_disk = models.BooleanField(default=False, help_text="The newest good backup stays on the app's disk for downloading.")

    class Meta:
        ordering = ("-started_at", "-pk")
        default_permissions = ()

    def __str__(self):
        return self.filename or f"Backup {self.pk}"


class BackupDownload(models.Model):
    """Someone downloaded a backup (for the hard-drive copy). Drives the monthly reminder."""
    run = models.ForeignKey(BackupRun, null=True, on_delete=models.SET_NULL, related_name="downloads")
    filename = models.CharField(max_length=120, blank=True)
    downloaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    downloaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-downloaded_at", "-pk")
        default_permissions = ()
