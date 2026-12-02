import logging
from apps.internal_ui.people_editors import people_render, people_review_saved
"""Private intake sessions and staff review UI. Never expose matched people publicly."""
import secrets
from datetime import date
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from apps.events.models import Event, OfflineEventPreparation, ParticipantMatchReview
from .models import IntakeFormAssignment, IntakeSession, Participant
from . import ad_tracking
from .intake_submission import start_session, complete_session
from .intake_screens import public_screens
from .intake_wizard import (browser_key, session_for, session_revision, IntakeStepForm,
                            save_step, UI_STEP_NAMES, current_ui_step, contract_step_for,
                            save_personal_information)
from .intake_review import require_review, decide, review_revision, retry_registration
from .intake_admin_guards import full_dob_allowed
from .workspace_views import context


def _errors(form, exc):
    if hasattr(exc, "message_dict"):
        for key, values in exc.message_dict.items():
            for value in values:
                form.add_error(key if key in form.fields else None, value)
    else:
        form.add_error(None, exc)


def assigned(channel, *, event=None, trailer=None):
    return IntakeFormAssignment.objects.filter(
        channel=channel, event=event, trailer=trailer, is_active=True).first()


def public_assignment(event=None):
    """The form the public gets: the event's own form, else the general online form."""
    usable = dict(is_active=True, form__is_active=True, active_version__status="published")
    if event is not None:
        own = (IntakeFormAssignment.objects.filter(channel="event", event=event, **usable).first()
               or IntakeFormAssignment.objects.filter(channel="event", event=None, trailer=None, **usable).first())
        if own:
            return own
    return IntakeFormAssignment.objects.filter(channel="online", event=None, trailer=None, **usable).first()


def public_start_url(event=None):
    assignment = public_assignment(event)
    if assignment is None:
        return None
    url = reverse("participants:intake-start", args=[assignment.pk])
    return url + ("?event=" + str(event.pk) if event is not None and assignment.event_id is None else "")


@never_cache
@require_http_methods(["GET", "POST"])
def start(request, assignment_id):
    assignment = get_object_or_404(IntakeFormAssignment, pk=assignment_id, is_active=True)
    preparation = None
    if assignment.channel == "trailer":
        preparation = get_object_or_404(OfflineEventPreparation, event=assignment.event,
                                       trailer=assignment.trailer, status="active")
    if assignment.channel in {"staff", "trailer"}:
        from .intake_submission import _staff_channel
        _staff_channel(request.user, assignment.channel)
    event = assignment.event
    if assignment.channel == "online" or (assignment.channel == "event" and assignment.event_id is None):
        raw_event = request.GET.get("event") or request.POST.get("event")
        if raw_event:
            try:
                event = Event.objects.get(pk=raw_event)
            except (Event.DoesNotExist, ValueError, ValidationError):
                raise Http404
    error = ""
    if request.method == "GET" and assignment.channel in {"online", "event"}:
        ad_tracking.capture(request)
    screens = public_screens(assignment.active_version)
    if screens["welcome_skip"]:
        return _start_on_step_one(request, assignment, event, preparation)
    if request.method == "POST":
        try:
            session = start_session(assignment=assignment, browser_key=browser_key(request),
                                    actor=request.user, event=event, preparation=preparation,
                                    ad=ad_tracking.from_post(request) if assignment.channel == "online" else None)
        except ValidationError as exc:
            error = "; ".join(exc.messages)
        else:
            return redirect("participants:intake-session", session_id=session.pk)
    return render(request, "participants/intake_start.html", {
        "assignment": assignment, "event": event, "error": error, "ad_token": ad_tracking.token(request),
        "screens": public_screens(assignment.active_version)})


def _start_on_step_one(request, assignment, event, preparation):
    """No welcome screen: Step 1 shows straight away. Nothing is saved until the person presses
    Save and continue, so someone who only looks at the page doesn't leave an empty sign-up behind."""
    version = assignment.active_version
    form = IntakeStepForm(request.POST if request.method == "POST" else None, contract=version.snapshot,
                          step=contract_step_for(1), answers={}, consent_only=False, event=event, context={})
    if request.method == "POST" and form.is_valid():
        try:
            session = start_session(assignment=assignment, browser_key=browser_key(request),
                                    actor=request.user, event=event, preparation=preparation,
                                    ad=ad_tracking.from_post(request) if assignment.channel == "online" else None)
            session = save_personal_information(session=session, values=form.payload(), expected_revision=session_revision(session))
            if _consent_at_submit(session):
                _pass_consent_page(session)
        except ValidationError as exc:
            _errors(form, exc)
        else:
            return redirect("participants:intake-session", session_id=session.pk)
    return render(request, "participants/intake_step.html", {
        "session": None, "event": event, "form": form, "step": 1, "step_name": UI_STEP_NAMES[1],
        "progress": 25 if _light_assignment(assignment, event) else 20,
        "shown_step": 1, "total_steps": 4 if _light_assignment(assignment, event) else 5,
        "ad_token": ad_tracking.token(request),
        "questions": form.display_questions(), "experience_rows": form.display_rows(),
        "experience_question": form.experience_question, "event_fields": [form[name] for name in form.event_fields],
        "contract": version.snapshot, "prior_answers": {}, "revision": "", "previous_step": 0,
        "marketing_wording": _marketing_wording(), "marketing_checked": False})


