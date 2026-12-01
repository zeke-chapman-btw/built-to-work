from django.db import migrations


def seed(apps, schema_editor):
    from apps.training.handbook_content import HANDBOOK
    Section = apps.get_model("training", "HandbookSection")
    for data in HANDBOOK:
        if data["slug"] == "insights":
            Section.objects.get_or_create(slug=data["slug"], defaults={k: v for k, v in data.items() if k != "slug"})


class Migration(migrations.Migration):
    dependencies = [("training", "0010_help_questions_and_welcome")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
