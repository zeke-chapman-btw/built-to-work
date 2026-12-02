"""Make, check and restore a backup file.

A backup is one password-protected zip (AES-256) that opens in 7-Zip, WinZip,
Keka or The Unarchiver with the backup password, even if the app is gone:

    READ-ME.txt      what's inside and how to restore it
    manifest.json    when it was made, app version, counts and checksums
    database.jsonl   every row of every table (Django "jsonl" format)
    files.zip        every uploaded file (documents, consents, W-9s, imports, pictures)

Uploaded files sit in their own inner zip so their names are hidden by the
password too.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import zipfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pyzipper
from django.conf import settings
from django.core.management import call_command
from django.db import connection, transaction
from django.db.migrations.recorder import MigrationRecorder
from django.utils import timezone

EASTERN = ZoneInfo("America/New_York")
FORMAT = 1
PREFIX = "btw-backup-"
# Session rows are sign-ins; people simply sign in again after a restore.
EXCLUDE = ["sessions"]
CHUNK = 1024 * 1024
SERIALIZER = "btwjsonl"  # jsonl with exact times; see serializer.py


class BackupError(Exception):
    """A plain-English problem the page can show."""


# ------------------------------------------------------------------ where things live

def file_roots():
    """(label, folder) for every place the app keeps uploaded files."""
    candidates = [
        ("documents", getattr(settings, "PRIVATE_DOCUMENT_ROOT", None)),
        ("consents", getattr(settings, "PRIVATE_CONSENT_ROOT", None)),
        ("historical", getattr(settings, "PRIVATE_HISTORICAL_ROOT", None)),
        ("onboarding", getattr(settings, "PRIVATE_ONBOARDING_ROOT", None)),
        ("operations", getattr(settings, "OPERATIONAL_DOCUMENT_ROOT", None)),
        ("media", getattr(settings, "MEDIA_ROOT", None)),
    ]
    seen, roots = set(), []
    for label, folder in candidates:
        if not folder:
            continue
        path = Path(folder).resolve()
        if path in seen:
            continue
        seen.add(path)
        roots.append((label, path))
    return roots


def local_root():
    """Where the newest backup is kept for downloading (on the app's disk in production)."""
    configured = os.environ.get("BACKUP_LOCAL_ROOT") or getattr(settings, "BACKUP_LOCAL_ROOT", "")
    if configured:
        return Path(configured)
    return Path(settings.PRIVATE_DOCUMENT_ROOT).resolve().parent / "backups"


def backup_name(now=None):
    local = timezone.localtime(now or timezone.now(), EASTERN)
    return f"{PREFIX}{local:%Y-%m-%d-%H%M}.zip"


def name_date(name):
    """The Eastern date and time in a backup's file name, or None."""
    try:
        return datetime.strptime(name[len(PREFIX):len(PREFIX) + 15], "%Y-%m-%d-%H%M").replace(tzinfo=EASTERN)
    except (ValueError, TypeError):
        return None


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def _migrations():
    latest = {}
    for app, name in MigrationRecorder(connection).applied_migrations():
        if name > latest.get(app, ""):
            latest[app] = name
    return dict(sorted(latest.items()))


def _folder_size(path):
    total = 0
    for dirpath, _dirs, names in os.walk(path):
        for name in names:
            try:
                total += os.path.getsize(os.path.join(dirpath, name))
            except OSError:
                pass
    return total


def check_space(work):
    """Fail early, in plain words, when the disk is too full for a backup."""
    needed = sum(_folder_size(folder) for _label, folder in file_roots() if folder.exists()) * 2 + 200 * 1024 * 1024
    free = shutil.disk_usage(work).free
    if free < needed:
        raise BackupError(f"The app's disk is too full to make a backup ({free // 2**20} MB free, about "
                          f"{needed // 2**20} MB needed). Make the disk bigger in Render (btw-production → Disks).")


# ------------------------------------------------------------------ making one

READ_ME = """Built to Work app backup
========================

Made: {made}
App version: {commit}

This file holds a complete copy of the Built to Work app's data:

  database.jsonl  every record in the app (participants, events, staff, pay,
                  customers, recruiting, settings...), one per line
  files.zip       every uploaded file (participant documents, consents, W-9s
                  and other customer documents, SOP files, imports, pictures)
  manifest.json   counts and checksums, used to check the backup is complete

To put it back into the app, follow "Getting data back" in the app's
docs/backups.md guide.
In short: on a fresh copy of the app at the same version, run

  python manage.py restore_backup {name}

and enter the backup password when asked.

Keep this file somewhere safe. It holds private information about people.
"""


def build(work_dir, now=None):
    """Write a new backup into ``work_dir``. Returns a dict about it (path, size, counts, sha256)."""
    from .secrets import backup_password
    password = backup_password()
    if not password:
        raise BackupError("Set a backup password first (Settings → Backups).")
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    check_space(work)
    now = now or timezone.now()
    name = backup_name(now)
    stage = Path(tempfile.mkdtemp(prefix="stage-", dir=work))
    try:
        # 1. Every table, read straight through without loading it all into memory.
        database = stage / "database.jsonl"
        call_command("dumpdata", format=SERIALIZER, exclude=EXCLUDE, use_base_manager=True, output=str(database), verbosity=0)
        counts, records = {}, 0
        with open(database, "rb") as handle:
            for line in handle:
                if not line.strip():
                    continue
                model = json.loads(line)["model"]
                counts[model] = counts.get(model, 0) + 1
                records += 1

        # 2. Every uploaded file, in an inner zip.
        files_zip = stage / "files.zip"
        file_counts = {}
        with zipfile.ZipFile(files_zip, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as inner:
            for label, folder in file_roots():
                file_counts[label] = 0
                if not folder.exists():
                    continue
                for dirpath, dirs, names in os.walk(folder):
                    dirs.sort()
                    for filename in sorted(names):
                        path = Path(dirpath) / filename
                        if not path.is_file() or path.is_symlink():
                            continue
                        inner.write(path, f"{label}/{path.relative_to(folder).as_posix()}")
                        file_counts[label] += 1

        manifest = {
            "format": FORMAT,
            "made_at": now.isoformat(),
            "made_at_eastern": timezone.localtime(now, EASTERN).strftime("%b %-d, %Y %-I:%M %p"),
            "app_commit": os.environ.get("RENDER_GIT_COMMIT", ""),
            "service": os.environ.get("RENDER_SERVICE_NAME", ""),
            "migrations": _migrations(),
            "excluded": EXCLUDE,
            "records": records,
            "tables": dict(sorted(counts.items())),
            "files": file_counts,
            "file_roots": {label: str(folder) for label, folder in file_roots()},
            "sha256": {"database.jsonl": _sha256(database), "files.zip": _sha256(files_zip)},
        }
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2))
        (stage / "READ-ME.txt").write_text(READ_ME.format(
            made=manifest["made_at_eastern"] + " Eastern", commit=manifest["app_commit"] or "not recorded", name=name))

        # 3. Lock it all in one password-protected zip.
        partial = work / (name + ".partial")
        with pyzipper.AESZipFile(partial, "w", compression=pyzipper.ZIP_DEFLATED, encryption=pyzipper.WZ_AES,
                                 allowZip64=True) as outer:
            outer.setpassword(password.encode("utf-8"))
            outer.setencryption(pyzipper.WZ_AES, nbits=256)
            outer.write(stage / "READ-ME.txt", "READ-ME.txt")
            outer.write(stage / "manifest.json", "manifest.json")
            outer.write(database, "database.jsonl")
            outer.write(files_zip, "files.zip", compress_type=pyzipper.ZIP_STORED)

        # 4. Open it again and check every byte before calling it good.
        verify(partial, password, expect=manifest)
        final = work / name
        partial.replace(final)
        return {"path": final, "name": name, "size": final.stat().st_size, "records": records,
                "files": sum(file_counts.values()), "sha256": _sha256(final), "manifest": manifest}
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        leftover = work / (name + ".partial")
        if leftover.exists():
            leftover.unlink()


