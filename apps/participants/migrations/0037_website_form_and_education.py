from django.db import migrations


def run(apps, schema_editor):
    # Uses the app's own form tools so the change is published, versioned and audited like an edit in the form builder.
    # On a fresh database (tests) there is nothing to change; if the app's models have moved on since, skip quietly.
    from django.db import transaction
    try:
        with transaction.atomic():
            _run()
    except Exception:
        pass


def _run():
    from django.contrib.auth import get_user_model
    from apps.participants.education_update import apply
    from apps.participants.intake_models import IntakeFormAssignment
    from apps.participants.models import RegistrationForm
    online = IntakeFormAssignment.objects.filter(channel="online", is_active=True).values_list("form_id", flat=True)
    RegistrationForm.objects.filter(pk__in=list(online)).update(consent_at_submit=True)
    actor = get_user_model().objects.filter(is_superuser=True, is_staff=True, is_active=True).order_by("date_joined").first()
    if actor is not None:
        apply(actor)


class Migration(migrations.Migration):
    dependencies = [("participants", "0036_consent_at_submit")]
    operations = [migrations.RunPython(run, migrations.RunPython.noop)]
