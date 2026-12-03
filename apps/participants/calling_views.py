"""My calls (the intern's daily list), the quick call log, and the scorecard."""
import uuid
from datetime import date, timedelta

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Max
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


def recruiting_page(request, template, **ctx):
    from apps.recruiting.views import page
    return page(request, template, **ctx)


def works_people(user):
    return bool(roles_for(user) & {"recruiter", "manager", "administrator"})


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
    return recruiting_page(request, "participants/my_calls.html", page_title="Recruiting",
        staff=staff, own_list=staff.pk == request.user.pk, staff_label=assignments.staff_name(staff), staff_picker=_staff_picker(request, staff),
        page_obj=page, total=len(rows), today=today, due_count=sum(1 for r in rows if r["due"]), never_count=sum(1 for r in rows if r["never"]),
        called_today=len({r["participant_id"] for r in activity if r["kind"] == "calls"}),
        activity_days=calling.ACTIVITY_DAYS, can_assign_people=manager(request.user))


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
    back = request.GET.get("return_to") or request.POST.get("return_to") or reverse("recruiting:calls")
    if not back.startswith("/"):
        back = reverse("recruiting:calls")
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
    show = request.GET.get("show", "")
    if show not in dict(calling.LOG_KINDS):
        show = ""
    log_page = Paginator(calling.activity_log(staff.pk, monday, last, show), 50).get_page(request.GET.get("page"))
    from .models import Participant as _P
    log_people = {p.pk: p for p in _P.objects.filter(pk__in={e["participant_id"] for e in log_page.object_list})}
    for entry in log_page.object_list:
        entry["person"] = log_people.get(entry["participant_id"])
    calls = card["totals"]["calls"]
    paid = sum(card["totals"][k] for k, _ in calling.RESULTS)
    base = reverse("recruiting:calls-scorecard") + (f"?staff={staff.pk}&" if staff.pk != request.user.pk else "?")
    return recruiting_page(request, "participants/scorecard.html", page_title="Recruiting",
        staff=staff, staff_label=assignments.staff_name(staff), staff_picker=_staff_picker(request, staff), own=staff.pk == request.user.pk,
        monday=monday, sunday=monday + timedelta(days=6), card=card, results=results,
        activity_columns=calling.ACTIVITY, result_columns=calling.RESULTS,
        result_short=(("culture_index", "Culture Index"), ("resume", "Resumes"), ("certification", "Certs confirmed")),
        per_ten=round(10 * paid / calls, 1) if calls else None,
        prev_url=base + "week=" + (monday - timedelta(days=7)).isoformat(),
        next_url=base + "week=" + (monday + timedelta(days=7)).isoformat() if monday + timedelta(days=7) <= timezone.localdate() else "",
        own_list=staff.pk == request.user.pk, can_assign_people=manager(request.user),
        log_page=log_page, show=show, log_kinds=calling.LOG_KINDS,
        log_base=reverse("recruiting:calls-scorecard") + "?" + (f"staff={staff.pk}&" if staff.pk != request.user.pk else "") + f"week={monday.isoformat()}")


# ---- results pay (step 4) --------------------------------------------------

class RatesForm(forms.Form):
    def __init__(self, *args, current=None, **kwargs):
        super().__init__(*args, **kwargs)
        for key, label in calling.RESULTS:
            self.fields[key] = forms.DecimalField(label=label + " ($)", required=False, min_value=0, max_digits=8, decimal_places=2,
                                                  initial=(current or {}).get(key), help_text="Blank = not set yet.")


@workspace
@require_http_methods(["GET", "POST"])
def results_rates(request):
    from apps.reporting import results_pay
    if not manager(request.user):
        raise PermissionDenied
    back = request.GET.get("return_to") or request.POST.get("return_to") or reverse("workdays:settings")
    if not back.startswith("/"):
        back = reverse("workdays:settings")
    form = RatesForm(request.POST or None, current=results_pay.rates())
    if request.method == "POST" and form.is_valid():
        results_pay.set_rates(actor=request.user, values={k: form.cleaned_data.get(k) for k, _ in calling.RESULTS})
        messages.success(request, "Pay rates saved.")
        return people_saved(request, back)
    ctx = context(request, form=form, page_title="Results pay rates", save_label="Save rates", back=back, editor_return_label="pay settings",
                  form_description="What each confirmed result pays. Applies to weeks approved from now on.",
                  fields_template="participants/assignment_fields.html", full_page_editor=request.headers.get("X-BTW-Editor") != "1")
    return editor_response(request, template="participants/compact_form.html", panel="internal/ui/record_form_panel.html", context=ctx)


