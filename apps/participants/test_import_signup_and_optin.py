"""Importing old form sign-ups: 'Signed up on' date and the news-email opt-in."""
import tempfile
from datetime import date

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from apps.messaging import marketing, stay_in_touch
from apps.messaging.models import MarketingConsent
from apps.participants.historical import create_batch, guess_mapping, import_ready, preview_batch
from apps.participants.models import Participant
from apps.participants.workspace_models import ParticipantAcquisition

HEADER = "First name,Last name,Email,Phone,City,State,How they found us,Signed up on,Opted in to updates\n"


class ImportSignupAndOptInTests(TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        setting = override_settings(PRIVATE_HISTORICAL_ROOT=self.temp.name)
        setting.enable()
        self.addCleanup(setting.disable)
        self.admin = get_user_model().objects.create_superuser("synthetic-optin", "optin@example.test", "synthetic-password")

    def run_import(self, body):
        upload = SimpleUploadedFile("wpforms.csv", (HEADER + body).encode(), content_type="text/csv")
        batch = create_batch(uploaded_file=upload, actor=self.admin)
        mapping = guess_mapping(HEADER.strip().split(","))
        self.assertEqual(mapping.get("signed_up_on"), "Signed up on")
        self.assertEqual(mapping.get("marketing_opt_in"), "Opted in to updates")
        list(preview_batch(batch, mapping, actor=self.admin))
        import_ready(batch, actor=self.admin)
        return batch

    def test_signup_date_and_optin_are_recorded(self):
        self.run_import("Ann,Yes,ann@example.test,9125550101,Savannah,GA,Social Media,11/1/2026,\"Yes, I opt In\"\n"
                        "Bo,No,bo@example.test,9125550102,Macon,GA,Google/ Website,11/1/2026,No\n")
        ann = Participant.objects.get(contact_email="ann@example.test")
        bo = Participant.objects.get(contact_email="bo@example.test")
        came = ParticipantAcquisition.objects.get(participant=ann)
        self.assertEqual(came.channel, "online")
        self.assertEqual(came.acquired_at.date(), date(2026, 11, 1))
        self.assertEqual(came.online_source, "Social Media")
        self.assertEqual(marketing.status_of(ann), MarketingConsent.Status.ON)
        self.assertTrue(MarketingConsent.objects.get(participant=ann).needs_sync)
        self.assertEqual(marketing.status_of(bo), MarketingConsent.Status.OFF)
        self.assertTrue(MarketingConsent.objects.filter(participant=bo).exists())
        # Everyone with an answer is skipped by the one-time stay-in-touch email.
        self.assertNotIn("ann@example.test", stay_in_touch.candidates())
        self.assertNotIn("bo@example.test", stay_in_touch.candidates())

    def test_existing_answer_is_never_changed(self):
        person = Participant.objects.create(first_name="Cy", last_name="Gone", contact_email="cy@example.test")
        marketing.set_status(participant=person, status=MarketingConsent.Status.UNSUBSCRIBED, source=MarketingConsent.Source.MAILCHIMP)
        batch = self.run_import("Cy,Gone,cy@example.test,,Savannah,GA,,11/1/2026,\"Yes, I opt In\"\n")
        self.assertEqual(marketing.status_of(person), MarketingConsent.Status.UNSUBSCRIBED)

    def test_future_signup_date_is_refused(self):
        upload = SimpleUploadedFile("future.csv", (HEADER + "Di,Later,di@example.test,,,,,1/1/2099,Yes\n").encode(), content_type="text/csv")
        batch = create_batch(uploaded_file=upload, actor=self.admin)
        rows = list(preview_batch(batch, guess_mapping(HEADER.strip().split(",")), actor=self.admin))
        self.assertEqual(import_ready(batch, actor=self.admin), 0)
        self.assertFalse(Participant.objects.filter(contact_email="di@example.test").exists())


class ImportMaybeTests(ImportSignupAndOptInTests):
    test_signup_date_and_optin_are_recorded = None
    test_existing_answer_is_never_changed = None
    test_future_signup_date_is_refused = None

    def test_maybe_for_travel_and_looking_for_work(self):
        global HEADER
        saved = HEADER
        HEADER = "First name,Last name,Email,Willing to travel,Looking for work\n"
        try:
            upload = SimpleUploadedFile("maybe.csv", (HEADER + "Ed,Maybe,ed@example.test,Maybe,Maybe\nFi,Yes,fi@example.test,Yes,Yes\n").encode(), content_type="text/csv")
            batch = create_batch(uploaded_file=upload, actor=self.admin)
            list(preview_batch(batch, guess_mapping(HEADER.strip().split(",")), actor=self.admin))
            self.assertEqual(import_ready(batch, actor=self.admin), 2)
        finally:
            HEADER = saved
        from apps.participants.travel_state import resolve_travel
        ed = Participant.objects.get(contact_email="ed@example.test").career_profile
        fi = Participant.objects.get(contact_email="fi@example.test").career_profile
        self.assertEqual(resolve_travel(ed, None, preference=None), "maybe")
        self.assertIsNone(ed.willing_to_travel)
        self.assertEqual(ed.employment_interest, "open")
        self.assertEqual(resolve_travel(fi, None, preference=None), "yes")
        self.assertTrue(fi.willing_to_travel)
        self.assertEqual(fi.employment_interest, "seeking")
