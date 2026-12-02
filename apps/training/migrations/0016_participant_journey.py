from django.db import migrations


def seed(apps, schema_editor):
    from apps.training.handbook_content import HANDBOOK
    Section = apps.get_model("training", "HandbookSection")
    for data in HANDBOOK:
        if data["slug"] == "participant-journey":
            Section.objects.get_or_create(slug=data["slug"], defaults={k: v for k, v in data.items() if k != "slug"})


class Migration(migrations.Migration):
    dependencies = [("training", "0015_finish_signup_and_event_reminder")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
