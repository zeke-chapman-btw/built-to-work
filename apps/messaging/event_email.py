"""Event email: turn upcoming events into a Mailchimp draft for people in those states.

Same idea as the job email. Staff pick upcoming events; the app fills event cards (date,
name, place, time, and a Sign up button when public sign-up is open), picks people with
email news On from its own records, tags them in Mailchimp for this send and creates a
draft. Nothing is sent from the app.
"""
from __future__ import annotations

from zoneinfo import ZoneInfo

from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from . import geo, mailchimp
from .job_email import make_draft
from .models import MarketingConsent

RADIUS_CHOICES = (25, 50, 100, 150, 250)
MODES = {**{f"within_{n}": f"People within {n} miles of the event" for n in RADIUS_CHOICES},
         "state": "Everyone in the event's state",
         "all": "Everyone on the email news list"}
DEFAULT_MODE = "within_100"
WEBSITE = "https://builttoworkusa.com"


def upcoming_events():
    from apps.events.models import Event
    return list(Event.objects.filter(status=Event.Status.UPCOMING, end_at__gte=timezone.now(),
                                     admin_preview_fixture__isnull=True).order_by("start_at"))


def _hour(dt):
    return dt.strftime("%-I:%M %p").replace(":00 ", " ")


def signup_link(event, request=None):
    """The event's public sign-up page when it's open, else ''."""
    if event.public_registration_status != "open" or not event.registration_is_open:
        return ""
    link = event.public_slugs.filter(is_current=True).first()
    if not link:
        return ""
    path = reverse("public-event-registration", args=[link.slug])
    return request.build_absolute_uri(path) if request else path


def card(event, request=None):
    try:
        zone = ZoneInfo(event.timezone_name or "America/New_York")
    except Exception:
        zone = ZoneInfo("America/New_York")
    start, end = event.start_at.astimezone(zone), event.end_at.astimezone(zone)
    if start.date() == end.date():
        when = f"{start:%a, %b} {start.day} · {_hour(start)} – {_hour(end)}"
    elif start.month == end.month:
        when = f"{start:%b} {start.day} – {end.day}"
    else:
        when = f"{start:%b} {start.day} – {end:%b} {end.day}"
    state = mailchimp.state_code(event.state)
    city = ", ".join(p for p in (event.city.strip(), state if state in mailchimp.STATE_CODES else event.state.strip()) if p)
    place = " · ".join(p for p in (event.location_name.strip(), city) if p)
    link = signup_link(event, request)
    if event.map_latitude is not None and event.map_longitude is not None:
        point = (float(event.map_latitude), float(event.map_longitude))
    else:
        point = geo.locate(event.city, event.state)
    return {
        "point": point,
        "id": str(event.pk),
        "name": event.name,
        "month": f"{start:%b}".upper(),
        "day": str(start.day),
        "when": when,
        "place": place,
        "state": state if state in mailchimp.STATE_CODES else "",
        "link": link or WEBSITE,
        "button": "Sign up" if link else "Learn more",
        "internal": event.leave_out_of_reports,
    }


def _radius(mode):
    return int(mode.split("_", 1)[1]) if mode.startswith("within_") else None


def recipients(cards, mode, *, report=None):
    """Emails of people who should get this. ``report`` (a dict) is filled with who couldn't be placed."""
    if mode not in MODES:
        raise ValueError("Choose who gets it.")
    from apps.events.models import EventRegistration
    states = {c["state"] for c in cards if c["state"]}
    points = [c["point"] for c in cards if c.get("point")]
    radius = _radius(mode)
    ids = [c["id"] for c in cards]
    rows = (MarketingConsent.objects.filter(status=MarketingConsent.Status.ON, participant__archived_at__isnull=True)
            .exclude(synced_email="").select_related("participant"))
    signed_up = {}
    for participant_id, event_id in (EventRegistration.objects.filter(event_id__in=ids).exclude(status="void")
                                     .values_list("participant_id", "event_id")):
        signed_up.setdefault(participant_id, set()).add(str(event_id))
    chosen, unplaced = [], 0
    for row in rows:
        person = row.participant
        if radius is not None:
            where = geo.locate(person.city, person.state)
            if where is None:
                unplaced += 1
                continue
            if not any(geo.miles(where, p) <= radius for p in points):
                continue
        elif mode == "state" and mailchimp.state_code(person.state) not in states:
            continue
        if ids and signed_up.get(row.participant_id, set()) >= set(ids):
            continue  # already signed up for every event in this email
        chosen.append(row.synced_email)
    if report is not None:
        report["unplaced"] = unplaced
        report["unplaced_events"] = [c["name"] for c in cards if radius is not None and not c.get("point")]
    return sorted(set(chosen))


def render(cards, *, headline="Upcoming events"):
    return render_to_string("messaging/mailchimp/events.html", {"events": cards, "headline": headline})


def create_draft(*, actor, cards, mode, subject, preview_text=""):
    if not cards:
        raise mailchimp.MailchimpError("Choose at least one event.")
    from apps.events.models import Event
    emails = recipients(cards, mode)
    url = make_draft(actor=actor, emails=emails, html=render(cards), subject=subject, preview_text=preview_text,
                     label="Event announcement", audit_objects=Event.objects.filter(pk__in=[c["id"] for c in cards]))
    return url, len(emails)
