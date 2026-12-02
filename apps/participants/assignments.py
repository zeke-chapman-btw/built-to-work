"""Assigning participants to staff so work isn't done twice.

Rules (owner decisions, Dec 2, 2026):
- One person is assigned to one staff member at a time.
- Managers and admins assign, reassign and release.
- An assignment ends on its own after 30 days with no activity by the assigned
  person. Activity = a call/touchpoint, text, email, or profile/document change.
- Recruiters can always edit the people assigned to them. A per-staff setting
  ("Edit every participant") lets them edit everyone.
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts.roles import manager, roles_for
from apps.core.audit import record_audit

from .assignment_models import ParticipantAssignment

ACTIVITY_DAYS = 30
MAX_BATCH = 500


def _cutoff(now=None):
    return (now or timezone.now()) - timedelta(days=ACTIVITY_DAYS)


def live_q(now=None, prefix=""):
    """Open and touched within the last 30 days."""
    return Q(**{prefix + "ended_at__isnull": True, prefix + "last_activity_at__gte": _cutoff(now)})


def live():
    return ParticipantAssignment.objects.filter(live_q())


def _root(participant_id):
    from .identity import canonical_id
    return canonical_id(int(participant_id))


def current_for(participant_id):
    return live().filter(participant_id=_root(participant_id)).select_related("assigned_to", "assigned_to__staff_profile").first()


def current_map(participant_ids):
    rows = live().filter(participant_id__in=list(participant_ids)).select_related("assigned_to", "assigned_to__staff_profile")
    return {row.participant_id: row for row in rows}


def days_left(assignment, now=None):
    remaining = assignment.last_activity_at + timedelta(days=ACTIVITY_DAYS) - (now or timezone.now())
    return max(0, remaining.days + (1 if remaining.seconds else 0))


def staff_name(user):
    profile = getattr(user, "staff_profile", None)
    if profile:
        return f"{profile.first_name} {profile.last_name}".strip()
    return user.get_full_name() or user.username


def assignable_staff():
    """Active staff who can work participants: recruiters, managers and admins."""
    users = get_user_model().objects.filter(is_active=True, is_staff=True, customer_identity__isnull=True,
                                            participant_account__isnull=True).select_related("staff_profile").prefetch_related("groups")
    result = [u for u in users if roles_for(u) & {"recruiter", "manager", "administrator"}]
    return sorted(result, key=lambda u: staff_name(u).lower())


def require_assigner(actor):
    if not manager(actor):
        raise PermissionDenied("Only managers and admins can assign people.")


def _close_stale(participant_ids, now):
    """Mark open-but-expired rows as ended so the one-open-row rule holds."""
    stale = ParticipantAssignment.objects.filter(participant_id__in=participant_ids, ended_at__isnull=True,
                                                 last_activity_at__lt=_cutoff(now))
    for row in stale:
        row.ended_at = row.last_activity_at + timedelta(days=ACTIVITY_DAYS)
        row.end_reason = ParticipantAssignment.EndReason.EXPIRED
        row.save(update_fields=["ended_at", "end_reason"])


@transaction.atomic
def assign(*, actor, participant_ids, assignee, take_over=False):
    """Assign people to one staff member. Returns (assigned_count, skipped_count).

    People already assigned to someone else are skipped unless take_over is set.
    People already assigned to this staff member keep their current assignment.
    """
    require_assigner(actor)
    if assignee.pk not in {u.pk for u in assignable_staff()}:
        raise ValidationError("Choose an active recruiter or manager.")
    from .models import Participant
    roots = sorted({_root(pk) for pk in participant_ids})
    if len(roots) > MAX_BATCH:
        raise ValidationError(f"Assign up to {MAX_BATCH} people at a time. Narrow the filters and try again.")
    people = list(Participant.objects.select_for_update().filter(pk__in=roots, kind="person", archived_at__isnull=True).values_list("pk", flat=True))
    now = timezone.now()
    _close_stale(people, now)
    open_rows = {row.participant_id: row for row in ParticipantAssignment.objects.select_for_update().filter(participant_id__in=people, ended_at__isnull=True)}
    assigned = skipped = 0
    for pk in people:
        current = open_rows.get(pk)
        if current and current.assigned_to_id == assignee.pk:
            skipped += 1
            continue
        if current and not take_over:
            skipped += 1
            continue
        if current:
            current.ended_at, current.ended_by, current.end_reason = now, actor, ParticipantAssignment.EndReason.REASSIGNED
            current.save(update_fields=["ended_at", "ended_by", "end_reason"])
        row = ParticipantAssignment.objects.create(participant_id=pk, assigned_to=assignee, assigned_by=actor,
                                                   assigned_at=now, last_activity_at=now)
        record_audit(actor=actor, action="participant.assignment.assigned", instance=row, source="participant_assignments",
                     old_data={"assigned_to": str(current.assigned_to_id)} if current else None,
                     new_data={"assigned_to": str(assignee.pk)})
        assigned += 1
    skipped += len(roots) - len(people)
    return assigned, skipped


@transaction.atomic
def release(*, actor, participant_id):
    require_assigner(actor)
    row = ParticipantAssignment.objects.select_for_update().filter(participant_id=_root(participant_id), ended_at__isnull=True).first()
    if not row:
        return None
    row.ended_at, row.ended_by, row.end_reason = timezone.now(), actor, ParticipantAssignment.EndReason.RELEASED
    row.save(update_fields=["ended_at", "ended_by", "end_reason"])
    record_audit(actor=actor, action="participant.assignment.released", instance=row, source="participant_assignments",
                 old_data={"assigned_to": str(row.assigned_to_id)})
    return row


def touch(user, participant_id):
    """Activity by the assigned person restarts their 30 days. Others' activity doesn't."""
    if not getattr(user, "pk", None):
        return 0
    return live().filter(participant_id=_root(participant_id), assigned_to_id=user.pk).update(last_activity_at=timezone.now())


def edits_everyone(user):
    profile = getattr(user, "staff_profile", None) if getattr(user, "pk", None) else None
    if profile is None and getattr(user, "pk", None):
        from apps.staffing.models import StaffProfile
        profile = StaffProfile.objects.filter(user_id=user.pk).first()
    return bool(profile and profile.is_active and profile.edit_all_participants)


def can_work_person(user, participant_id):
    """True when a recruiter may edit this person: assigned to them, or the edit-everyone setting is on."""
    if not (getattr(user, "is_authenticated", False) and user.is_active and user.is_staff):
        return False
    if not (roles_for(user) & {"recruiter", "manager", "administrator"}):
        return False
    if edits_everyone(user):
        return True
    return live().filter(participant_id=_root(participant_id), assigned_to_id=user.pk).exists()


@transaction.atomic
def set_edit_everyone(*, actor, profile_id, enabled, expected_revision):
    from apps.staffing.models import StaffProfile
    from apps.staffing import services as profiles
    require_assigner(actor)
    profile = StaffProfile.objects.select_for_update().get(pk=profile_id)
    profiles.revision(profile, expected_revision)
    before = profile.edit_all_participants
    profile.edit_all_participants = bool(enabled)
    profile.save(update_fields=["edit_all_participants", "updated_at"])
    record_audit(actor=actor, action="staff.edit_all_participants", instance=profile, source="participant_assignments",
                 old_data={"edit_all_participants": before}, new_data={"edit_all_participants": profile.edit_all_participants})
    return profile
