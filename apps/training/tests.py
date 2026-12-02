from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.roles import ROLE_GROUPS, role_configuration
from .models import Guide, GuideProgress

BACKEND = "django.contrib.auth.backends.ModelBackend"


class TrainingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        role_configuration(apply=True)
        User = get_user_model()
        cls.admin = User.objects.create_superuser("training-admin", "ta@example.test", "x-test-only")
        cls.staff = User.objects.create_user("training-staff", password="x-test-only", is_staff=True)
        cls.staff.groups.add(Group.objects.get(name=ROLE_GROUPS["event_staff"]))
        cls.recruiter = User.objects.create_user("training-recruiter", password="x-test-only", is_staff=True)
        cls.recruiter.groups.add(Group.objects.get(name=ROLE_GROUPS["recruiter"]))

    def test_starting_guides_are_there(self):
        self.assertIn("event_staff", Guide.objects.get(slug="ask-to-work-an-event").audiences)
        self.assertGreaterEqual(Guide.objects.get(slug="check-in-at-an-event").steps.count(), 4)

    def test_event_staff_see_their_list_and_can_finish_a_guide(self):
        self.client.force_login(self.staff, backend=BACKEND)
        page = self.client.get(reverse("training:mine"))
        self.assertContains(page, "Ask to work an event")
        self.assertContains(page, "0 of 6 done")
        guide = self.client.get(reverse("training:guide", args=["ask-to-work-an-event"]))
        self.assertContains(guide, "Walk me through it")
        self.assertContains(guide, "training/es-request-days.jpg")
        steps = self.client.get(reverse("training:steps", args=["ask-to-work-an-event"])).json()
        self.assertEqual(len(steps["steps"]), 5)
        self.client.post(reverse("training:done", args=["ask-to-work-an-event"]))
        self.assertTrue(GuideProgress.objects.filter(user=self.staff, guide__slug="ask-to-work-an-event").exists())
        self.assertContains(self.client.get(reverse("training:mine")), "1 of 6 done")

    def test_recruiter_does_not_see_event_staff_only_guides(self):
        self.client.force_login(self.recruiter, backend=BACKEND)
        page = self.client.get(reverse("training:mine"))
        self.assertContains(page, "Find your way around")
        self.assertNotContains(page, "Ask to work an event")
        self.assertEqual(self.client.get(reverse("training:guide", args=["ask-to-work-an-event"])).status_code, 200)

    def test_help_lists_the_guides(self):
        self.client.force_login(self.staff, backend=BACKEND)
        page = self.client.get(reverse("security:help"))
        self.assertContains(page, "Step-by-step guides")
        self.assertContains(page, reverse("training:guide", args=["check-in-at-an-event"]))

    def test_admin_page_edits_guides_and_shows_progress(self):
        self.client.force_login(self.admin, backend=BACKEND)
        page = self.client.get(reverse("training:manage"))
        self.assertContains(page, "Staff progress")
        self.assertContains(page, "training-staff")
        response = self.client.post(reverse("training:new"), {
            "title": "SYNTHETIC Log a touchpoint", "summary": "Record a call", "audiences": ["recruiter"], "minutes": 2,
            "position": 60, "required": "on", "published": "on", "video_url": "https://youtu.be/abc123",
            "step_title": ["Open the profile", ""], "step_body": ["Find the person", ""], "step_page": ["", ""],
            "step_target": ["", ""], "step_image": ["", ""]})
        self.assertEqual(response.status_code, 302)
        guide = Guide.objects.get(title="SYNTHETIC Log a touchpoint")
        self.assertEqual(guide.steps.count(), 1)
        self.assertEqual(guide.video_embed(), "https://www.youtube.com/embed/abc123")
        self.client.force_login(self.recruiter, backend=BACKEND)
        self.assertContains(self.client.get(reverse("training:mine")), "SYNTHETIC Log a touchpoint")

    def test_only_admins_manage_training(self):
        self.client.force_login(self.recruiter, backend=BACKEND)
        self.assertEqual(self.client.get(reverse("training:manage")).status_code, 403)

    def test_my_stuff_has_a_training_tab(self):
        self.client.force_login(self.staff, backend=BACKEND)
        self.assertContains(self.client.get(reverse("my:schedule")), reverse("training:mine"))