# ------------------------------------------------------------------ checking and opening

def open_backup(path, password):
    try:
        archive = pyzipper.AESZipFile(path)
        archive.setpassword(password.encode("utf-8"))
        archive.read("manifest.json")
    except RuntimeError as exc:
        raise BackupError("That password doesn't open this backup.") from exc
    except (zipfile.BadZipFile, OSError, KeyError) as exc:
        raise BackupError("That file isn't a Built to Work backup, or it's damaged.") from exc
    return archive


def verify(path, password, expect=None):
    """Read every part back and check sizes and checksums. Returns the manifest."""
    with open_backup(path, password) as archive:
        try:
            bad = archive.testzip()
        except RuntimeError as exc:
            raise BackupError("That password doesn't open this backup.") from exc
        if bad:
            raise BackupError(f"The backup is damaged ({bad} doesn't check out).")
        manifest = json.loads(archive.read("manifest.json"))
        for part, digest in manifest["sha256"].items():
            check = hashlib.sha256()
            with archive.open(part) as handle:
                for block in iter(lambda: handle.read(CHUNK), b""):
                    check.update(block)
            if check.hexdigest() != digest:
                raise BackupError(f"The backup is damaged ({part} doesn't match its checksum).")
        if expect and manifest["sha256"] != expect["sha256"]:
            raise BackupError("The backup doesn't match what was just written.")
    return manifest


