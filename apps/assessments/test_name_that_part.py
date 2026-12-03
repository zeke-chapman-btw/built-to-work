from django.test import TestCase
from django.urls import reverse

from apps.assessments import name_that_part
from apps.assessments.models import AssessmentCategory, Question, QuestionChoice, QuestionSet, QuestionSetItem


class NameThatPartTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        AssessmentCategory.objects.create(name="welding", slug="welding")  # an existing trade is reused
        cls.made = name_that_part.load(AssessmentCategory, QuestionSet, Question, QuestionChoice, QuestionSetItem)

    def test_nine_published_trades_with_fifteen_pictures_each(self):
        sets = QuestionSet.objects.filter(name=name_that_part.SET_NAME)
        self.assertEqual(sets.count(), 9)
        for question_set in sets:
            self.assertEqual(question_set.status, QuestionSet.Status.PUBLISHED)
            self.assertEqual(question_set.readiness()["total"], 15)
            self.assertTrue(question_set.readiness()["ready"])
        self.assertEqual(self.made, 9)
        self.assertTrue(AssessmentCategory.objects.filter(name="Heavy Equipment Technician").exists())
        self.assertEqual(AssessmentCategory.objects.filter(name__iexact="welding").count(), 1)

    def test_answers_match_the_spreadsheet(self):
        washer = Question.objects.get(image="assessment_questions/name-that-part/auto-mechanic-01.png")
        self.assertEqual([c.text for c in washer.choices.order_by("display_order")],
                         ["Bolt", "Nut", "Washer", "None of these"])
        self.assertEqual(washer.choices.get(is_correct=True).text, "Washer")
        spark_plugs = Question.objects.get(image="assessment_questions/name-that-part/auto-mechanic-03.png")
        self.assertEqual(spark_plugs.choices.get(is_correct=True).text, "None of these")

    def test_no_brackets_and_no_none_of_the_above(self):
        self.assertFalse(QuestionChoice.objects.filter(text__contains="(").exists())
        self.assertFalse(QuestionChoice.objects.filter(text="None of the above").exists())
        self.assertTrue(QuestionChoice.objects.filter(text="Reciprocating saw", is_correct=True).exists())

    def test_wording_update_fixes_quizzes_already_loaded(self):
        import importlib
        from django.apps import apps as django_apps
        step = importlib.import_module("apps.assessments.migrations.0005_name_that_part_answer_wording")
        QuestionChoice.objects.filter(text="None of these").update(text="None of the above")
        QuestionChoice.objects.filter(text="Reciprocating saw").update(text="Reciprocating saw (SAWZALL)")
        step.forwards(django_apps, None)
        self.assertFalse(QuestionChoice.objects.filter(text="None of the above").exists())
        self.assertEqual(QuestionChoice.objects.filter(text="None of these").count(), 135)
        self.assertTrue(QuestionChoice.objects.filter(text="Reciprocating saw", is_correct=True).exists())

    def test_running_again_adds_nothing(self):
        before = Question.objects.count()
        made = name_that_part.load(AssessmentCategory, QuestionSet, Question, QuestionChoice, QuestionSetItem)
        self.assertEqual(made, 0)
        self.assertEqual(Question.objects.count(), before)

    def test_pictures_are_served_for_the_kiosk(self):
        question = Question.objects.get(image="assessment_questions/name-that-part/welding-02.png")
        response = self.client.get(question.image.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertTrue(b"".join(response.streaming_content).startswith(b"\x89PNG"))

    def test_picture_address_refuses_other_files(self):
        for name in ("name-that-part/../../config/settings/base.py", "name-that-part/missing.png", "questions.json"):
            response = self.client.get("/media/assessment_questions/" + name)
            self.assertEqual(response.status_code, 404, name)
