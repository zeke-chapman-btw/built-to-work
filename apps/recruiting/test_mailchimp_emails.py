"""Mailchimp job and event emails: made in the app as drafts for the right people; nothing is sent."""
import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.messaging import job_email
from apps.messaging.models import MarketingConsent
from apps.participants.models import Participant, ParticipantCareerProfile
from .test_workflow import WorkflowFixtures


class _Resp:
    def __init__(self, data=None):
        self._d = json.dumps(data or {}).encode()
    def read(self):
        return self._d
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


def subscriber(email, state, trades, status="on", city=""):
    person = Participant.objects.create(first_name="SYNTHETIC", last_name=email.split("@")[0], state=state,
                                        city=city, contact_email=email)
    ParticipantCareerProfile.objects.create(participant=person, career_interests=trades)
    MarketingConsent.objects.create(participant=person, status=status, changed_at=timezone.now(),
                                    synced_email=email if status == "on" else "")
    return person


class JobEmailTests(WorkflowFixtures, TestCase):
    def setUp(self):
        self.workflow_setup()
        self.publish(details={"title": "SYNTHETIC Welder", "trade": "Welding", "summary": "SYNTHETIC public copy",
                              "location": "Athens, Georgia", "employment_type": "Full time", "pay": "$24 - $30 per hour",
                              "travel": "Per diem when traveling to job sites across the Southeast region"})
        subscriber("ga-welder@example.test", "GA", "Welding, Electrician")
        subscriber("ga-driver@example.test", "Georgia", "Truck Driver")
        subscriber("tn-welder@example.test", "TN", "Welding")
        subscriber("off@example.test", "GA", "Welding", status="off")

    def cards(self):
        return [job_email.card(item) for item in job_email.open_jobs()]

    def test_state_is_read_from_the_job_location(self):
        self.assertEqual(job_email.state_of("Athens, GA"), "GA")
        self.assertEqual(job_email.state_of("Knoxville, Tennessee"), "TN")
        self.assertEqual(job_email.state_of("Augusta, GA 30901"), "GA")
        self.assertEqual(job_email.state_of("Remote"), "")

    def test_card_uses_published_copy_only_and_short_facts(self):
        card = self.cards()[0]
        self.assertEqual(card["title"], "SYNTHETIC Welder")
        self.assertEqual(card["state"], "GA")
        self.assertEqual(card["facts"][:2], ["Full time", "Welding"])
        self.assertLessEqual(len(card["facts"][2]), job_email.FACT_LENGTH)
        self.assertIn(reverse("recruiting:portal-job", args=[self.opportunity.pk]), card["link"])
        html = job_email.render([card])
        self.assertIn("SYNTHETIC WELDER", html)
        self.assertIn("*|UNSUB|*", html)
        self.assertNotIn(self.organization.name, html)

    def test_recipients_follow_the_choice(self):
        cards = self.cards()
        self.assertEqual(job_email.recipients(cards, "match"), ["ga-welder@example.test"])
        self.assertEqual(job_email.recipients(cards, "state"), ["ga-driver@example.test", "ga-welder@example.test"])
        self.assertEqual(len(job_email.recipients(cards, "all")), 3)

    def test_draft_is_made_but_nothing_is_sent(self):
        calls = []
        def fake(req, timeout):
            calls.append((req.get_method(), req.full_url, json.loads(req.data) if req.data else None))
            if req.full_url.endswith("/segments") and req.get_method() == "POST":
                return _Resp({"id": 77})
            if req.get_method() == "GET":
                return _Resp({"campaign_defaults": {"from_name": "Built to Work", "from_email": "noreply@built2work.com"}})
            if req.full_url.endswith("/campaigns"):
                return _Resp({"id": "c1", "web_id": 555})
            return _Resp()
        with patch("apps.messaging.mailchimp.connected", return_value=True), \
             patch("apps.messaging.mailchimp.credentials", return_value=("abc123-us7", "aud1")), \
             patch("apps.messaging.mailchimp.request.urlopen", side_effect=fake):
            url, count = job_email.create_draft(actor=self.admin, cards=self.cards(), mode="match", subject="SYNTHETIC jobs")
        self.assertEqual(count, 1)
        self.assertEqual(url, "https://us7.admin.mailchimp.com/campaigns/edit?id=555")
        self.assertIn({"members_to_add": ["ga-welder@example.test"]}, [c[2] for c in calls])
        campaign = next(c for c in calls if c[1].endswith("/campaigns"))
        self.assertEqual(campaign[2]["recipients"]["segment_opts"]["saved_segment_id"], 77)
        self.assertTrue(any(c[0] == "PUT" and c[1].endswith("/campaigns/c1/content") for c in calls))
        self.assertFalse(any("/actions/send" in c[1] for c in calls))

    def test_job_page_opens_from_mailchimp_and_previews_before_drafting(self):
        recruiter = get_user_model().objects.create_user(username="synthetic-je-recruiter", password="x-test-only", is_staff=True)
        self.client.force_login(recruiter, backend="django.contrib.auth.backends.ModelBackend")
        self.assertEqual(self.client.get(reverse("messaging:mailchimp-email", args=["jobs"])).status_code, 403)
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        self.assertRedirects(self.client.get(reverse("recruiting:job-email")), reverse("messaging:mailchimp-email", args=["jobs"]),
                             fetch_redirect_response=False)
        connections = self.client.get(reverse("messaging:connections"))
        self.assertContains(connections, reverse("messaging:mailchimp-email", args=["jobs"]))
        self.assertContains(connections, reverse("messaging:mailchimp-email", args=["events"]))
        page = self.client.get(reverse("messaging:mailchimp-email", args=["jobs"]))
        self.assertContains(page, "SYNTHETIC Welder")
        preview = self.client.post(reverse("messaging:mailchimp-email", args=["jobs"]),
                                   {"items": [str(self.opportunity.pk)], "mode": "state", "step": "preview",
                                    "subject": "SYNTHETIC", "preview_text": ""})
        self.assertContains(preview, "would get this")
        self.assertContains(preview, "<strong>2</strong>")
        self.assertNotContains(preview, "Make draft in Mailchimp")  # Mailchimp isn't connected in tests