# ------------------------------------------------------------------ restoring

@contextmanager
def _integrity_checks_paused():
    """The app's database checks (Postgres triggers) judge each row as it arrives, before the rows it
    points to are loaded. A backup is a copy of data that already passed them, so they're paused while
    it loads and turned back on in the same transaction; if anything fails, they were never off.
    Only the app's own checks are paused: links between tables are still enforced at the end."""
    if connection.vendor != "postgresql":
        yield
        return
    with connection.cursor() as cursor:
        cursor.execute("""SELECT DISTINCT c.relname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
                          JOIN pg_namespace n ON n.oid = c.relnamespace
                          WHERE NOT t.tgisinternal AND n.nspname = current_schema() ORDER BY 1""")
        tables = [row[0] for row in cursor.fetchall()]
        quote = connection.ops.quote_name
        for table in tables:
            cursor.execute(f"ALTER TABLE {quote(table)} DISABLE TRIGGER USER")
    yield
    with connection.cursor() as cursor:
        for table in tables:
            cursor.execute(f"ALTER TABLE {quote(table)} ENABLE TRIGGER USER")


def _has_data():
    from django.contrib.auth import get_user_model
    return get_user_model().objects.exists()


def restore(path, password, *, database=True, files=True, replace=False, log=print):
    """Put a backup back. The database must be a fresh, migrated copy of the app unless ``replace`` is set."""
    manifest = verify(path, password)
    log(f"Backup made {manifest['made_at_eastern']} Eastern: {manifest['records']} records, "
        f"{sum(manifest['files'].values())} files.")
    current = _migrations()
    differences = [app for app in set(current) | set(manifest["migrations"])
                   if current.get(app) != manifest["migrations"].get(app)]
    if differences and database:
        raise BackupError("This copy of the app is a different version from the one that made the backup "
                          f"(differs in: {', '.join(sorted(differences)[:8])}). Deploy app version "
                          f"{manifest.get('app_commit') or 'from the backup date'} first, then restore.")
    if database and _has_data() and not replace:
        raise BackupError("This app already has data in it. Restore into a fresh, empty database, "
                          "or add --replace-everything to wipe this one and replace it with the backup.")
    with tempfile.TemporaryDirectory(prefix="btw-restore-") as temp, open_backup(path, password) as archive:
        temp = Path(temp)
        if database:
            target = temp / "database.jsonl"
            with archive.open("database.jsonl") as source, open(target, "wb") as out:
                shutil.copyfileobj(source, out, CHUNK)
            log("Clearing the database…")
            call_command("flush", interactive=False, inhibit_post_migrate=True, verbosity=0)
            log("Loading records…")
            with transaction.atomic(), _integrity_checks_paused():
                call_command("loaddata", str(target), verbosity=0)  # read as .jsonl
            log(f"Loaded {manifest['records']} records.")
        if files:
            inner_path = temp / "files.zip"
            with archive.open("files.zip") as source, open(inner_path, "wb") as out:
                shutil.copyfileobj(source, out, CHUNK)
            roots = dict(file_roots())
            restored = 0
            with zipfile.ZipFile(inner_path) as inner:
                for entry in inner.infolist():
                    if entry.is_dir():
                        continue
                    label, _, relative = entry.filename.partition("/")
                    root = roots.get(label)
                    if root is None:
                        log(f"Skipped {entry.filename}: this app has no '{label}' folder.")
                        continue
                    destination = (root / relative).resolve()
                    if root not in destination.parents:
                        continue  # never write outside the folder
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with inner.open(entry) as source, open(destination, "wb") as out:
                        shutil.copyfileobj(source, out, CHUNK)
                    restored += 1
            log(f"Put back {restored} files.")
    return manifest
