"""One "finish your sign-up" email for someone who stopped partway through the online sign-up form.

They gave their name and email on the first page. About a day after their last step we send one
email with a link back to where they left off. The link opens a page with a "Continue" button (so
email scanners that open links don't use it up); pressing it moves the sign-up to that browser.
"""
import hashlib
import logging
from datetime import timedelta

from django.core import signing
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from . import store
from .models import ConnectionSetting, EmailBounce, FinishSignupReminder
from .signup_thanks import _send

log = logging.getLogger(__name__)
KEY = "finish_signup"
SALT = "btw-finish-signup"
WAIT = timedelta(hours=24)
LATEST = timedelta(days=5)

DEFAULT_SUBJECT = "Finish signing up with Built to Work"
DEFAULT_BODY = (
    "Hi {first_name},\n\n"
    "You started signing up with Built to Work but didn't get to the end. Your answers are saved, "
    "so it only takes a few minutes to finish:\n\n"
    "[Finish my sign-up]({link})\n\n"
    "Once you're signed up, we'll reach out when we have job openings, training or events that fit you.\n\n"
    "Talk soon,\nThe Built to Work team"
)


def config():
    row = ConnectionSetting.objects.filter(key=KEY).first()
    values = dict(row.values or {}) if row else {}
    for field in ("subject", "body"):
        if isinstance(values.get(field), str):
            values[field] = values[field].replace("\r\n", "\n").replace("\r", "\n")
    values.setdefault("subject", DEFAULT_SUBJECT)
    values.setdefault("body", DEFAULT_BODY)
    values.setdefault("enabled", False)
    return values


def save_config(actor, **changes):
    values = config()
    values.update({k: v.replace("\r\n", "\n") if isinstance(v, str) else v for k, v in changes.items()})
    store.save(key=KEY, values=values, actor=actor)
    return values


def compose(first_name, link, values=None):
    values = values or config()
    name = (first_name or "").strip().title() or "there"
    body = values["body"].replace("{first_name}", name)
    body = body.replace("{link}", link) if "{link}" in body else f"{body.rstrip()}\n\n[Finish my sign-up]({link})"
    return values["subject"], body.rstrip()


def _key_hash(session):
    return hashlib.sha256(session.browser_key.encode()).hexdigest()[:16]


def token(session):
    return signing.dumps({"s": str(session.pk), "k": _key_hash(session)}, salt=SALT)


def session_for_token(value):
    """The unfinished sign-up for a link, or None (used, finished, too old or tampered)."""
    from apps.participants.intake_models import IntakeSession
    try:
        payload = signing.loads(value, salt=SALT, max_age=14 * 24 * 3600)
        session = IntakeSession.objects.get(pk=payload["s"])
    except (signing.BadSignature, KeyError, ValueError, TypeError, IntakeSession.DoesNotExist):
        return None
    if session.state == "submitted" or payload.get("k") != _key_hash(session):
        return None
    return session


def link(session):
    from apps.participants.portal_accounts import portal_base_url
    base = portal_base_url()
    return base + reverse("messaging:finish-signup", args=[token(session)]) if base else ""


def candidates(now=None):
    """Online sign-ups (not tied to an event) stopped for a day, with an email on page 1, never reminded."""
    from apps.participants.intake_models import IntakeSession
    from apps.participants.models import Participant
    now = now or timezone.now()
    reminded = FinishSignupReminder.objects.values("session_id")
    rows = (IntakeSession.objects.filter(channel="online", event__isnull=True, submission__isnull=True, test_run=False,
                                         updated_at__lte=now - WAIT, updated_at__gte=now - LATEST)
            .exclude(state="submitted").exclude(pk__in=reminded).order_by("updated_at"))
    out = []
    for session in rows[:200]:
        address = str((session.answers or {}).get("email") or "").strip().lower()
        if not address or "@" not in address:
            continue
        # Finished on another phone or computer since, or the address bounced: leave them be.
        if Participant.objects.filter(contact_email__iexact=address, created_at__gte=session.created_at).exists():
            continue
        if EmailBounce.objects.filter(address__iexact=address, cleared_at__isnull=True).exists():
            continue
        out.append((session, address))
    return out


def run_pass(limit=25):
    values = config()
    if not values.get("enabled") or not store.automatic_sending_enabled():
        return 0
    sent = 0
    for session, address in candidates()[:limit]:
        url = link(session)
        if not url:
            return sent
        with transaction.atomic():
            row, created = FinishSignupReminder.objects.get_or_create(session=session, defaults={"address": address})
            if not created:
                continue
            subject, body = compose((session.answers or {}).get("preferred_name") or (session.answers or {}).get("first_name"), url, values)
            try:
                ok = _send(address, subject, body)
            except Exception as exc:
                log.warning("FINISH_SIGNUP_FAILED %s", type(exc).__name__)
                ok, row.detail = False, type(exc).__name__
            row.status = FinishSignupReminder.Status.SENT if ok else FinishSignupReminder.Status.FAILED
            row.save(update_fields=["status", "detail"])
            sent += int(ok)
    return sent


def resume(request, session):
    """Move the unfinished sign-up to this browser and return where to go next."""
    from apps.participants.intake_wizard import browser_key
    session.browser_key = browser_key(request)
    session.save(update_fields=["browser_key"])
    FinishSignupReminder.objects.filter(session=session, resumed_at__isnull=True).update(resumed_at=timezone.now())
    return reverse("participants:intake-session", kwargs={"session_id": session.pk})


def send_test(address):
    from apps.participants.portal_accounts import portal_base_url
    base = portal_base_url()
    subject, body = compose("there", (base + reverse("messaging:finish-signup-preview")) if base else "https://example.test")
    return _send(address, "[Test] " + subject, body)


def stats():
    rows = FinishSignupReminder.objects
    return {"sent": rows.filter(status=FinishSignupReminder.Status.SENT).count(),
            "resumed": rows.filter(resumed_at__isnull=False).count(),
            "finished": rows.filter(session__state="submitted").count(),
            "failed": rows.filter(status=FinishSignupReminder.Status.FAILED).count(), "last": None,
            "waiting": 0}
