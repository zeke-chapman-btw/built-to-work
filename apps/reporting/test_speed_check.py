from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


class SpeedCheckTests(TestCase):
    def test_admin_only_and_each_part_runs(self):
        User = get_user_model()
        staff = User.objects.create_user("sc-staff", password="x-test-only", is_staff=True)
        self.client.force_login(staff, backend="django.contrib.auth.backends.ModelBackend")
        self.assertEqual(self.client.get(reverse("reporting:speed-check")).status_code, 403)
        admin = User.objects.create_superuser("sc-admin", "sc@example.test", "x-test-only")
        self.client.force_login(admin, backend="django.contrib.auth.backends.ModelBackend")
        for part in ("events", "cost", "finalized", "participants", "want", "recruiting", "hires", "customers", "facets", "blocks", "grouped", "rest"):
            page = self.client.get(reverse("reporting:speed-check") + "?part=" + part)
            self.assertEqual(page.status_code, 200)
