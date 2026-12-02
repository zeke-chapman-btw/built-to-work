"""A one-time "do you want to hear from us?" email to people who never said yes or no to marketing.

Each address gets one email with a personal link to a short page: email news, texts,
or no thanks. Nothing is sent until an administrator presses Start sending in
Settings → Connections, and then only a limited number per day (with Automatic messages on).
"""
import logging
from datetime import timedelta

from django.core import signing
from django.db import transaction
from django.db.models.functions import Lower
from django.urls import reverse
from django.utils import timezone

from . import marketing, signatures, store
from .models import (MARKETING_WORDING, TEXT_MARKETING_WORDING, ConnectionSetting, EmailBounce, MarketingConsent,
                     StayInTouchAsk)

log = logging.getLogger(__name__)
KEY = "stay_in_touch"
SALT = "btw-stay-in-touch"
PER_PASS = 25

DEFAULT_SUBJECT = "Want to hear about trade jobs and events near you?"
DEFAULT_BODY = (
    "Hi {first_name},\n\n"
    "You signed up with Built to Work {event}. We'd like to keep you posted about job openings, "
    "training and events near you, but only if you want us to.\n\n"
    "Choose how you'd like to hear from us: email, text, both, or not at all. It takes about 10 seconds:\n\n"
    "{link}\n\n"
    "If you don't answer, we won't add you to our news list.\n\n"
    "Thanks,\nThe Built to Work team"
)
ADDRESS = "Built to Work · 1725 Electric Ave, Unit 210, Watkinsville, GA 30677"
WHY = "You're getting this one-time email because you gave us your email address at a Built to Work event."


def footer():
    """Why they got it, plus our mailing address unless the company signature already shows it."""
    import html, re
    signature = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", signatures.company() or ""))).replace("\xa0", " ")
    return "\n\n" + WHY + ("" if "Electric Ave" in signature else "\n" + ADDRESS)


# ---- settings -----------------------------------------------------------------------------------

def config():
    row = ConnectionSetting.objects.filter(key=KEY).first()
    values = dict(row.values or {}) if row else {}
    for field in ("subject", "body"):
        if isinstance(values.get(field), str):
            values[field] = values[field].replace("\r\n", "\n").replace("\r", "\n")
    values.setdefault("subject", DEFAULT_SUBJECT)
    values.setdefault("body", DEFAULT_BODY)
    values.setdefault("per_day", 300)
    values.setdefault("state", "draft")  # draft · sending · paused · done
    return values


def save_config(actor, **changes):
    values = config()
    values.update({k: v.replace("\r\n", "\n") if isinstance(v, str) else v for k, v in changes.items()})
    store.save(key=KEY, values=values, actor=actor)
    return values


# ---- who gets it --------------------------------------------------------------------------------

def candidates():
    """``{address: participant}`` for people with an email who never gave a marketing answer and haven't been asked."""
    from apps.participants.models import Participant
    asked = set(StayInTouchAsk.objects.annotate(a=Lower("address")).values_list("a", flat=True))
    bounced = set(EmailBounce.objects.filter(cleared_at__isnull=True).annotate(a=Lower("address")).values_list("a", flat=True))
    answered = set(MarketingConsent.objects.annotate(a=Lower("participant__contact_email")).values_list("a", flat=True))
    from apps.participants.intake_models import IntakeSession
    # People who saw the news boxes on the sign-up form already gave their answer (unticked means no).
    chose_at_signup = IntakeSession.objects.filter(context__has_key="marketing_email",
                                                   submission__participant__isnull=False).values("submission__participant_id")
    people = (Participant.objects.filter(kind=Participant.Kind.PERSON, archived_at__isnull=True)
              .exclude(pk__in=chose_at_signup)
              .exclude(contact_email="").exclude(marketing_consent__isnull=False).order_by("-created_at", "-pk"))
    chosen = {}
    for person in people.only("pk", "contact_email", "first_name", "preferred_name", "created_at"):
        address = person.contact_email.strip().lower()
        if not address or "@" not in address or address in chosen or address in asked or address in bounced or address in answered:
            continue
        chosen[address] = person  # newest record for that address
    return chosen


