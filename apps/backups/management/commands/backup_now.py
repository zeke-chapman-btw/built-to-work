"""Make a backup right away (same as the button in Settings → Backups)."""
from django.core.management.base import BaseCommand, CommandError

from apps.backups import service


class Command(BaseCommand):
    help = "Make a backup now, save it to Google Drive (if connected) and keep it on the app for downloading."

    def handle(self, *args, **options):
        if not service.ready():
            raise CommandError("Backups aren't ready: set a backup password in Settings → Backups (production app only).")
        run = service.run_backup(kind="manual")
        if run is None:
            raise CommandError("A backup is already running.")
        if run.status != "ok":
            raise CommandError(run.detail)
        self.stdout.write(self.style.SUCCESS(f"{run.filename}: {run.record_count} records, {run.file_count} files. "
                                             f"{run.get_drive_display()}. {run.detail}".strip()))
