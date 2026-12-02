from django.test import TestCase


class PreviewSizeTests(TestCase):
    def test_sizes_and_website_screens(self):
        from apps.participants.intake_config_views import DEVICE_SIZES, _preview_screens
        self.assertEqual(set(DEVICE_SIZES), {"phone", "tablet", "computer"})
        self.assertTrue(callable(_preview_screens))