def stats():
    rows = StayInTouchAsk.objects
    answered = rows.filter(answered_at__isnull=False)
    return {
        "not_asked": len(candidates()),
        "queued": rows.filter(status=StayInTouchAsk.Status.QUEUED).count(),
        "sent": rows.filter(status=StayInTouchAsk.Status.SENT).count(),
        "failed": rows.filter(status=StayInTouchAsk.Status.FAILED).count(),
        "answered": answered.count(),
        "yes_email": answered.filter(wants_email=True).count(),
        "yes_texts": answered.filter(wants_texts=True).count(),
        "no_thanks": answered.filter(wants_email=False, wants_texts=False).count(),
        "sent_today": rows.filter(sent_at__gte=timezone.now() - timedelta(hours=24)).count(),
    }


# ---- the email ----------------------------------------------------------------------------------

def token(ask):
    return signing.dumps(ask.pk, salt=SALT)


def ask_for(value):
    try:
        pk = signing.loads(value, salt=SALT, max_age=60 * 60 * 24 * 180)
    except signing.BadSignature:
        return None
    return StayInTouchAsk.objects.select_related("participant").filter(pk=pk).first()


def link(ask, base=""):
    from apps.participants.portal_accounts import portal_base_url
    base = (base or portal_base_url()).rstrip("/")
    return f"{base}{reverse('messaging:stay-in-touch', args=[token(ask)])}" if base else ""


def event_phrase(person):
    """'at Talladega in April 2026', or 'at one of our events' when we don't know which."""
    from apps.participants.workspace_models import ParticipantAcquisition
    acquisition = ParticipantAcquisition.objects.select_related("event").filter(participant=person).first() if person else None
    event = acquisition.event if acquisition else None
    if event is None:
        return "at one of our events"
    when = timezone.localtime(event.start_at).strftime("%B %Y") if event.start_at else ""
    return f"at {event.name.strip()}" + (f" in {when}" if when else "")


def compose(first_name, url, values=None, event="at one of our events"):
    values = values or config()
    name = (first_name or "").strip().title() or "there"
    body = values["body"].replace("{first_name}", name).replace("{link}", url).replace("{event}", event)
    if "{link}" not in values["body"]:
        body = f"{body.rstrip()}\n\n{url}"
    return values["subject"], body.rstrip() + footer()


def _send(address, subject, body):
    settings_ = store.email_settings()
    connection = store.smtp_connection()
    if connection is None or not settings_.get("from_address"):
        raise RuntimeError("Automatic email isn't set up.")
    message = signatures.build(subject, body, settings_["from_address"], [address],
                               signature_html=signatures.company(), reply_to=[settings_["reply_to"]] if settings_.get("reply_to") else None,
                               connection=connection)
    return message.send(fail_silently=False) == 1


def send_test(address, *, base=""):
    """Send the email to a staff member's own address. Its link opens a preview that saves nothing."""
    url = (base.rstrip("/") + reverse("messaging:stay-in-touch-preview")) if base else ""
    subject, body = compose("there", url, event="at Talladega in April 2026")
    return _send(address, "[Test] " + subject, body)


# ---- sending ------------------------------------------------------------------------------------

@transaction.atomic
def start(actor, per_day):
    """Queue everyone not yet asked and turn sending on. Returns how many were queued."""
    queued = 0
    for address, person in candidates().items():
        StayInTouchAsk.objects.create(address=address, participant=person)
        queued += 1
    save_config(actor, state="sending", per_day=max(1, min(int(per_day), 2000)), started_at=timezone.now().isoformat())
    return queued


def pause(actor):
    save_config(actor, state="paused")


def resume(actor):
    save_config(actor, state="sending")


