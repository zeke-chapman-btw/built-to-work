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
    "{account}\n\n"
    "Here's what happens next: our team looks at your interests and experience, and we'll reach out "
    "when we have job openings, training or events that fit you.\n\n"
    "In the meantime, follow us on [Facebook](https://www.facebook.com/BuiltToWorkUSA/) and [Instagram](https://www.instagram.com/builttoworkusa/) to see where we'll be next.\n\n"
    "Talk soon,\nThe Built to Work team"
)


OLD_DEFAULT_LINE = "In the meantime, you can see where we'll be next at builttoworkusa.com."
NEW_DEFAULT_LINE = "In the meantime, follow us on [Facebook](https://www.facebook.com/BuiltToWorkUSA/) and [Instagram](https://www.instagram.com/builttoworkusa/) to see where we'll be next."


def config():
    row = ConnectionSetting.objects.filter(key=KEY).first()
    values = dict(row.values or {}) if row else {}
    for field in ("subject", "body"):
        if isinstance(values.get(field), str):
            values[field] = values[field].replace("\r\n", "\n").replace("\r", "\n")
    got = "We've got your information.\n\n"
    if values.get("body") and "{account}" not in values["body"] and got in values["body"]:
        values["body"] = values["body"].replace(got, got + "{account}\n\n", 1)
    if OLD_DEFAULT_LINE in values.get("body", ""):  # saved before the Facebook link was added
        values["body"] = values["body"].replace(OLD_DEFAULT_LINE, NEW_DEFAULT_LINE)
    values.setdefault("subject", DEFAULT_SUBJECT)
    values.setdefault("body", DEFAULT_BODY)
    values.setdefault("enabled", False)
    return values


def save_config(actor, **changes):
    values = config()
    values.update({k: v.replace("\r\n", "\n") if isinstance(v, str) else v for k, v in changes.items()})
    store.save(key=KEY, values=values, actor=actor)
    return values


ACCOUNT_LINE = ("Your Built to Work account is ready: [Set up your account]({url}) to see your events, "
                "job matches and profile. The link works for 30 days.")


def fill_account(body, url):
    """Put the account sentence where {account} is (or leave it out when there's no link)."""
    import re
    if "{account}" not in body:
        if not url:
            return body
        parts = body.split("\n\n")
        at = 2 if len(parts) > 2 else len(parts)  # after "Hi …" and the first paragraph
        return "\n\n".join(parts[:at] + [ACCOUNT_LINE.replace("{url}", url)] + parts[at:])
    if url:
        return body.replace("{account}", ACCOUNT_LINE.replace("{url}", url))
    return re.sub(r"[ \t]*\{account\}[ \t]*\n?\n?", "", body)


def compose(first_name, values=None, account_url=""):
    values = values or config()
    name = (first_name or "").strip().title() or "there"
    body = fill_account(values["body"].replace("{first_name}", name), account_url)
    return values["subject"], body.rstrip()


def _send(address, subject, body):
    settings_ = store.email_settings()
    connection = store.smtp_connection()
    if connection is None or not settings_.get("from_address"):
        raise RuntimeError("Automatic email isn't set up.")
    message = signatures.build(subject, body, settings_["from_address"], [address], signature_html=signatures.company(),
                               reply_to=settings_.get("reply_to") or None, connection=connection)
    return message.send(fail_silently=False) == 1


def _safe(body):
    """The touchpoint keeps the wording, not personal set-up links."""
    import re
    return re.sub(r"\]\((https?://[^)]*/(welcome|finish-signup|stay-in-touch|ticket)/[^)]*)\)", "](link)", body)


def send_test(address):
    from django.urls import reverse
    from apps.participants.portal_accounts import portal_base_url
    base = portal_base_url()
    subject, body = compose("there", account_url=base + reverse("participants:portal-home") if base else "")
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
            from apps.participants.portal_accounts import account_link, link_sent
            try:
                url = account_link(person)
            except Exception:
                log.warning("SIGNUP_THANKS_ACCOUNT_LINK_FAILED")
                url = ""
            subject, body = compose(person.preferred_name or person.first_name, values, url)
            try:
                ok = _send(row.address, subject, body)
            except Exception as exc:
                log.warning("SIGNUP_THANKS_FAILED %s", type(exc).__name__)
                ok, row.detail = False, type(exc).__name__
            if ok and url:
                link_sent(person, "thank-you email")
            if ok:
                from apps.crm.services import log_automatic_email
                log_automatic_email(person, kind="Thank-you email", subject=subject, body=_safe(body), key=f"signup-thanks-{row.pk}")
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
