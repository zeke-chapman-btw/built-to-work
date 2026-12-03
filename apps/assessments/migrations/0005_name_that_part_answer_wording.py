"""Name That Part answer wording (Dec 3, 2026).

- "None of the above" -> "None of these": answers sit in a 2x2 grid, so "above"
  didn't make sense for every answer.
- Words in brackets removed: "Reciprocating saw (SAWZALL)" -> "Reciprocating saw",
  "Ignition Coil (Coil Pack)" -> "Ignition Coil".

Only the wording changes; which answer is correct stays the same. Past quiz
results keep their own copy of the wording, so they're unaffected. Published
choices are locked against edits in the app, so this one-time fix updates the
rows directly, and only in the Name That Part sets.
"""
from django.db import migrations

RENAMES = {
    "None of the above": "None of these",
    "Reciprocating saw (SAWZALL)": "Reciprocating saw",
    "Ignition Coil (Coil Pack)": "Ignition Coil",
}


def forwards(apps, schema_editor):
    QuestionChoice = apps.get_model("assessments", "QuestionChoice")
    choices = QuestionChoice.objects.filter(question__set_memberships__question_set__name__icontains="Name That Part")
    for old, new in RENAMES.items():
        QuestionChoice.objects.filter(pk__in=choices.filter(text=old).values("pk")).update(text=new)


def backwards(apps, schema_editor):
    QuestionChoice = apps.get_model("assessments", "QuestionChoice")
    choices = QuestionChoice.objects.filter(question__set_memberships__question_set__name__icontains="Name That Part")
    for old, new in RENAMES.items():
        QuestionChoice.objects.filter(pk__in=choices.filter(text=new).values("pk")).update(text=old)


class Migration(migrations.Migration):
    dependencies = [("assessments", "0004_name_that_part_quizzes")]
    operations = [migrations.RunPython(forwards, backwards)]