def run_pass():
    """Send the next few queued emails, staying under the daily limit."""
    values = config()
    if values.get("state") != "sending" or not store.automatic_sending_enabled():
        return 0
    room = int(values.get("per_day", 300)) - StayInTouchAsk.objects.filter(sent_at__gte=timezone.now() - timedelta(hours=24)).count()
    if room <= 0:
        return 0
    sent = 0
    for pk in list(StayInTouchAsk.objects.filter(status=StayInTouchAsk.Status.QUEUED).values_list("pk", flat=True)[:min(room, PER_PASS)]):
        with transaction.atomic():
            ask = StayInTouchAsk.objects.select_for_update(skip_locked=True).select_related("participant").filter(
                pk=pk, status=StayInTouchAsk.Status.QUEUED).first()
            if ask is None:
                continue
            person = ask.participant
            if MarketingConsent.objects.filter(participant=person).exists() or EmailBounce.objects.filter(
                    address__iexact=ask.address, cleared_at__isnull=True).exists():
                ask.status, ask.detail = StayInTouchAsk.Status.SKIPPED, "Already answered or the address bounced."
                ask.save(update_fields=["status", "detail"])
                continue
            url = link(ask)
            if not url:
                return sent  # no public address for the app yet; try again later
            subject, body = compose(person.preferred_name or person.first_name, url, values, event_phrase(person))
            try:
                ok = _send(ask.address, subject, body)
            except Exception as exc:  # mail server errors vary; mark it and move on
                log.warning("STAY_IN_TOUCH_FAILED %s", type(exc).__name__)
                ok, ask.detail = False, type(exc).__name__
            if ok:
                from apps.crm.services import log_automatic_email
                log_automatic_email(person, kind="Stay-in-touch email", subject=subject,
                                    body=body.replace(url, "(their personal link)"), key=f"stay-{ask.pk}")
            ask.status = StayInTouchAsk.Status.SENT if ok else StayInTouchAsk.Status.FAILED
            ask.sent_at = timezone.now() if ok else None
            ask.save(update_fields=["status", "sent_at", "detail"])
            sent += int(ok)
    if not StayInTouchAsk.objects.filter(status=StayInTouchAsk.Status.QUEUED).exists():
        save_config(None, state="done")
    return sent


# ---- the answer ---------------------------------------------------------------------------------

def record_answer(ask, *, wants_email, wants_texts):
    """Save someone's choice for every record with that email address."""
    from apps.participants.models import Participant
    now = timezone.now()
    people = list(Participant.objects.filter(contact_email__iexact=ask.address, archived_at__isnull=True)) or [ask.participant]
    for person in people:
        row = marketing.set_status(
            participant=person, status=MarketingConsent.Status.ON if wants_email else MarketingConsent.Status.OFF,
            source=MarketingConsent.Source.EMAIL_ASK, wording=MARKETING_WORDING if wants_email else "",
            note="Answered the stay-in-touch email: " + ("yes to email news" if wants_email else "no email news")
                 + (", yes to texts" if wants_texts else ", no texts") + ".")
        if row.texts != wants_texts or wants_texts:
            row.texts, row.texts_changed_at = wants_texts, now
            row.texts_wording = TEXT_MARKETING_WORDING if wants_texts else row.texts_wording
            row.needs_sync = row.texts_needs_sync = True
            row.save(update_fields=["texts", "texts_changed_at", "texts_wording", "needs_sync", "texts_needs_sync"])
    ask.answered_at, ask.wants_email, ask.wants_texts = now, wants_email, wants_texts
    ask.save(update_fields=["answered_at", "wants_email", "wants_texts"])


def account_after_answer(ask):
    """Whatever they chose, offer their account: a link on the thanks page, and the usual set-up email."""
    from apps.participants.portal_accounts import account_link, send_invitation_now
    person = ask.participant
    try:
        url = account_link(person)
        if url and "/welcome/" in url:
            send_invitation_now(person)  # the set-up email (with day 3 and day 7 reminders)
        return url
    except Exception:
        log.warning("STAY_IN_TOUCH_ACCOUNT_FAILED")
        return ""
