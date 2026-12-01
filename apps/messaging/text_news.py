"""Keep an EZ Texting group of everyone who said yes to news by text, like the Mailchimp audience for email.

Staff write and send the bulk text in EZ Texting (it handles STOP and texting rules). This only
adds and removes people. One-to-one texts from the app don't depend on this at all.
"""
import base64
import json
import logging
from urllib import error, parse, request

from django.utils import timezone

from apps.events import sms_providers

from . import store
from .models import ConnectionSetting, MarketingConsent, TextOptOut

log = logging.getLogger(__name__)
KEY = "text_news"
BASE = "https://a.eztexting.com/v1"
GROUP_NAME = "Built to Work news"


class TextNewsError(Exception):
    pass


def _auth():
    username, password, _source = sms_providers.ez_credentials()
    if not username or not password:
        raise TextNewsError("Texting isn't set up.")
    return "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode("ascii")


def call(method, path, body=None, query=None):
    url = BASE + path + ("?" + parse.urlencode(query, doseq=True) if query else "")
    data = json.dumps(body).encode() if body is not None else None
    req = request.Request(url, data=data, method=method, headers={
        "Authorization": _auth(), "Accept": "application/json", **({"Content-Type": "application/json"} if data else {})})
    try:
        with request.urlopen(req, timeout=15) as response:
            raw = response.read()
    except error.HTTPError as exc:
        if exc.code == 404 and method == "DELETE":
            return {}
        raise TextNewsError(f"EZ Texting said no (error {exc.code}).") from None
    except (error.URLError, TimeoutError):
        raise TextNewsError("EZ Texting could not be reached.") from None
    try:
        return json.loads(raw or b"{}")
    except ValueError:
        return {}


def config():
    row = ConnectionSetting.objects.filter(key=KEY).first()
    return dict(row.values or {}) if row else {}


def _save(**changes):
    row, _ = ConnectionSetting.objects.get_or_create(key=KEY)
    row.values = {**(row.values or {}), **changes}
    row.save(update_fields=["values", "updated_at"])


def _items(payload):
    if isinstance(payload, list):
        return payload
    for key in ("content", "data", "items", "groups", "results"):
        if isinstance(payload, dict) and isinstance(payload.get(key), list):
            return payload[key]
    return []


def group_id():
    """The EZ Texting group's id, finding or creating "Built to Work news" the first time."""
    saved = config().get("group_id")
    if saved:
        return str(saved)
    for group in _items(call("GET", "/contact-groups")):
        if str(group.get("name", "")).strip().lower() == GROUP_NAME.lower():
            _save(group_id=str(group.get("id")), group_name=GROUP_NAME)
            return str(group.get("id"))
    created = call("POST", "/contact-groups", {"name": GROUP_NAME, "note": "Kept up to date by the Built to Work app: people who said yes to news by text."})
    found = created.get("id") or (created.get("data") or {}).get("id") if isinstance(created, dict) else None
    if not found:
        raise TextNewsError("EZ Texting didn't return the new group.")
    _save(group_id=str(found), group_name=GROUP_NAME, created_at=timezone.now().isoformat())
    return str(found)


def _phone(participant):
    try:
        return sms_providers.us_number(participant.contact_phone or "")
    except ValueError:
        return ""


def push(row, gid):
    person = row.participant
    phone = _phone(person)
    blocked = bool(phone) and TextOptOut.objects.filter(phone__in=[phone, phone[1:]]).exists()
    wanted = row.texts and phone and not blocked and not person.archived_at
    if row.texts_synced_phone and row.texts_synced_phone != (phone if wanted else ""):
        call("DELETE", f"/contact-groups/{gid}/contacts", query={"phoneNumbers": [row.texts_synced_phone]})
        row.texts_synced_phone = ""
    if wanted:
        call("POST", "/contacts", {"phoneNumber": phone, "firstName": person.preferred_name or person.first_name,
                                   "lastName": person.last_name, "email": person.contact_email or "", "groupIdsAdd": [gid]})
        row.texts_synced_phone = phone
    row.texts_needs_sync, row.texts_sync_error = False, ""
    row.save(update_fields=["texts_needs_sync", "texts_synced_phone", "texts_sync_error"])


def sync_pending(limit=50):
    rows = list(MarketingConsent.objects.select_related("participant").filter(texts_needs_sync=True)[:limit])
    if not rows or not sms_providers.ez_credentials()[0]:
        return 0
    try:
        gid = group_id()
    except TextNewsError as exc:
        _save(last_error=str(exc), last_sync=timezone.now().isoformat())
        return 0
    done = 0
    for row in rows:
        try:
            push(row, gid)
            done += 1
        except TextNewsError as exc:
            row.texts_sync_error = str(exc)[:240]
            row.save(update_fields=["texts_sync_error"])
    _save(last_sync=timezone.now().isoformat(), last_count=done, last_error="")
    return done


def mark_stop(phone):
    """Someone replied STOP: they're off news texts too (EZ Texting already blocks the number)."""
    digits = phone[-10:]
    for row in MarketingConsent.objects.filter(texts=True, participant__contact_phone__regex=r"\d").select_related("participant"):
        if (_phone(row.participant) or "")[-10:] == digits:
            row.texts, row.texts_changed_at, row.texts_needs_sync = False, timezone.now(), True
            row.save(update_fields=["texts", "texts_changed_at", "texts_needs_sync"])


def summary():
    values = config()
    rows = MarketingConsent.objects
    return {"yes": rows.filter(texts=True).count(), "in_group": rows.exclude(texts_synced_phone="").count(),
            "waiting": rows.filter(texts_needs_sync=True).count(),
            "errors": rows.exclude(texts_sync_error="").count(), "group": values.get("group_name") or "",
            "last_sync": values.get("last_sync") or "", "last_error": values.get("last_error") or ""}
