from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.participants.models import Participant

from . import marketing, stay_in_touch as sit
from .models import EmailBounce, MarketingConsent, StayInTouchAsk


@override_settings(PARTICIPANT_PORTAL_BASE_URL="https://app.example.test")
class StayInTouchTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username="sit-admin", password="x-test-only", email="boss@example.test")
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        P = Participant.objects.create
        self.ann = P(first_name="SYNTHETIC", last_name="Ann", contact_email="ann@example.test", contact_phone="7065550101")
        self.ann_dup = P(first_name="SYNTHETIC", last_name="Ann2", contact_email="ANN@example.test")
        self.yes = P(first_name="SYNTHETIC", last_name="Yes", contact_email="yes@example.test")
        marketing.set_status(participant=self.yes, status="on", source="staff", note="test")
        self.bounced = P(first_name="SYNTHETIC", last_name="Bounce", contact_email="bad@example.test")
        EmailBounce.objects.create(address="bad@example.test", bounced_at="2026-11-01T00:00Z")
        P(first_name="SYNTHETIC", last_name="NoEmail")

    def test_only_unasked_unique_addresses(self):
        self.assertEqual(set(sit.candidates()), {"ann@example.test"})

    def test_nothing_sends_before_start(self):
        with patch("apps.messaging.store.automatic_sending_enabled", return_value=True):
            self.assertEqual(sit.run_pass(), 0)
        self.assertEqual(len(mail.outbox), 0)
        self.assertFalse(StayInTouchAsk.objects.exists())

    def test_start_requires_confirmation(self):
        self.client.post(reverse("messaging:stay-in-touch-admin"), {"action": "start"})
        self.assertEqual(sit.config()["state"], "draft")
        self.client.post(reverse("messaging:stay-in-touch-admin"), {"action": "start", "confirm": "yes"})
        self.assertEqual(sit.config()["state"], "sending")
        self.assertEqual(StayInTouchAsk.objects.count(), 1)

    def test_send_and_answer_turns_on_email_and_texts_for_every_record(self):
        sit.start(self.admin, 10)
        with patch("apps.messaging.store.automatic_sending_enabled", return_value=True), \
             patch("apps.messaging.stay_in_touch._send", return_value=True) as send:
            self.assertEqual(sit.run_pass(), 1)
        subject, body = send.call_args.args[1], send.call_args.args[2]
        self.assertIn("Watkinsville", body)  # no company signature in tests, so the address is added
        self.assertIn("at one of our events", body)
        ask = StayInTouchAsk.objects.get()
        # The link carries the second it was made, so take it from the email rather than rebuilding it
        # (a rebuilt one can differ if the clock ticks over in between).
        import re
        found = re.search(r"https://app\.example\.test(/messaging/stay-in-touch/[^\s/]+/)", body)
        self.assertIsNotNone(found, body)
        path = found.group(1)
        self.assertTrue(sit.link(ask).startswith("https://app.example.test/messaging/stay-in-touch/"))
        self.assertEqual(sit.config()["state"], "done")
        self.client.logout()
        page = self.client.get(path)
        self.assertContains(page, "Both email and text")
        self.client.post(path, {"choice": "both"})
        for person in (self.ann, self.ann_dup):
            row = MarketingConsent.objects.get(participant=person)
            self.assertEqual(row.status, "on")
            self.assertEqual(row.source, "email_ask")
            self.assertTrue(row.texts)

    def test_no_thanks_records_off(self):
        sit.start(self.admin, 10)
        ask = StayInTouchAsk.objects.get()
        path = sit.link(ask).replace("https://app.example.test", "")
        self.assertContains(self.client.post(path, {}), "Pick one of the options")
        self.client.post(path, {"choice": "none"})
        row = MarketingConsent.objects.get(participant=self.ann)
        self.assertEqual(row.status, "off")
        self.assertFalse(row.texts)
        self.assertEqual(sit.candidates(), {})

    def test_daily_limit(self):
        for i in range(5):
            Participant.objects.create(first_name="SYNTHETIC", last_name=f"P{i}", contact_email=f"p{i}@example.test")
        sit.start(self.admin, 3)
        with patch("apps.messaging.store.automatic_sending_enabled", return_value=True), \
             patch("apps.messaging.stay_in_touch._send", return_value=True):
            self.assertEqual(sit.run_pass(), 3)
            self.assertEqual(sit.run_pass(), 0)

    def test_bad_link_and_preview_save_nothing(self):
        self.assertEqual(self.client.get(reverse("messaging:stay-in-touch", args=["nope"])).status_code, 404)
        self.client.post(reverse("messaging:stay-in-touch-preview"), {"choice": "email"})
        self.assertEqual(MarketingConsent.objects.count(), 1)

    def test_admin_page_shows_preview(self):
        page = self.client.get(reverse("messaging:stay-in-touch-admin"))
        self.assertContains(page, "Not started: nothing has been sent")
        self.assertContains(page, "Hi Jordan")

    def test_second_round_only_asks_new_people(self):
        sit.start(self.admin, 10)
        sit.save_config(self.admin, state="done")
        Participant.objects.create(first_name="SYNTHETIC", last_name="New", contact_email="new@example.test")
        self.client.post(reverse("messaging:stay-in-touch-admin"), {"action": "start", "confirm": "yes"})
        self.assertEqual(set(StayInTouchAsk.objects.values_list("address", flat=True)), {"ann@example.test", "new@example.test"})

    def test_event_named_in_email(self):
        from datetime import datetime, timezone as tz
        from apps.events.models import Event
        from apps.participants.workspace_models import ParticipantAcquisition
        event = Event.objects.create(name="Talladega", start_at=datetime(2026, 4, 25, 15, tzinfo=tz.utc),
                                     end_at=datetime(2026, 4, 25, 22, tzinfo=tz.utc))
        ParticipantAcquisition.objects.create(participant=self.ann_dup, channel="event", event=event)
        self.assertEqual(sit.event_phrase(self.ann_dup), "at Talladega in April 2026")

    def test_address_left_out_when_signature_has_it(self):
        with patch("apps.messaging.signatures.company", return_value="<p>1725 Electric Ave</p>"):
            self.assertNotIn("Watkinsville", sit.compose("Ann", "https://x.test/l")[1])
