import uuid

from django.test import TestCase

from apps.participants.models import Participant

from . import services
from .models import Interaction
from .presentation import staff_item


class AutomaticTouchpointTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        self.person = Participant.objects.create(first_name="SYNTHETIC", last_name="Auto", contact_email="a@example.test")
        self.staff = get_user_model().objects.create_superuser(username="auto-admin", password="x-test-only")

    def test_logged_once_labelled_automatic_without_personal_links(self):
        row = services.log_automatic_email(self.person, kind="Thank-you email", subject="Thanks!",
                                           body="Set up: https://app.example.test/participants/portal/welcome/abc123/ now", key="k1")
        again = services.log_automatic_email(self.person, kind="Thank-you email", subject="Thanks!", body="x", key="k1")
        self.assertEqual(Interaction.objects.count(), 1)
        self.assertEqual(row.pk, again.pk)
        self.assertNotIn("abc123", row.notes)
        self.assertEqual(row.created_by.username, "btw-automatic")
        self.assertFalse(row.created_by.is_active)
        item = staff_item(self.staff, row)
        self.assertEqual(item["app_label"], "Automatic")
        self.assertEqual(item["author"], "Automatic")

    def test_mailchimp_line_updates_in_place(self):
        op = uuid.uuid4()
        services.record_automatic(participant_id=self.person.pk, activity_type="email", summary="News: Sent", notes="",
                                  provider="mailchimp", reference="c1", operation_id=op)
        row = services.record_automatic(participant_id=self.person.pk, activity_type="email", summary="News: Opened", notes="",
                                        provider="mailchimp", reference="c1", operation_id=op)
        self.assertEqual(Interaction.objects.count(), 1)
        self.assertEqual(row.summary, "News: Opened")
        self.assertEqual(staff_item(self.staff, row)["app_label"], "Mailchimp")
