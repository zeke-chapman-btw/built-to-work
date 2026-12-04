"""A form's Results page: counts, how far people get, typical time, the list and a full download."""
import csv
import io
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .intake_models import IntakeSession
from .models import RegistrationSubmission
from . import test_intake_ui_11b as base


class FormResultsTests(TestCase):
    def setUp(self):
        base.IntakeUI11BTests.setUp(self)
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")

    def test_results_count_funnel_and_download(self):
        now = timezone.now()
        form = self.version.form
        submission = RegistrationSubmission.objects.create(form_version=self.version, status="submitted", submitted_at=now,
            answers={"first_name": "SYNTHETIC", "last_name": "=cmd", "travel_willingness": "yes"},
            answer_snapshot={"contract": self.version.snapshot}, intake_metadata={"channel": "online"}, source="smart_intake")
        fields = dict(form_version=self.version, contract_hash="x", consent_document=self.document, consent_hash="x", channel="online", browser_key="b")
        done = IntakeSession.objects.create(current_step=4, state="submitted", submission=submission, **fields)
        IntakeSession.objects.filter(pk=done.pk).update(created_at=now - timedelta(minutes=6))
        IntakeSession.objects.create(current_step=1, **fields)
        IntakeSession.objects.create(current_step=2, **fields)
        page = self.client.get(reverse("participants:intake-config-results", args=[form.pk])).content.decode()
        self.assertIn("Download all (1)", page)
        self.assertIn("3 started", page)
        self.assertIn("1 · 33%", page)  # finished
        self.assertIn("6 min", page)
        response = self.client.get(reverse("participants:intake-config-results", args=[form.pk]) + "?download=1")
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
        self.assertEqual(len(rows), 2)
        header, row = rows
        self.assertEqual(row[header.index("Where")], "Website")
        travel = next(q for q in self.version.snapshot["questions"] if q["key"] == "travel_willingness")
        self.assertEqual(row[header.index(travel["label"])], next(o["label"] for o in travel["options"] if o["value"] == "yes"))
        self.assertIn("'=cmd", ";".join(row))  # never runs as a formula in Excel
        self.assertContains(self.client.get(reverse("participants:intake-config-detail", args=[form.pk])), "Results · 1")
        RegistrationSubmission.objects.create(form_version=self.version, status="submitted", submitted_at=now, source="historical_import",
                                              answers={}, answer_snapshot={})
        self.assertIn("Download all (1)", self.client.get(reverse("participants:intake-config-results", args=[form.pk])).content.decode())
        self.assertIn("Download all (1)", self.client.get(reverse("participants:intake-config-results", args=[form.pk]) + "?source=imported").content.decode())


class FormResultsDownloadTimesTests(TestCase):
    def setUp(self):
        base.IntakeUI11BTests.setUp(self)
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        self.url = reverse("participants:intake-config-results", args=[self.version.form.pk])
        self.fields = dict(form_version=self.version, contract_hash="x", consent_document=self.document, consent_hash="x",
                           channel="online", browser_key="b")

    def rows(self, query):
        response = self.client.get(self.url + query)
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
        return rows[0], rows[1:]

    def test_finished_download_has_start_time_and_minutes(self):
        now = timezone.now()
        submission = RegistrationSubmission.objects.create(form_version=self.version, status="submitted", submitted_at=now,
            answers={"first_name": "SYNTHETIC"}, answer_snapshot={"contract": self.version.snapshot},
            intake_metadata={"channel": "online"}, source="smart_intake")
        done = IntakeSession.objects.create(current_step=4, state="submitted", submission=submission, **self.fields)
        IntakeSession.objects.filter(pk=done.pk).update(created_at=now - timedelta(minutes=7))
        header, rows = self.rows("?download=1")
        self.assertEqual(rows[0][header.index("Minutes to finish")], "7")
        self.assertTrue(rows[0][header.index("Started (Eastern)")])

    def test_stopped_partway_download(self):
        from apps.messaging.models import FinishSignupReminder
        now = timezone.now()
        stopped = IntakeSession.objects.create(current_step=3, answers={"first_name": "SYNTHETIC", "last_name": "Stopper",
            "email": "stopper@example.test", "phone": "=555"}, **self.fields)
        IntakeSession.objects.filter(pk=stopped.pk).update(created_at=now - timedelta(minutes=12))
        FinishSignupReminder.objects.create(session=stopped, address="stopper@example.test")
        submission = RegistrationSubmission.objects.create(form_version=self.version, status="submitted", submitted_at=now,
            answers={}, answer_snapshot={"contract": self.version.snapshot}, intake_metadata={"channel": "online"}, source="smart_intake")
        IntakeSession.objects.create(current_step=4, state="submitted", submission=submission, **self.fields)
        self.assertContains(self.client.get(self.url), "Download people who stopped partway (1)")
        header, rows = self.rows("?download=stopped")
        self.assertEqual(len(rows), 1)
        row = dict(zip(header, rows[0]))
        self.assertEqual(row["Got as far as"], "Trade interests")
        self.assertEqual(row["Email"], "stopper@example.test")
        self.assertEqual(row["Phone"], "'=555")
        self.assertEqual(row["Where"], "Website")
        self.assertNotEqual(row["Finish-sign-up email sent"], "No")
        self.assertEqual(row["Came back from the email"], "")

    def test_downloads_are_admin_only(self):
        self.client.logout()
        response = self.client.get(self.url + "?download=stopped")
        self.assertNotEqual(response.status_code, 200)


