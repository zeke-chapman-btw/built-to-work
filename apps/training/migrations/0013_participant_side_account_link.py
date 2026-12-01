from django.db import migrations

OLD = """- **Help:** participant guides.

To see it the way they do: Settings → Portals."""


def update(apps, schema_editor):
    from apps.training.handbook_content import HANDBOOK
    Section = apps.get_model("training", "HandbookSection")
    new = next(d["body"] for d in HANDBOOK if d["slug"] == "participant-side")
    row = Section.objects.filter(slug="participant-side").first()
    if row and row.body.rstrip().endswith(OLD):  # only if nobody has edited it
        row.body = new
        row.save(update_fields=["body", "updated_at"])


class Migration(migrations.Migration):
    dependencies = [("training", "0012_automatic_emails_section")]
    operations = [migrations.RunPython(update, migrations.RunPython.noop)]
