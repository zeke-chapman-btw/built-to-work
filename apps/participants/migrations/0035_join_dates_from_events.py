from datetime import timedelta

from django.db import migrations


def fix(apps, schema_editor):
    """People brought in from past events got the upload day (Nov 20) as their first-contact date, or none.
    Use the event's start instead when the recorded time is missing or after the event was over."""
    Acquisition = apps.get_model("participants", "ParticipantAcquisition")
    rows = Acquisition.objects.select_related("event").filter(event__isnull=False)
    for row in rows.iterator():
        event = row.event
        if not event.start_at:
            continue
        if row.acquired_at is None or row.acquired_at > (event.end_at or event.start_at) + timedelta(days=2):
            Acquisition.objects.filter(pk=row.pk).update(acquired_at=event.start_at)


class Migration(migrations.Migration):
    dependencies = [("participants", "0034_undo_backfilled_employment_status")]
    operations = [migrations.RunPython(fix, migrations.RunPython.noop)]
