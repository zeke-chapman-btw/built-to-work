"""Thank-you email at 10 AM the morning after an event, to everyone who checked in.

It carries their account set-up link (and Facebook). Off until an administrator turns it on.
"""
import logging
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.db import IntegrityError, transaction
from django.utils import timezone

from . import store
from .models import ConnectionSetting, EmailBounce, EventThanks
from .signup_thanks import _send, fill_account

log = logging.getLogger(__name__)
KEY = "event_thanks"
SEND_AT = time(10, 0)
LATEST = timedelta(days=3)  # never send a "thanks for coming" more than a few days late

DEFAULT_SUBJECT = "Thanks for coming out to {event}!"
DEFAULT_BODY = (
    "Hi {first_name},\n\n"
    "Thanks for coming out to see Built to Work at {event}! It was great meeting you.\n\n"
    "{account}\n\n"
    "We'll reach out when we have job openings, training or events that fit your interests. In the meantime, "
    "follow us on [Facebook](https://www.facebook.com/BuiltToWorkUSA/) and [Instagram](https://www.instagram.com/builttoworkusa/) to see where we'll be next.\n\n"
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


def compose(first_name, event_name, values=None, account_url=""):
    values = values or config()
    name = (first_name or "").strip().title() or "there"
    event_name = (event_name or "").strip() or "our event"
    body = fill_account(values["body"].replace("{first_name}", name).replace("{event}", event_name), account_url)
    return values["subject"].replace("{event}", event_name), body.rstrip()


def send_time(event):
    """10 AM, event time zone, the day after the event ends."""
    zone = ZoneInfo(event.timezone_name or "America/New_York")
    day = timezone.localtime(event.end_at, zone).date() + timedelta(days=1)
    return datetime.combine(day, SEND_AT, tzinfo=zone)


def due_events(now=None):
    from apps.events.models import Event
    now = now or timezone.now()
    events = Event.objects.filter(admin_preview_fixture__isnull=True, end_at__lte=now, end_at__gte=now - LATEST - timedelta(days=2))
    return [e for e in events if send_time(e) <= now <= send_time(e) + LATEST]


def queue_event(event):
    """One row per person who checked in (and has an email)."""
    from apps.events.models import Attendance
    added = 0
    seen = set()
    for attendance in Attendance.objects.filter(event=event, is_void=False).select_related("participant"):
        person = attendance.participant
        address = (person.contact_email or "").strip().lower()
        if person.pk in seen or not address or "@" not in address or person.archived_at:
            continue
        seen.add(person.pk)
        try:
            with transaction.atomic():
                EventThanks.objects.create(event=event, participant=person, address=address)
                added += 1
        except IntegrityError:
            pass
    return added


def run_pass(limit=25):
    values = config()
    if not values.get("enabled") or not store.automatic_sending_enabled():
        return 0
    for event in due_events():
        queue_event(event)
    sent = 0
    for pk in list(EventThanks.objects.filter(status=EventThanks.Status.QUEUED).values_list("pk", flat=True)[:limit]):
        with transaction.atomic():
            row = EventThanks.objects.select_for_update(skip_locked=True).select_related("participant", "event").filter(
                pk=pk, status=EventThanks.Status.QUEUED).first()
            if row is None:
                continue
            if timezone.now() > send_time(row.event) + LATEST or EmailBounce.objects.filter(
                    address__iexact=row.address, cleared_at__isnull=True).exists():
                row.status, row.detail = EventThanks.Status.SKIPPED, "Too late, or the address bounced."
                row.save(update_fields=["status", "detail"])
                continue
            person = row.participant
            from apps.participants.portal_accounts import account_link, link_sent
            try:
                url = account_link(person)
            except Exception:
                log.warning("EVENT_THANKS_ACCOUNT_LINK_FAILED")
                url = ""
            subject, body = compose(person.preferred_name or person.first_name, row.event.name, values, url)
            try:
                ok = _send(row.address, subject, body)
            except Exception as exc:
                log.warning("EVENT_THANKS_FAILED %s", type(exc).__name__)
                ok, row.detail = False, type(exc).__name__
            if ok and url:
                link_sent(person, "after-event email")
            if ok:
                from apps.crm.services import log_automatic_email
                from .signup_thanks import _safe
                log_automatic_email(person, kind="After-event email", subject=subject, body=_safe(body), key=f"event-thanks-{row.pk}")
            row.status = EventThanks.Status.SENT if ok else EventThanks.Status.FAILED
            row.sent_at = timezone.now() if ok else None
            row.save(update_fields=["status", "sent_at", "detail"])
            sent += int(ok)
    return sent


def send_test(address):
    from django.urls import reverse
    from apps.participants.portal_accounts import portal_base_url
    base = portal_base_url()
    subject, body = compose("there", "Talladega", account_url=base + reverse("participants:portal-home") if base else "")
    return _send(address, "[Test] " + subject, body)


def stats():
    rows = EventThanks.objects
    return {"sent": rows.filter(status=EventThanks.Status.SENT).count(),
            "waiting": rows.filter(status=EventThanks.Status.QUEUED).count(),
            "failed": rows.filter(status=EventThanks.Status.FAILED).count(),
            "last": rows.filter(status=EventThanks.Status.SENT).order_by("-sent_at").first()}
