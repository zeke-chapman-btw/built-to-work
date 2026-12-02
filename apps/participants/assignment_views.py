"""Manager pages for assigning participants to recruiters (and interns)."""
from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from apps.accounts.roles import manager
from apps.internal_ui.people_editors import people_saved
from apps.internal_ui.record_editors import editor_response

from . import assignments
from .workspace_views import workspace, context, person_for, _criteria_from_request


def _staff_choices(blank):
    return [("", blank)] + [(str(u.pk), assignments.staff_name(u)) for u in assignments.assignable_staff()]


def _chosen(value):
    for user in assignments.assignable_staff():
        if str(user.pk) == value:
            return user
    raise ValidationError("Choose an active recruiter or manager.")


class AssignPeopleForm(forms.Form):
    assignee = forms.ChoiceField(label="Assign to")
    take_over = forms.BooleanField(required=False, label="Also take over people already assigned to someone else",
        help_text="Leave off so nobody's current work gets moved.")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["assignee"].choices = _staff_choices("Choose a staff member")


class PersonAssignmentForm(forms.Form):
    assignee = forms.ChoiceField(label="Assigned to", required=False,
        help_text="Choose nobody to release them back to the pool.")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["assignee"].choices = _staff_choices("Nobody")


def _editor(request, ctx):
    ctx.update(save_label=ctx.pop("submit_label"), back=ctx.pop("return_url"), fields_template="participants/assignment_fields.html",
               editor_return_label="list", full_page_editor=request.headers.get("X-BTW-Editor") != "1")
    return editor_response(request, template="participants/compact_form.html", panel="internal/ui/record_form_panel.html", context=ctx)


@workspace
@require_http_methods(["GET", "POST"])
def assign_people(request):
    """Assign everyone matching the current Participants filters."""
    if not manager(request.user):
        raise PermissionDenied
    from .discovery import discover, query_string
    try:
        form_criteria, population, criteria = discover(request.user, _criteria_from_request(request))
    except ValidationError as exc:
        raise PermissionDenied("; ".join(exc.messages))
    if not form_criteria.is_valid():
        raise PermissionDenied("Fix the search filters first.")
    listing = reverse("participants:staff-directory") + "?" + query_string(criteria)
    ids = list(population.values_list("pk", flat=True)[:assignments.MAX_BATCH + 1])
    total = population.count()
    current = assignments.current_map(ids)
    form = AssignPeopleForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if total > assignments.MAX_BATCH:
            form.add_error(None, f"{total} people match. Narrow the filters to {assignments.MAX_BATCH} or fewer.")
        else:
            try:
                done, skipped = assignments.assign(actor=request.user, participant_ids=ids,
                    assignee=_chosen(form.cleaned_data["assignee"]), take_over=form.cleaned_data["take_over"])
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                note = f" {skipped} skipped (already assigned)." if skipped else ""
                messages.success(request, f"Assigned {done} {'person' if done == 1 else 'people'}.{note}")
                return people_saved(request, listing)
    taken = len(current)
    description = (f"{total} {'person matches' if total == 1 else 'people match'} your current filters."
                   + (f" {taken} already assigned to someone." if taken else "")
                   + (f" Narrow the filters to {assignments.MAX_BATCH} or fewer to assign them." if total > assignments.MAX_BATCH else ""))
    return _editor(request, context(request, form=form, page_title="Assign people", form_description=description,
        submit_label="Assign" if total <= assignments.MAX_BATCH else "Too many to assign", return_url=listing))


@workspace
@require_http_methods(["GET", "POST"])
def person_assignment(request, participant_id):
    if not manager(request.user):
        raise PermissionDenied
    person = person_for(participant_id, editing=True)
    current = assignments.current_for(person.pk)
    profile_url = reverse("participants:staff-profile", args=[person.pk])
    form = PersonAssignmentForm(request.POST or None, initial={"assignee": str(current.assigned_to_id) if current else ""})
    if request.method == "POST" and form.is_valid():
        try:
            value = form.cleaned_data["assignee"]
            if not value:
                assignments.release(actor=request.user, participant_id=person.pk)
                messages.success(request, "Released. They're back in the pool.")
            elif current and str(current.assigned_to_id) == value:
                messages.success(request, "No change.")
            else:
                assignments.assign(actor=request.user, participant_ids=[person.pk], assignee=_chosen(value), take_over=True)
                messages.success(request, "Assigned.")
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            return people_saved(request, "participants:staff-profile", participant_id=person.pk)
    if current:
        description = (f"Assigned to {assignments.staff_name(current.assigned_to)} since {timezone.localtime(current.assigned_at):%b %-d}. "
                       f"Releases on its own in {assignments.days_left(current)} days without activity.")
    else:
        description = "Not assigned to anyone."
    return _editor(request, context(request, participant=person, form=form, page_title="Assignment",
        form_description=description, submit_label="Save", return_url=profile_url))