class FormResultsReminderTests(FormResultsDownloadTimesTests):
    def test_finish_email_card_counts_sent_came_back_and_finished(self):
        from apps.messaging.models import FinishSignupReminder
        a = IntakeSession.objects.create(current_step=2, answers={"email": "a@example.test"}, **self.fields)
        b = IntakeSession.objects.create(current_step=2, answers={"email": "b@example.test"}, **self.fields)
        page = self.client.get(self.url).content.decode()
        self.assertIn("Finish-your-sign-up email", page)
        self.assertIn("No emails yet", page)
        FinishSignupReminder.objects.create(session=a, address="a@example.test", resumed_at=timezone.now())
        FinishSignupReminder.objects.create(session=b, address="b@example.test")
        IntakeSession.objects.filter(pk=a.pk).update(state="submitted")
        page = self.client.get(self.url).content.decode()
        self.assertIn("Finished after the email", page)
        self.assertIn("50% of emails", page)

    test_finished_download_has_start_time_and_minutes = None
    test_stopped_partway_download = None
    test_downloads_are_admin_only = None


class FormTestRunTests(FormResultsDownloadTimesTests):
    test_finished_download_has_start_time_and_minutes = None
    test_stopped_partway_download = None
    test_downloads_are_admin_only = None

    def test_marking_test_runs_removes_them_from_numbers_and_finish_email(self):
        from apps.messaging import finish_signup
        real = IntakeSession.objects.create(current_step=2, answers={"first_name": "SYNTHETIC", "last_name": "Real", "email": "real@mailbox.test"}, **self.fields)
        mine = IntakeSession.objects.create(current_step=2, answers={"first_name": self.admin.first_name or "Pat", "last_name": "Tester",
                                                                      "email": "test@example.test"}, **self.fields)
        old = timezone.now() - timedelta(hours=30)
        IntakeSession.objects.filter(pk__in=[real.pk, mine.pk]).update(updated_at=old, created_at=old)
        attempts = reverse("participants:intake-config-attempts", args=[self.version.form.pk])
        page = self.client.get(attempts).content.decode()
        self.assertIn("real@mailbox.test", page)
        self.assertIn("Says &quot;test&quot;", page)
        self.assertIn("Started", self.client.get(self.url).content.decode())
        response = self.client.post(attempts, {"action": "mark", "session": [str(mine.pk)]})
        self.assertEqual(response.status_code, 302)
        mine.refresh_from_db()
        self.assertTrue(mine.test_run)
        self.assertEqual(mine.test_marked_by, self.admin)
        page = self.client.get(self.url).content.decode()
        self.assertIn("Download people who stopped partway (1)", page)
        self.assertNotIn(mine.pk, [s.pk for s, _ in finish_signup.candidates(now=timezone.now())])
        self.assertIn(real.pk, [s.pk for s, _ in finish_signup.candidates(now=timezone.now())])
        header, rows = self.rows("?download=stopped")
        self.assertEqual([r[header.index("Email")] for r in rows], ["real@mailbox.test"])
        # And it can be counted again.
        self.client.post(attempts, {"action": "unmark", "session": [str(mine.pk)]})
        mine.refresh_from_db()
        self.assertFalse(mine.test_run)

    def test_finished_test_run_leaves_the_totals(self):
        now = timezone.now()
        submission = RegistrationSubmission.objects.create(form_version=self.version, status="submitted", submitted_at=now,
            answers={}, answer_snapshot={"contract": self.version.snapshot}, intake_metadata={"channel": "online"}, source="smart_intake")
        done = IntakeSession.objects.create(current_step=4, state="submitted", submission=submission, **self.fields)
        self.assertIn("Download all (1)", self.client.get(self.url).content.decode())
        IntakeSession.objects.filter(pk=done.pk).update(test_run=True)
        self.assertIn("Download all (0)", self.client.get(self.url).content.decode())

    def test_attempts_page_is_admin_only(self):
        self.client.logout()
        attempts = reverse("participants:intake-config-attempts", args=[self.version.form.pk])
        self.assertNotEqual(self.client.get(attempts).status_code, 200)
