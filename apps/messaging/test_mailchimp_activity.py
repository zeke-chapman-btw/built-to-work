from unittest.mock import patch

from django.test import TestCase

from apps.crm.models import Interaction
from apps.participants.models import Participant

from . import mailchimp_activity, marketing


class MailchimpActivityTests(TestCase):
    def setUp(self):
        self.ann = Participant.objects.create(first_name="SYNTHETIC", last_name="Ann", contact_email="ann@example.test")
        marketing.set_status(participant=self.ann, status="on", source="staff", note="test")
        self.bo = Participant.objects.create(first_name="SYNTHETIC", last_name="Bo", contact_email="bo@example.test")
        marketing.set_status(participant=self.bo, status="on", source="staff", note="test")
        self.opened = False

    def fake_call(self, method, path, query=None, **kw):
        if path == "/campaigns":
            return {"campaigns": [{"id": "c1", "send_time": "2026-11-25T15:00:00+00:00", "settings": {"subject_line": "December jobs"}}]}
        if path.endswith("/email-activity"):
            return {"emails": [{"email_address": "ann@example.test", "activity": [{"action": "open"}, {"action": "click"}] if self.opened else []}]}
        if path.endswith("/sent-to"):
            return {"sent_to": [{"email_address": "ann@example.test", "status": "sent"}, {"email_address": "bo@example.test", "status": "hard"},
                                {"email_address": "stranger@example.test", "status": "sent"}]}
        return {}

    def run_sync(self):
        with patch("apps.messaging.mailchimp.connected", return_value=True), \
             patch("apps.messaging.mailchimp.credentials", return_value=("k-us1", "aud")), \
             patch("apps.messaging.mailchimp.settings_row") as row, \
             patch("apps.messaging.mailchimp.call", side_effect=self.fake_call):
            row.return_value.values = {}
            return mailchimp_activity.run(force=True)

    def test_sent_then_opened_updates_one_line_each(self):
        self.assertEqual(self.run_sync(), 2)
        ann = Interaction.objects.get(participant=self.ann)
        self.assertEqual(ann.summary, "News email “December jobs”: Sent")
        self.assertEqual(Interaction.objects.get(participant=self.bo).outcome, "Bounced")
        self.opened = True
        self.run_sync()
        ann.refresh_from_db()
        self.assertEqual(Interaction.objects.filter(participant=self.ann).count(), 1)
        self.assertEqual(ann.summary, "News email “December jobs”: Opened and clicked")
        self.assertEqual(ann.provider, "mailchimp")
