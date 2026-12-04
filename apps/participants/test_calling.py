import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.roles import ROLE_GROUPS, role_configuration
from apps.crm.models import Interaction
from apps.messaging.models import CultureIndexResult
from apps.staffing.models import StaffProfile

from . import assignments, calling
from .assignment_models import ParticipantWorkLog
from .models import Participant, ParticipantCareerProfile
from .participant_document_models import ParticipantDocumentCategory
from .qualification_models import ParticipantQualification
from .verification_models import ParticipantVerificationRecord

BACKEND = "django.contrib.auth.backends.ModelBackend"


@override_settings(PRIVATE_DOCUMENT_ROOT="/tmp/btw-test-calling-documents")
class CallingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        role_configuration(apply=True)
        User = get_user_model()
        cls.manager = User.objects.create_user("calls-manager", password="x-test-only", is_staff=True)
        cls.manager.groups.add(Group.objects.get(name=ROLE_GROUPS["manager"]))
        cls.intern = User.objects.create_user("calls-intern", password="x-test-only", is_staff=True)
        cls.intern.groups.add(Group.objects.get(name=ROLE_GROUPS["recruiter"]))
        StaffProfile.objects.create(first_name="Sam", last_name="Intern", user=cls.intern)
        cls.other = User.objects.create_user("calls-recruiter", password="x-test-only", is_staff=True)
        cls.other.groups.add(Group.objects.get(name=ROLE_GROUPS["recruiter"]))
        cls.event_staff = User.objects.create_user("calls-event", password="x-test-only", is_staff=True)
        cls.event_staff.groups.add(Group.objects.get(name=ROLE_GROUPS["event_staff"]))
        cls.ann = Participant.objects.create(first_name="Ann", last_name="Caller", contact_phone="7065550111", contact_email="ann@example.test")
        cls.bob = Participant.objects.create(first_name="Bob", last_name="Caller", contact_phone="7065550112")
        for person in (cls.ann, cls.bob):
            ParticipantCareerProfile.objects.create(participant=person)

    def setUp(self):
        assignments.assign(actor=self.manager, participant_ids=[self.ann.pk, self.bob.pk], assignee=self.intern)

    def log_call(self, person, outcome, **extra):
        return self.client.post(reverse("participants:quick-call", args=[person.pk]),
                                {"outcome": outcome, "operation_id": str(uuid.uuid4()), **extra})

    def test_my_calls_lists_assigned_people_and_call_backs_first(self):
        self.client.force_login(self.intern, backend=BACKEND)
        self.assertEqual(self.log_call(self.bob, "call_back", call_back_on=timezone.localdate().isoformat()).status_code, 302)
        page = self.client.get(reverse("recruiting:calls"))
        self.assertEqual(page.status_code, 200)
        rows = list(page.context["page_obj"])
        self.assertEqual([r["person"] for r in rows], [self.bob, self.ann])
        self.assertTrue(rows[0]["due"])
        self.assertContains(page, "Call back today")
        self.assertContains(page, "Not contacted yet")

    def test_quick_call_records_a_touchpoint_and_restarts_the_clock(self):
        old = timezone.now() - timedelta(days=10)
        from .assignment_models import ParticipantAssignment
        ParticipantAssignment.objects.filter(participant=self.ann).update(last_activity_at=old)
        self.client.force_login(self.intern, backend=BACKEND)
        self.log_call(self.ann, "no_answer")
        self.log_call(self.ann, "talked", note="Wants welding work")
        kinds = list(Interaction.objects.filter(participant=self.ann).order_by("created_at").values_list("activity_type", "outcome"))
        self.assertEqual(kinds, [("attempt", "No answer"), ("conversation", "Talked")])
        self.assertGreater(ParticipantAssignment.objects.get(participant=self.ann, ended_at__isnull=True).last_activity_at, old + timedelta(days=9))

    def test_call_back_needs_a_date(self):
        self.client.force_login(self.intern, backend=BACKEND)
        response = self.log_call(self.ann, "call_back")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Interaction.objects.exists())

    def test_people_who_dont_work_people_cant_open_my_calls(self):
        self.client.force_login(self.event_staff, backend=BACKEND)
        self.assertIn(self.client.get(reverse("recruiting:calls")).status_code, (302, 403))

    def test_only_managers_see_someone_elses_list_and_scorecard(self):
        self.client.force_login(self.other, backend=BACKEND)
        self.assertEqual(self.client.get(reverse("recruiting:calls") + f"?staff={self.intern.pk}").status_code, 403)
        self.assertEqual(self.client.get(reverse("recruiting:calls-scorecard") + f"?staff={self.intern.pk}").status_code, 403)
        self.client.force_login(self.manager, backend=BACKEND)
        page = self.client.get(reverse("recruiting:calls") + f"?staff={self.intern.pk}")
        self.assertContains(page, "Sam Intern")
        self.assertEqual(self.client.get(reverse("recruiting:calls-scorecard") + f"?staff={self.intern.pk}").status_code, 200)

    def test_scorecard_counts_activity_and_results(self):
        self.client.force_login(self.intern, backend=BACKEND)
        self.log_call(self.ann, "talked")
        self.log_call(self.bob, "no_answer")
        self.log_call(self.bob, "voicemail")
        # Profile update through a card editor.
        card = reverse("participants:profile-card-edit", args=[self.ann.pk, "skills"])
        revision = self.client.get(card).context["form"].initial["revision"]
        self.client.post(card, {"revision": revision, "skills_interests": "Welding", "years_of_experience": ""})
        self.assertEqual(ParticipantWorkLog.objects.filter(staff=self.intern, kind="profile").count(), 1)
        # Resume uploaded by the intern.
        resume, _ = ParticipantDocumentCategory.objects.get_or_create(slug="resume", defaults={"name": "Resume"})
        self.client.post(reverse("participants:staff-participant-documents", args=[self.ann.pk]), {
            "category": resume.pk, "file": SimpleUploadedFile("resume.pdf", b"%PDF-1.4 fixture", content_type="application/pdf")})
        # Culture Index: the most recent sender of the survey gets the credit.
        now = timezone.now()
        for who, hours in ((self.other, 5), (self.intern, 3)):
            Interaction.objects.create(audience="btw", participant=self.ann, created_by=who, activity_type="email", direction="outbound",
                summary="Culture Index survey", notes="Please take the Culture Index survey.", occurred_at=now - timedelta(hours=hours),
                source="provider", provider="gmail", external_reference=f"ref-{hours}", delivery_status="sent", payload_fingerprint="x")
        CultureIndexResult.objects.create(survey_id="s-1", participant=self.ann, email="ann@example.test", taken_at=now - timedelta(hours=1))
        # Certification confirmed by a manager while assigned.
        qualification = ParticipantQualification.objects.create(participant=self.bob, custom_name="OSHA 10", reported_kind="credential")
        ParticipantVerificationRecord.objects.create(participant=self.bob, qualification=qualification, status="verified",
            method="staff_confirmed", evidence_notes="Checked the card", reviewer=self.manager, reviewed_at=now)
        today = timezone.localdate()
        # The survey emails above are a few hours old; start the range on the day of the oldest one so this
        # also holds when it runs just after midnight (the nightly release runs about 3 AM).
        first = timezone.localtime(now - timedelta(hours=6)).date()
        card = calling.scorecard(self.intern.pk, first, today)
        totals = card["totals"]
        self.assertEqual((totals["calls"], totals["talked"], totals["profiles"]), (2, 1, 1))
        self.assertEqual((totals["culture_index"], totals["resume"], totals["certification"]), (1, 1, 1))
        self.assertEqual(totals["emails"], 1)  # only the intern's own survey email
        other = calling.scorecard(self.other.pk, first, today)["totals"]
        self.assertEqual(other["culture_index"], 0)

    def test_participant_self_upload_counts_for_assigned_staff(self):
        from .participant_document_models import ParticipantDocument
        resume, _ = ParticipantDocumentCategory.objects.get_or_create(slug="resume", defaults={"name": "Resume"})
        ParticipantDocument.objects.create(participant=self.bob, category=resume, original_filename="r.pdf", content_type="application/pdf",
            file_size=10, file=SimpleUploadedFile("r.pdf", b"%PDF-1.4 x"), upload_source="participant")
        today = timezone.localdate()
        self.assertEqual(calling.scorecard(self.intern.pk, today, today)["totals"]["resume"], 1)

    def test_skills_dont_count_as_certifications(self):
        qualification = ParticipantQualification.objects.create(participant=self.bob, custom_name="Welding", reported_kind="skill")
        ParticipantVerificationRecord.objects.create(participant=self.bob, qualification=qualification, status="verified",
            method="staff_confirmed", evidence_notes="Checked the card", reviewer=self.manager, reviewed_at=timezone.now())
        today = timezone.localdate()
        self.assertEqual(calling.scorecard(self.intern.pk, today, today)["totals"]["certification"], 0)

    def test_completeness(self):
        result = calling.completeness(self.ann)
        self.assertEqual(result["percent"], 0)
        self.ann.career_profile.career_interests = "Welding"
        self.ann.career_profile.save()
        self.assertIn("trades", calling.completeness(self.ann)["done"])

    def test_team_page_shows_everyone_to_managers_only(self):
        self.client.force_login(self.intern, backend=BACKEND)
        self.log_call(self.ann, "talked")
        self.assertEqual(self.client.get(reverse("recruiting:calls-team")).status_code, 403)
        self.client.force_login(self.manager, backend=BACKEND)
        self.log_call(self.bob, "no_answer")
        page = self.client.get(reverse("recruiting:calls-team"))
        self.assertEqual(page.status_code, 200)
        rows = {r["user"].pk: r for r in page.context["rows"]}
        self.assertEqual(rows[self.intern.pk]["counts"]["talked"], 1)
        self.assertEqual(rows[self.manager.pk]["counts"]["calls"], 1)
        self.assertTrue(rows[self.intern.pk]["paid"])
        self.assertFalse(rows[self.manager.pk]["paid"])

    def test_scorecard_activity_log_lists_each_action(self):
        self.client.force_login(self.intern, backend=BACKEND)
        self.log_call(self.ann, "talked", note="Wants welding work")
        self.log_call(self.bob, "no_answer")
        card = reverse("participants:profile-card-edit", args=[self.ann.pk, "skills"])
        revision = self.client.get(card).context["form"].initial["revision"]
        self.client.post(card, {"revision": revision, "skills_interests": "Welding", "years_of_experience": ""})
        self.client.force_login(self.manager, backend=BACKEND)
        page = self.client.get(reverse("recruiting:calls-scorecard") + f"?staff={self.intern.pk}")
        labels = [e["label"] for e in page.context["log_page"]]
        self.assertEqual(sorted(labels), ["Call attempt", "Conversation", "Updated profile"])
        self.assertContains(page, "Talked")
        only_talked = self.client.get(reverse("recruiting:calls-scorecard") + f"?staff={self.intern.pk}&show=talked")
        self.assertEqual([e["label"] for e in only_talked.context["log_page"]], ["Conversation"])