class EventEmailTests(WorkflowFixtures, TestCase):
    def setUp(self):
        from apps.events.models import Event, EventPublicSlug
        self.workflow_setup()
        start = timezone.now() + timezone.timedelta(days=20)
        self.open_event = Event.objects.create(name="SYNTHETIC Athens Career Day", start_at=start, end_at=start + timezone.timedelta(hours=6),
                                               city="Athens", state="Georgia", location_name="SYNTHETIC High School",
                                               status=Event.Status.UPCOMING, public_registration_status="open")
        EventPublicSlug.objects.create(event=self.open_event, slug="synthetic-athens", is_current=True)
        self.closed_event = Event.objects.create(name="SYNTHETIC Knoxville Expo", start_at=start, end_at=start + timezone.timedelta(days=2),
                                                 city="Knoxville", state="TN", status=Event.Status.UPCOMING)
        Event.objects.create(name="SYNTHETIC draft", start_at=start, end_at=start, status=Event.Status.DRAFT)
        self.ga = subscriber("ga@example.test", "GA", "Welding")
        self.ga_signed = subscriber("ga-signed@example.test", "GA", "Welding")
        subscriber("tn@example.test", "TN", "Welding")
        subscriber("nc@example.test", "NC", "Welding")
        from apps.events.models import EventRegistration
        EventRegistration.objects.create(event=self.open_event, participant=self.ga_signed)

    def cards(self):
        from apps.messaging import event_email
        return {c["name"]: c for c in (event_email.card(e) for e in event_email.upcoming_events())}

    def test_cards_list_upcoming_events_with_sign_up_only_when_open(self):
        cards = self.cards()
        self.assertEqual(set(cards), {"SYNTHETIC Athens Career Day", "SYNTHETIC Knoxville Expo"})
        athens = cards["SYNTHETIC Athens Career Day"]
        self.assertEqual((athens["state"], athens["button"]), ("GA", "Sign up"))
        self.assertIn("/e/synthetic-athens/", athens["link"])
        self.assertIn("SYNTHETIC High School · Athens, GA", athens["place"])
        knox = cards["SYNTHETIC Knoxville Expo"]
        self.assertEqual((knox["button"], knox["link"]), ("Learn more", "https://builttoworkusa.com"))
        self.assertIn("–", knox["when"])

    def test_recipients_by_state_and_leave_out_people_already_signed_up(self):
        from apps.messaging import event_email
        cards = self.cards()
        athens = [cards["SYNTHETIC Athens Career Day"]]
        self.assertEqual(event_email.recipients(athens, "state"), ["ga@example.test"])
        both = list(cards.values())
        self.assertEqual(event_email.recipients(both, "state"), ["ga-signed@example.test", "ga@example.test", "tn@example.test"])
        self.assertEqual(len(event_email.recipients(both, "all")), 4)
        html = event_email.render(both)
        self.assertIn("SYNTHETIC ATHENS CAREER DAY", html)
        self.assertIn("*|UNSUB|*", html)

    def test_event_draft_is_made_but_nothing_is_sent(self):
        from apps.messaging import event_email
        calls = []
        def fake(req, timeout):
            calls.append((req.get_method(), req.full_url, json.loads(req.data) if req.data else None))
            if req.full_url.endswith("/segments") and req.get_method() == "POST":
                return _Resp({"id": 9})
            if req.get_method() == "GET":
                return _Resp({"campaign_defaults": {}})
            if req.full_url.endswith("/campaigns"):
                return _Resp({"id": "c2", "web_id": 42})
            return _Resp()
        with patch("apps.messaging.mailchimp.connected", return_value=True), \
             patch("apps.messaging.mailchimp.credentials", return_value=("abc123-us7", "aud1")), \
             patch("apps.messaging.mailchimp.request.urlopen", side_effect=fake):
            url, count = event_email.create_draft(actor=self.admin, cards=[self.cards()["SYNTHETIC Athens Career Day"]],
                                                  mode="state", subject="SYNTHETIC")
        self.assertEqual((url, count), ("https://us7.admin.mailchimp.com/campaigns/edit?id=42", 1))
        self.assertFalse(any("/actions/send" in c[1] for c in calls))
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        page = self.client.get(reverse("messaging:mailchimp-email", args=["events"]))
        self.assertContains(page, "SYNTHETIC Knoxville Expo")
        self.assertNotContains(page, "SYNTHETIC draft")


