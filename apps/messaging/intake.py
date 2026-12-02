"""Carry the optional marketing checkbox from the sign-up consent page to the saved record."""
from django.db import transaction
from django.utils import timezone

from .models import MARKETING_WORDING, TEXT_MARKETING_WORDING


@transaction.atomic
def remember_choice(session, opted_in, texts=False, email_wording=None, text_wording=None):
    from apps.participants.intake_models import IntakeSession
    row = IntakeSession.objects.select_for_update().get(pk=session.pk)
    now = timezone.now().isoformat()
    row.context = dict(row.context or {}, marketing_email={
        "opt_in": bool(opted_in), "at": now if opted_in else "", "wording": email_wording or MARKETING_WORDING},
        marketing_texts={"opt_in": bool(texts), "at": now if texts else "", "wording": text_wording or TEXT_MARKETING_WORDING})
    row.save(update_fields=["context"])
    session.context = row.context


def apply_choice(session_id):
    from django.utils.dateparse import parse_datetime
    from apps.participants.intake_models import IntakeSession
    from . import marketing
    session = IntakeSession.objects.select_related("submission__participant").filter(pk=session_id).first()
    from .models import MarketingConsent
    context = (session.context or {}) if session else {}
    choice, texts = context.get("marketing_email"), context.get("marketing_texts")
    submission = getattr(session, "submission", None) if session else None
    if not (submission and submission.participant_id):
        return None
    row = None
    if choice and choice.get("opt_in"):
        row = marketing.record_signup(participant=submission.participant, submission=submission,
                                      agreed_at=parse_datetime(choice.get("at") or "") or timezone.now(),
                                      wording=choice.get("wording") or None)
    if texts and texts.get("opt_in"):
        row = row or marketing.current(submission.participant) or marketing.set_status(
            participant=submission.participant, status=MarketingConsent.Status.OFF, source=MarketingConsent.Source.SIGNUP,
            submission=submission, note="Said yes to texts only on the sign-up form.")
        row.texts = True
        row.texts_changed_at = parse_datetime(texts.get("at") or "") or timezone.now()
        row.texts_wording = texts.get("wording") or TEXT_MARKETING_WORDING
        row.texts_needs_sync = True
        row.save(update_fields=["texts", "texts_changed_at", "texts_wording", "texts_needs_sync"])
    return row
