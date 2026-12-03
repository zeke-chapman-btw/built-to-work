"""Monthly job email: turn published jobs into a Mailchimp draft, aimed at the right people.

Staff pick open jobs in the app. The app fills the job cards from each job's published
participant copy (never the employer or private terms), works out who should get it
from the app's own records (email news On, already in Mailchimp, state and trade), puts
those people in a Mailchimp tag for this send, and creates a draft campaign. Nothing is
sent: staff review the draft in Mailchimp and press Send there.
"""
from __future__ import annotations

import re

from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from . import mailchimp
from .models import MarketingConsent

FACT_LENGTH = 40
MODES = {
    "match": "People in those states who work in one of those trades",
    "state": "Everyone in those states",
    "all": "Everyone on the email news list",
}


def _short(text, limit=FACT_LENGTH):
    text = re.sub(r"\s+", " ", (text or "").strip())
    return text if len(text) <= limit else text[: limit - 1].rstrip(" ,;-") + "…"


def state_of(location):
    """Two-letter state from a job location like "Athens, GA" or "Knoxville, Tennessee"."""
    text = (location or "").strip()
    if not text:
        return ""
    last = text.split(",")[-1].strip()
    last = re.sub(r"\s+\d{5}(-\d{4})?$", "", last)  # drop a ZIP code
    code = mailchimp.state_code(last)
    if code in mailchimp.STATE_CODES:
        return code
    code = mailchimp.state_code(text)
    return code if code in mailchimp.STATE_CODES else ""


def _trades(text):
    return {part.strip().casefold() for part in re.split(r"[,;\n/]+", text or "") if part.strip()}


def card(item, request=None):
    """What one job card shows. Uses only the job's published participant copy."""
    d = dict(item.publication.safe_details)
    facts = [_short(d.get("employment_type")), _short(d.get("trade"))]
    facts.append(_short(d.get("travel")) or _short(d.get("schedule")))
    path = reverse("recruiting:portal-job", args=[item.pk])
    return {
        "id": str(item.pk),
        "title": d.get("title", ""),
        "location": d.get("location", ""),
        "pay": _short(d.get("pay"), 60),
        "facts": [f for f in facts if f],
        "trade": d.get("trade", ""),
        "state": state_of(d.get("location")),
        "link": request.build_absolute_uri(path) if request else path,
    }


def open_jobs():
    """Published jobs still taking interest, newest first."""
    from apps.recruiting import jobs
    return list(jobs.published().filter(publication_state="published").order_by("-publication__created_at"))


def recipients(cards, mode):
    """Emails (as they are in Mailchimp) of people who should get this job email."""
    if mode not in MODES:
        raise ValueError("Choose who gets it.")
    states = {c["state"] for c in cards if c["state"]}
    trades = set().union(*(_trades(c["trade"]) for c in cards)) if cards else set()
    rows = (MarketingConsent.objects.filter(status=MarketingConsent.Status.ON, participant__archived_at__isnull=True)
            .exclude(synced_email="").select_related("participant", "participant__career_profile"))
    chosen = []
    for row in rows:
        person = row.participant
        if mode != "all":
            if mailchimp.state_code(person.state) not in states:
                continue
            if mode == "match":
                profile = getattr(person, "career_profile", None)
                if not _trades(profile.career_interests if profile else "") & trades:
                    continue
        chosen.append(row.synced_email)
    return sorted(set(chosen))


def render(cards, *, headline="New jobs this month"):
    return render_to_string("messaging/mailchimp/job_postings.html", {"jobs": cards, "headline": headline})


def make_draft(*, actor, emails, html, subject, preview_text, label, audit_objects):
    """Put these people in a Mailchimp tag and make a draft campaign. Returns the edit link. Sends nothing."""
    if not mailchimp.connected():
        raise mailchimp.MailchimpError("Mailchimp isn't connected. Connect it under Settings \u2192 Connections.")
    if not emails:
        raise mailchimp.MailchimpError("No one on the email news list matches. Try a wider choice of who gets it.")
    key, audience = mailchimp.credentials()
    stamp = timezone.localtime().strftime("%b %-d, %Y %-I:%M %p")
    segment = mailchimp.call("POST", f"/lists/{audience}/segments",
                             body={"name": f"{label} {stamp}"[:100], "static_segment": []})
    for start in range(0, len(emails), 500):
        mailchimp.call("POST", f"/lists/{audience}/segments/{segment['id']}",
                       body={"members_to_add": emails[start:start + 500]})
    defaults = mailchimp.call("GET", f"/lists/{audience}", query={"fields": "campaign_defaults"}).get("campaign_defaults", {})
    campaign = mailchimp.call("POST", "/campaigns", body={
        "type": "regular",
        "recipients": {"list_id": audience, "segment_opts": {"saved_segment_id": segment["id"]}},
        "settings": {"subject_line": subject[:150], "preview_text": preview_text[:150],
                     "title": f"{label} {stamp}"[:100],
                     "from_name": defaults.get("from_name") or "Built to Work",
                     "reply_to": defaults.get("from_email") or "noreply@built2work.com"},
    })
    mailchimp.call("PUT", f"/campaigns/{campaign['id']}/content", body={"html": html})
    from apps.core.audit import record_audit
    for item in audit_objects:
        record_audit(actor=actor, action="messaging.mailchimp_draft_created", instance=item, source="mailchimp_draft",
                     new_data={"campaign": campaign.get("id"), "kind": label, "recipients": len(emails)},
                     reason=f"Included in a {label.lower()} draft in Mailchimp")
    return f"https://{mailchimp._datacenter(key)}.admin.mailchimp.com/campaigns/edit?id={campaign.get('web_id', '')}"


def create_draft(*, actor, cards, mode, subject, preview_text=""):
    """Make the job email draft. Returns (edit_url, recipient_count). Sends nothing."""
    if not cards:
        raise mailchimp.MailchimpError("Choose at least one job.")
    from apps.recruiting.models import RecruitingOpportunity
    emails = recipients(cards, mode)
    url = make_draft(actor=actor, emails=emails, html=render(cards), subject=subject, preview_text=preview_text,
                     label="Job email", audit_objects=RecruitingOpportunity.objects.filter(pk__in=[c["id"] for c in cards]))
    return url, len(emails)