@workspace
@require_http_methods(["GET", "POST"])
def results_approval(request):
    """Jason's weekly review: one staff member's results for a finished week → approve (minus any he takes out)."""
    from apps.reporting import results_pay
    if not manager(request.user):
        raise PermissionDenied
    paid = [u for u in assignments.assignable_staff() if results_pay.paid_on_results(u)]
    wanted = request.GET.get("staff")
    staff = next((u for u in paid if str(u.pk) == wanted), paid[0] if paid else None)
    if staff is None:
        return render(request, "reporting/results_pay.html", dict(page_title="Results pay", no_recruiters=True))
    picker = [dict(id=str(u.pk), name=assignments.staff_name(u), selected=u.pk == staff.pk) for u in paid]
    today = timezone.localdate()
    try:
        monday = date.fromisoformat(request.GET.get("week", ""))
    except ValueError:
        monday = today - timedelta(days=today.weekday() + 7)  # last full week
    monday -= timedelta(days=monday.weekday())
    url = reverse("reporting:results-pay") + f"?staff={staff.pk}&week={monday.isoformat()}"
    if request.method == "POST":
        try:
            if request.POST.get("action") == "undo":
                approval = results_pay.current_approval(staff, monday)
                if approval:
                    results_pay.undo_week(actor=request.user, approval=approval)
                    messages.success(request, "Approval undone. Nothing from this week will be paid until it's approved again.")
            else:
                approval = results_pay.approve_week(actor=request.user, user=staff, monday=monday, removed_keys=request.POST.getlist("remove"))
                messages.success(request, f"Approved {approval.lines.count()} result(s). They'll be on the {monday:%b %-d} payroll week.")
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        from django.shortcuts import redirect
        return redirect(url)
    rows = results_pay.week_results(staff, monday)
    amounts = results_pay.rates()
    from .models import Participant
    people = {p.pk: p for p in Participant.objects.filter(pk__in={r["participant_id"] for r in rows})}
    for row in rows:
        row["person"] = people.get(row["participant_id"])
        row["label"] = calling.RESULT_LABELS[row["kind"]]
        row["rate"] = amounts.get(row["kind"])
    approval = results_pay.current_approval(staff, monday)
    payable = [r for r in rows if not r["paid_elsewhere"] and (r["paid_here"] if approval else True)]
    total = sum((r["rate"] or 0) for r in payable if not r["removed"]) if all(r["rate"] is not None for r in payable) else None
    week_done = monday + timedelta(days=6) < today
    return render(request, "reporting/results_pay.html", dict(page_title="Results pay",
        staff=staff, staff_label=assignments.staff_name(staff), staff_picker=picker, monday=monday, sunday=monday + timedelta(days=6),
        rows=rows, rates=[(label, f"${amounts[key]}" if amounts.get(key) is not None else None) for key, label in calling.RESULTS], approval=approval, total=total,
        missing_rate=any(r["rate"] is None for r in payable), week_done=week_done,
        prev_url=reverse("reporting:results-pay") + f"?staff={staff.pk}&week={(monday - timedelta(days=7)).isoformat()}",
        next_url=(reverse("reporting:results-pay") + f"?staff={staff.pk}&week={(monday + timedelta(days=7)).isoformat()}") if monday + timedelta(days=7) <= today else "",
        scorecard_url=reverse("recruiting:calls-scorecard") + f"?staff={staff.pk}&week={monday.isoformat()}",
        payroll_url=reverse("reporting:payroll", args=[monday.isoformat()])))


# ---- Recruiting → Calls → Assign people -----------------------------------

ASSIGN_FILTERS = ("q", "channel", "event", "acquired_from", "acquired_to", "trade_interest", "location", "employment", "sort")


