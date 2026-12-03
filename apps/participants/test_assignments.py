from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.roles import ROLE_GROUPS, role_configuration
from apps.staffing.models import StaffProfile

from . import assignments
from .assignment_models import ParticipantAssignment
from .models import Participant, ParticipantCareerProfile
from .participant_document_models import ParticipantDocument, ParticipantDocumentCategory
from .verification_models import ParticipantVerificationRecord

BACKEND = "django.contrib.auth.backends.ModelBackend"


@override_settings(PRIVATE_DOCUMENT_ROOT="/tmp/btw-test-assignment-documents")
class AssignmentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        role_configuration(apply=True)
        User = get_user_model()
        cls.manager = User.objects.create_user("assign-manager", password="x-test-only", is_staff=True)
        cls.manager.groups.add(Group.objects.get(name=ROLE_GROUPS["manager"]))
        cls.intern = User.objects.create_user("assign-intern", password="x-test-only", is_staff=True)
        cls.intern.groups.add(Group.objects.get(name=ROLE_GROUPS["recruiter"]))
        cls.intern_profile = StaffProfile.objects.create(first_name="Sam", last_name="Intern", user=cls.intern)
        cls.other = User.objects.create_user("assign-recruiter", password="x-test-only", is_staff=True)
        cls.other.groups.add(Group.objects.get(name=ROLE_GROUPS["recruiter"]))
        StaffProfile.objects.create(first_name="Riley", last_name="Recruiter", user=cls.other)
        cls.ann = Participant.objects.create(first_name="Ann", last_name="Assigned", contact_phone="7065550101")
        cls.bob = Participant.objects.create(first_name="Bob", last_name="Unassigned", contact_phone="7065550102")
        for person in (cls.ann, cls.bob):
            ParticipantCareerProfile.objects.create(participant=person)

    def card_url(self, person, card="skills"):
        return reverse("participants:profile-card-edit", args=[person.pk, card])

    def save_skills(self, person, text):
        page = self.client.get(self.card_url(person))
        self.assertEqual(page.status_code, 200)
        return self.client.post(self.card_url(person), {"revision": page.context["form"].initial["revision"],
                                                        "skills_interests": text, "years_of_experience": ""})

    def test_recruiter_edits_only_assigned_people(self):
        self.client.force_login(self.intern, backend=BACKEND)
        self.assertEqual(self.client.get(self.card_url(self.ann)).status_code, 403)
        assignments.assign(actor=self.manager, participant_ids=[self.ann.pk], assignee=self.intern)
        response = self.save_skills(self.ann, "Forklift, welding")
        self.assertIn(response.status_code, (200, 302))
        self.ann.career_profile.refresh_from_db()
        self.assertEqual(self.ann.career_profile.skills_interests, "Forklift, welding")
        self.assertEqual(self.client.get(self.card_url(self.bob)).status_code, 403)
        # The grant is per request: the search page doesn't make them an editor.
        self.assertFalse(self.client.get(reverse("participants:staff-directory")).context["can_edit_profile"])

    def test_profile_shows_edit_button_only_for_assigned(self):
        assignments.assign(actor=self.manager, participant_ids=[self.ann.pk], assignee=self.intern)
        self.client.force_login(self.intern, backend=BACKEND)
        mine = self.client.get(reverse("participants:staff-profile", args=[self.ann.pk]))
        self.assertTrue(mine.context["can_edit_profile"])
        self.assertContains(mine, "Assigned to you")
        theirs = self.client.get(reverse("participants:staff-profile", args=[self.bob.pk]))
        self.assertFalse(theirs.context["can_edit_profile"])

    def test_edit_everyone_setting(self):
        self.intern_profile.edit_all_participants = True
        self.intern_profile.save()
        self.client.force_login(self.intern, backend=BACKEND)
        self.assertIn(self.save_skills(self.bob, "Carpentry").status_code, (200, 302))

    def test_saving_restarts_the_30_days(self):
        assignments.assign(actor=self.manager, participant_ids=[self.ann.pk], assignee=self.intern)
        old = timezone.now() - timedelta(days=20)
        ParticipantAssignment.objects.update(last_activity_at=old)
        self.client.force_login(self.intern, backend=BACKEND)
        self.save_skills(self.ann, "Driving")
        self.assertGreater(ParticipantAssignment.objects.get().last_activity_at, old + timedelta(days=19))

    def test_other_staff_activity_does_not_restart_the_clock(self):
        assignments.assign(actor=self.manager, participant_ids=[self.ann.pk], assignee=self.intern)
        old = timezone.now() - timedelta(days=20)
        ParticipantAssignment.objects.update(last_activity_at=old)
        self.assertEqual(assignments.touch(self.other, self.ann.pk), 0)
        self.assertEqual(ParticipantAssignment.objects.get().last_activity_at, old)

    def test_expires_after_30_days_without_activity(self):
        assignments.assign(actor=self.manager, participant_ids=[self.ann.pk], assignee=self.intern)
        ParticipantAssignment.objects.update(last_activity_at=timezone.now() - timedelta(days=31))
        self.assertIsNone(assignments.current_for(self.ann.pk))
        self.client.force_login(self.intern, backend=BACKEND)
        self.assertEqual(self.client.get(self.card_url(self.ann)).status_code, 403)
        done, skipped = assignments.assign(actor=self.manager, participant_ids=[self.ann.pk], assignee=self.other)
        self.assertEqual((done, skipped), (1, 0))
        expired = ParticipantAssignment.objects.get(assigned_to=self.intern)
        self.assertEqual(expired.end_reason, "expired")

    def test_no_double_assignment_without_take_over(self):
        assignments.assign(actor=self.manager, participant_ids=[self.ann.pk], assignee=self.intern)
        self.assertEqual(assignments.assign(actor=self.manager, participant_ids=[self.ann.pk], assignee=self.other), (0, 1))
        self.assertEqual(assignments.current_for(self.ann.pk).assigned_to, self.intern)
        self.assertEqual(assignments.assign(actor=self.manager, participant_ids=[self.ann.pk], assignee=self.other, take_over=True), (1, 0))
        self.assertEqual(assignments.current_for(self.ann.pk).assigned_to, self.other)
        self.assertEqual(ParticipantAssignment.objects.filter(ended_at__isnull=True).count(), 1)

    def test_recruiters_cannot_assign(self):
        self.client.force_login(self.intern, backend=BACKEND)
        self.assertEqual(self.client.get(reverse("recruiting:calls-assign")).status_code, 403)
        self.assertEqual(self.client.get(reverse("participants:person-assignment", args=[self.ann.pk])).status_code, 403)

    def test_manager_assigns_from_recruiting_and_releases(self):
        self.client.force_login(self.manager, backend=BACKEND)
        page = self.client.get(reverse("recruiting:calls-assign"))
        self.assertContains(page, "Ann Assigned")
        # Tick one person.
        response = self.client.post(reverse("recruiting:calls-assign"), {"people": [str(self.ann.pk)], "assignee": str(self.intern.pk), "action": "assign"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(assignments.current_for(self.ann.pk).assigned_to, self.intern)
        self.assertIsNone(assignments.current_for(self.bob.pk))
        # Everyone matching a search ("unassigned" is the default view, so Ann isn't included).
        url = reverse("recruiting:calls-assign") + "?q=Unassigned"
        self.client.post(url, {"scope": "all", "assignee": str(self.other.pk), "action": "assign"})
        self.assertEqual(assignments.current_for(self.bob.pk).assigned_to, self.other)
        listing = self.client.get(reverse("participants:staff-directory"))
        self.assertContains(listing, "Assigned · Sam Intern")
        self.client.post(reverse("recruiting:calls-assign") + "?assigned=any", {"people": [str(self.bob.pk)], "action": "release"})
        self.assertIsNone(assignments.current_for(self.bob.pk))
        release = self.client.post(reverse("participants:person-assignment", args=[self.ann.pk]), {"assignee": ""})
        self.assertEqual(release.status_code, 302)
        self.assertIsNone(assignments.current_for(self.ann.pk))

    def test_assigned_upload_waits_for_a_manager_to_confirm(self):
        category, _ = ParticipantDocumentCategory.objects.get_or_create(slug="certification", defaults={"name": "Certification"})
        assignments.assign(actor=self.manager, participant_ids=[self.ann.pk], assignee=self.intern)
        self.client.force_login(self.intern, backend=BACKEND)
        response = self.client.post(reverse("participants:staff-participant-documents", args=[self.ann.pk]), {
            "category": category.pk, "file": SimpleUploadedFile("cert.pdf", b"%PDF-1.4 fixture", content_type="application/pdf")})
        self.assertIn(response.status_code, (200, 302))
        document = ParticipantDocument.objects.get(participant=self.ann)
        self.assertEqual(document.uploaded_by, self.intern)
        self.assertFalse(ParticipantVerificationRecord.objects.filter(document=document).exists())

    def test_manager_turns_edit_everyone_on(self):
        self.client.force_login(self.manager, backend=BACKEND)
        page = self.client.get(reverse("staffing:profile", args=[self.intern_profile.pk]))
        self.assertContains(page, "Edit every participant")
        self.client.post(reverse("staffing:roster-action", args=[self.intern_profile.pk, "edit-all"]),
                         {"enabled": "1", "revision": self.intern_profile.updated_at.isoformat()})
        self.intern_profile.refresh_from_db()
        self.assertTrue(self.intern_profile.edit_all_participants)