@never_cache
@require_http_methods(["GET", "POST"])
def wizard(request, session_id):
    try:
        session = session_for(request, session_id)
    except IntakeSession.DoesNotExist:
        raise Http404
    if session.state == "submitted":
        result = {"event": session.event, "screens": public_screens(session.form_version)}
        if request.user.is_authenticated and request.user.is_staff:
            source = session.submission
            review = ParticipantMatchReview.objects.filter(source_submission=source).first()
            if review and review.status in {"open", "later"} and request.user.has_perms(
                    ("participants.view_participant", "events.view_participantmatchreview")):
                result["intake_review"] = review
            registration_id = ((review.evidence.get("registration_id") if review else None)
                               or source.intake_metadata.get("registration_id"))
            if registration_id and request.user.has_perms(("events.view_eventregistration", "events.view_qrticket")):
                from apps.events.models import EventRegistration
                result["registration"] = EventRegistration.objects.filter(pk=registration_id, event=session.event).first()
        result.update(_finished_ticket(request, session))
        return render(request, "participants/intake_complete.html", result)
    try:
        step = int(request.GET.get("step", current_ui_step(session)))
    except ValueError:
        raise Http404
    if step not in UI_STEP_NAMES or step > current_ui_step(session):
        raise Http404
    light = _consent_at_submit(session)
    if light and step == 2:  # no separate consent page on this form
        return redirect(reverse("participants:intake-session", kwargs={"session_id": session.pk}) + "?step=3")
    contract_step = contract_step_for(step)
    form = IntakeStepForm(request.POST if request.method == "POST" else None,
        contract=session.form_version.snapshot, step=contract_step, answers=session.answers,
        consent_only=(step == 2) if step <= 2 else None,
        event=session.event, context=session.context)
    if request.method == "POST" and form.is_valid():
        try:
            if step == 1:
                session = save_personal_information(session=session, values=form.payload(),
                    expected_revision=request.POST.get("revision", ""))
                if light:
                    session = _pass_consent_page(session)
            else:
                values = form.payload()
                if step == 2:
                    personal_keys = {q["key"] for q in session.form_version.snapshot["questions"]
                                     if q["step"] == 1 and q["type"] != "consent"}
                    values = {**{key: value for key, value in session.answers.items() if key in personal_keys}, **values}
                session = save_step(session=session, step=contract_step, values=values,
                    extras=form.extras(), expected_revision=request.POST.get("revision", ""))
                if step == 2:
                    # Optional and separate from the required consent: ticking it is the only way to opt in.
                    from apps.messaging.intake import remember_choice
                    remember_choice(session, request.POST.get("marketing_email") == "yes",
                                    texts=request.POST.get("marketing_texts") == "yes")
            if step == 5 and light:
                session = _agree_at_submit(session, email=request.POST.get("updates_email") == "yes",
                                           texts=request.POST.get("updates_text") == "yes")
            if step == 5:
                complete_session(session_id=session.pk, actor=request.user)
                from apps.messaging.intake import apply_choice
                apply_choice(session.pk)
                try:
                    from apps.messaging.signup_thanks import queue as queue_thanks
                    queue_thanks(session.pk)
                except Exception:  # a thank-you email never blocks finishing the sign-up
                    logging.getLogger(__name__).exception("SIGNUP_THANKS_QUEUE_FAILED")
                return redirect("participants:intake-session", session_id=session.pk)
        except ValidationError as exc:
            _errors(form, exc)
        else:
            return redirect("participants:intake-session", session_id=session.pk)
    return render(request, "participants/intake_step.html", {
        "session": session, "event": session.event, "form": form, "step": step,
        "step_name": UI_STEP_NAMES[step], "progress": (_shown_step(step, light) * 100) // (4 if light else 5),
        "shown_step": _shown_step(step, light), "total_steps": 4 if light else 5, "consent_at_submit": light,
        "privacy_url": PRIVACY_URL, "updates_question": UPDATES_QUESTION,
        "updates_email_checked": bool((session.context or {}).get("marketing_email", {}).get("opt_in")),
        "updates_text_checked": bool((session.context or {}).get("marketing_texts", {}).get("opt_in")),
        "questions": form.display_questions(), "experience_rows": form.display_rows(),
        "experience_question": form.experience_question,
        "event_fields": [form[name] for name in form.event_fields],
        "contract": session.form_version.snapshot,
        "prior_answers": session.answers, "revision": session_revision(session),
        "previous_step": 1 if (light and step == 3) else step - 1, "marketing_wording": _marketing_wording(),
        "marketing_checked": bool((session.context or {}).get("marketing_email", {}).get("opt_in")),
        "text_marketing_wording": _text_wording(),
        "texts_checked": bool((session.context or {}).get("marketing_texts", {}).get("opt_in"))})


