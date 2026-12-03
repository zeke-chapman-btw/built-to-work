import json
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.core.models import AuditLog
from apps.participants.intake_wizard import session_revision
from apps.participants.models import Participant
from apps.participants import test_intake_ui_11b as intake_ui

from . import mailchimp, marketing, store
from .models import MARKETING_WORDING, MarketingConsent


class SignupCheckboxTests(TestCase):
    setUp = intake_ui.IntakeUI11BTests.setUp
    answers = intake_ui.IntakeUI11BTests.answers
    begin = intake_ui.IntakeUI11BTests.begin
    step = intake_ui.IntakeUI11BTests.step

    def consent_step(self, session, url, marketing_box, texts_box=False):
        answers = self.answers()
        values = {q["key"]: answers[q["key"]] for q in self.version.snapshot["questions"]
                  if q["step"] == 1 and q["type"] == "consent" and q["key"] in answers}
        session.refresh_from_db()
        values["revision"] = session_revision(session)
        if marketing_box:
            values["marketing_email"] = "yes"
        if texts_box:
            values["marketing_texts"] = "yes"
        return self.client.post(url + "?step=2", values)

    def run_signup(self, marketing_box, texts_box=False):
        session, url = self.begin()
        self.step(session, url, 1)
        page = self.client.get(url)
        self.assertContains(page, MARKETING_WORDING)
        self.assertContains(page, 'name="marketing_email"')
        self.assertContains(page, 'name="marketing_texts"')
        self.assertEqual(self.consent_step(session, url, marketing_box, texts_box).status_code, 302)
        for number in (3, 4, 5):
            self.assertEqual(self.step(session, url, number).status_code, 302)
        session.refresh_from_db()
        self.assertEqual(session.state, "submitted")
        return session

    def test_ticked_box_turns_marketing_on_with_proof(self):
        session = self.run_signup(True)
        row = MarketingConsent.objects.get()
        self.assertEqual((row.status, row.source, row.wording), ("on", "signup", MARKETING_WORDING))
        self.assertEqual(row.participant_id, session.submission.participant_id)
        self.assertEqual(row.submission_id, session.submission_id)
        self.assertTrue(AuditLog.objects.filter(source="marketing_consent").exists())

    def test_unticked_box_records_nothing(self):
        self.run_signup(False)
        self.assertFalse(MarketingConsent.objects.exists())
        from . import stay_in_touch
        self.assertEqual(stay_in_touch.candidates(), {})  # they already answered on the form

    def test_texts_only(self):
        session = self.run_signup(False, texts_box=True)
        row = MarketingConsent.objects.get()
        self.assertEqual(row.status, "off")
        self.assertTrue(row.texts)
        self.assertIn("Reply STOP", row.texts_wording)

    def test_email_and_texts(self):
        self.run_signup(True, texts_box=True)
        row = MarketingConsent.objects.get()
        self.assertEqual(row.status, "on")
        self.assertTrue(row.texts)


class StaffConsentTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username="mk-admin", password="x-test-only")
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        self.person = Participant.objects.create(first_name="SYNTHETIC", last_name="Person", contact_email="p@example.test")
        self.url = reverse("messaging:marketing-edit", args=[self.person.pk])

    def test_turning_on_needs_a_reason_and_off_is_simple(self):
        response = self.client.post(self.url, {"status": "on", "note": ""})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(MarketingConsent.objects.exists())
        self.client.post(self.url, {"status": "on", "note": "Paper form, Augusta event"})
        self.assertEqual(marketing.status_of(self.person), "on")
        self.client.post(self.url, {"status": "off", "note": ""})
        self.assertEqual(marketing.status_of(self.person), "off")
        self.assertEqual(len(marketing.history(self.person)), 2)

    def test_profile_shows_chip(self):
        marketing.set_status(participant=self.person, status="on", source="staff", actor=self.admin, note="x")
        page = self.client.get(reverse("participants:staff-profile", args=[self.person.pk]))
        self.assertContains(page, "Marketing email")
        self.assertContains(page, 'cp3-chip g')


class _Resp:
    def __init__(self, data=None):
        self._d = json.dumps(data or {}).encode()
    def read(self):
        return self._d
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


class MailchimpTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username="mc-admin", password="x-test-only")
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        self.person = Participant.objects.create(first_name="SYNTHETIC", last_name="Welder", state="GA",
                                                 contact_email="Welder@Example.test")

    def connect(self):
        calls = []
        def fake(req, timeout):
            calls.append((req.get_method(), req.full_url, req.data))
            if req.full_url.endswith("/lists?fields=lists.id%2Clists.name%2Clists.stats.member_count&count=50"):
                return _Resp({"lists": [{"id": "aud1", "name": "BTW", "stats": {"member_count": 0}}]})
            return _Resp({"webhooks": []} if req.get_method() == "GET" else {})
        with patch("apps.messaging.mailchimp.request.urlopen", side_effect=fake):
            response = self.client.post(reverse("messaging:mailchimp-setup"), {"api_key": "abc123-us21"}, follow=True)
            self.assertContains(response, "BTW (0 contacts)", status_code=200)
            self.client.post(reverse("messaging:mailchimp-setup"), {"step": "audience", "audience_id": "aud1"})
        return calls

    def test_key_step_in_pop_up_opens_the_audience_step(self):
        def fake(req, timeout):
            return _Resp({"lists": [{"id": "aud1", "name": "BTW", "stats": {"member_count": 0}}]})
        with patch("apps.messaging.mailchimp.request.urlopen", side_effect=fake):
            response = self.client.post(reverse("messaging:mailchimp-setup"), {"api_key": "abc123-us21"}, HTTP_X_BTW_EDITOR="1")
            self.assertEqual(response["X-BTW-Editor"], "1")
            step = response.json()["next"]
            panel = self.client.get(step, HTTP_X_BTW_EDITOR="1")
        self.assertEqual(panel.status_code, 200)
        self.assertEqual(panel["X-BTW-Editor"], "1")
        self.assertContains(panel, "BTW (0 contacts)")
        self.assertContains(panel, 'name="step" value="audience"')

    def test_connect_stores_key_encrypted_and_registers_webhook(self):
        calls = self.connect()
        self.assertTrue(mailchimp.connected())
        row = mailchimp.settings_row()
        self.assertNotIn("abc123", row.secret_encrypted)
        self.assertTrue(any(m == "POST" and u.endswith("/lists/aud1/webhooks") for m, u, _ in calls))
        self.assertTrue(all("us21.api.mailchimp.com" in u for _, u, _ in calls))
        self.assertTrue(row.values["webhook_ok"])

    def test_sync_adds_opted_in_people_with_tags_and_archives_others(self):
        self.connect()
        marketing.set_status(participant=self.person, status="on", source="staff", actor=self.admin, note="x")
        sent = []
        with patch("apps.messaging.mailchimp.request.urlopen", side_effect=lambda req, timeout: sent.append(req) or _Resp()):
            self.assertEqual(mailchimp.sync_pending(), 1)
        put = sent[0]
        self.assertEqual(put.get_method(), "PUT")
        self.assertIn(mailchimp.subscriber_hash("welder@example.test"), put.full_url)
        self.assertEqual(sent[1].get_method(), "GET")
        tags = json.loads(sent[2].data)["tags"]
        self.assertIn({"name": "State: GA", "status": "active"}, tags)
        self.assertEqual(MarketingConsent.objects.get().synced_email, "welder@example.test")
        marketing.set_status(participant=self.person, status="off", source="staff", actor=self.admin)
        with patch("apps.messaging.mailchimp.request.urlopen", side_effect=lambda req, timeout: sent.append(req) or _Resp()):
            mailchimp.sync_pending()
        self.assertEqual(sent[-1].get_method(), "DELETE")
        self.assertEqual(MarketingConsent.objects.get().synced_email, "")

    def test_state_tag_is_always_the_two_letter_code_and_old_state_tags_are_dropped(self):
        self.assertEqual(mailchimp.state_code("Georgia"), "GA")
        self.assertEqual(mailchimp.state_code(" north  carolina "), "NC")
        self.assertEqual(mailchimp.state_code("tn."), "TN")
        self.assertEqual(mailchimp.state_code("Ontario"), "Ontario")
        self.assertEqual(mailchimp.state_code(""), "")
        self.person.state = "Georgia"
        self.person.save()
        self.connect()
        marketing.set_status(participant=self.person, status="on", source="staff", actor=self.admin, note="x")
        sent = []
        def fake(req, timeout):
            sent.append(req)
            if req.get_method() == "GET" and "/tags" in req.full_url:
                return _Resp({"tags": [{"name": "State: Georgia"}, {"name": "State: GA"}, {"name": "Staff pick"}]})
            return _Resp()
        with patch("apps.messaging.mailchimp.request.urlopen", side_effect=fake):
            mailchimp.sync_pending()
        tags = json.loads(sent[-1].data)["tags"]
        self.assertIn({"name": "State: GA", "status": "active"}, tags)
        self.assertIn({"name": "State: Georgia", "status": "inactive"}, tags)
        self.assertNotIn({"name": "State: GA", "status": "inactive"}, tags)
        self.assertFalse(any(t["name"] == "Staff pick" for t in tags))

    def test_unsubscribe_webhook_turns_off_and_needs_secret(self):
        self.connect()
        marketing.set_status(participant=self.person, status="on", source="staff", actor=self.admin, note="x")
        with patch("apps.messaging.mailchimp.request.urlopen", return_value=_Resp()):
            mailchimp.sync_pending()
        secret = mailchimp.settings_row().values["webhook_secret"]
        self.client.logout()
        self.assertEqual(self.client.post(reverse("messaging:mailchimp-webhook", args=["wrong"]), {}).status_code, 404)
        self.assertEqual(self.client.get(reverse("messaging:mailchimp-webhook", args=[secret])).status_code, 200)
        self.client.post(reverse("messaging:mailchimp-webhook", args=[secret]),
                         {"type": "unsubscribe", "data[email]": "welder@example.test"})
        row = MarketingConsent.objects.get()
        self.assertEqual((row.status, row.source, row.needs_sync), ("unsubscribed", "mailchimp", True))

    def test_profile_change_marks_for_resync(self):
        self.connect()
        marketing.set_status(participant=self.person, status="on", source="staff", actor=self.admin, note="x")
        with patch("apps.messaging.mailchimp.request.urlopen", return_value=_Resp()):
            mailchimp.sync_pending()
        self.assertFalse(MarketingConsent.objects.get().needs_sync)
        self.person.city = "Augusta"
        self.person.save()
        self.assertTrue(MarketingConsent.objects.get().needs_sync)

    def test_connections_page_shows_mailchimp_card(self):
        page = self.client.get(reverse("messaging:connections"))
        self.assertContains(page, "Marketing email · Mailchimp")
        self.assertContains(page, "Connect Mailchimp")