class MonthlyReportTests(EventEmailTests):
    def test_monthly_report_fills_upcoming_events_and_goes_to_everyone(self):
        from apps.messaging import newsletter_email
        cards = list(self.cards().values())
        html = newsletter_email.render(cards, month="January 2027")
        self.assertIn("JANUARY 2027", html)
        self.assertIn("SYNTHETIC Athens Career Day", html)
        self.assertIn("/e/synthetic-athens/", html)
        self.assertIn("HIRED", html)
        self.assertEqual(len(newsletter_email.recipients(cards, "all")), 4)
        self.assertNotIn("UPCOMING EVENTS", newsletter_email.render([], month="January 2027"))
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        page = self.client.get(reverse("messaging:mailchimp-email", args=["report"]))
        self.assertContains(page, "SYNTHETIC Athens Career Day")
        self.assertContains(page, f'value="{self.open_event.pk}" checked')
        preview = self.client.post(reverse("messaging:mailchimp-email", args=["report"]),
                                   {"items": [str(self.open_event.pk)], "mode": "all", "step": "preview"})
        self.assertContains(preview, "<strong>4</strong>")


class EventDistanceTests(WorkflowFixtures, TestCase):
    def setUp(self):
        from apps.events.models import Event
        self.workflow_setup()
        start = timezone.now() + timezone.timedelta(days=10)
        self.event = Event.objects.create(name="SYNTHETIC Athens Day", start_at=start, end_at=start + timezone.timedelta(hours=5),
                                          city="Athens", state="GA", status=Event.Status.UPCOMING)
        subscriber("watkinsville@example.test", "GA", "", city="Watkinsville")
        subscriber("atlanta@example.test", "Georgia", "", city="Atlanta")
        subscriber("knoxville@example.test", "TN", "", city="Knoxville")
        subscriber("nocity@example.test", "GA", "")
        subscriber("typo@example.test", "GA", "", city="Atlnta")

    def test_city_lookup_and_distance(self):
        from apps.messaging import geo
        athens, atlanta = geo.locate("Athens", "Georgia"), geo.locate("atlanta", "GA")
        self.assertIsNotNone(athens)
        self.assertTrue(55 < geo.miles(athens, atlanta) < 75)
        self.assertEqual(geo.locate("St. Marys", "GA"), geo.locate("Saint Marys", "GA"))
        self.assertIsNone(geo.locate("Atlnta", "GA"))
        self.assertIsNone(geo.locate("", "GA"))

    def test_announcement_reaches_people_within_the_miles_chosen(self):
        from apps.messaging import event_email
        card = event_email.card(self.event)
        report = {}
        self.assertEqual(event_email.recipients([card], "within_25", report=report), ["watkinsville@example.test"])
        self.assertEqual(report["unplaced"], 2)
        self.assertEqual(event_email.recipients([card], "within_100"), ["atlanta@example.test", "watkinsville@example.test"])
        self.assertIn("knoxville@example.test", event_email.recipients([card], "within_250"))
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        preview = self.client.post(reverse("messaging:mailchimp-email", args=["events"]),
                                   {"items": [str(self.event.pk)], "mode": "within_100", "step": "preview"})
        self.assertContains(preview, "<strong>2</strong>")
        self.assertContains(preview, "be placed because their profile city")
