"""Results pay: managers approve a staff member's confirmed results for a week; approved results become pay.

Owner decisions (Dec 2, 2026): results only, no base pay; $5–$10 per result (rates set here);
Jason (a manager) approves for all recruiters. Approved lines flow into weekly payroll as
incentive lines, so they show on the person's pay stub and in My pay once payroll is approved.
"""
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.roles import manager
from apps.core.audit import record_audit

from .locks import compensation_lock
from .models import RESULT_KINDS, PayrollPeriod, ResultPayRate, ResultsPayApproval, ResultsPayLine


def paid_on_results(user):
    """Only recruiters (interns) are paid on results; managers and admins are tracked, never paid."""
    from apps.accounts.roles import roles_for
    roles = roles_for(user)
    return bool(user.is_active and not user.is_superuser and "recruiter" in roles and not roles & {"manager", "administrator"})


def require_approver(actor):
    if not manager(actor):
        raise PermissionDenied("Only managers and admins approve results pay.")


def rates():
    found = {row.kind: row.amount for row in ResultPayRate.objects.all()}
    return {kind: found.get(kind) for kind, _ in RESULT_KINDS}


@transaction.atomic
def set_rates(*, actor, values):
    require_approver(actor)
    before = rates()
    for kind, _ in RESULT_KINDS:
        amount = values.get(kind)
        if amount is not None and amount < 0:
            raise ValidationError("Rates can't be negative.")
        ResultPayRate.objects.update_or_create(kind=kind, defaults={"amount": amount, "updated_by": actor})
    after = rates()
    row = ResultPayRate.objects.order_by("kind").first()
    record_audit(actor=actor, action="reporting.results_pay.rates", instance=row, source="results_pay",
                 old_data={k: str(v) for k, v in before.items()}, new_data={k: str(v) for k, v in after.items()})
    return after


def paid_keys(keys):
    return set(ResultsPayLine.objects.filter(key__in=list(keys), is_active=True, approval__is_active=True).values_list("key", flat=True))


def week_results(user, monday):
    """This staff member's results for the week, each marked paid/already-paid elsewhere."""
    from apps.participants import calling
    start, end = calling.range_bounds(monday, monday + timedelta(days=6))
    rows = [r for r in calling.results_between(start, end) if r["staff_id"] == user.pk]
    paid = paid_keys(r["key"] for r in rows)
    approval = current_approval(user, monday)
    in_this = set(approval.lines.filter(is_active=True).values_list("key", flat=True)) if approval else set()
    for row in rows:
        row["paid_here"] = row["key"] in in_this
        row["paid_elsewhere"] = row["key"] in paid and row["key"] not in in_this
        row["removed"] = bool(approval and row["key"] in (approval.removed or []))
    return rows


def staff_profile(user):
    profile = getattr(user, "staff_profile", None)
    if profile is None:
        raise ValidationError("Add this person to the staff list (Settings → Staff) before approving their pay.")
    return profile


def current_approval(user, monday):
    profile = getattr(user, "staff_profile", None)
    if profile is None:
        return None
    return ResultsPayApproval.objects.filter(staff=profile, week_start=monday, is_active=True).first()


def _payroll_locked(monday):
    period = PayrollPeriod.objects.filter(starts_on=monday).first()
    return bool(period and period.state == "approved")


def approve_week(*, actor, user, monday, removed_keys=()):
    with compensation_lock():
        require_approver(actor)
        if monday.weekday() != 0:
            raise ValidationError("Choose a Monday.")
        if monday + timedelta(days=6) >= timezone.localdate():
            raise ValidationError("Approve a week after it ends (the Monday after).")
        if _payroll_locked(monday):
            raise ValidationError("Payroll for this week is already approved. Reopen it in Reports → Payroll first.")
        if not paid_on_results(user):
            raise ValidationError("Only recruiters are paid on results. Managers' and admins' results are tracked but not paid.")
        profile = staff_profile(user)
        if ResultsPayApproval.objects.filter(staff=profile, week_start=monday, is_active=True).exists():
            raise ValidationError("This week is already approved.")
        rows = week_results(user, monday)
        removed = {k for k in removed_keys if k}
        to_pay = [r for r in rows if r["key"] not in removed and not r["paid_elsewhere"]]
        amounts = rates()
        missing = sorted({r["kind"] for r in to_pay if amounts.get(r["kind"]) is None})
        if missing:
            labels = dict(RESULT_KINDS)
            raise ValidationError("Set a pay rate first for: " + ", ".join(labels[k] for k in missing) + ".")
        approval = ResultsPayApproval.objects.create(staff=profile, week_start=monday, approved_by=actor, approved_at=timezone.now(),
                                                     removed=sorted(removed & {r["key"] for r in rows}))
        for row in to_pay:
            ResultsPayLine.objects.create(approval=approval, staff=profile, kind=row["kind"], key=row["key"], participant_id=row["participant_id"],
                                          occurred_at=row["at"], occurred_on=timezone.localtime(row["at"]).date(), amount=amounts[row["kind"]])
        total = sum((amounts[r["kind"]] for r in to_pay), Decimal("0"))
        record_audit(actor=actor, action="reporting.results_pay.approved", instance=approval, source="results_pay",
                     new_data={"staff": str(profile.pk), "week": monday.isoformat(), "paid": len(to_pay), "removed": len(approval.removed), "total": str(total)})
        return approval


def undo_week(*, actor, approval):
    with compensation_lock():
        require_approver(actor)
        approval = ResultsPayApproval.objects.select_for_update().get(pk=approval.pk)
        if not approval.is_active:
            return approval
        if _payroll_locked(approval.week_start):
            raise ValidationError("Payroll for this week is already approved. Reopen it in Reports → Payroll first.")
        approval.is_active, approval.undone_by, approval.undone_at = False, actor, timezone.now()
        approval.save(update_fields=["is_active", "undone_by", "undone_at", "updated_at"])
        approval.lines.update(is_active=False)
        record_audit(actor=actor, action="reporting.results_pay.undone", instance=approval, source="results_pay",
                     new_data={"week": approval.week_start.isoformat()})
        return approval