from apps.participants import test_portal_12 as portal_fixture


class PortalOptInTests(TestCase):
    setUp = portal_fixture.Portal12Tests.setUp
    submit = portal_fixture.Portal12Tests.submit
    account = portal_fixture.Portal12Tests.account

    def test_participant_turns_news_on_and_off(self):
        self.account()
        url = reverse("participants:portal-account")
        page = self.client.get(url)
        self.assertContains(page, "Job &amp; event news")
        self.assertContains(page, "Yes, send me news")
        self.client.post(url, {"marketing": "on"})
        row = MarketingConsent.objects.get(participant=self.person)
        self.assertEqual((row.status, row.source, row.wording), ("on", "portal", MARKETING_WORDING))
        self.client.post(url, {"marketing": "off"})
        self.assertEqual(marketing.status_of(self.person), "off")


class AddParticipantOptInTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username="add-admin", password="x-test-only")
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")

    def test_add_with_marketing_needs_note(self):
        url = reverse("participants:staff-add")
        headers = {"HTTP_X_BTW_EDITOR": "1"}
        self.assertContains(self.client.get(url, **headers), "Marketing email (optional)")
        self.client.post(url, {"first_name": "SYNTHETIC", "last_name": "NoNote", "marketing_email": "yes"}, **headers)
        self.assertFalse(Participant.objects.filter(last_name="NoNote").exists())
        self.client.post(url, {"first_name": "SYNTHETIC", "last_name": "Paper", "marketing_email": "yes",
                               "marketing_note": "Paper form, Augusta"}, **headers)
        person = Participant.objects.get(last_name="Paper")
        self.assertEqual(marketing.status_of(person), "on")


class RecommendedFormTests(TestCase):
    def test_old_updates_question_removed_from_recommended_form(self):
        from apps.participants.intake_defaults import recommended_contract
        self.assertNotIn("updates_preference", [q["key"] for q in recommended_contract()["questions"]])


