from datetime import datetime, timedelta, timezone as tz
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.events.models import Event, EventRegistration
from apps.participants import test_intake_ui_11b as intake_ui
from apps.participants.intake_models import IntakeSession
from apps.participants.models import Participant

from . import event_reminder as er
from . import finish_signup as fs
from .models import EventReminder, FinishSignupReminder


@override_settings(PARTICIPANT_PORTAL_BASE_URL="https://app.example.test")
class FinishSignupTests(TestCase):
    setUp = intake_ui.IntakeUI11BTests.setUp
    answers = intake_ui.IntakeUI11BTests.answers
    begin = intake_ui.IntakeUI11BTests.begin
    step = intake_ui.IntakeUI11BTests.step

    def stopped_after_page_one(self, hours=30):
        session, url = self.begin()
        self.step(session, url, 1)
        session.refresh_from_db()
        IntakeSession.objects.filter(pk=session.pk).update(updated_at=timezone.now() - timedelta(hours=hours))
        session.refresh_from_db()
        return session

    def test_one_email_then_link_resumes_on_another_browser(self):
        session = self.stopped_after_page_one()
        if session.event_id or session.channel != "online":
            self.skipTest("fixture is an event sign-up")
        fs.save_config(None, enabled=True)
        with patch("apps.messaging.store.automatic_sending_enabled", return_value=True), \
             patch("apps.messaging.finish_signup._send", return_value=True) as send:
            self.assertEqual(fs.run_pass(), 1)
            self.assertEqual(fs.run_pass(), 0)
        body = send.call_args.args[2]
        self.assertIn("[Finish my sign-up](https://app.example.test/", body)
        path = fs.link(session).replace("https://app.example.test", "")
        self.client.logout()
        other = self.client_class()
        self.assertContains(other.get(path), "Continue my sign-up")
        go = other.post(path)
        self.assertEqual(go.status_code, 302)
        self.assertEqual(other.get(go["Location"]).status_code, 200)
        self.assertEqual(other.get(path).status_code, 404)  # used once
        self.assertIsNotNone(FinishSignupReminder.objects.get().resumed_at)

    def test_too_soon_or_finished_elsewhere_is_skipped(self):
        session = self.stopped_after_page_one(hours=3)
        self.assertEqual(fs.candidates(), [])
        IntakeSession.objects.filter(pk=session.pk).update(updated_at=timezone.now() - timedelta(hours=30))
        Participant.objects.create(first_name="SYNTHETIC", last_name="Done", contact_email=session.answers.get("email", "x@y.z"))
        self.assertEqual(fs.candidates(), [])


@override_settings(PARTICIPANT_PORTAL_BASE_URL="https://app.example.test")
class EventReminderTests(TestCase):
    def setUp(self):
        self.event = Event.objects.create(name="Waycross Skills Day", start_at=datetime(2026, 12, 6, 14, tzinfo=tz.utc),
                                          end_at=datetime(2026, 12, 6, 20, tzinfo=tz.utc), timezone_name="America/New_York", status="upcoming")
        self.person = Participant.objects.create(first_name="SYNTHETIC", last_name="Reg", contact_email="reg@example.test",
                                                 contact_phone="7065550111")
        self.reg = EventRegistration.objects.create(event=self.event, participant=self.person, ticket_email_opt_in=True,
                                                    ticket_sms_opt_in=True, ticket_communication_opt_in_at=timezone.now() - timedelta(days=3),
                                                    registered_at=timezone.now() - timedelta(days=3))

    def test_send_time_and_window(self):
        when = er.send_time(self.event)
        self.assertEqual((when.date().isoformat(), when.hour), ("2026-12-05", 16))
        self.assertEqual(er.due_events(datetime(2026, 12, 5, 20, tzinfo=tz.utc)), [])  # 3 PM Eastern: too early
        self.assertEqual(er.due_events(datetime(2026, 12, 5, 21, 30, tzinfo=tz.utc)), [self.event])
        self.assertEqual(er.due_events(datetime(2026, 12, 6, 12, tzinfo=tz.utc)), [])  # event morning: too late

    def test_sends_email_and_text_once(self):
        er.save_config(None, enabled=True)
        now = datetime(2026, 12, 5, 21, 30, tzinfo=tz.utc)
        with patch("apps.messaging.store.automatic_sending_enabled", return_value=True), \
             patch("apps.messaging.event_reminder.timezone.now", return_value=now), \
             patch("apps.messaging.signup_thanks._send", return_value=True) as email, \
             patch("apps.events.communications._provider_send", return_value="x") as text:
            self.assertEqual(er.run_pass(), 2)
            self.assertEqual(er.run_pass(), 0)
        self.assertIn("Waycross Skills Day tomorrow, Sunday, Dec 6 at 9:00 AM", email.call_args.args[2])
        self.assertIn("Reply STOP", text.call_args.kwargs["body"])
        self.assertEqual(EventReminder.objects.count(), 2)

    def test_compose_without_ticket_drops_line(self):
        _s, body, text = er.compose("ann", "X", "Sat", "", "")
        self.assertNotIn("{ticket}", body)
        self.assertNotIn("Open your ticket", body)
        self.assertNotIn("Your ticket", text)
