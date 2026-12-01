from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.participants import test_intake_ui_11b as intake_ui

from . import signup_thanks as st
from .models import SignupThanks
from .test_marketing import SignupCheckboxTests


class SignupThanksTests(TestCase):
    setUp = intake_ui.IntakeUI11BTests.setUp
    answers = intake_ui.IntakeUI11BTests.answers
    begin = intake_ui.IntakeUI11BTests.begin
    step = intake_ui.IntakeUI11BTests.step
    consent_step = SignupCheckboxTests.consent_step
    run_signup = SignupCheckboxTests.run_signup

    def test_off_by_default_queues_nothing(self):
        self.run_signup(False)
        self.assertFalse(SignupThanks.objects.exists())

    def test_on_queues_and_sends_once(self):
        st.save_config(None, enabled=True)
        session = self.run_signup(False)
        rows = list(SignupThanks.objects.all())
        if session.event_id:  # event sign-ups get a ticket instead
            self.assertEqual(rows, [])
            return
        self.assertEqual(len(rows), 1)
        with patch("apps.messaging.store.automatic_sending_enabled", return_value=True), \
             patch("apps.messaging.signup_thanks._send", return_value=True) as send:
            self.assertEqual(st.run_pass(), 1)
            self.assertEqual(st.run_pass(), 0)
        self.assertIn("Thanks for signing up", send.call_args.args[1])

    def test_event_sessions_skipped(self):
        st.save_config(None, enabled=True)
        session = self.run_signup(False)
        if not session.event_id:
            self.skipTest("this fixture signs up online")
        self.assertFalse(SignupThanks.objects.exists())


class SignupThanksPageTests(TestCase):
    def test_admin_page_and_save(self):
        admin = get_user_model().objects.create_superuser(username="st-admin", password="x-test-only", email="b@example.test")
        self.client.force_login(admin, backend="django.contrib.auth.backends.ModelBackend")
        url = reverse("messaging:signup-thanks-admin")
        self.assertContains(self.client.get(url + "?from=form"), "Hi Jordan")
        self.client.post(url, {"action": "save", "enabled": "on", "subject": "Thanks!", "body": "Hi {first_name}"})
        self.assertTrue(st.config()["enabled"])
        self.assertEqual(st.compose("ann")[1], "Hi Ann")


class FacebookLinkTests(TestCase):
    def test_link_is_clickable_in_html_and_spelled_out_in_text(self):
        from . import signatures
        _subject, body = st.compose("ann")
        message = signatures.build("s", body, "noreply@example.test", ["a@example.test"])
        html = message.alternatives[0][0]
        self.assertIn('<a href="https://www.facebook.com/BuiltToWorkUSA/"', html)
        self.assertIn(">Facebook</a>", html)
        self.assertIn("Facebook (https://www.facebook.com/BuiltToWorkUSA/)", message.body)

    def test_old_saved_wording_gets_the_link(self):
        st.save_config(None, body="Hi\n\nIn the meantime, you can see where we'll be next at builttoworkusa.com.")
        self.assertIn("[Facebook](", st.config()["body"])


class WordingSavedFromBrowserTests(TestCase):
    def test_windows_line_breaks_still_get_the_account_sentence(self):
        st.save_config(None, body="Hi {first_name},\r\n\r\nThanks for signing up with Built to Work! We've got your information.\r\n\r\nTalk soon")
        _s, body = st.compose("ann", account_url="https://x.test/w/1")
        self.assertIn("We've got your information.\n\nYour Built to Work account is ready: [Set up your account](https://x.test/w/1)", body)
        self.assertNotIn("\r", body)

    def test_custom_wording_without_placeholder_still_gets_link(self):
        st.save_config(None, body="Hi {first_name},\n\nWelcome aboard.\n\nBye")
        _s, body = st.compose("ann", account_url="https://x.test/w/1")
        self.assertEqual(body.split("\n\n")[2][:30], "Your Built to Work account is ")