PRIVACY_URL = "https://builttoworkusa.com/privacy-policy/"
UPDATES_QUESTION = "How would you like to be updated about job openings, upcoming events, and news from Built to Work?"


def _consent_at_submit(session):
    return bool(getattr(session.form_version.form, "consent_at_submit", False)) and session.channel == "online" and not session.event_id


def _light_assignment(assignment, event):
    return bool(getattr(assignment.form, "consent_at_submit", False)) and assignment.channel == "online" and event is None


def _shown_step(step, light):
    return step - 1 if light and step >= 3 else step


def _pass_consent_page(session):
    """Personal info saved: move on to step 2 without the consent page. The agreement itself is taken at Submit."""
    from .intake_wizard import save_step, session_revision
    consent_keys = [q["key"] for q in session.form_version.snapshot["questions"] if q["type"] == "consent"]
    personal = {q["key"]: session.answers.get(q["key"]) for q in session.form_version.snapshot["questions"]
                if q["step"] == 1 and q["type"] != "consent"}
    session = save_step(session=session, step=1, values={**personal, **{key: True for key in consent_keys}},
                        expected_revision=session_revision(session))
    session.consent_accepted_at = None
    session.context = dict(session.context, consent_at_submit=True)
    session.save(update_fields=["consent_accepted_at", "context", "updated_at"])
    return session


def _agree_at_submit(session, *, email, texts):
    """They pressed Submit under "By submitting, you agree to our Privacy Policy": that's when they agree."""
    from django.utils import timezone as tz
    from apps.messaging.intake import remember_choice
    session.consent_accepted_at = tz.now()
    session.context = dict(session.context, consent_at_submit=True,
                           consent_wording=f"By submitting, you agree to our Privacy Policy ({PRIVACY_URL})")
    session.save(update_fields=["consent_accepted_at", "context", "updated_at"])
    remember_choice(session, email, texts=texts, email_wording=f"{UPDATES_QUESTION} Email",
                    text_wording=f"{UPDATES_QUESTION} Text. Message frequency varies. Msg & data rates may apply. Reply STOP to opt out.")
    session.refresh_from_db()
    return session


def _text_wording():
    from apps.messaging.models import TEXT_MARKETING_WORDING
    return TEXT_MARKETING_WORDING


def _marketing_wording():
    from apps.messaging.models import MARKETING_WORDING
    return MARKETING_WORDING


def review_page(view):
    @login_required(login_url="admin:login")
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        require_review(request.user)
        return view(request, *args, **kwargs)
    return wrapped


@review_page
@never_cache
@require_http_methods(["GET"])
def review_queue(request):
    status = request.GET.get("status", "open")
    if status not in {"open", "later", "resolved", "rejected"}:
        status = "open"
    state_filter = (Q(status="open") | Q(status__in=["resolved", "rejected"], evidence__registration_status="held")) if status == "open" else Q(status=status)
    rows = ParticipantMatchReview.objects.filter(state_filter, source_submission__isnull=False).select_related(
        "source_participant", "source_submission__event").order_by("created_at", "pk")
    return people_render(request, "participants/intake_review_queue.html", context(request,
        page_title="Participant Review Queue", reviews=Paginator(rows, 25).get_page(request.GET.get("page")),
        status=status))


