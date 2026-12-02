"""My calls (the intern's daily list), the quick call log, and the scorecard."""
import uuid
from datetime import date, timedelta

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Max
from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from apps.accounts.roles import manager, roles_for
from apps.internal_ui.people_editors import people_saved
from apps.internal_ui.record_editors import editor_response

from . import assignments, calling
from .workspace_views import workspace, context, person_for


def works_people(user):
    return bool(roles_for(user) & {"recruiter", "manager", "administrator"})


def calls_tab(request, panel):
    """Adds "My calls" to the Participants tabs for anyone who works people."""
    if works_people(request.user):
        panel["directory_sections"].append(dict(label="My calls", selected=False, url=reverse("participants:my-calls")))
    return panel


def calls_tabs(request):
    """The Participants tabs as seen from My calls / Scorecard, with My calls selected."""
    listing = reverse("participants:staff-directory")
    tabs = [dict(label="All participants", url=listing, selected=False),
            dict(label="Recent activity", url=listing + "?listing=activity", selected=False),
            dict(label="Follow-ups", url=listing + "?listing=followups", selected=False),
            dict(label="My calls", url=reverse("participants:my-calls"), selected=True)]
    return {"directory_listing": "calls", "directory_sections": tabs}


def _staff_for(request):
    """Whose list/scorecard: yourself, or (managers only) any staff member."""
    wanted = request.GET.get("staff")
    if not wanted or wanted == str(request.user.pk):
        return request.user
    if not manager(request.user):
        raise PermissionDenied
    user = get_user_model().objects.filter(pk=wanted, is_active=True, is_staff=True).select_related("staff_profile").first()
    if not user:
        raise Http404
    return user


def _staff_picker(request, staff):
    if not manager(request.user):
        return []
    return [dict(id=str(u.pk), name=assignments.staff_name(u), selected=u.pk == staff.pk) for u in assignments.assignable_staff()]


@workspace
@require_http_methods(["GET"])
def my_calls(request):
    staff = _staff_for(request)
    if staff.pk == request.user.pk and not works_people(request.user):
        raise PermissionDenied
    today = timezone.localdate()
    from apps.crm.models import Interaction
    live = list(assignments.live().filter(assigned_to=staff).select_related("participant").order_by("assigned_at"))
    ids = [row.participant_id for row in live]
    mine = Interaction.objects.filter(audience="btw", participant_id__in=ids, created_by=staff, archived_at__isnull=True)
    last_touch = {row["participant_id"]: row["last"] for row in mine.values("participant_id").annotate(last=Max("occurred_at"))}
    followups = {}
    for row in mine.filter(follow_up_on__isnull=False).order_by("occurred_at").values("participant_id", "follow_up_on", "occurred_at"):
        followups[row["participant_id"]] = (row["follow_up_on"], row["occurred_at"])  # the latest one wins
    rows = []
    for item in live:
        person = item.participant
        touched = last_touch.get(person.pk)
        if touched and touched < item.assigned_at:
            touched = None
        due, set_at = followups.get(person.pk, (None, None))
        if due and touched and touched > set_at:
            due = None  # a later contact already followed up
        rows.append(dict(person=person, assignment=item, days_left=assignments.days_left(item), last_touch=touched,
                         call_back=due, due=bool(due and due <= today), never=touched is None))
    # Call-backs due first, then people not contacted yet, then the longest since last contact.
    rows.sort(key=lambda r: (0 if r["due"] else 1 if r["never"] else 2, r["call_back"] or date.max,
                             r["last_touch"] or timezone.now(), r["person"].last_name))
    page = Paginator(rows, 40).get_page(request.GET.get("page"))
    for row in page.object_list:
        row["complete"] = calling.completeness(row["person"])
        row["certified"] = calling.has_confirmed_certification(row["person"])
    start, end = calling.day_bounds(today)
    activity = calling.activity_rows(start, end, [staff.pk])
    panel = calls_tabs(request)
    return render(request, "participants/my_calls.html", context(request, page_title="Participants", active_participant_tab="directory",
        staff=staff, own_list=staff.pk == request.user.pk, staff_label=assignments.staff_name(staff), staff_picker=_staff_picker(request, staff),
        page_obj=page, total=len(rows), today=today, due_count=sum(1 for r in rows if r["due"]), never_count=sum(1 for r in rows if r["never"]),
        called_today=len({r["participant_id"] for r in activity if r["kind"] == "calls"}),
        activity_days=calling.ACTIVITY_DAYS, **panel))