class PortalInviteAfterChoiceTests(TestCase):
    setUp = intake_ui.IntakeUI11BTests.setUp
    answers = intake_ui.IntakeUI11BTests.answers
    begin = intake_ui.IntakeUI11BTests.begin
    step = intake_ui.IntakeUI11BTests.step
    consent_step = SignupCheckboxTests.consent_step
    run_signup = SignupCheckboxTests.run_signup

    def test_everyone_gets_an_invitation_held_for_the_thank_you_email(self):
        from apps.participants.models import PortalInvitation
        session = self.run_signup(False)
        invite = PortalInvitation.objects.get(participant_id=session.submission.participant_id)
        self.assertEqual(invite.deliveries.count(), 0)


class WebsiteFormAgreeAtSubmitTests(TestCase):
    setUp = intake_ui.IntakeUI11BTests.setUp
    answers = intake_ui.IntakeUI11BTests.answers
    begin = intake_ui.IntakeUI11BTests.begin
    step = intake_ui.IntakeUI11BTests.step

    def run_light(self, email=False, text=False):
        session, url = self.begin()
        if session.channel != "online" or session.event_id:
            self.skipTest("fixture is not a website sign-up")
        form = session.form_version.form
        form.consent_at_submit = True
        form.save(update_fields=["consent_at_submit"])
        self.assertEqual(self.step(session, url, 1).status_code, 302)
        page = self.client.get(url)  # straight to the next questions: no consent page
        self.assertContains(page, "Step 2 of 4")
        self.assertNotContains(page, "consent-agreement")
        self.assertRedirects(self.client.get(url + "?step=2"), url + "?step=3", fetch_redirect_response=False)
        self.assertEqual(self.step(session, url, 3).status_code, 302)
        self.assertEqual(self.step(session, url, 4).status_code, 302)
        last = self.client.get(url)
        self.assertContains(last, "Step 4 of 4")
        self.assertContains(last, "How would you like to be updated about job openings")
        self.assertContains(last, 'href="https://builttoworkusa.com/privacy-policy/" target="_blank"')
        self.assertContains(last, ">Back</a>")
        session.refresh_from_db()
        self.assertIsNone(session.consent_accepted_at)  # not agreed until Submit
        from apps.participants.intake_wizard import session_revision
        answers = self.answers()
        values = {q["key"]: answers[q["key"]] for q in self.version.snapshot["questions"] if q["step"] == 4 and q["key"] in answers}
        values["revision"] = session_revision(session)
        if email:
            values["updates_email"] = "yes"
        if text:
            values["updates_text"] = "yes"
        self.assertEqual(self.client.post(url + "?step=5", values).status_code, 302)
        session.refresh_from_db()
        self.assertEqual(session.state, "submitted")
        self.assertIsNotNone(session.consent_accepted_at)
        return session

    def test_submit_records_agreement_and_choices(self):
        from apps.participants.models import ConsentAcceptance
        session = self.run_light(email=True, text=True)
        self.assertTrue(ConsentAcceptance.objects.filter(submission=session.submission).exists())
        row = MarketingConsent.objects.get()
        self.assertEqual(row.status, "on")
        self.assertIn("How would you like to be updated", row.wording)
        self.assertTrue(row.texts)

    def test_neither_box_means_no_news(self):
        self.run_light()
        self.assertFalse(MarketingConsent.objects.exists())


    def test_website_without_welcome_screen_goes_straight_to_step_two(self):
        from apps.participants.intake_lifecycle import revision, save_screens, publish
        from apps.participants.intake_models import IntakeFormAssignment
        assignment = self.assignment
        if assignment.channel != "online":
            self.skipTest("fixture is not a website sign-up")
        form = assignment.form
        form.consent_at_submit = True
        form.save(update_fields=["consent_at_submit"])
        draft = save_screens(actor=self.admin, form_id=form.pk, screens={"welcome_skip": "yes"},
                             expected_revision=revision(form.versions.order_by("-version").first()))
        publish(actor=self.admin, version_id=draft.pk, expected_revision=revision(draft))
        start = reverse("participants:intake-start", args=[assignment.pk])
        first = self.client.get(start)
        self.assertContains(first, "Step 1 of 4")
        answers = self.answers()
        assignment.refresh_from_db()
        values = {q["key"]: answers[q["key"]] for q in assignment.active_version.snapshot["questions"]
                  if q["step"] == 1 and q["type"] != "consent" and q["key"] in answers}
        response = self.client.post(start, values)
        self.assertEqual(response.status_code, 302)
        page = self.client.get(response.url, follow=True)
        self.assertContains(page, "Step 2 of 4")