class GuidesMatchTheAppTests(TestCase):
    """Fails if a guide points at a page, button or screenshot that no longer exists.
    When this fails after a change to the app, update the guide in apps/training/content.py (and a migration
    for guides already in the app), so training always matches what people see."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        import html
        from pathlib import Path
        from django.conf import settings
        root = Path(settings.BASE_DIR)
        texts = []
        for pattern in ("templates/**/*.html", "apps/**/templates/**/*.html", "apps/**/*.py", "static/**/*.js"):
            for path in root.glob(pattern):
                if "/tests" in str(path) or path.name.startswith("test") or "training/content.py" in str(path):
                    continue
                try:
                    texts.append(path.read_text(errors="ignore"))
                except OSError:
                    pass
        cls.source = html.unescape("\n".join(texts))
        cls.static = root / "static" / "training"

    def _found(self, target):
        import re
        if target.startswith("text:"):
            return target[5:].strip() in self.source
        names = re.findall(r"\[name=([\w-]+)\]", target)
        classes = re.findall(r"\.([\w-]+)", target)
        attrs = re.findall(r"\[([\w-]+)\]", target)
        if names:
            return all(re.search(rf"""name=["']?{n}\b|["']{n}["']""", self.source) for n in names)
        if classes:
            return all(c in self.source for c in classes)
        if attrs:
            return all(a in self.source for a in attrs)
        return True

    def test_every_guide_step_points_at_something_real(self):
        from django.urls import Resolver404, resolve
        from .content import GUIDES
        problems = []
        for guide in GUIDES:
            for number, step in enumerate(guide["steps"], 1):
                where = f'{guide["title"]} → step {number} ({step["title"]})'
                if step.get("page"):
                    try:
                        resolve(step["page"].split("?")[0])
                    except Resolver404:
                        problems.append(f"{where}: page {step['page']} doesn't exist")
                if step.get("image") and not (self.static / step["image"]).exists():
                    problems.append(f"{where}: screenshot {step['image']} is missing")
                options = [t.strip() for t in step.get("target", "").split("||") if t.strip()]
                if options and not any(self._found(t) for t in options):
                    problems.append(f"{where}: can't find {step['target']!r} anywhere in the app")
        self.assertEqual(problems, [], "Guides out of date:\n" + "\n".join(problems))


@override_settings(SIGN_IN_MESSAGES_ENABLED=True)
class SignInMessageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        role_configuration(apply=True)
        User = get_user_model()
        cls.admin = User.objects.create_superuser("msg-admin", "ma@example.test", "x-test-only-Pw1!")
        cls.staff = User.objects.create_user("prompt-staff", password="x-test-only-Pw1!", is_staff=True)
        cls.staff.groups.add(Group.objects.get(name=ROLE_GROUPS["event_staff"]))
        cls.recruiter = User.objects.create_user("msg-recruiter", password="x-test-only-Pw1!", is_staff=True)
        cls.recruiter.groups.add(Group.objects.get(name=ROLE_GROUPS["recruiter"]))

    def sign_in(self, name):
        self.client.logout()
        self.assertTrue(self.client.login(username=name, password="x-test-only-Pw1!"))

    def test_training_message_after_sign_in_until_answered(self):
        self.sign_in("prompt-staff")
        self.assertContains(self.client.get(reverse("my:schedule")), "Learn the app, step by step")
        from .models import Announcement
        item = Announcement.objects.get(button_url="/my/training/")
        self.client.post(reverse("training:announcement-answer", args=[item.pk]), {"answer": "later", "next": "/my/schedule/"})
        self.assertNotContains(self.client.get(reverse("my:schedule")), "Learn the app, step by step")
        self.sign_in("prompt-staff")
        self.assertContains(self.client.get(reverse("my:schedule")), "Learn the app, step by step")
        response = self.client.post(reverse("training:announcement-answer", args=[item.pk]), {"answer": "go"})
        self.assertRedirects(response, reverse("training:mine"))
        self.sign_in("prompt-staff")
        self.assertNotContains(self.client.get(reverse("my:schedule")), "Learn the app, step by step")

    def test_admin_sends_a_message_to_one_account_type(self):
        from .models import Announcement
        Announcement.objects.all().delete()
        self.sign_in("msg-admin")
        self.assertContains(self.client.get(reverse("training:announcements")), "+ New message")
        response = self.client.post(reverse("training:announcement-new"), {
            "title": "SYNTHETIC New check-in screen", "body": "Check in from the TODAY card.", "audiences": ["event_staff"],
            "button_label": "", "button_url": "", "starts_on": "", "ends_on": "", "active": "on"})
        self.assertEqual(response.status_code, 302)
        self.sign_in("msg-recruiter")
        self.assertNotContains(self.client.get(reverse("my:schedule")), "SYNTHETIC New check-in screen")
        self.sign_in("prompt-staff")
        page = self.client.get(reverse("my:schedule"))
        self.assertContains(page, "SYNTHETIC New check-in screen")
        self.assertContains(page, "Got it")
        item = Announcement.objects.get(title="SYNTHETIC New check-in screen")
        self.client.post(reverse("training:announcement-answer", args=[item.pk]), {"answer": "ok", "next": "/my/schedule/"})
        self.assertEqual(item.seen.count(), 1)
        self.assertNotContains(self.client.get(reverse("my:schedule")), "SYNTHETIC New check-in screen")

    def test_unsafe_button_links_are_refused_and_only_admins_manage(self):
        self.sign_in("msg-admin")
        response = self.client.post(reverse("training:announcement-new"), {
            "title": "x", "body": "y", "audiences": ["event_staff"], "button_label": "Go", "button_url": "javascript:alert(1)",
            "active": "on"})
        self.assertEqual(response.status_code, 200)
        self.sign_in("msg-recruiter")
        self.assertEqual(self.client.get(reverse("training:announcements")).status_code, 403)


class HandbookTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        TrainingTests.setUpTestData.__func__(cls)
    def test_each_role_sees_only_its_sections(self):
        self.client.force_login(self.staff, backend=BACKEND)  # event staff
        page = self.client.get(reverse("training:handbook"))
        self.assertContains(page, "Working an event")
        self.assertNotContains(page, 'id="payroll"')
        self.assertNotContains(page, 'id="positions-and-hires"')
        self.client.force_login(self.recruiter, backend=BACKEND)
        page = self.client.get(reverse("training:handbook"))
        self.assertContains(page, "Positions, recruiting and hires")
        self.assertNotContains(page, 'id="billing"')
        self.assertNotContains(page, 'id="admin-setup"')
        self.client.force_login(self.admin, backend=BACKEND)
        page = self.client.get(reverse("training:handbook"))
        for title in ("Payroll", "Billing", "Admin and setup", "Working an event"):
            self.assertContains(page, title)
        self.assertContains(self.client.get("/help/"), ">Handbook</a>")

    def test_admin_edits_a_section_and_text_is_escaped(self):
        from apps.training.models import HandbookSection
        self.client.force_login(self.admin, backend=BACKEND)
        section = HandbookSection.objects.get(slug="payroll")
        self.client.post(reverse("training:section-edit", args=["payroll"]), {
            "title": "Payroll", "summary": "x", "audiences": ["admin", "manager", "event_staff"],
            "body": "1. **Check** days\n<script>bad()</script>", "position": 230, "published": "on"})
        section.refresh_from_db()
        self.assertIn("event_staff", section.audiences)
        self.client.force_login(self.staff, backend=BACKEND)
        page = self.client.get(reverse("training:handbook"))
        self.assertContains(page, "<strong>Check</strong>")
        self.assertNotContains(page, "<script>bad()")

    def test_only_admins_edit_and_only_staff_read(self):
        self.client.force_login(self.recruiter, backend=BACKEND)
        self.assertEqual(self.client.get(reverse("training:section-edit", args=["payroll"])).status_code, 403)

    def test_handbook_links_only_point_to_real_guides(self):
        from apps.training.handbook_content import HANDBOOK
        slugs = set(Guide.objects.values_list("slug", flat=True))
        for section in HANDBOOK:
            self.assertFalse(set(section["guides"]) - slugs, section["slug"])


class AskForHelpTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        TrainingTests.setUpTestData.__func__(cls)

    def participant_login(self):
        from django.utils import timezone as tz
        from apps.participants.models import Participant, ParticipantAccount
        user = get_user_model().objects.create_user("synthetic-asker")
        person = Participant.objects.create(first_name="SYNTHETIC", last_name="Asker")
        ParticipantAccount.objects.create(user=user, participant=person, login_email="asker@example.test", status="active", email_verified_at=tz.now())
        self.client.force_login(user, backend="apps.participants.auth.ParticipantAuthenticationBackend")
        return person

    def test_participant_asks_and_recruiting_lead_is_reminded_and_staff_handle_it(self):
        from apps.training.models import HelpRequest
        from apps.reminders import sources
        from django.utils import timezone as tz
        person = self.participant_login()
        page = self.client.get(reverse("participants:portal-help"))
        self.assertContains(page, "Ask for help")
        sent = self.client.post(reverse("training:ask"), {"message": "How do I sign up for an event?", "page": "/participants/portal/events/",
                                                          "back": "/participants/portal/help/"})
        self.assertRedirects(sent, "/participants/portal/help/?asked=1", fetch_redirect_response=False)
        item = HelpRequest.objects.get()
        self.assertEqual((item.sent_from, item.participant_id), ("participant", person.pk))
        found = list(sources.help_requests(tz.localdate(), tz.now()))
        self.assertEqual(len(found), 1)
        self.assertIn("How do I sign up", found[0].line)
        # A recruiter sees it and marks it handled; then the reminder stops.
        self.client.force_login(self.recruiter, backend=BACKEND)
        self.assertContains(self.client.get("/help/"), "Questions<span class=\"hn-count\">1</span>")
        self.assertContains(self.client.get(reverse("training:help-requests")), "How do I sign up for an event?")
        self.client.post(reverse("training:help-request-handled", args=[item.pk]))
        item.refresh_from_db(); self.assertIsNotNone(item.handled_at)
        self.assertEqual(list(sources.help_requests(tz.localdate(), tz.now())), [])

    def test_event_staff_cannot_see_questions_and_outside_links_are_ignored(self):
        self.client.force_login(self.staff, backend=BACKEND)
        self.assertEqual(self.client.get(reverse("training:help-requests")).status_code, 403)
        sent = self.client.post(reverse("training:ask"), {"message": "Where is my schedule?", "back": "https://evil.example/"})
        self.assertRedirects(sent, "/?asked=1", fetch_redirect_response=False)

    def test_customers_and_participants_get_a_welcome_message(self):
        from apps.training.models import Announcement
        self.assertTrue(Announcement.objects.filter(audiences=["customer"], button_url="/customer/workspace/help/").exists())
        self.assertTrue(Announcement.objects.filter(audiences=["participant"], button_url="/participants/portal/help/").exists())


@override_settings(PAGE_HELP_ENABLED=True)
class PageHelpLinkTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        TrainingTests.setUpTestData.__func__(cls)

    def setUp(self):
        from apps.training import page_help
        page_help._INDEX["at"] = 0.0

    def test_staff_page_links_to_its_guide_for_the_right_role(self):
        self.client.force_login(self.recruiter, backend=BACKEND)
        page = self.client.get("/participants/")
        self.assertContains(page, "Help with this page")
        self.assertContains(page, "/my/training/find-a-participant/")
        self.assertNotContains(self.client.get("/help/"), "Help with this page")

    def test_participant_page_links_to_the_portal_guide(self):
        AskForHelpTests.participant_login(self)
        page = self.client.get(reverse("participants:portal-jobs"))
        self.assertContains(page, reverse("participants:portal-help-guide", args=["participant-jobs"]))


class ParticipantJourneyTests(TestCase):
    def test_section_renders_with_diagram(self):
        from apps.training.handbook import render
        from apps.training.handbook_content import HANDBOOK
        section = next(d for d in HANDBOOK if d["slug"] == "participant-journey")
        html = str(render(section["body"]))
        self.assertIn("<svg", html)
        self.assertIn("Finish-your-sign-up email", html)
        self.assertNotIn("[[diagram", html)

    def test_unknown_diagram_name_stays_plain_text(self):
        from apps.training.handbook import render
        self.assertNotIn("<svg", str(render("[[diagram:nope]]")))


class HelpTabsSearchFeedbackTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.staff = User.objects.create_user(username="help-staff", password="x-test-only", is_staff=True, first_name="Sam")
        self.boss = User.objects.create_superuser(username="help-boss", password="x-test-only", email="b@example.test")

    def login(self, user):
        self.client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")

    def test_tabs_on_every_help_page(self):
        self.login(self.boss)
        for name in ("security:help", "security:help-basics", "training:handbook", "training:feedback", "training:help-requests", "security:help-search"):
            page = self.client.get(reverse(name))
            self.assertEqual(page.status_code, 200, name)
            for tab in ("Guides", "Handbook", "Quick answers", "Feedback", 'name="q"'):
                self.assertContains(page, tab, msg_prefix=name)

    def test_quick_answers_moved_off_guides_page(self):
        self.login(self.staff)
        self.assertNotContains(self.client.get(reverse("security:help")), "Signing in</h3>")
        self.assertContains(self.client.get(reverse("security:help-basics")), "Signing in</h3>")

    def test_search_finds_quick_answers_and_handbook(self):
        from apps.training.models import HandbookSection
        HandbookSection.objects.update_or_create(slug="t-search", defaults={"title": "Mileage rules", "body": "How **mileage** is paid.",
                                                                            "audiences": ["admin"], "published": True})
        self.login(self.boss)
        page = self.client.get(reverse("security:help-search"), {"q": "mileage"})
        self.assertContains(page, "Mileage rules")
        self.assertContains(page, "Quick answer")
        self.assertContains(page, "<mark>")
        self.assertContains(self.client.get(reverse("security:help-search"), {"q": "zzzznotthere"}), "Nothing found")

    def test_feedback_sent_reviewed_and_answered(self):
        from apps.training.models import Feedback
        self.login(self.staff)
        self.client.post(reverse("training:feedback"), {"kind": "problem", "message": "Payroll page is slow", "page": "Payroll"})
        row = Feedback.objects.get()
        self.assertEqual(row.name, "Sam")
        page = self.client.get(reverse("training:feedback"))
        self.assertNotContains(page, "Feedback from staff")
        self.assertEqual(self.client.post(reverse("training:feedback-done", args=[row.pk])).status_code, 403)
        self.login(self.boss)
        self.assertContains(self.client.get(reverse("training:feedback")), "Payroll page is slow")
        self.client.post(reverse("training:feedback-done", args=[row.pk]), {"response": "Sped it up"})
        self.login(self.staff)
        self.assertContains(self.client.get(reverse("training:feedback")), "Sped it up")
