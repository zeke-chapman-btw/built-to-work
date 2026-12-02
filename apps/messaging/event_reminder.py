"""Reminder the day before an event, to people who registered ahead, by the way they chose for their ticket.

Email to people who chose their ticket by email, a text to people who chose it by text. Includes when,
where and their ticket link. One per person per channel. Off until an administrator turns it on.
"""
import logging
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from . import store
from .models import ConnectionSetting, EventReminder

log = logging.getLogger(__name__)
KEY = "event_reminder"

DEFAULT_SUBJECT = "See you tomorrow at {event}!"
DEFAULT_BODY = (
    "Hi {first_name},\n\n"
    "Just a reminder: you're signed up for {event} tomorrow, {when}{where}.\n\n"
    "{ticket}\n\n"
    "Can't make it anymore? No problem, just reply to let us know.\n\n"
    "See you there,\nThe Built to Work team"
)
DEFAULT_TEXT = "Built to Work: see you tomorrow at {event}, {when}{where}. {ticket} Reply STOP to opt out."
TICKET_LINE = "[Open your ticket]({url}) and show it when you arrive."


def config():
    row = ConnectionSetting.objects.filter(key=KEY).first()
    values = dict(row.values or {}) if row else {}
    for field in ("subject", "body", "text"):
        if isinstance(values.get(field), str):
            values[field] = values[field].replace("\r\n", "\n").replace("\r", "\n")
    values.setdefault("subject", DEFAULT_SUBJECT)
    values.setdefault("body", DEFAULT_BODY)
    values.setdefault("text", DEFAULT_TEXT)
    values.setdefault("hour", 16)
    values.setdefault("enabled", False)
    return values


def save_config(actor, **changes):
    values = config()
    values.update({k: v.replace("\r\n", "\n") if isinstance(v, str) else v for k, v in changes.items()})
    store.save(key=KEY, values=values, actor=actor)
    return values


def _zone(event):
    return ZoneInfo(event.timezone_name or "America/New_York")


def send_time(event, hour=16):
    """The day before the event starts, at the chosen hour, in the event's time zone."""
    day = timezone.localtime(event.start_at, _zone(event)).date() - timedelta(days=1)
    return datetime.combine(day, time(int(hour), 0), tzinfo=_zone(event))


def details(event):
    start = timezone.localtime(event.start_at, _zone(event))
    when = start.strftime("%A, %b ") + str(start.day) + " at " + start.strftime("%I:%M %p").lstrip("0")
    try:
        from apps.events.ticket_text import event_place
        place = (event_place(event) or "").strip()
    except Exception:
        place = ""
    return when, (f" at {place}" if place else "")


def ticket_url(registration):
    from apps.events.models import QrTicket
    from apps.participants.portal_accounts import portal_base_url
    ticket = QrTicket.objects.filter(registration=registration, is_current=True).first()
    base = portal_base_url()
    return base + reverse("events:ticket_present", kwargs={"token": ticket.token}) if ticket and base else ""


def compose(first_name, event_name, when, where, url, values=None):
    values = values or config()
    name = (first_name or "").strip().title() or "there"

    def fill(text, ticket):
        return (text.replace("{first_name}", name).replace("{event}", event_name).replace("{when}", when)
                .replace("{where}", where).replace("{ticket}", ticket))
    email_ticket = TICKET_LINE.replace("{url}", url) if url else ""
    body = fill(values["body"], email_ticket)
    body = "\n\n".join(p for p in body.split("\n\n") if p.strip())
    text = " ".join(fill(values["text"], f"Your ticket: {url}" if url else "").split())
    return fill(values["subject"], ""), body, text


def due_events(now=None, hour=16):
    from apps.events.models import Event
    now = now or timezone.now()
    events = Event.objects.filter(admin_preview_fixture__isnull=True, start_at__gt=now, start_at__lte=now + timedelta(days=2))
    events = events.exclude(status__in=["cancelled", "archived", "draft"])
    # Only in the hours right after the send time, so turning it on late never sends "see you tomorrow" on the day.
    return [e for e in events if send_time(e, hour) <= now <= send_time(e, hour) + timedelta(hours=6)]


def _registrations(event, cutoff):
    from apps.events.models import EventRegistration
    return (EventRegistration.objects.filter(event=event, status=EventRegistration.Status.ACTIVE, registered_at__lte=cutoff,
                                             ticket_communication_opt_in_at__isnull=False)
            .select_related("participant", "event"))


def run_pass(limit=40):
    values = config()
    if not values.get("enabled") or not store.automatic_sending_enabled():
        return 0
    from apps.events.communications import _provider_send
    sent = 0
    for event in due_events(hour=values["hour"]):
        when, where = details(event)
        # People who signed up in the last couple of hours just got their ticket; skip them.
        cutoff = send_time(event, values["hour"]) - timedelta(hours=2)
        for registration in _registrations(event, cutoff):
            person = registration.participant
            channels = [c for c, wanted, to in (("email", registration.ticket_email_opt_in, person.contact_email),
                                                ("sms", registration.ticket_sms_opt_in, person.contact_phone)) if wanted and to]
            for channel in channels:
                if sent >= limit:
                    return sent
                try:
                    with transaction.atomic():
                        row = EventReminder.objects.create(registration=registration, channel=channel)
                except IntegrityError:
                    continue
                url = ticket_url(registration)
                subject, body, text = compose(person.preferred_name or person.first_name, event.name, when, where, url, values)
                try:
                    if channel == "email":
                        from .signup_thanks import _send
                        ok = _send(person.contact_email.strip(), subject, body)
                    else:
                        _provider_send("sms", person.contact_phone, subject="", body=text,
                                       idempotency_key=f"btw-event-reminder-{row.pk}")
                        ok = True
                except Exception as exc:
                    log.warning("EVENT_REMINDER_FAILED %s", type(exc).__name__)
                    ok, row.detail = False, str(exc)[:240] if isinstance(exc, ValueError) else type(exc).__name__
                if ok:
                    from apps.crm.services import log_automatic_email
                    from .signup_thanks import _safe
                    log_automatic_email(person, kind="Event reminder", subject=subject if channel == "email" else event.name,
                                        body=_safe(body) if channel == "email" else text, key=f"event-reminder-{row.pk}", channel=channel)
                row.status = EventReminder.Status.SENT if ok else EventReminder.Status.FAILED
                row.save(update_fields=["status", "detail"])
                sent += int(ok)
    return sent


def send_test(address):
    from .signup_thanks import _send
    subject, body, _text = compose("there", "Southeast Georgia Skills Challenge", "Saturday, Dec 12 at 9:00 AM", " at Waycross, GA",
                                   "https://app.builttoworkusa.com/")
    return _send(address, "[Test] " + subject, body)


def stats():
    rows = EventReminder.objects
    return {"sent": rows.filter(status=EventReminder.Status.SENT, channel="email").count(),
            "texts": rows.filter(status=EventReminder.Status.SENT, channel="sms").count(),
            "failed": rows.filter(status=EventReminder.Status.FAILED).count(), "waiting": 0, "last": None}
