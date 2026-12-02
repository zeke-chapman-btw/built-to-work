from datetime import date

from django.db import migrations


def undo(apps, schema_editor):
    """Migration 0033 copied the sign-up's 'right now' answer into the older employment-status text, which the
    recruiting preferences form treats as a staff-kept value. Put it back to blank; 'Working now' now reads the
    answer directly. Only rows changed today whose text exactly matches that answer are touched."""
    from apps.participants.intake_derived import SITUATION_LABEL
    Career = apps.get_model("participants", "ParticipantCareerProfile")
    Submission = apps.get_model("participants", "RegistrationSubmission")
    for career in Career.objects.select_related("participant").exclude(employment_status="").filter(updated_at__date=date(2026, 12, 2)):
        person = career.participant
        labels = {SITUATION_LABEL.get(person.life_stage, "")}
        sub = Submission.objects.filter(participant=person, status="submitted", intake_operation_id__isnull=False).select_related(
            "form_version").order_by("-submitted_at", "-pk").first()
        for question in ((sub.form_version.snapshot or {}).get("questions", []) if sub else []):
            if question.get("destination") == "current_situation":
                labels.update(o.get("label", "") for o in question.get("options") or [] if isinstance(o, dict) and o.get("value") == person.life_stage)
        if career.employment_status in labels - {""}:
            Career.objects.filter(pk=career.pk).update(employment_status="")


class Migration(migrations.Migration):
    dependencies = [("participants", "0033_fill_employment_status_from_signup")]
    operations = [migrations.RunPython(undo, migrations.RunPython.noop)]
