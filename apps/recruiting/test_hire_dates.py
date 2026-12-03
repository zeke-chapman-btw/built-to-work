"""Hire date (required) and start date (optional) when someone is marked hired."""
import importlib
from datetime import date, timedelta

from django.apps import apps as django_apps
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.participants.workspace_models import ParticipantWorkExperience
from . import workflow
from .models import CandidateOpportunity
from .test_workflow import WorkflowFixtures
from .workflow_forms import StageChangeForm


class HireDateTests(WorkflowFixtures, TestCase):
    def setUp(self):
        self.workflow_setup()

    def hire(self, row, **dates):
        return workflow.transition(actor=self.admin, candidate_id=row.pk, stage_key='hired', expected_revision=row.revision,
                                   why='SYNTHETIC hired', confirm_hired=True, **dates)

    def test_hire_keeps_hire_and_start_dates_and_adds_work_history(self):
        hired_on = timezone.localdate() - timedelta(days=3)
        row = self.hire(self.select(), hired_on=hired_on, start_on=hired_on + timedelta(days=7))
        row.refresh_from_db()
        self.assertEqual(row.hired_on, hired_on)
        self.assertEqual(row.start_on, hired_on + timedelta(days=7))
        job = ParticipantWorkExperience.objects.get(participant_id=row.participant_id, source='placement')
        self.assertEqual(job.started_on, hired_on + timedelta(days=7))

    def test_hire_without_a_date_uses_today_and_future_dates_are_refused(self):
        row = self.select()
        with self.assertRaises(ValidationError):
            self.hire(row, hired_on=timezone.localdate() + timedelta(days=10))
        row = self.hire(CandidateOpportunity.objects.get(pk=row.pk))
        self.assertEqual(row.hired_on, timezone.localdate())

    def test_stage_form_requires_a_hire_date_only_for_hired(self):
        form = StageChangeForm({'expected_revision': 1, 'stage': 'hired', 'confirm_hired': 'on', 'reason': 'x'})
        self.assertFalse(form.is_valid())
        self.assertIn('hired_on', form.errors)
        form = StageChangeForm({'expected_revision': 1, 'stage': 'interview', 'reason': 'x'})
        self.assertTrue(form.is_valid(), form.errors)

    def test_dates_can_be_fixed_later_and_counts_use_the_hire_date(self):
        row = self.hire(self.select())
        last_month = timezone.localdate().replace(day=1) - timedelta(days=3)
        row = workflow.set_hire_dates(actor=self.admin, candidate_id=row.pk, expected_revision=row.revision,
                                      hired_on=last_month, start_on=None, why='SYNTHETIC fix date')
        self.assertEqual(row.hired_on, last_month)
        # A later unrelated change doesn't move the hire into this month.
        CandidateOpportunity.objects.filter(pk=row.pk).update(updated_at=timezone.now())
        from .workflow_views import _overview_extras
        from .models import RecruitingOpportunity
        numbers = _overview_extras(RecruitingOpportunity.objects.all(), CandidateOpportunity.objects.all())
        self.assertEqual(numbers['hired_month'], 0)
        self.assertEqual(numbers['hired_last_month'], 1)

    def test_candidate_page_shows_dates_and_edit(self):
        row = self.hire(self.select(), hired_on=date(2026, 11, 20), start_on=date(2026, 12, 1))
        self.client.force_login(self.admin, backend='django.contrib.auth.backends.ModelBackend')
        url = reverse('recruiting:candidate-detail', args=[row.pk])
        page = self.client.get(url).content.decode()
        self.assertIn('Nov 20, 2026', page)
        self.assertIn('Starts Dec 1, 2026', page)
        self.assertEqual(self.client.get(url + '?edit=dates').status_code, 200)

    def test_existing_hires_get_a_hire_date(self):
        row = self.hire(self.select())
        CandidateOpportunity.objects.filter(pk=row.pk).update(hired_on=None)
        step = importlib.import_module('apps.recruiting.migrations.0011_hire_and_start_dates')
        step.fill_hire_dates(django_apps, None)
        self.assertEqual(CandidateOpportunity.objects.get(pk=row.pk).hired_on, timezone.localdate())