def _comparison(user, source, target):
    answer = source.answers
    rows = []
    fields = [("first_name", "First name"), ("last_name", "Last name"),
              ("preferred_name", "Preferred name"), ("email", "Email"), ("phone", "Phone"),
              ("city", "City"), ("state", "State"), ("postal_code", "ZIP")]
    attrs = {"email": "contact_email", "phone": "contact_phone"}
    for key, label in fields:
        rows.append({"label": label, "reported": answer.get(key) or "Not answered",
                     "current": getattr(target, attrs.get(key, key), "") if target else "Choose a participant"})
    if full_dob_allowed(user):
        rows.append({"label": "Date of birth", "reported": answer.get("dob"),
                     "current": target.date_of_birth if target else "Choose a participant"})
    rows.append({"label": "Age classification", "reported": source.age_classification,
                 "current": target.age_classification if target else "Choose a participant"})
    return rows


@review_page
@never_cache
@require_http_methods(["GET", "POST"])
def review_detail(request, review_id):
    review = get_object_or_404(ParticipantMatchReview.objects.select_related(
        "source_submission__participant", "source_submission__event", "source_participant"),
        pk=review_id, source_submission__isnull=False)
    target = None
    raw_target = request.POST.get("target") if request.method == "POST" else request.GET.get("target")
    if raw_target:
        try:
            target = Participant.objects.filter(pk=int(raw_target), kind="person", archived_at__isnull=True).first()
        except ValueError:
            pass
    error = ""
    if request.method == "POST":
        try:
            if request.POST.get("action") == "retry_registration":
                retry_registration(actor=request.user, review_id=review.pk,
                    expected_revision=request.POST.get("revision"), reason=request.POST.get("reason"),
                    confirmed=request.POST.get("confirmed") == "yes")
            else:
                decide(actor=request.user, review_id=review.pk, action=request.POST.get("action"),
                    target_id=target.pk if target else None, reason=request.POST.get("reason"),
                    expected_revision=request.POST.get("revision"), confirmed=request.POST.get("confirmed") == "yes")
        except ValidationError as exc:
            error = "; ".join(exc.messages)
            review.refresh_from_db()
        else:
            messages.success(request, "Review decision saved. Established records and IDs were retained.")
            return people_review_saved(request,review.pk)
    candidates = list(Participant.objects.filter(pk__in=review.candidates, kind="person"))
    search = request.GET.get("q", "").strip()[:100]
    matches = []
    if search:
        matches = list(Participant.objects.filter(kind="person", archived_at__isnull=True).filter(
            Q(first_name__icontains=search) | Q(last_name__icontains=search) |
            Q(contact_email__icontains=search) | Q(contact_phone__icontains=search)).order_by("last_name")[:25])
    return people_render(request, "participants/intake_review_detail.html", context(request,
        page_title="Review intake identity", review=review, candidates=candidates, matches=matches,
        conflict_labels=[{
            "one_contact_only": "Only one contact matches an existing participant",
            "contacts_different_people": "Email and phone match different participants",
            "multiple_records": "More than one participant matches these contacts",
            "name_conflict": "The reported name differs",
            "dob_conflict": "The reported date of birth differs",
            "archived_identity": "A matching participant is archived",
            "identity_link_conflict": "Existing identity associations need review",
            "stable_identity_contact_conflict": "The retained identity and contact matches differ",
            "offline_registration_conflict": "Offline ticket or registration evidence needs review",
        }.get(code, "Additional identity or registration review required") for code in review.conflict_reasons],
        search=search, target=target, comparison=_comparison(request.user, review.source_submission, target),
        revision=request.POST.get("revision") if error and request.method == "POST" else review_revision(review), error=error,
        can_decide=request.user.has_perm("events.change_participantmatchreview"),
        can_update=request.user.has_perm("participants.change_participant"),
        can_retry_registration=request.user.has_perms(("events.change_participantmatchreview", "events.add_eventregistration")),
        decisions=review.decisions.select_related("actor").order_by("-created_at")))


def _finished_ticket(request, session):
    """The ticket for this browser's own intake, shown on the finish page (session is browser-bound)."""
    from django.utils import timezone as tz
    from apps.events.models import QrTicket
    from apps.events.views import _ticket_qr_data
    submission = session.submission
    meta = (submission.intake_metadata or {}) if submission else {}
    if meta.get("registration_status") == "pending_identity_review":
        return {"ticket_pending": True}
    registration_id = meta.get("registration_id")
    if not registration_id:
        return {}
    ticket = (QrTicket.objects.select_related("registration__participant", "registration__event")
              .filter(registration_id=registration_id, registration__status="active", is_current=True,
                      revoked_at__isnull=True, expires_at__gte=tz.now()).first())
    if not ticket:
        return {"ticket_pending": True}
    from django.urls import reverse
    return {"ticket": ticket, "ticket_qr_data": _ticket_qr_data(request, ticket),
            "ticket_image_url": reverse("events:ticket_image", kwargs={"token": ticket.token})}
