"""Run a backup from start to finish, and the nightly timer that starts one."""
from __future__ import annotations

import logging
import os
import threading
from datetime import datetime, time, timedelta

from django.db import close_old_connections
from django.utils import timezone

from . import drive
from .archive import EASTERN, PREFIX, BackupError, build, local_root
from .models import BackupRun, BackupSetup
from .secrets import backup_password, drive_key

log = logging.getLogger("apps.backups")
NIGHTLY_HOUR = 3          # 3 AM Eastern, after the other nightly jobs
RETRY_AFTER = timedelta(hours=1)
STUCK_AFTER = timedelta(hours=3)
CHECK_EVERY = 300         # seconds between checks
_lock = threading.Lock()
_stop = threading.Event()
_thread = None


def is_production():
    """Backups run on the production app only; the preview holds test data."""
    return os.environ.get("BTW_PREVIEW_GATE_ENABLED", "").lower() != "true"


def ready():
    return is_production() and bool(backup_password())


def mark_stuck():
    """A deploy or restart mid-backup leaves a run marked Running; close it out."""
    for run in BackupRun.objects.filter(status=BackupRun.Status.RUNNING, started_at__lt=timezone.now() - STUCK_AFTER):
        run.status, run.finished_at = BackupRun.Status.FAILED, timezone.now()
        run.detail = "Stopped before it finished (the app restarted). The next one will try again."
        run.save(update_fields=["status", "finished_at", "detail"])


def running():
    mark_stuck()
    return BackupRun.objects.filter(status=BackupRun.Status.RUNNING).first()


def _keep_newest(run):
    """Only the newest good backup stays on the app's disk, so the disk doesn't fill up."""
    folder = local_root()
    for path in folder.glob(PREFIX + "*.zip"):
        if path.name != run.filename:
            path.unlink(missing_ok=True)
    BackupRun.objects.exclude(pk=run.pk).filter(kept_on_disk=True).update(kept_on_disk=False)


def run_backup(kind=BackupRun.Kind.NIGHTLY, user=None, run=None, now=None):
    """Make a backup, save it to Google Drive, tidy old copies. Never raises; the run records what happened."""
    with _lock:
        if run is None:
            if running():
                return None
            run = BackupRun.objects.create(kind=kind, started_by=user)
        try:
            result = build(local_root() / "work", now=now)
        except Exception as exc:  # noqa: BLE001 - record any failure in plain words
            log.exception("BACKUP_FAILED")
            run.status, run.finished_at = BackupRun.Status.FAILED, timezone.now()
            run.detail = str(exc)[:500] if isinstance(exc, BackupError) else f"Something went wrong making the backup: {exc}"[:500]
            run.save(update_fields=["status", "finished_at", "detail"])
            return run
        final = local_root() / result["name"]
        result["path"].replace(final)
        run.filename, run.size_bytes, run.sha256 = result["name"], result["size"], result["sha256"]
        run.record_count, run.file_count = result["records"], result["files"]
        run.status, run.kept_on_disk = BackupRun.Status.OK, True
        run.save()
        _keep_newest(run)

        setup = BackupSetup.current()
        key = drive_key()
        if not (key and setup.drive_folder_id):
            run.drive, run.detail = BackupRun.Drive.NOT_SET_UP, "Kept on the app only. Connect Google Drive so a copy is kept off the app."
        else:
            try:
                run.drive_file_id = drive.upload(key, setup.drive_folder_id, final,
                                                 description=f"{result['records']} records, {result['files']} files")
                run.drive, run.detail = BackupRun.Drive.UPLOADED, ""
                try:
                    removed = drive.prune(key, setup.drive_folder_id)
                    if removed:
                        run.detail = f"Moved {removed} older backup{'s' if removed != 1 else ''} to the Shared Drive's trash."
                except drive.DriveError as exc:
                    run.detail = f"Saved, but couldn't tidy older backups: {exc}"[:500]
            except drive.DriveError as exc:
                log.warning("BACKUP_DRIVE_FAILED %s", exc)
                run.drive, run.detail = BackupRun.Drive.FAILED, str(exc)[:500]
        run.finished_at = timezone.now()
        run.save(update_fields=["drive", "drive_file_id", "detail", "finished_at"])
        return run


def start_now(user):
    """The 'Make a backup now' button: runs in the background so the page doesn't wait."""
    if running():
        return None
    run = BackupRun.objects.create(kind=BackupRun.Kind.MANUAL, started_by=user)

    def work():
        close_old_connections()
        try:
            run_backup(run=run)
        finally:
            close_old_connections()

    threading.Thread(target=work, daemon=True, name="backup-now").start()
    return run


# ------------------------------------------------------------------ nightly

def nightly_due(now=None):
    if not ready():
        return False
    now = timezone.localtime(now or timezone.now(), EASTERN)
    if now.time() < time(NIGHTLY_HOUR):
        return False
    if running():
        return False
    tonight = datetime.combine(now.date(), time(NIGHTLY_HOUR), EASTERN)
    nightly = BackupRun.objects.filter(kind=BackupRun.Kind.NIGHTLY, started_at__gte=tonight)
    if nightly.filter(status=BackupRun.Status.OK).exclude(drive=BackupRun.Drive.FAILED).exists():
        return False
    if nightly.count() >= 3:
        return False  # tried three times tonight; the reminder tells someone, and tomorrow starts fresh
    last_try = nightly.order_by("-started_at").first()
    return not (last_try and last_try.started_at > now - RETRY_AFTER)


def check(now=None):
    if nightly_due(now):
        return run_backup(BackupRun.Kind.NIGHTLY, now=now)
    return None


def _loop():
    while not _stop.is_set():
        close_old_connections()
        try:
            check()
        except Exception:  # noqa: BLE001
            log.exception("BACKUP_CHECK_FAILED")
        finally:
            close_old_connections()
        _stop.wait(CHECK_EVERY)


def permitted():
    if os.environ.get("BTW_BACKUP_WORKER", "").lower() == "false":
        return False
    return (bool(os.environ.get("RENDER_SERVICE_ID")) or os.environ.get("BTW_BACKUP_WORKER", "").lower() == "true") and is_production()


def start():
    global _thread
    if not permitted() or (_thread and _thread.is_alive()):
        return False
    _stop.clear()
    _thread = threading.Thread(target=_loop, daemon=True, name="nightly-backup")
    _thread.start()
    return True


def stop():
    _stop.set()
    if _thread:
        _thread.join(timeout=3)


# ------------------------------------------------------------------ for the page and reminders

def last_good():
    return BackupRun.objects.filter(status=BackupRun.Status.OK).first()


def downloadable():
    run = BackupRun.objects.filter(status=BackupRun.Status.OK, kept_on_disk=True).first()
    if run and (local_root() / run.filename).is_file():
        return run
    return None


def problem(now=None):
    """A plain-English problem worth a reminder, or ''."""
    if not ready():
        return ""
    now = now or timezone.now()
    latest = BackupRun.objects.exclude(status=BackupRun.Status.RUNNING).first()
    good = last_good()
    if latest and latest.status == BackupRun.Status.FAILED:
        return f"The last backup failed: {latest.detail}"
    if latest and latest.drive == BackupRun.Drive.FAILED:
        return f"The last backup didn't reach Google Drive: {latest.detail}"
    if latest and latest.drive == BackupRun.Drive.NOT_SET_UP:
        return "Backups are only being kept on the app. Connect Google Drive in Settings → Backups."
    setup = BackupSetup.current()
    since = good.started_at if good else setup.password_set_at
    if since and since < now - timedelta(hours=36):
        return "No backup has finished in the last day and a half."
    return ""
