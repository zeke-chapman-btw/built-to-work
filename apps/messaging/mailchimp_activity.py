"""Once a day: Mailchimp news emails as touchpoints on each person (Sent, Opened, Clicked).

One line per news email per person, updated as they open or click, labelled "Mailchimp".
Only emails sent to our audience in the last 30 days are checked (opens trickle in for a while).
"""
import logging
import uuid
from datetime import timedelta

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from . import mailchimp
from .models import ConnectionSetting, MarketingConsent

log = logging.getLogger(__name__)
WINDOW = timedelta(days=30)
EVERY = timedelta(hours=20)


def _people_by_email():
    rows = MarketingConsent.objects.select_related("participant").exclude(participant__contact_email="")
    return {r.participant.contact_email.strip().lower(): r.participant for r in rows}


def _pages(path, key, fields, count=1000):
    offset = 0
    while True:
        data = mailchimp.call("GET", path, query={"count": count, "offset": offset, "fields": fields})
        items = data.get(key) or []
        yield from items
        if len(items) < count:
            return
        offset += count


def campaign_summary(subject, opened, clicked):
    state = "Opened and clicked" if clicked else "Opened" if opened else "Sent"
    return f"News email “{subject}”: {state}"[:240]


def sync_campaign(campaign, people):
    from apps.crm.services import record_automatic
    cid = campaign["id"]
    subject = (campaign.get("settings") or {}).get("subject_line") or (campaign.get("settings") or {}).get("title") or "Mailchimp email"
    sent_at = parse_datetime(campaign.get("send_time") or "") or timezone.now()
    activity = {}
    for row in _pages(f"/reports/{cid}/email-activity", "emails", "emails.email_address,emails.activity"):
        kinds = {a.get("action") for a in row.get("activity") or []}
        activity[(row.get("email_address") or "").lower()] = ("open" in kinds, "click" in kinds)
    logged = 0
    for row in _pages(f"/reports/{cid}/sent-to", "sent_to", "sent_to.email_address,sent_to.status"):
        address = (row.get("email_address") or "").lower()
        person = people.get(address)
        if person is None:
            continue
        opened, clicked = activity.get(address, (False, False))
        bounced = row.get("status") in ("hard", "soft")
        record_automatic(participant_id=person.pk, activity_type="email", provider="mailchimp", reference=f"mailchimp:{cid}",
                         summary=campaign_summary(subject, opened, clicked) if not bounced else f"News email “{subject}”: Bounced",
                         notes="Sent through Mailchimp. Open counts can include email apps that open images automatically; clicks are reliable.",
                         operation_id=uuid.uuid5(uuid.NAMESPACE_URL, f"btw-mailchimp-{cid}-{person.pk}"), occurred_at=sent_at,
                         outcome="Clicked" if clicked else "Opened" if opened else ("Bounced" if bounced else ""))
        logged += 1
    return logged


def run(force=False):
    if not mailchimp.connected():
        return 0
    row = mailchimp.settings_row()
    values = dict(row.values or {})
    last = parse_datetime(values.get("activity_synced_at") or "")
    if not force and last and timezone.now() - last < EVERY:
        return 0
    _key, audience = mailchimp.credentials()
    since = (timezone.now() - WINDOW).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    people = _people_by_email()
    total = 0
    try:
        campaigns = mailchimp.call("GET", "/campaigns", query={"status": "sent", "list_id": audience, "since_send_time": since,
                                                               "count": 100, "fields": "campaigns.id,campaigns.send_time,campaigns.settings"})
        for campaign in campaigns.get("campaigns") or []:
            total += sync_campaign(campaign, people)
        values.update(activity_synced_at=timezone.now().isoformat(), activity_error="", activity_last_count=total)
    except mailchimp.MailchimpError as exc:
        values.update(activity_synced_at=timezone.now().isoformat(), activity_error=str(exc)[:200])
    row.values = values
    row.save(update_fields=["values", "updated_at"])
    return total