@workspace
@require_http_methods(["GET", "POST"])
def assign_people(request):
    """Pick people to give a recruiter: tick a few, or take everyone matching the filters."""
    if not manager(request.user):
        raise PermissionDenied
    from django.shortcuts import redirect
    from .discovery import discover
    params = request.GET.copy()
    params.setdefault("sort", "newest")
    shown = params.get("assigned", "unassigned")
    try:
        form, population, criteria = discover(request.user, {k: v for k, v in params.items() if k in ASSIGN_FILTERS})
    except ValidationError:
        form, population = None, None
    if population is None:
        from .models import Participant
        population = Participant.objects.none()
    open_rows = assignments.live()
    if shown == "unassigned":
        population = population.exclude(pk__in=open_rows.values("participant_id"))
    elif shown != "any":
        population = population.filter(pk__in=open_rows.filter(assigned_to_id=shown).values("participant_id"))
    here = request.get_full_path()
    if request.method == "POST":
        action = request.POST.get("action")
        if request.POST.get("scope") == "all":
            ids = list(population.values_list("pk", flat=True)[:assignments.MAX_BATCH + 1])
        else:
            ids = [int(v) for v in request.POST.getlist("people") if v.isdigit()]
        try:
            if not ids:
                raise ValidationError("Tick at least one person first.")
            if len(ids) > assignments.MAX_BATCH:
                raise ValidationError(f"That's more than {assignments.MAX_BATCH} people. Narrow the filters first.")
            if action == "release":
                done = sum(1 for pk in ids if assignments.release(actor=request.user, participant_id=pk))
                messages.success(request, f"Released {done} {'person' if done == 1 else 'people'} back to the pool.")
            else:
                value = request.POST.get("assignee", "")
                chosen = next((u for u in assignments.assignable_staff() if str(u.pk) == value), None)
                if not chosen:
                    raise ValidationError("Choose who to assign them to.")
                done, skipped = assignments.assign(actor=request.user, participant_ids=ids, assignee=chosen,
                                                   take_over=request.POST.get("take_over") == "1")
                note = f" {skipped} skipped (already assigned)." if skipped else ""
                messages.success(request, f"Assigned {done} {'person' if done == 1 else 'people'} to {assignments.staff_name(chosen)}.{note}")
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        return redirect(here)
    total = population.count()
    page = Paginator(population if population.ordered else population.order_by("-pk"), 50).get_page(request.GET.get("page"))
    current = assignments.current_map([p.pk for p in page.object_list])
    rows = [dict(person=p, assigned=assignments.staff_name(current[p.pk].assigned_to) if p.pk in current else "") for p in page.object_list]
    staff_options = [dict(id=str(u.pk), name=assignments.staff_name(u)) for u in assignments.assignable_staff()]
    keep = request.GET.copy()
    keep.pop("page", None)
    return recruiting_page(request, "participants/calls_assign.html", page_title="Recruiting", form=form, rows=rows, page_obj=page,
        total=total, shown=shown, staff_options=staff_options, max_batch=assignments.MAX_BATCH, keep_query=keep.urlencode(),
        filter_fields=[form[name] for name in ASSIGN_FILTERS if form is not None and name in form.fields and name != "sort"],
        sort_field=form["sort"] if form is not None else None, can_assign_people=True, own_list=True, staff=request.user)


@workspace
@require_http_methods(["GET"])
def team(request):
    """Everyone's calls, touchpoints, profile updates and results for a week, side by side (managers/admins)."""
    if not manager(request.user):
        raise PermissionDenied
    from apps.reporting.results_pay import paid_on_results
    monday = _week_start(request)
    today = timezone.localdate()
    last = min(monday + timedelta(days=6), today) if monday <= today else monday + timedelta(days=6)
    totals = calling.team_totals(monday, last)
    assigned = {row["assigned_to_id"]: row["n"] for row in assignments.live().values("assigned_to_id").annotate(n=Count("pk"))}
    rows = []
    for user in assignments.assignable_staff():
        counts = totals.get(user.pk) or {k: 0 for k, _ in calling.ACTIVITY + calling.RESULTS}
        rows.append(dict(user=user, name=assignments.staff_name(user), counts=counts, assigned=assigned.get(user.pk, 0),
                         paid=paid_on_results(user), busy=sum(counts.values()) + assigned.get(user.pk, 0)))
    rows.sort(key=lambda r: (-r["busy"], r["name"].lower()))
    sums = {k: sum(r["counts"][k] for r in rows) for k, _ in calling.ACTIVITY + calling.RESULTS}
    base = reverse("recruiting:calls-team") + "?week="
    return recruiting_page(request, "participants/calls_team.html", page_title="Recruiting", rows=rows, sums=sums,
        assigned_total=sum(r["assigned"] for r in rows), monday=monday, sunday=monday + timedelta(days=6),
        activity_columns=calling.ACTIVITY, result_short=(("culture_index", "Culture Index"), ("resume", "Resumes"), ("certification", "Certs confirmed")),
        prev_url=base + (monday - timedelta(days=7)).isoformat(),
        next_url=base + (monday + timedelta(days=7)).isoformat() if monday + timedelta(days=7) <= today else "",
        can_assign_people=True, own_list=True, staff=request.user)