class QuickCallForm(forms.Form):
    outcome = forms.ChoiceField(choices=[(k, label) for k, label, _ in calling.OUTCOMES], label="How did it go?",
                                widget=forms.RadioSelect(attrs={"class": "btw-chip-choices"}))
    call_back_on = forms.DateField(required=False, label="Call back on", widget=forms.DateInput(attrs={"type": "date"}),
                                   help_text="Puts them at the top of My calls on that day.")
    note = forms.CharField(required=False, max_length=1000, label="Note", widget=forms.Textarea(attrs={"rows": 3}),
                           help_text="What you learned or what they asked for.")
    operation_id = forms.UUIDField(widget=forms.HiddenInput, initial=uuid.uuid4)

    def clean(self):
        data = super().clean()
        if data.get("outcome") == "call_back" and not data.get("call_back_on"):
            self.add_error("call_back_on", "Pick the day to call back.")
        if data.get("call_back_on") and data["call_back_on"] < timezone.localdate():
            self.add_error("call_back_on", "Pick today or a later day.")
        return data


@workspace
@require_http_methods(["GET", "POST"])
def quick_call(request, participant_id):
    person = person_for(participant_id, editing=True)
    back = request.GET.get("return_to") or request.POST.get("return_to") or reverse("participants:my-calls")
    if not back.startswith("/"):
        back = reverse("participants:my-calls")
    form = QuickCallForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        from apps.crm import services
        label = calling.OUTCOME_LABELS[form.cleaned_data["outcome"]]
        note = form.cleaned_data["note"].strip()
        try:
            services.create_internal(actor=request.user, operation_id=form.cleaned_data["operation_id"], participant_id=person.pk, data={
                "activity_type": calling.OUTCOME_TYPES[form.cleaned_data["outcome"]], "direction": "outbound",
                "summary": (f"Call: {label}" + (f" — {note}" if note else ""))[:240], "outcome": label, "notes": note,
                "occurred_at": timezone.now(), "follow_up_on": form.cleaned_data["call_back_on"],
                "next_step": "Call back" if form.cleaned_data["call_back_on"] else ""})
        except (ValidationError, PermissionDenied) as exc:
            form.add_error(None, exc if isinstance(exc, ValidationError) else "Your role can't log calls for this person.")
        else:
            messages.success(request, f"Call logged: {label}.")
            return people_saved(request, back)
    ctx = context(request, participant=person, form=form, page_title="Log a call", save_label="Save call", back=back,
                  fields_template="internal/ui/section_fields.html", editor_return_label="list",
                  full_page_editor=request.headers.get("X-BTW-Editor") != "1")
    return editor_response(request, template="participants/compact_form.html", panel="internal/ui/record_form_panel.html", context=ctx)


def _week_start(request):
    try:
        value = date.fromisoformat(request.GET.get("week", ""))
    except ValueError:
        value = timezone.localdate()
    return value - timedelta(days=value.weekday())


@workspace
@require_http_methods(["GET"])
def scorecard(request):
    staff = _staff_for(request)
    if staff.pk == request.user.pk and not works_people(request.user):
        raise PermissionDenied
    monday = _week_start(request)
    last = min(monday + timedelta(days=6), timezone.localdate()) if monday <= timezone.localdate() else monday + timedelta(days=6)
    card = calling.scorecard(staff.pk, monday, last)
    from .models import Participant
    people = {p.pk: p for p in Participant.objects.filter(pk__in={r["participant_id"] for r in card["results"]})}
    results = [dict(r, person=people.get(r["participant_id"]), label=calling.RESULT_LABELS[r["kind"]]) for r in reversed(card["results"])]
    calls = card["totals"]["calls"]
    paid = sum(card["totals"][k] for k, _ in calling.RESULTS)
    base = reverse("participants:scorecard") + (f"?staff={staff.pk}&" if staff.pk != request.user.pk else "?")
    panel = calls_tabs(request)
    return render(request, "participants/scorecard.html", context(request, page_title="Participants", active_participant_tab="directory",
        staff=staff, staff_label=assignments.staff_name(staff), staff_picker=_staff_picker(request, staff), own=staff.pk == request.user.pk,
        monday=monday, sunday=monday + timedelta(days=6), card=card, results=results,
        activity_columns=calling.ACTIVITY, result_columns=calling.RESULTS,
        result_short=(("culture_index", "Culture Index"), ("resume", "Resumes"), ("certification", "Certs confirmed")),
        per_ten=round(10 * paid / calls, 1) if calls else None,
        prev_url=base + "week=" + (monday - timedelta(days=7)).isoformat(),
        next_url=base + "week=" + (monday + timedelta(days=7)).isoformat() if monday + timedelta(days=7) <= timezone.localdate() else "",
        my_calls_url=reverse("participants:my-calls") + (f"?staff={staff.pk}" if staff.pk != request.user.pk else ""), **panel))
