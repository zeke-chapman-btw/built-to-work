"""Settings → Import base44 pay: past work days, mileage and approved pay weeks from base44.

Rows are base44 DailyWorkReport records (one per person per event day). Amounts are kept exactly as base44
paid them (base44 used one-way straight-line miles + 20% and mileage tiers); nothing is recalculated.
Voided base44 days are skipped. Each import is one batch: it can be previewed first and removed again.

Pay weeks are compiled and approved for the weeks the rows fall in, so My pay, payroll history and event
costs fill in. Nothing is paid and no email is sent: these are records of pay that already happened.
"""
import json
import uuid
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

EASTERN = ZoneInfo("America/New_York")
ROLE_NAMES = {"staff": "Staff", "driver": "Driver", "staff_lead": "Staff Lead", "lead": "Staff Lead", "combined": "Combined"}
MARK = "Imported from base44 pay history"
SESSION_KEY = "base44_pay_rows"


def _money(value):
    try:
        return Decimal(str(value or "0").replace(",", "").replace("$", "") or "0").quantize(Decimal("0.01"))
    except InvalidOperation:
        raise ValidationError(f"Couldn't read the amount {value!r}.")


def _day(value):
    value = str(value or "").strip()
    for fmt in ("%Y-%m-%d", "%b %d, %Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    raise ValidationError(f"Couldn't read the date {value!r}.")


def parse(text):
    """Rows from JSON: a list of objects with base44's column names (or the short keys below)."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        raise ValidationError("That isn't valid import data.")
    rows = []
    for raw in data if isinstance(data, list) else []:
        get = lambda *keys: next((raw.get(k) for k in keys if raw.get(k) not in (None, "")), "")
        status = str(get("Status", "status")).strip().lower()
        rows.append(dict(
            staff_name=str(get("Staff Name", "staff")).strip(), staff_email=str(get("Staff Email", "email")).strip().lower(),
            event_name=str(get("Event Name", "event")).strip(), work_date=_day(get("Work Date", "date")),
            role=str(get("Role for the Day", "role")).strip().lower().replace(" ", "_") or "staff",
            base=_money(get("Base Rate", "base")), per_diem=_money(get("Per Diem", "per_diem")),
            miles=_money(get("Travel Miles", "miles")), travel=_money(get("Travel Reimbursement", "travel")),
            total=_money(get("Total Pay", "total")), voided=status.startswith("void")))
    if not rows:
        raise ValidationError("No rows found.")
    return rows


def _staff_index():
    from apps.staffing.models import StaffProfile
    index = {}
    for s in StaffProfile.objects.all():
        index.setdefault(("name", f"{s.first_name} {s.last_name}".strip().lower()), s)
        if s.email:
            index.setdefault(("email", s.email.strip().lower()), s)
    return index


def _event_for(name, dates):
    """The app event these base44 days belong to: same dates (setup day allowed), name as a tie-breaker."""
    from apps.events.models import Event
    first, last = min(dates), max(dates)
    lo = datetime.combine(first - timedelta(days=3), time.min, EASTERN)
    hi = datetime.combine(last + timedelta(days=1), time.max, EASTERN)
    found = list(Event.objects.filter(admin_preview_fixture__isnull=True, start_at__lte=hi, end_at__gte=lo - timedelta(days=1)))
    if len(found) > 1:
        words = {w for w in name.lower().replace("&", " ").split() if len(w) > 3}
        scored = sorted(found, key=lambda e: -len(words & set(e.name.lower().split())))
        if len(words & set(scored[0].name.lower().split())) > len(words & set(scored[1].name.lower().split())):
            return scored[0], []
        return None, found
    return (found[0] if found else None), found


def plan(rows):
    """What would be saved, with anything that needs a look. Read-only."""
    from apps.workdays.models import Workday, StaffRole
    staff = _staff_index()
    roles = {r.name: r for r in StaffRole.objects.all()}
    by_event = defaultdict(list)
    for r in rows:
        by_event[r["event_name"]].append(r)
    events, problems, keep, skipped = {}, [], [], []
    for name, items in by_event.items():
        event, options = _event_for(name, [r["work_date"] for r in items])
        events[name] = event
        if event is None:
            problems.append(f"No app event matches “{name}” ({min(r['work_date'] for r in items):%b %d}–{max(r['work_date'] for r in items):%b %d})."
                            + (" Possible: " + ", ".join(e.name for e in options) if options else ""))
    seen = set()
    for r in rows:
        if r["voided"]:
            skipped.append((r, "Voided in base44"))
            continue
        person = staff.get(("email", r["staff_email"])) if r["staff_email"] else None
        person = person or staff.get(("name", r["staff_name"].lower()))
        event = events.get(r["event_name"])
        role = roles.get(ROLE_NAMES.get(r["role"], r["role"].replace("_", " ").title()))
        if person is None:
            problems.append(f"No staff member named {r['staff_name']}.")
            continue
        if role is None:
            problems.append(f"No day role called “{r['role']}”.")
            continue
        if event is None:
            continue
        key = (event.pk, person.pk, r["work_date"])
        if key in seen:
            skipped.append((r, "Same person and day listed twice"))
            continue
        seen.add(key)
        if Workday.objects.filter(event=event, staff=person, work_date=r["work_date"], is_active=True).exists():
            skipped.append((r, "Already in the app"))
            continue
        if r["base"] + r["per_diem"] + r["travel"] != r["total"]:
            problems.append(f"{r['staff_name']} {r['work_date']:%b %d}: pay parts don't add up to the total (${r['total']}).")
        keep.append(dict(r, staff=person, event=event, role_obj=role))
    weeks = sorted({r["work_date"] - timedelta(days=r["work_date"].weekday()) for r in keep})
    totals = defaultdict(lambda: defaultdict(Decimal))
    for r in keep:
        for bucket in ("event:" + r["event"].name, "person:" + str(r["staff"]), "week:" + str(r["work_date"] - timedelta(days=r["work_date"].weekday()))):
            totals[bucket]["days"] += 1
            totals[bucket]["total"] += r["total"]
    return dict(rows=keep, skipped=skipped, problems=sorted(set(problems)), weeks=weeks, events=events,
                totals={k: dict(v) for k, v in totals.items()}, grand=sum((r["total"] for r in keep), Decimal("0")))


def _history_mileage_rate(actor):
    """One rate record that base44 mileage points to (each trip keeps its own paid amount).

    Dated and timestamped before every real rate so it is never picked for new pay or shown as the current rate."""
    from apps.workdays.models import CompensationRate
    existing = CompensationRate.objects.filter(kind="mileage", reason=MARK).first()
    if existing:
        return existing
    earliest = CompensationRate.objects.filter(kind="mileage").order_by("effective_from", "created_at").first()
    rate = CompensationRate.objects.create(kind="mileage", amount=earliest.amount if earliest else Decimal("0"),
                                           effective_from=date(2000, 1, 1), created_by=actor, reason=MARK)
    CompensationRate.objects.filter(pk=rate.pk).update(created_at=datetime(2000, 1, 1, tzinfo=EASTERN))
    return rate


@transaction.atomic
def save(*, actor, rows, approve_weeks=True):
    from apps.workdays.models import MileageTrip, Workday
    result = plan(rows)
    if result["problems"]:
        raise ValidationError(result["problems"])
    batch = uuid.uuid4().hex[:10]
    now = timezone.now()
    note = f"{MARK} (batch {batch})"
    rate = None
    numbers = defaultdict(int)
    for r in result["rows"]:
        trip = None
        if r["travel"] > 0 or r["miles"] > 0:
            rate = rate or _history_mileage_rate(actor)
            key = (r["event"].pk, r["staff"].pk)
            if key not in numbers:
                numbers[key] = MileageTrip.objects.filter(event=r["event"], staff=r["staff"]).count()
            numbers[key] += 1
            one_way = r["miles"]
            round_trip = one_way * 2
            trip = MileageTrip.objects.create(
                event=r["event"], staff=r["staff"], number=numbers[key], claim_date=r["work_date"],
                travel_start=r["work_date"], travel_end=r["work_date"], one_way_miles=one_way, round_trip_miles=round_trip,
                rate=rate, rate_amount=(r["travel"] / round_trip).quantize(Decimal("0.0001")) if round_trip else Decimal("0"),
                amount=r["travel"], status="approved", source="manager", approved_at=now, approved_by=actor,
                created_by=actor, updated_by=actor, reason=note + " · base44 mileage tier, one way")
        Workday.objects.create(
            event=r["event"], staff=r["staff"], work_date=r["work_date"], role=r["role_obj"], role_name=r["role_obj"].name,
            drove=trip is not None, trip=trip, source="manager", submitted_at=None,
            effective_checkin_at=datetime.combine(r["work_date"], time(8, 0), EASTERN),
            approval="approved", approved_at=now, approved_by=actor, pay_amount=r["base"],
            per_diem="eligible" if r["per_diem"] > 0 else "ineligible", per_diem_amount=r["per_diem"],
            created_by=actor, updated_by=actor, reason=note)
    weeks_done = []
    if approve_weeks:
        from apps.reporting import payroll
        from apps.reporting.models import PayrollPeriod
        for week in result["weeks"]:
            period = PayrollPeriod.objects.filter(starts_on=week).first()
            if period and period.state == "approved":
                continue  # an approved week in the app is left alone
            version = payroll.compile_payroll(actor=actor, starts_on=week, why=note,
                                              expected_revision=period.revision if period else None)
            period = PayrollPeriod.objects.get(starts_on=week)
            payroll.approve_payroll(actor=actor, starts_on=week, expected_revision=period.revision, why=note)
            weeks_done.append(week)
    return dict(batch=batch, days=len(result["rows"]), weeks=weeks_done, total=result["grand"])


@transaction.atomic
def undo(*, actor, batch):
    """Take one import batch back out the way any payroll correction works: the pay weeks it approved are
    reopened (their approved versions stay in history) and its work days and mileage are voided."""
    from apps.workdays.models import MileageTrip, Workday
    from apps.reporting import payroll
    from apps.reporting.models import PayrollPeriod
    note = f"{MARK} (batch {batch})"
    days = Workday.objects.filter(reason=note, is_active=True)
    weeks = {d - timedelta(days=d.weekday()) for d in days.values_list("work_date", flat=True)}
    for period in PayrollPeriod.objects.filter(starts_on__in=weeks, state="approved"):
        payroll.reopen_payroll(actor=actor, starts_on=period.starts_on, expected_revision=period.revision,
                               why=f"Undo {note}")
    trips = list(days.exclude(trip=None).values_list("trip_id", flat=True))
    count = days.update(is_active=False, updated_by=actor)
    MileageTrip.objects.filter(pk__in=trips).update(status="void", updated_by=actor)
    return count, sorted(weeks)


# ------------------------------------------------------------------ page

def _admin(user):
    if not (user.is_authenticated and user.is_superuser):
        raise PermissionDenied


@login_required
@require_http_methods(["GET", "POST"])
def import_page(request):
    _admin(request.user)
    from apps.internal_ui.views import _staff_context
    preview, error, done = None, "", None
    action = request.POST.get("action", "")
    if request.method == "POST" and action == "preview":
        try:
            rows = parse(request.POST.get("data", ""))
            preview = plan(rows)
            request.session[SESSION_KEY] = request.POST.get("data", "")
        except ValidationError as exc:
            error = " ".join(exc.messages)
    elif request.method == "POST" and action == "save":
        try:
            from apps.reporting.access import can_approve_payroll
            approver = can_approve_payroll(request.user)
            done = save(actor=request.user, rows=parse(request.session.get(SESSION_KEY, "")), approve_weeks=approver)
            request.session.pop(SESSION_KEY, None)
            messages.success(request, f"Imported {done['days']} work days (${done['total']:,.2f})"
                             + (f" and approved {len(done['weeks'])} pay weeks." if approver else
                                ". Pay weeks weren't approved because your account doesn't have weekly payroll approval turned on; approve them from Reports → Payroll.")
                             + f" Batch {done['batch']}.")
            return redirect("workdays:base44-pay")
        except ValidationError as exc:
            error = " ".join(exc.messages)
    elif request.method == "POST" and action == "undo":
        count, weeks = undo(actor=request.user, batch=request.POST.get("batch", "")[:20])
        messages.success(request, f"Voided {count} imported work days. {len(weeks)} pay weeks were reopened; compile and approve them again from Payroll.")
        return redirect("workdays:base44-pay")
    from apps.workdays.models import Workday
    batches = sorted({r.split("batch ")[-1].rstrip(")") for r in Workday.objects.filter(reason__startswith=MARK, is_active=True).values_list("reason", flat=True)})
    return render(request, "workdays/base44_pay.html", _staff_context(request, page_title="Import base44 pay", preview=preview,
                                                                       error=error, batches=batches))
