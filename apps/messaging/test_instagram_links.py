import importlib

from django.test import TestCase

mig = importlib.import_module("apps.messaging.migrations.0019_instagram_in_thank_you_emails")


class InstagramLinkTests(TestCase):
    def test_plain_facebook_becomes_two_links(self):
        out = mig.add_instagram("In the meantime, keep up with us on Facebook for news & events.")
        self.assertIn("on [Facebook](https://www.facebook.com/BuiltToWorkUSA/) and [Instagram](https://www.instagram.com/builttoworkusa/) for news", out)

    def test_linked_facebook_gets_instagram_once(self):
        once = mig.add_instagram("follow us on [Facebook](https://www.facebook.com/BuiltToWorkUSA/) to see")
        self.assertEqual(once.count("Instagram"), 1)
        self.assertEqual(mig.add_instagram(once), once)

    def test_defaults_and_finish_page(self):
        from apps.messaging import event_thanks, signup_thanks
        self.assertIn("[Instagram](https://www.instagram.com/builttoworkusa/)", signup_thanks.DEFAULT_BODY)
        self.assertIn("[Instagram](https://www.instagram.com/builttoworkusa/)", event_thanks.DEFAULT_BODY)
