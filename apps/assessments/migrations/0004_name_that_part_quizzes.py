from django.db import migrations


def forwards(apps, schema_editor):
    from django.conf import settings
    if not getattr(settings, "BTW_STARTER_QUIZZES", True):
        return
    from apps.assessments.name_that_part import load
    load(apps.get_model("assessments", "AssessmentCategory"), apps.get_model("assessments", "QuestionSet"),
         apps.get_model("assessments", "Question"), apps.get_model("assessments", "QuestionChoice"),
         apps.get_model("assessments", "QuestionSetItem"))


class Migration(migrations.Migration):
    dependencies = [("assessments", "0003_eventassessmentcategory_curated_questions_and_more")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
