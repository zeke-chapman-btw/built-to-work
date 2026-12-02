"""Check a backup file opens with the password and is complete, without changing anything."""
import getpass

from django.core.management.base import BaseCommand, CommandError

from apps.backups.archive import BackupError, verify


class Command(BaseCommand):
    help = "Check a backup file: the password opens it and every part matches its checksum. Changes nothing."

    def add_arguments(self, parser):
        parser.add_argument("file")

    def handle(self, *args, **options):
        password = getpass.getpass("Backup password: ")
        try:
            manifest = verify(options["file"], password)
        except BackupError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(
            f"Good backup from {manifest['made_at_eastern']} Eastern: {manifest['records']} records, "
            f"{sum(manifest['files'].values())} files, app version {manifest.get('app_commit') or 'not recorded'}."))
