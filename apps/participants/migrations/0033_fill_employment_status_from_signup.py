from django.db import migrations


def backfill(apps, schema_editor):
    from apps.participants.intake_derived import derive
    Career = apps.get_model("participants", "ParticipantCareerProfile")
    rows = Career.objects.select_related("participant").exclude(intake_data={})
    for career in rows.iterator():
        changed = derive(career, career.participant)
        if changed:
            career.save(update_fields=changed + ["updated_at"])


class Migration(migrations.Migration):
    dependencies = [("participants", "0032_fill_preferences_from_signup")]
    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
