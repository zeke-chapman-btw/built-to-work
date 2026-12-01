"""Online sign-ups remember which ad brought the person in."""
from django.test import RequestFactory, TestCase
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.urls import reverse
from django.utils import timezone

from . import ad_tracking
from .intake_submission import start_session, complete_session
from .workspace_models import ParticipantAcquisition
from . import test_intake_submission_11b as baseline


class AdTagTests(TestCase):
    def test_channel_and_description(self):
        self.assertEqual(ad_tracking.channel({"utm_source": "facebook", "utm_medium": "paid"}), "facebook")
        self.assertEqual(ad_tracking.channel({"fbclid": "x"}), "facebook")
        self.assertEqual(ad_tracking.channel({"gclid": "x"}), "google")
        self.assertEqual(ad_tracking.channel({"utm_source": "newsletter"}), "other")
        self.assertEqual(ad_tracking.channel({"referrer": "l.facebook.com"}), "facebook")
        self.assertEqual(ad_tracking.channel({}), "")
        self.assertEqual(ad_tracking.describe({"utm_source": "facebook", "utm_medium": "paid", "utm_campaign": "Spring welders"}),
                         "Facebook ad · Spring welders")

    def test_signed_form_field_survives_without_a_session(self):
        rf = RequestFactory()
        landing = rf.get("/participants/register/?utm_source=google&utm_campaign=123&gclid=abc")
        landing.session = SessionStore()
        ad_tracking.capture(landing)
        token = ad_tracking.token(landing)
        post = rf.post("/x/", {"btw_ad": token})
        post.session = SessionStore()  # e.g. embedded on the website where the cookie is blocked
        self.assertEqual(ad_tracking.from_post(post)["utm_campaign"], "123")
        tampered = rf.post("/x/", {"btw_ad": token + "x"})
        tampered.session = SessionStore()
        self.assertEqual(ad_tracking.from_post(tampered), {})


class AdSourceOnSignupTests(TestCase):
    setUp = baseline.IntakeSubmission11BTests.setUp
    answers = baseline.IntakeSubmission11BTests.answers

    def test_completed_online_signup_records_the_ad(self):
        session = start_session(assignment=self.assignment, browser_key="a" * 64,
                                ad={"utm_source": "facebook", "utm_medium": "paid", "utm_campaign": "Welders Dec"})
        session.answers = self.answers()
        session.current_step = 4
        session.consent_accepted_at = timezone.now()
        session.save()
        submission = complete_session(session_id=session.pk)
        item = ParticipantAcquisition.objects.get(participant=submission.participant)
        self.assertEqual((item.channel, item.ad_channel, item.ad_campaign), ("online", "facebook", "Welders Dec"))
        self.assertEqual(item.online_source, "Facebook ad · Welders Dec")

    def test_landing_with_tags_keeps_them_through_the_start_page(self):
        page = self.client.get(reverse("participants:intake-start", args=[self.assignment.pk]) + "?utm_source=google&utm_campaign=55")
        self.assertEqual(page.status_code, 200)
        self.assertEqual(self.client.session[ad_tracking.SESSION_KEY]["utm_campaign"], "55")
