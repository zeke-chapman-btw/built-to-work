from datetime import datetime, timedelta, timezone as tz
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from apps.events.models import Attendance, Event, EventRegistration
from apps.participants.models import Participant

from . import event_thanks as et
from . import signup_thanks as st
from .models import EventThanks


class EventThanksTests(TestCase):
    def setUp(self):
        self.event = Event.objects.create(name="Talladega", start_at=datetime(2026, 4, 25, 13, tzinfo=tz.utc),
                                          end_at=datetime(2026, 4, 25, 22, tzinfo=tz.utc), timezone_name="America/New_York")
        self.came = Participant.objects.create(first_name="SYNTHETIC", last_name="Came", contact_email="came@example.test")
        self.noshow = Participant.objects.create(first_name="SYNTHETIC", last_name="NoShow", contact_email="no@example.test")
        for person in (self.came, self.noshow):
            reg = EventRegistration.objects.create(event=self.event, participant=person)
            if person is self.came:
                Attendance.objects.create(event=self.event, registration=reg, participant=person)

    def test_send_time_is_10am_next_day_event_time(self):
        when = et.send_time(self.event)
        self.assertEqual((when.date().isoformat(), when.hour), ("2026-04-26", 10))

    def test_only_checked_in_people_after_10am(self):
        et.save_config(None, enabled=True)
        early = datetime(2026, 4, 26, 13, tzinfo=tz.utc)  # 9 AM Eastern
        self.assertEqual(et.due_events(early), [])
        later = datetime(2026, 4, 26, 15, tzinfo=tz.utc)
        self.assertEqual(et.due_events(later), [self.event])
        et.queue_event(self.event)
        et.queue_event(self.event)
        self.assertEqual(list(EventThanks.objects.values_list("address", flat=True)), ["came@example.test"])

    def test_never_more_than_3_days_late(self):
        self.assertEqual(et.due_events(datetime(2026, 5, 5, 15, tzinfo=tz.utc)), [])

    def test_compose_names_event_and_drops_missing_account(self):
        subject, body = et.compose("ann", "Talladega")
        self.assertEqual(subject, "Thanks for coming out to Talladega!")
        self.assertIn("see Built to Work at Talladega", body)
        self.assertNotIn("{account}", body)
        self.assertNotIn("Set up your account", body)
        _s, with_link = et.compose("ann", "Talladega", account_url="https://x.test/w/1")
        self.assertIn("[Set up your account](https://x.test/w/1)", with_link)

    def test_signup_thanks_account_sentence(self):
        _s, body = st.compose("ann", account_url="https://x.test/w/1")
        self.assertIn("[Set up your account](https://x.test/w/1)", body)
        _s, body = st.compose("ann")
        self.assertNotIn("account is ready", body)
