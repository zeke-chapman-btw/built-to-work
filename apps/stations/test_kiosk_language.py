from django.test import TestCase
from django.urls import reverse

from .kiosk_language import SESSION_KEY, SPANISH
from . import test_kiosk_test_mode as base


class KioskLanguageTests(TestCase):
    setUp = base.KioskTestModeTests.setUp
    _url = base.KioskTestModeTests._url
    _create_ready_category = base.KioskTestModeTests._create_ready_category

    def home(self):
        return reverse("stations:kiosk", kwargs={"station_code": self.station.code})

    def switch(self, to, next_url):
        url = reverse("stations:kiosk_language", kwargs={"station_code": self.station.code})
        return self.client.get(url, {"to": to, "next": next_url})

    def test_home_starts_in_english_with_espanol_button(self):
        response = self.client.get(self.home())
        self.assertContains(response, '<html lang="en">')
        self.assertContains(response, "TEST YOUR SKILLS")
        self.assertContains(response, "ESPAÑOL")

    def test_switch_to_spanish_and_back(self):
        response = self.switch("es", self.home())
        self.assertRedirects(response, self.home())
        response = self.client.get(self.home())
        self.assertContains(response, '<html lang="es">')
        self.assertContains(response, "PRUEBA TUS HABILIDADES")
        self.assertContains(response, "REGÍSTRATE AQUÍ")
        self.assertContains(response, ">ENGLISH</a>")
        self.assertNotContains(response, "TEST YOUR SKILLS")
        self.switch("en", self.home())
        self.assertContains(self.client.get(self.home()), "TEST YOUR SKILLS")

    def test_switch_only_returns_to_this_site(self):
        response = self.switch("es", "https://example.com/elsewhere")
        self.assertRedirects(response, self.home())
        response = self.switch("es", "//example.com/elsewhere")
        self.assertRedirects(response, self.home())

    def test_ticket_messages_are_translated(self):
        self.switch("es", self.home())
        response = self.client.post(self.home(), {"token": "not-a-real-ticket"})
        self.assertContains(response, "Intentémoslo de nuevo")
        self.assertContains(response, "No pudimos leer ese boleto")

    def test_timeout_return_starts_next_person_in_english(self):
        self.switch("es", self.home())
        response = self.client.get(self.home() + "?fresh=1")
        self.assertRedirects(response, self.home())
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertContains(self.client.get(self.home()), 'data-home-url="%s?fresh=1"' % self.home())

    def test_whole_quiz_in_spanish_then_english_after_finish(self):
        self.client.post(self._url("service_start_test", station_code=self.station.code))
        session_id = self.client.session["test_kiosk_session"]
        kw = {"station_code": self.station.code, "session_id": session_id}
        instructions = reverse("assessments:station_start", kwargs=kw)
        self.switch("es", instructions)
        response = self.client.get(instructions)
        self.assertContains(response, "ASÍ FUNCIONA")
        self.assertContains(response, "<strong>2 categorías de habilidades</strong>", html=False)
        self.client.post(instructions)
        selection = reverse("assessments:category_selection", kwargs=kw)
        response = self.client.get(selection)
        self.assertContains(response, "ELIGE 2 HABILIDADES")
        self.assertContains(response, 'data-pick="Elige {n} más."')
        self.client.post(selection, {"categories": [str(self.first_config.pk), str(self.second_config.pk)]})
        response = self.client.get(reverse("assessments:attempt", kwargs=kw))
        self.assertContains(response, "CATEGORÍA 1 DE 2")
        self.assertContains(response, "Pregunta 1 de 15")
        self.assertContains(response, "PREPÁRATE")
        # Switching works mid-quiz and comes back to the same screen.
        attempt = reverse("assessments:attempt", kwargs=kw)
        self.assertRedirects(self.switch("en", attempt), attempt, fetch_redirect_response=False)
        self.assertContains(self.client.get(attempt), "CATEGORY 1 OF 2")
        self.switch("es", attempt)
        # Finishing the visit puts the kiosk back in English for the next person.
        self.client.post(reverse("assessments:finish", kwargs=kw))
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_quiz_categories_and_prompt_have_spanish(self):
        for english in ("Auto Mechanic", "Welding", "Name that tool or part.", "None of the above"):
            self.assertIn(english, SPANISH)
