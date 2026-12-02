import io
import json
import shutil
import tempfile
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from pathlib import Path
from unittest.mock import patch
from urllib import error

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.reminders import sources

from . import archive, drive, service
from .archive import EASTERN, BackupError
from .models import BackupDownload, BackupRun, BackupSetup
from .secrets import lock, read_key_file

BACKEND = "django.contrib.auth.backends.ModelBackend"
PASSWORD = "correct horse battery staple"


def fake_key():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return {"type": "service_account", "client_email": "btw-app-backups@btw.iam.gserviceaccount.com",
            "private_key": pem.decode(), "token_uri": "https://oauth2.googleapis.com/token"}


class Folders:
    """Each test gets its own upload folders and backup folder."""

    def setUp(self):
        super().setUp()
        self.root = Path(tempfile.mkdtemp(prefix="btw-backup-test-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        roots = {name: self.root / "disk" / name for name in ("documents", "consents", "historical", "onboarding", "ops", "media")}
        for folder in roots.values():
            folder.mkdir(parents=True)
        (roots["documents"] / "2026").mkdir()
        (roots["documents"] / "2026" / "w9.pdf").write_bytes(b"%PDF-1.4 pretend W-9" * 500)
        (roots["consents"] / "consent.txt").write_text("signed")
        override = override_settings(
            PRIVATE_DOCUMENT_ROOT=roots["documents"], PRIVATE_CONSENT_ROOT=roots["consents"],
            PRIVATE_HISTORICAL_ROOT=roots["historical"], PRIVATE_ONBOARDING_ROOT=roots["onboarding"],
            OPERATIONAL_DOCUMENT_ROOT=str(roots["ops"]), MEDIA_ROOT=roots["media"],
            BACKUP_LOCAL_ROOT=str(self.root / "disk" / "backups"))
        override.enable()
        self.addCleanup(override.disable)
        self.roots = roots
        env = patch.dict("os.environ", {"BTW_PREVIEW_GATE_ENABLED": "false"})
        env.start()
        self.addCleanup(env.stop)

    def set_password(self, password=PASSWORD):
        setup = BackupSetup.current()
        setup.password_encrypted, setup.password_set_at = lock(password), timezone.now()
        setup.save()
        return setup


class ArchiveTests(Folders, TestCase):
    def test_backup_holds_every_record_and_file_and_needs_the_password(self):
        self.set_password()
        get_user_model().objects.create_user(username="someone", password="x-test-only")
        result = archive.build(self.root / "work")
        manifest = archive.verify(result["path"], PASSWORD)
        self.assertEqual(manifest["files"]["documents"], 1)
        self.assertEqual(manifest["files"]["consents"], 1)
        self.assertGreaterEqual(manifest["tables"]["accounts.user"], 1)
        self.assertNotIn("sessions.session", manifest["tables"])
        self.assertEqual(result["records"], manifest["records"])
        with self.assertRaisesMessage(BackupError, "password doesn't open"):
            archive.verify(result["path"], "not the password")
        # Nothing readable without the password, not even the file names inside files.zip.
        raw = result["path"].read_bytes()
        self.assertNotIn(b"w9.pdf", raw)
        self.assertNotIn(b"someone", raw)

    def test_times_keep_every_digit(self):
        self.set_password()
        user = get_user_model().objects.create_user(username="exact", password="x-test-only")
        exact = datetime(2026, 12, 2, 15, 4, 5, 123456, tzinfo=EASTERN)
        get_user_model().objects.filter(pk=user.pk).update(date_joined=exact)
        result = archive.build(self.root / "work")
        with archive.open_backup(result["path"], PASSWORD) as backup:
            rows = [json.loads(line) for line in backup.read("database.jsonl").splitlines() if line.strip()]
        row = next(r for r in rows if r["model"] == "accounts.user" and r["fields"]["username"] == "exact")
        self.assertIn(".123456", row["fields"]["date_joined"])

    def test_damaged_backup_is_caught(self):
        self.set_password()
        path = archive.build(self.root / "work")["path"]
        data = bytearray(path.read_bytes())
        middle = len(data) // 2
        data[middle:middle + 64] = bytes(64)
        path.write_bytes(bytes(data))
        with self.assertRaises(BackupError):
            archive.verify(path, PASSWORD)

    def test_needs_a_password_first(self):
        with self.assertRaisesMessage(BackupError, "Set a backup password first"):
            archive.build(self.root / "work")

    def test_restore_refuses_a_database_that_has_data(self):
        self.set_password()
        get_user_model().objects.create_user(username="keep-me", password="x-test-only")
        path = archive.build(self.root / "work")["path"]
        with self.assertRaisesMessage(BackupError, "already has data"):
            archive.restore(path, PASSWORD, log=lambda line: None)
        self.assertTrue(get_user_model().objects.filter(username="keep-me").exists())

    def test_files_only_restore_puts_files_back(self):
        self.set_password()
        path = archive.build(self.root / "work")["path"]
        (self.roots["documents"] / "2026" / "w9.pdf").unlink()
        (self.roots["consents"] / "consent.txt").write_text("changed")
        archive.restore(path, PASSWORD, database=False, log=lambda line: None)
        self.assertTrue((self.roots["documents"] / "2026" / "w9.pdf").read_bytes().startswith(b"%PDF"))
        self.assertEqual((self.roots["consents"] / "consent.txt").read_text(), "signed")

    def test_names_sort_by_date(self):
        name = archive.backup_name(datetime(2026, 12, 3, 8, 5, tzinfo=dt_timezone.utc))
        self.assertEqual(name, "btw-backup-2026-12-03-0305.zip")
        self.assertEqual(archive.name_date(name), datetime(2026, 12, 3, 3, 5, tzinfo=EASTERN))
        self.assertIsNone(archive.name_date("something-else.zip"))


class KeepRuleTests(TestCase):
    def test_keeps_30_days_and_first_of_each_month_for_a_year(self):
        now = datetime(2026, 12, 15, 9, tzinfo=EASTERN)
        names = [archive.backup_name(now - timedelta(days=d)) for d in range(0, 500)]
        remove = set(drive.to_remove(names, now))
        kept = [n for n in names if n not in remove]
        recent = [n for n in kept if archive.name_date(n) >= now - timedelta(days=30)]
        self.assertEqual(len(recent), 31)
        older = sorted(n for n in kept if archive.name_date(n) < now - timedelta(days=30))
        self.assertEqual([n[11:18] for n in older], [f"2026-{m:02d}" for m in range(1, 12)])
        self.assertTrue(all(archive.name_date(n).day == 1 for n in older))
        self.assertIn(names[0], kept)

    def test_never_removes_the_newest(self):
        old = archive.backup_name(timezone.now() - timedelta(days=900))
        self.assertEqual(drive.to_remove([old]), [])


class FakeResponse(io.BytesIO):
    def __init__(self, body=b"", headers=None):
        super().__init__(body)
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeDrive:
    """Answers like Google: a token, a Shared Drive folder, a two-piece resumable upload, listing and trash."""

    def __init__(self, files=None, folder=None):
        self.calls, self.trashed, self.received = [], [], 0
        self.files = files or []
        self.folder = folder or {"id": "FOLDER123456", "name": "BTW App Backups", "mimeType": "application/vnd.google-apps.folder",
                                 "driveId": "DRIVE1", "capabilities": {"canAddChildren": True}}

    def __call__(self, req, timeout=None):
        url, method = req.full_url, req.get_method()
        self.calls.append((method, url))
        if "oauth2" in url:
            return FakeResponse(json.dumps({"access_token": "t"}).encode())
        if method == "GET" and "/files/FOLDER" in url:
            return FakeResponse(json.dumps(self.folder).encode())
        if method == "GET" and "/files?" in url:
            return FakeResponse(json.dumps({"files": self.files}).encode())
        if method == "PATCH":
            self.trashed.append(url.split("/files/")[1].split("?")[0])
            return FakeResponse(b"{}")
        if "uploadType=multipart" in url:
            return FakeResponse(json.dumps({"id": "TEST"}).encode())
        if "uploadType=resumable" in url:
            self.size = int(req.headers["X-upload-content-length"])
            self.name = json.loads(req.data)["name"]
            return FakeResponse(headers={"Location": "https://upload.example/session"})
        if method == "PUT":
            self.received += len(req.data)
            if self.received < self.size:
                raise error.HTTPError(url, 308, "Resume", {"Range": f"bytes=0-{self.received - 1}"}, io.BytesIO())
            self.files.append({"id": "NEWFILE", "name": self.name})  # like Drive, the new file now shows in the folder
            return FakeResponse(json.dumps({"id": "NEWFILE", "size": str(self.size)}).encode())
        raise AssertionError(f"unexpected call {method} {url}")


@override_settings()
class DriveTests(Folders, TestCase):
    def connect(self):
        setup = self.set_password()
        setup.drive_key_encrypted, setup.drive_folder_id = lock(json.dumps(fake_key())), "FOLDER123456"
        setup.save()

    def test_folder_links(self):
        self.assertEqual(drive.folder_id_from("https://drive.google.com/drive/folders/0AbCdEfGhIjKlMnOp?usp=sharing"), "0AbCdEfGhIjKlMnOp")
        self.assertEqual(drive.folder_id_from("https://drive.google.com/drive/u/0/folders/1x2y3z4w5v6u7t"), "1x2y3z4w5v6u7t")
        self.assertEqual(drive.folder_id_from("not a link"), "")

    def test_key_file_check(self):
        self.assertTrue(read_key_file(json.dumps(fake_key()))[0])
        self.assertIn("service account", read_key_file(json.dumps({"type": "authorized_user"}))[1])
        self.assertIn(".json", read_key_file("hello")[1])

    def test_nightly_backup_uploads_in_pieces_and_tidies_old_ones(self):
        self.connect()
        old = archive.backup_name(timezone.now() - timedelta(days=45))
        older = archive.backup_name(timezone.now() - timedelta(days=46))
        fake = FakeDrive(files=[{"id": "OLD1", "name": older}, {"id": "OLD2", "name": old}])
        with patch.object(drive, "PIECE", 16 * 1024), patch("apps.backups.drive.request.urlopen", fake):
            run = service.run_backup(BackupRun.Kind.NIGHTLY)
        self.assertEqual(run.status, "ok", run.detail)
        self.assertEqual(run.drive, "uploaded", run.detail)
        self.assertEqual(run.drive_file_id, "NEWFILE")
        self.assertEqual(fake.received, run.size_bytes)
        self.assertGreater(sum(1 for m, _ in fake.calls if m == "PUT"), 1)
        # 45 and 46 days old in the same month: only the later one goes unless it's the month's first.
        self.assertEqual(len(fake.trashed), 1)
        self.assertEqual(service.problem(), "")
        self.assertTrue((archive.local_root() / run.filename).exists())

    def test_my_drive_folder_is_refused_in_plain_words(self):
        self.connect()
        fake = FakeDrive(folder={"id": "FOLDER123456", "name": "Mine", "mimeType": "application/vnd.google-apps.folder",
                                 "capabilities": {"canAddChildren": True}})
        with patch("apps.backups.drive.request.urlopen", fake):
            run = service.run_backup(BackupRun.Kind.NIGHTLY)
        self.assertEqual(run.status, "ok")  # the backup itself is fine and kept for downloading
        self.assertEqual(run.drive, "failed")
        self.assertIn("Shared Drive", run.detail)
        self.assertIn("didn't reach Google Drive", service.problem())

    def test_only_the_newest_backup_stays_on_the_disk(self):
        self.set_password()
        first = service.run_backup(BackupRun.Kind.MANUAL, now=timezone.now() - timedelta(minutes=5))
        second = service.run_backup(BackupRun.Kind.MANUAL)
        self.assertNotEqual(first.filename, second.filename)
        files = sorted(p.name for p in archive.local_root().glob("btw-backup-*.zip"))
        self.assertEqual(files, [second.filename])
        self.assertEqual(service.downloadable(), second)


class NightlyTimingTests(Folders, TestCase):
    def at(self, hour, day=3):
        return datetime(2026, 12, day, hour, 10, tzinfo=EASTERN)

    def test_runs_once_after_3_am_and_retries_a_failure_after_an_hour(self):
        self.assertFalse(service.nightly_due(self.at(4)))  # no password yet
        self.set_password()
        self.assertFalse(service.nightly_due(self.at(2)))
        self.assertTrue(service.nightly_due(self.at(4)))
        failed = BackupRun.objects.create(kind="nightly", status="failed")
        BackupRun.objects.filter(pk=failed.pk).update(started_at=self.at(3))
        self.assertFalse(service.nightly_due(self.at(3).replace(minute=40)))
        self.assertTrue(service.nightly_due(self.at(4).replace(minute=20)))
        done = BackupRun.objects.create(kind="nightly", status="ok", drive="uploaded")
        BackupRun.objects.filter(pk=done.pk).update(started_at=self.at(5))
        self.assertFalse(service.nightly_due(self.at(9)))
        self.assertTrue(service.nightly_due(self.at(4, day=4)))

    def test_preview_never_backs_up(self):
        self.set_password()
        with patch.dict("os.environ", {"BTW_PREVIEW_GATE_ENABLED": "true"}):
            self.assertFalse(service.nightly_due(self.at(4)))
            self.assertFalse(service.ready())

    def test_a_backup_cut_off_by_a_restart_is_closed_out(self):
        stuck = BackupRun.objects.create(kind="nightly")
        BackupRun.objects.filter(pk=stuck.pk).update(started_at=timezone.now() - timedelta(hours=4))
        self.assertIsNone(service.running())
        self.assertEqual(BackupRun.objects.get(pk=stuck.pk).status, "failed")


class ReminderTests(Folders, TestCase):
    def test_monthly_hard_drive_reminder_follows_the_last_download(self):
        now = timezone.now()
        self.assertEqual(list(sources.hard_drive_backup(now.date(), now)), [])  # not set up yet
        self.set_password()
        first = list(sources.hard_drive_backup(now.date(), now))
        self.assertEqual(len(first), 1)
        self.assertIn("first hard-drive backup", first[0].line)
        download = BackupDownload.objects.create(filename="x.zip")
        BackupDownload.objects.filter(pk=download.pk).update(downloaded_at=now - timedelta(days=31))
        item = list(sources.hard_drive_backup(now.date(), now))[0]
        self.assertIn("monthly hard-drive backup", item.line)
        self.assertEqual(item.anchor, timezone.localtime(now - timedelta(days=31), EASTERN).date())
        self.assertNotEqual(item.ref, first[0].ref)

    def test_failing_backup_reminder(self):
        now = timezone.now()
        self.set_password()
        BackupRun.objects.create(kind="nightly", status="failed", detail="The app's disk is too full")
        items = list(sources.backup_failing(now.date(), now))
        self.assertEqual(len(items), 1)
        self.assertIn("disk is too full", items[0].line)

    def test_reminder_rules_exist(self):
        from apps.reminders.models import ReminderRule
        monthly = ReminderRule.objects.get(key="hard_drive_backup")
        self.assertEqual((monthly.mode, monthly.days, monthly.repeat_every), ("after", "30", 7))
        self.assertTrue(ReminderRule.objects.filter(key="backup_failing", source="backup_failing").exists())


class PageTests(Folders, TestCase):
    def setUp(self):
        super().setUp()
        self.admin = get_user_model().objects.create_superuser(username="bk-admin", password="x-test-only", email="bk@example.test")

    def test_only_administrators(self):
        manager = get_user_model().objects.create_user(username="bk-staff", password="x-test-only", is_staff=True)
        self.client.force_login(manager, backend=BACKEND)
        self.assertEqual(self.client.get(reverse("backups:settings")).status_code, 403)
        self.assertEqual(self.client.get(reverse("backups:download", args=[1])).status_code, 403)

    def test_page_password_backup_and_download(self):
        self.client.force_login(self.admin, backend=BACKEND)
        page = self.client.get(reverse("backups:settings"))
        self.assertContains(page, "Set password")
        self.assertContains(page, "Connect Google Drive")
        self.assertContains(page, "No backups yet")
        bad = self.client.post(reverse("backups:password"), {"password": "short", "confirm": "short", "saved_it": "on"})
        self.assertEqual(bad.status_code, 400)
        unsaved = self.client.post(reverse("backups:password"), {"password": PASSWORD, "confirm": PASSWORD})
        self.assertEqual(unsaved.status_code, 400)
        ok = self.client.post(reverse("backups:password"), {"password": PASSWORD, "confirm": PASSWORD, "saved_it": "on"})
        self.assertRedirects(ok, reverse("backups:settings"), fetch_redirect_response=False)
        self.assertTrue(BackupSetup.current().has_password)
        self.assertNotIn(PASSWORD, BackupSetup.current().password_encrypted)

        run = service.run_backup(BackupRun.Kind.MANUAL, user=self.admin)
        page = self.client.get(reverse("backups:settings"))
        self.assertContains(page, "Download backup")
        self.assertContains(page, "Drive not set up")
        response = self.client.get(reverse("backups:download", args=[run.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment", response["Content-Disposition"])
        body = b"".join(response.streaming_content)
        self.assertEqual(len(body), run.size_bytes)
        self.assertEqual(BackupDownload.objects.get().downloaded_by, self.admin)
        self.assertContains(self.client.get(reverse("backups:settings")), "Done this month")

    def test_connect_drive_tests_it(self):
        self.client.force_login(self.admin, backend=BACKEND)
        upload = SimpleUploadedFile("key.json", json.dumps(fake_key()).encode(), content_type="application/json")
        with patch("apps.backups.drive.request.urlopen", FakeDrive()):
            response = self.client.post(reverse("backups:drive"), {
                "key_file": upload, "folder": "https://drive.google.com/drive/folders/FOLDER123456"})
        self.assertRedirects(response, reverse("backups:settings"), fetch_redirect_response=False)
        setup = BackupSetup.current()
        self.assertTrue(setup.drive_test_ok)
        self.assertEqual(setup.drive_folder_name, "BTW App Backups")
        self.assertEqual(setup.drive_account, "btw-app-backups@btw.iam.gserviceaccount.com")
        self.assertNotIn("PRIVATE KEY", setup.drive_key_encrypted)

    def test_in_settings_menu_for_admins(self):
        self.client.force_login(self.admin, backend=BACKEND)
        self.assertContains(self.client.get(reverse("internal:settings")), reverse("backups:settings"))

    def test_preview_explains_backups_are_production_only(self):
        self.client.force_login(self.admin, backend=BACKEND)
        with patch.dict("os.environ", {"BTW_PREVIEW_GATE_ENABLED": "true"}):
            page = self.client.get(reverse("backups:settings"))
            self.assertContains(page, "production app only")
            now = self.client.post(reverse("backups:now"), follow=True)
        self.assertContains(now, "production app only")
        self.assertFalse(BackupRun.objects.exists())
