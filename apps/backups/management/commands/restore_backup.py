"""Put a backup back into the app. See docs/backups.md before using this."""
import getpass
import os

from django.core.management.base import BaseCommand, CommandError

from apps.backups.archive import BackupError, restore


class Command(BaseCommand):
    help = ("Restore a backup into a fresh, migrated copy of the app at the same version. "
            "Refuses to touch a database that already has data unless --replace-everything is given.")

    def add_arguments(self, parser):
        parser.add_argument("file")
        parser.add_argument("--database-only", action="store_true", help="Restore records but not uploaded files.")
        parser.add_argument("--files-only", action="store_true", help="Restore uploaded files but not records.")
        parser.add_argument("--replace-everything", action="store_true",
                            help="Wipe this app's current data and replace it with the backup. Cannot be undone.")
        parser.add_argument("--yes", action="store_true", help="Don't ask before starting.")

    def handle(self, *args, **options):
        if options["database_only"] and options["files_only"]:
            raise CommandError("Choose --database-only or --files-only, not both.")
        password = os.environ.get("BACKUP_RESTORE_PASSWORD") or getpass.getpass("Backup password: ")
        if options["replace_everything"] and not options["yes"]:
            answer = input("This wipes ALL current data in this app and replaces it with the backup. Type REPLACE to go on: ")
            if answer.strip() != "REPLACE":
                raise CommandError("Stopped. Nothing was changed.")
        try:
            manifest = restore(options["file"], password, database=not options["files_only"],
                               files=not options["database_only"], replace=options["replace_everything"],
                               log=lambda line: self.stdout.write(line))
        except BackupError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(f"Restored the backup from {manifest['made_at_eastern']} Eastern. "
                                             "Everyone will need to sign in again."))
