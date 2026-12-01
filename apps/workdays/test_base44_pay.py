import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.events.models import Event
from apps.staffing.models import StaffProfile
from .models import CompensationRate, MileageTrip, StaffRole, Workday
from . import base44_pay

ET = ZoneInfo("America/New_York")
ROWS = [
    {"Staff Name": "SYNTHETIC Kevin", "Event Name": "Alabama BASS Fest", "Work Date": "Sep 11, 2026", "Role for the Day": "combined",
     "Base Rate": "600", "Per Diem": "40", "Travel Miles": "", "Travel Reimbursement": "0", "Total Pay": "640", "Status": "reported"},
    {"Staff Name": "SYNTHETIC Logan", "Event Name": "Alabama BASS Fest", "Work Date": "Sep 11, 2026", "Role for the Day": "staff",
     "Base Rate": "200", "Per Diem": "40", "Travel Miles": "211", "Travel Reimbursement": "125", "Total Pay": "365", "Status": "reported"},
    {"Staff Name": "SYNTHETIC Logan", "Event Name": "Alabama BASS Fest", "Work Date": "Sep 13, 2026", "Role for the Day": "staff",
     "Base Rate": "200", "Per Diem": "40", "Travel Miles": "", "Travel Reimbursement": "0", "Total Pay": "240", "Status": "voided"},
    {"Staff Name": "SYNTHETIC Logan", "Event Name": "Alabama BASS Fest", "Work Date": "Sep 12, 2026", "Role for the Day": "staff",
     "Base Rate": "200", "Per Diem": "40", "Travel Miles": "", "Travel Reimbursement": "0", "Total Pay": "240", "Status": "reported"},
]


class Base44PayImportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.admin = User.objects.create_superuser("b44pay-admin", "b44@example.test", "x-test-only", can_approve_weekly_payroll=True)
        for name in ("Staff", "Driver", "Staff Lead", "Combined"):
            StaffRole.objects.get_or_create(name=name)
        cls.kevin = StaffProfile.objects.create(first_name="SYNTHETIC", last_name="Kevin")
        cls.logan = StaffProfile.objects.create(first_name="SYNTHETIC", last_name="Logan")
        cls.event = Event.objects.create(name="Bass Master Combine", start_at=datetime(2026, 9, 12, 8, tzinfo=ET),
                                         end_at=datetime(2026, 9, 13, 17, tzinfo=ET), status="completed")
        cls.real_rate = CompensationRate.objects.create(kind="mileage", amount=Decimal("0.70"), effective_from=date(2026, 11, 1), reason="SYNTHETIC current")

    def test_preview_matches_by_date_and_skips_voided(self):
        result = base44_pay.plan(base44_pay.parse(json.dumps(ROWS)))
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["events"]["Alabama BASS Fest"], self.event)
        self.assertEqual(len(result["rows"]), 3)
        self.assertEqual(result["grand"], Decimal("1245.00"))
        self.assertEqual([why for _, why in result["skipped"]], ["Voided in base44"])

    def test_save_records_pay_mileage_and_approved_week_then_undo(self):
        from apps.reporting.models import PayrollPeriod, ContractorStatement
        from apps.reporting.metrics import event_finances
        done = base44_pay.save(actor=self.admin, rows=base44_pay.parse(json.dumps(ROWS)))
        self.assertEqual(done["days"], 3)
        self.assertEqual(done["weeks"], [date(2026, 9, 7)])
        self.assertEqual(PayrollPeriod.objects.get(starts_on=date(2026, 9, 7)).state, "approved")
        self.assertEqual(ContractorStatement.objects.count(), 2)
        trip = MileageTrip.objects.get()
        self.assertEqual((trip.amount, trip.one_way_miles, trip.status), (Decimal("125.00"), Decimal("211.00"), "approved"))
        self.assertTrue(Workday.objects.get(staff=self.logan, work_date=date(2026, 9, 11)).drove)
        # The history rate never becomes the current mileage rate.
        from apps.workdays.services import rate_for
        self.assertEqual(rate_for("mileage", date(2026, 12, 1)), self.real_rate)
        latest = CompensationRate.objects.filter(kind="mileage").order_by("-created_at", "-pk").first()
        self.assertEqual(latest, self.real_rate)
        money = event_finances(self.admin, self.event)
        self.assertEqual(money["recorded"], Decimal("1245.00"))
        # Running it again adds nothing.
        again = base44_pay.plan(base44_pay.parse(json.dumps(ROWS)))
        self.assertEqual(len(again["rows"]), 0)
        count, weeks = base44_pay.undo(actor=self.admin, batch=done["batch"])
        self.assertEqual(count, 3)
        self.assertEqual(PayrollPeriod.objects.get(starts_on=date(2026, 9, 7)).state, "reopened")
        self.assertFalse(Workday.objects.filter(is_active=True).exists())

    def test_page_is_admin_only_and_previews(self):
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        page = self.client.post(reverse("workdays:base44-pay"), {"action": "preview", "data": json.dumps(ROWS)})
        self.assertContains(page, "Preview: 3 work days")
        self.assertContains(page, "Bass Master Combine")
        staff = get_user_model().objects.create_user("b44pay-staff", password="x-test-only", is_staff=True)
        self.client.force_login(staff, backend="django.contrib.auth.backends.ModelBackend")
        self.assertEqual(self.client.get(reverse("workdays:base44-pay")).status_code, 403)
