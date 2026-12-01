import io
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import metrics, spend_import
from .models import MarketingSpend, QualificationRules

BACKEND = "django.contrib.auth.backends.ModelBackend"

FACEBOOK_CSV = """Campaign name,Reporting starts,Reporting ends,Amount spent (USD),Results
Welders Dec,2026-11-01,2026-11-30,"1,250.50",40
Electricians,2026-11-01,2026-11-30,300,12
,,,"1,550.50",
"""
GOOGLE_CSV = """Campaign performance report
"November 1, 2026 - November 30, 2026"
Campaign,Day,Cost,Clicks
Trades search,2026-11-03,12.40,8
Trades search,2026-11-04,0,0
Total: Account,,12.40,8
"""


class SpendImportTests(TestCase):
    def test_facebook_export(self):
        rows, problems = spend_import.read(SimpleUploadedFile("fb.csv", FACEBOOK_CSV.encode()))
        self.assertEqual(problems, [])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["channel"], "facebook")
        self.assertEqual(rows[0]["amount"], Decimal("1250.50"))
        self.assertEqual((rows[0]["starts_on"], rows[0]["ends_on"]), (date(2026, 11, 1), date(2026, 11, 30)))
        self.assertEqual(rows[0]["campaign"], "Welders Dec")

    def test_google_export_with_title_lines_and_totals(self):
        rows, problems = spend_import.read(SimpleUploadedFile("google.csv", GOOGLE_CSV.encode()))
        self.assertEqual(len(rows), 1)  # zero-cost day and the total line are skipped
        self.assertEqual((rows[0]["channel"], rows[0]["amount"], rows[0]["starts_on"]), ("google", Decimal("12.40"), date(2026, 11, 3)))

    def test_monthly_rows_cover_the_month_and_bad_files_explain(self):
        rows, _ = spend_import.read(SimpleUploadedFile("m.csv", b"Month,Cost\nNovember 2026,300\n"), "google")
        self.assertEqual((rows[0]["starts_on"], rows[0]["ends_on"]), (date(2026, 11, 1), date(2026, 11, 30)))
        rows, problems = spend_import.read(SimpleUploadedFile("x.csv", b"Name,Thing\nA,B\n"))
        self.assertEqual(rows, [])
        self.assertIn("Couldn't find the columns", problems[0])

    def test_spend_is_shared_out_by_days(self):
        MarketingSpend.objects.create(channel="facebook", starts_on=date(2026, 11, 1), ends_on=date(2026, 11, 30), amount=Decimal("300"))
        self.assertEqual(metrics.spend_between(date(2026, 11, 1), date(2026, 11, 10), "facebook"), Decimal("100.00"))
        self.assertEqual(metrics.spend_between(date(2026, 12, 1), date(2026, 12, 31), "facebook"), Decimal("0.00"))


class PayMathTests(TestCase):
    def test_pay_is_compared_per_hour(self):
        from apps.customers.models import WorkforceNeedRevision
        r = WorkforceNeedRevision(pay_minimum=Decimal("20"), pay_maximum=Decimal("30"), pay_basis="hour")
        self.assertEqual(metrics.hourly(r), 25.0)
        r = WorkforceNeedRevision(pay_minimum=Decimal("52000"), pay_basis="year")
        self.assertEqual(metrics.hourly(r), 25.0)
        r = WorkforceNeedRevision(pay_minimum=Decimal("1000"), pay_basis="week", hours_per_week=Decimal("50"))
        self.assertEqual(metrics.hourly(r), 20.0)
        self.assertIsNone(metrics.hourly(WorkforceNeedRevision(pay_basis="hour")))


class InsightsPageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.admin = User.objects.create_superuser("ins-admin", "ins@example.test", "x-test-only")
        from apps.participants.models import Participant, ParticipantCareerProfile, RegistrationSubmission
        from apps.participants.workspace_models import ParticipantAcquisition
        now = timezone.now()
        cls.people = []
        for i, (interest, trade, ad) in enumerate([("seeking", "Welding", "facebook"), ("open", "Electrical", "google"),
                                                   ("not_seeking", "Welding", "facebook"), ("seeking", "", "")]):
            p = Participant.objects.create(first_name="SYNTHETIC", last_name=f"Insight{i}", date_of_birth=date(1995, 1, 1), life_stage="employed_other")
            ParticipantCareerProfile.objects.create(participant=p, employment_interest=interest, career_interests=trade)
            ParticipantAcquisition.objects.create(participant=p, channel="online", acquired_at=now - timedelta(days=3),
                                                  online_source="Facebook ad" if ad else "", ad_channel=ad)
            cls.people.append(p)
        MarketingSpend.objects.create(channel="facebook", starts_on=timezone.localdate() - timedelta(days=9),
                                      ends_on=timezone.localdate(), amount=Decimal("100"))

    def setUp(self):
        self.client.force_login(self.admin, backend=BACKEND)

    def test_every_view_loads(self):
        for view in ("sources", "hiring", "market", "people"):
            page = self.client.get(reverse("insights:insights") + "?view=" + view)
            self.assertEqual(page.status_code, 200, view)
        self.assertEqual(self.client.get(reverse("insights:market-share")).status_code, 200)
        self.assertEqual(self.client.get(reverse("insights:spend")).status_code, 200)
        self.assertEqual(self.client.get(reverse("insights:rules")).status_code, 200)

    def test_lead_sources_use_the_editable_definition_and_ad_spend(self):
        rules = QualificationRules.current()
        rules.require_intake = False
        rules.save()
        today = timezone.localdate()
        data = metrics.lead_sources(self.admin, today - timedelta(days=30), today)
        online = next(r for r in data["totals"] if r["key"] == "online")
        self.assertEqual(online["people"], 4)
        self.assertEqual(online["qualified"], 2)  # Yes/Maybe and a trade interest
        facebook = next(r for r in data["channels"] if r["key"] == "facebook")
        self.assertEqual((facebook["people"], facebook["qualified"]), (2, 1))
        self.assertEqual(facebook["cost"], Decimal("100.00"))
        self.assertEqual(facebook["per_qualified"], Decimal("100.00"))
        # Counting only "Yes" drops the "Maybe" person.
        rules.interest_values = ["seeking"]
        rules.save()
        data = metrics.lead_sources(self.admin, today - timedelta(days=30), today)
        self.assertEqual(next(r for r in data["totals"] if r["key"] == "online")["qualified"], 1)

    def test_rules_preview_then_save(self):
        url = reverse("insights:rules")
        form = {"require_interest": "on", "interest_values": ["seeking", "open"], "require_trade": "on",
                "simulator_threshold": "50", "simulator_use": "note"}
        page = self.client.post(url, {**form, "action": "preview"})
        self.assertContains(page, "would count as qualified")
        self.assertFalse(QualificationRules.objects.exists())
        self.client.post(url, {**form, "action": "save"})
        saved = QualificationRules.objects.get(pk=1)
        self.assertFalse(saved.require_intake)
        self.assertEqual(saved.updated_by, self.admin)

    def test_spend_upload_and_undo(self):
        self.client.post(reverse("insights:spend"), {"action": "upload", "channel": "",
                                                     "file": SimpleUploadedFile("fb.csv", FACEBOOK_CSV.encode(), content_type="text/csv")})
        self.assertEqual(MarketingSpend.objects.filter(channel="facebook").exclude(upload_batch="").count(), 2)
        batch = MarketingSpend.objects.exclude(upload_batch="").first().upload_batch
        self.client.post(reverse("insights:spend-undo", args=[batch]))
        self.assertFalse(MarketingSpend.objects.exclude(upload_batch="").exists())

    def test_recruiters_and_event_staff_cannot_see_insights(self):
        from django.contrib.auth.models import Group
        from apps.accounts.roles import ROLE_GROUPS, role_configuration
        User = get_user_model()
        user = User.objects.create_user("ins-recruiter", password="x-test-only", is_staff=True)
        self.client.force_login(user, backend=BACKEND)
        self.assertEqual(self.client.get(reverse("insights:insights")).status_code, 403)
        self.assertEqual(self.client.get(reverse("insights:spend")).status_code, 403)


from apps.recruiting.test_employer import EmployerFixtures


class HiringNumbersTests(EmployerFixtures, TestCase):
    def setUp(self):
        self.employer_setup()

    def test_a_confirmed_hire_shows_in_hiring_speed(self):
        from apps.recruiting import employer
        from apps.participants.identity import identity_context
        grant = self.release()
        self.respond(grant, kind="interview_scheduled")
        event = self.respond(grant, kind="report_hired")
        self.candidate.refresh_from_db()
        employer.confirm_hire(actor=self.admin, feedback_id=event.pk, expected_candidate_revision=self.candidate.revision, why="SYNTHETIC confirmed")
        today = timezone.localdate()
        with identity_context():
            data = metrics.hiring(self.admin, today - timedelta(days=30), today)
        self.assertEqual(data["hires"], 1)
        self.assertEqual(data["shared_per_hire"], 1.0)
        labels = {f["label"]: f["count"] for f in data["funnel"]}
        self.assertEqual(labels["Hired (BTW confirmed)"], 1)
        self.assertEqual(labels["Interviewed or scheduled"], 1)
        self.client.force_login(self.admin, backend=BACKEND)
        self.assertContains(self.client.get(reverse("insights:insights") + "?view=hiring"), "Where candidates drop off")


class LeftOutEventTests(TestCase):
    def test_left_out_event_is_not_counted(self):
        from apps.events.models import Event
        from apps.participants.models import Participant
        from apps.participants.workspace_models import ParticipantAcquisition
        admin = get_user_model().objects.create_superuser("lo-admin", "lo@example.test", "x-test-only")
        now = timezone.now()
        kept = Event.objects.create(name="SYNTHETIC kept", start_at=now - timedelta(days=5), end_at=now - timedelta(days=4), status="completed")
        left = Event.objects.create(name="SYNTHETIC why day", start_at=now - timedelta(days=5), end_at=now - timedelta(days=4), status="completed",
                                    leave_out_of_reports=True, report_note="Parent company event")
        for i, event in enumerate([kept, left]):
            p = Participant.objects.create(first_name="SYNTHETIC", last_name=f"LO{i}")
            ParticipantAcquisition.objects.create(participant=p, channel="event", event=event, acquired_at=now - timedelta(days=5))
        today = timezone.localdate()
        data = metrics.lead_sources(admin, today - timedelta(days=30), today)
        self.assertEqual([r["event"].name for r in data["events"]], ["SYNTHETIC kept"])
        self.assertEqual(data["everyone"]["people"], 1)
        from apps.reporting.metrics import _event_cohort
        self.assertEqual(list(_event_cohort(admin, {}).values_list("name", flat=True)), ["SYNTHETIC kept"])
        self.assertEqual(list(_event_cohort(admin, {"event": left}).values_list("name", flat=True)), ["SYNTHETIC why day"])
        self.client.force_login(admin, backend=BACKEND)
        page = self.client.get(reverse("events:event_detail", args=[left.pk]))
        self.assertContains(page, "Left out of lead and cost reports: Parent company event")
