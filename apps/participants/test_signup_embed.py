"""The public sign-up pages can sit inside the Built to Work website; everything else stays un-embeddable."""
from django.test import TestCase, override_settings


@override_settings(SIGNUP_EMBED_ORIGINS=("https://builttoworkusa.com", "https://www.builttoworkusa.com"))
class SignupEmbedTests(TestCase):
    def test_signup_page_allows_only_our_website(self):
        response = self.client.get("/participants/register/")
        self.assertNotIn("X-Frame-Options", response)
        self.assertEqual(response["Content-Security-Policy"],
                         "frame-ancestors 'self' https://builttoworkusa.com https://www.builttoworkusa.com")
        self.assertContains(response, "btwSignupHeight")

    def test_other_pages_stay_blocked(self):
        response = self.client.get("/participants/login/")
        self.assertIn(response.get("X-Frame-Options"), ("DENY", "SAMEORIGIN"))
        self.assertNotIn("frame-ancestors", response.get("Content-Security-Policy", ""))


class SignupAnswersFillPreferencesTests(TestCase):
    def test_answers_fill_empty_preference_fields_only(self):
        from types import SimpleNamespace
        from apps.participants.intake_derived import derive
        career = SimpleNamespace(intake_data={"career_timeline": "asap", "opportunity_types": ["full_time", "apprenticeship"],
                                              "desired_pay": "20_24"},
                                 employment_interest="", work_availability="", preferred_work_type="", employment_status="")
        person = SimpleNamespace(life_stage="employed_other")
        self.assertEqual(set(derive(career, person)), {"employment_interest", "work_availability", "preferred_work_type", "employment_status"})
        self.assertEqual((career.employment_interest, career.work_availability, career.preferred_work_type, career.employment_status),
                         ("seeking", "ASAP", "full_time", "Employed in another industry"))
        career.employment_interest = "not_seeking"
        career.intake_data["career_timeline"] = "exploring"
        derive(career, person)
        self.assertEqual(career.employment_interest, "not_seeking")  # staff's answer is kept


    def test_experience_entries_read_as_words(self):
        from apps.participants.profile_followup import _entry_text
        children = [{"key": "area", "options": [{"value": "electrical", "label": "Electrical"}]},
                    {"key": "duration", "options": [{"value": "6_12_months", "label": "6–12 months"}]},
                    {"key": "skills", "options": []}]
        self.assertEqual(_entry_text({"area": "electrical", "duration": "6_12_months", "skills": None}, children), "Electrical · 6–12 months")
