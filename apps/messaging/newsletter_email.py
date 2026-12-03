"""Monthly report (newsletter): start the Mailchimp draft with upcoming events filled in from the app.

The events section comes from the app's upcoming events. The other sections (event
highlight, profile tip, new feature, industry news, Hired spotlight) are left as
placeholders to finish in Mailchimp before sending. Goes to everyone on the email list.
Nothing is sent from the app.
"""
from __future__ import annotations

from django.template.loader import render_to_string
from django.utils import timezone

from . import event_email, mailchimp
from .job_email import make_draft
from .models import MarketingConsent

MODES = {"all": "Everyone on the email news list"}
SUGGESTED = 3


def recipients(cards, mode):
    if mode not in MODES:
        raise ValueError("Choose who gets it.")
    rows = (MarketingConsent.objects.filter(status=MarketingConsent.Status.ON, participant__archived_at__isnull=True)
            .exclude(synced_email=""))
    return sorted(set(rows.values_list("synced_email", flat=True)))


def month_label():
    """The issue month: next month once we're past the 20th (it goes out on the 1st)."""
    today = timezone.localdate()
    if today.day > 20:
        today = (today.replace(day=28) + timezone.timedelta(days=4)).replace(day=1)
    return f"{today:%B %Y}"


def render(cards, *, month=None):
    return render_to_string("messaging/mailchimp/monthly_report.html",
                            {"events": cards, "month_label": month or month_label()})


def create_draft(*, actor, cards, mode, subject, preview_text=""):
    from apps.events.models import Event
    emails = recipients(cards, mode)
    url = make_draft(actor=actor, emails=emails, html=render(cards), subject=subject, preview_text=preview_text,
                     label="Monthly report", audit_objects=Event.objects.filter(pk__in=[c["id"] for c in cards]))
    return url, len(emails)
