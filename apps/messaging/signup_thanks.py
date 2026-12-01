"""Thank-you email after someone finishes the online sign-up form (not event sign-ups, which get a ticket).

It's a confirmation of their own sign-up, not marketing, so it goes to everyone who gave an email.
Wording and the on/off switch live in Settings (also reached from the form builder).
"""
import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from . import signatures, store
from .models import ConnectionSetting, EmailBounce, SignupThanks

log = logging.getLogger(__name__)
KEY = "signup_thanks"

DEFAULT_SUBJECT = "Thanks for signing up with Built to Work!"
DEFAULT_BODY = (
    "Hi {first_name},\n\n"
    "Thanks for signing up with Built to Work! We've got your information.\n\n"
    "Here's what happens next: our team looks at your interests and experience, and we'll reach out "
    "when we have job openings, training or events that fit you.\n\n"
    "In the meantime, follow us on [Facebook](https://www.facebook.com/BuiltToWorkUSA/) to see where we'll be next.\n\n"
    "Talk soon,\nThe Built to Work team"
)


OLD_DEFAULT_LINE = "In the meantime, you can see where we'll be next at builttoworkusa.com."
NEW_DEFAULT_LINE = "In the meantime, follow us on [Facebook](https://www.facebook.com/BuiltToWorkUSA/) to see where we'll be next."


def config():
    row = ConnectionSetting.objects.filter(key=KEY).first()
    values = dict(row.values or {}) if row else {}
    if OLD_DEFAULT_LINE in values.get("body", ""):  # saved before the Facebook link was added
        values["body"] = values["body"].replace(OLD_DEFAULT_LINE, NEW_DEFAULT_LINE)
    values.setdefault("subject", DEFAULT_SUBJECT)
    values.setdefault("body", DEFAULT_BODY)
    values.setdefault("enabled", False)
    return values


def save_config(actor, **changes):
    values = config()
    values.update(changes)
    store.save(key=KEY, values=values, actor=actor)
    return values


def compose(first_name, values=None):
    values = values or config()
    name = (first_name or "").strip().title() or "there"
    return values["subject"], values["body"].replace("{first_name}", name).rstrip()


def _send(address, subject, body):
    settings_ = store.email_settings()
    connection = store.smtp_connection()
    if connection is None or not settings_.get("from_address"):
        raise RuntimeError("Automatic email isn't set up.")
    message = signatures.build(subject, body, settings_["from_address"], [address], signature_html=signatures.company(),
                               reply_to=settings_.get("reply_to") or None, connection=connection)
    return message.send(fail_silently=False) == 1


def send_test(address):
    subject, body = compose("there")
    return _send(address, "[Test] " + subject, body)


def queue(session_id):
    """Called when an online sign-up is finished. Event sign-ups are left out (they get their ticket)."""
    from apps.participants.intake_models import IntakeSession
    session = IntakeSession.objects.select_related("submission__participant").filter(pk=session_id).first()
    submission = getattr(session, "submission", None) if session else None
    person = getattr(submission, "participant", None) if submission else None
    if session is None or session.event_id or person is None or not config().get("enabled"):
        return None
    address = (person.contact_email or "").strip().lower()
    if not address or "@" not in address:
        return None
    row, _ = SignupThanks.objects.get_or_create(session=session, defaults={"participant": person, "address": address})
    return row


def run_pass(limit=25):
    if not config().get("enabled") or not store.automatic_sending_enabled():
        return 0
    values, sent = config(), 0
    cutoff = timezone.now() - timedelta(days=3)  # don't send a "thanks" days late after an outage
    for pk in list(SignupThanks.objects.filter(status=SignupThanks.Status.QUEUED).values_list("pk", flat=True)[:limit]):
        with transaction.atomic():
            row = SignupThanks.objects.select_for_update(skip_locked=True).select_related("participant").filter(
                pk=pk, status=SignupThanks.Status.QUEUED).first()
            if row is None:
                continue
            if row.created_at < cutoff or EmailBounce.objects.filter(address__iexact=row.address, cleared_at__isnull=True).exists():
                row.status, row.detail = SignupThanks.Status.SKIPPED, "Too late to thank, or the address bounced."
                row.save(update_fields=["status", "detail"])
                continue
            person = row.participant
            subject, body = compose(person.preferred_name or person.first_name, values)
            try:
                ok = _send(row.address, subject, body)
            except Exception as exc:
                log.warning("SIGNUP_THANKS_FAILED %s", type(exc).__name__)
                ok, row.detail = False, type(exc).__name__
            row.status = SignupThanks.Status.SENT if ok else SignupThanks.Status.FAILED
            row.sent_at = timezone.now() if ok else None
            row.save(update_fields=["status", "sent_at", "detail"])
            sent += int(ok)
    return sent


def stats():
    rows = SignupThanks.objects
    return {"sent": rows.filter(status=SignupThanks.Status.SENT).count(),
            "waiting": rows.filter(status=SignupThanks.Status.QUEUED).count(),
            "failed": rows.filter(status=SignupThanks.Status.FAILED).count(),
            "last": rows.filter(status=SignupThanks.Status.SENT).order_by("-sent_at").first()}
