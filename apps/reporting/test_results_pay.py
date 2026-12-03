from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.roles import ROLE_GROUPS, role_configuration
from apps.crm.models import Interaction
from apps.messaging.models import CultureIndexResult
from apps.participants import assignments
from apps.participants.assignment_models import ParticipantAssignment
from apps.participants.models import Participant
from apps.staffing.models import StaffProfile

from . import results_pay
from .models import PayrollPeriod, ResultsPayLine
from .payroll import compile_data

BACKEND = "django.contrib.auth.backends.ModelBackend"


class ResultsPayTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        role_configuration(apply=True)
        User = get_user_model()
        cls.jason = User.objects.create_user("pay-manager", password="x-test-only", is_staff=True)
        cls.jason.groups.add(Group.objects.get(name=ROLE_GROUPS["manager"]))
        cls.intern = User.objects.create_user("pay-intern", password="x-test-only", is_staff=True)
        cls.intern.groups.add(Group.objects.get(name=ROLE_GROUPS["recruiter"]))
        cls.profile = StaffProfile.objects.create(first_name="Sam", last_name="Intern", user=cls.intern)
        cls.people = [Participant.objects.create(first_name=f"P{i}", last_name="Pay", contact_email=f"p{i}@example.test") for i in range(3)]

    def setUp(self):
        today = timezone.localdate()
        self.monday = today - timedelta(days=today.weekday() + 7)
        self.when = timezone.make_aware(timezone.datetime.combine(self.monday + timedelta(days=2), timezone.datetime.min.time())) + timedelta(hours=12)
        assignments.assign(actor=self.jason, participant_ids=[p.pk for p in self.people], assignee=self.intern)
        ParticipantAssignment.objects.update(assigned_at=self.when - timedelta(days=3), last_activity_at=timezone.now())
        for i, person in enumerate(self.people):
            Interaction.objects.create(audience="btw", participant=person, created_by=self.intern, activity_type="email", direction="outbound",
                summary="Culture Index survey", notes="Please take the Culture Index survey.", occurred_at=self.when - timedelta(hours=2),
                source="provider", provider="gmail", external_reference=f"ref-{i}", delivery_status="sent", payload_fingerprint="x")
            CultureIndexResult.objects.create(survey_id=f"s-{i}", participant=person, email=person.contact_email, taken_at=self.when)

    def set_rates(self):
        results_pay.set_rates(actor=self.jason, values={"culture_index": Decimal("7.50"), "resume": Decimal("5"), "certification": Decimal("10")})

    def test_rates_must_be_set_before_approving(self):
        with self.assertRaisesMessage(ValidationError, "Set a pay rate"):
            results_pay.approve_week(actor=self.jason, user=self.intern, monday=self.monday)

    def test_approved_results_become_payroll_lines(self):
        self.set_rates()
        removed = f"culture_index:{self.people[2].pk}"
        approval = results_pay.approve_week(actor=self.jason, user=self.intern, monday=self.monday, removed_keys=[removed])
        self.assertEqual(approval.lines.count(), 2)
        data, _ = compile_data(self.monday)
        mine = [r for r in data["rows"] if r["source_kind"] == "result"]
        self.assertEqual(len(mine), 2)
        self.assertEqual(sum(Decimal(r["total"]) for r in mine), Decimal("15.00"))
        self.assertEqual(mine[0]["staff_id"], str(self.profile.pk))

    def test_a_result_is_paid_once(self):
        self.set_rates()
        approval = results_pay.approve_week(actor=self.jason, user=self.intern, monday=self.monday)
        with self.assertRaisesMessage(ValidationError, "already approved"):
            results_pay.approve_week(actor=self.jason, user=self.intern, monday=self.monday)
        results_pay.undo_week(actor=self.jason, approval=approval)
        self.assertFalse(ResultsPayLine.objects.filter(is_active=True).exists())
        again = results_pay.approve_week(actor=self.jason, user=self.intern, monday=self.monday)
        self.assertEqual(again.lines.filter(is_active=True).count(), 3)

    def test_current_week_and_approved_payroll_are_locked(self):
        self.set_rates()
        today = timezone.localdate()
        with self.assertRaisesMessage(ValidationError, "after it ends"):
            results_pay.approve_week(actor=self.jason, user=self.intern, monday=today - timedelta(days=today.weekday()))
        approval = results_pay.approve_week(actor=self.jason, user=self.intern, monday=self.monday)
        PayrollPeriod.objects.create(starts_on=self.monday, state="approved")
        with self.assertRaisesMessage(ValidationError, "Reopen it"):
            results_pay.undo_week(actor=self.jason, approval=approval)

    def test_only_managers_open_the_approval_page(self):
        self.client.force_login(self.intern, backend=BACKEND)
        self.assertEqual(self.client.get(reverse("reporting:results-pay")).status_code, 403)
        self.client.force_login(self.jason, backend=BACKEND)
        page = self.client.get(reverse("reporting:results-pay") + f"?staff={self.intern.pk}&week={self.monday.isoformat()}")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Culture Index completed")
        self.set_rates()
        response = self.client.post(reverse("reporting:results-pay") + f"?staff={self.intern.pk}&week={self.monday.isoformat()}",
                                    {"action": "approve", "remove": [f"culture_index:{self.people[0].pk}"]})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ResultsPayLine.objects.filter(is_active=True).count(), 2)

    def test_managers_are_tracked_not_paid(self):
        self.set_rates()
        with self.assertRaisesMessage(ValidationError, "Only recruiters"):
            results_pay.approve_week(actor=self.jason, user=self.jason, monday=self.monday)
