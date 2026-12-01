"""Numbers for Reports & Analytics → Insights.

Everything is worked out from records already in the app; nothing here is typed in except ad spend.
Small groups are flagged so nobody reads too much into a handful of people.
"""
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from statistics import mean, median
from zoneinfo import ZoneInfo

from django.db.models import Min, Q
from django.utils import timezone

from .models import MarketingSpend, QualificationRules
from .qualification import evaluate

EASTERN = ZoneInfo("America/New_York")
SMALL = 10  # below this many, numbers are shown with a "small group" note
ZERO = Decimal("0")


def _bounds(start, end):
    return (datetime.combine(start, time.min, EASTERN), datetime.combine(end + timedelta(days=1), time.min, EASTERN))


def _per(total, count):
    if total is None or not count:
        return None
    return (Decimal(total) / count).quantize(Decimal("0.01"))


def _rate(part, whole):
    return round(100 * part / whole) if whole else None


def _avg(values):
    values = [v for v in values if v is not None]
    return round(mean(values), 1) if values else None


def _mid(values):
    values = [v for v in values if v is not None]
    return round(median(values), 1) if values else None


# ------------------------------------------------------------------ shared pieces

def shared_people():
    from apps.recruiting.models import CandidateDisclosure
    return set(CandidateDisclosure.objects.values_list("participant_id", flat=True))


def hires(actor):
    """{candidate pk: confirmed datetime} for BTW-confirmed hires, with the candidate rows."""
    from apps.reporting.metrics import _confirmed_hires
    rows = list(_confirmed_hires(actor, {}).select_related("opportunity__need"))
    return rows


def spend_between(start, end, channel=None):
    """Ad spend that falls in the period, sharing out multi-day rows by the days that overlap."""
    total = ZERO
    qs = MarketingSpend.objects.filter(starts_on__lte=end, ends_on__gte=start)
    if channel:
        qs = qs.filter(channel=channel)
    for row in qs:
        days = (row.ends_on - row.starts_on).days + 1
        overlap = (min(row.ends_on, end) - max(row.starts_on, start)).days + 1
        total += row.amount * Decimal(overlap) / Decimal(days)
    return total.quantize(Decimal("0.01"))


def event_costs(actor, events):
    """{event pk: (total or None, complete?)} using the same cost engine as event reports."""
    from apps.reporting.metrics import event_finances
    out = {}
    for event in events:
        try:
            money = event_finances(actor, event)
        except Exception:
            out[event.pk] = (None, False)
            continue
        total = money.get("total")
        out[event.pk] = (total if total is not None else money.get("recorded"), total is not None)
    return out


# ------------------------------------------------------------------ lead sources and cost

def lead_sources(actor, start, end):
    from apps.participants.workspace_access import people_for
    from apps.events.models import Event
    rules = QualificationRules.current()
    lo, hi = _bounds(start, end)
    people = (people_for(actor).filter(acquisition__acquired_at__gte=lo, acquisition__acquired_at__lt=hi)
              .exclude(acquisition__event__leave_out_of_reports=True))
    rows = list(people.values("pk", "acquisition__channel", "acquisition__ad_channel", "acquisition__event_id"))
    judged = evaluate(people, rules)
    qualified, strong = judged["qualified"], judged["high_score"]
    shared = shared_people()
    hired_rows = hires(actor)
    hired = {h.participant_id for h in hired_rows}

    def summarize(ids, cost=None, cost_complete=True):
        ids = set(ids)
        n = len(ids)
        q = len(ids & qualified)
        s = len(ids & shared)
        h = len(ids & hired)
        return dict(people=n, qualified=q, qualified_rate=_rate(q, n), high_score=len(ids & strong), shared=s, hired=h,
                    hire_rate=_rate(h, n), cost=cost, cost_complete=cost_complete, per_person=_per(cost, n),
                    per_qualified=_per(cost, q), per_hire=_per(cost, h), small=n < SMALL)

    by_event = defaultdict(set)
    online = defaultdict(set)
    for r in rows:
        if r["acquisition__channel"] == "event" and r["acquisition__event_id"]:
            by_event[r["acquisition__event_id"]].add(r["pk"])
        elif r["acquisition__channel"] == "online":
            online[r["acquisition__ad_channel"] or "untagged"].add(r["pk"])
    events = list(Event.objects.filter(pk__in=by_event.keys(), leave_out_of_reports=False).filter(admin_preview_fixture__isnull=True).order_by("start_at"))
    costs = event_costs(actor, events)
    event_rows = []
    for event in events:
        cost, complete = costs.get(event.pk, (None, False))
        if not complete and not cost:
            cost = None  # nothing recorded in this app (e.g. events run in base44 before pay was brought over)
        event_rows.append(dict(event=event, **summarize(by_event[event.pk], cost, complete)))
    all_event_ids = set().union(*by_event.values()) if by_event else set()
    # Cost per person/qualified/hire for events only counts events that have costs, so events
    # with nothing recorded don't make events look cheaper than they are.
    costed = [r for r in event_rows if r["cost"] is not None]
    costed_ids = set().union(*(by_event[r["event"].pk] for r in costed)) if costed else set()
    event_cost = sum((r["cost"] for r in costed), ZERO) if costed else None
    events_complete = bool(costed) and all(r["cost_complete"] for r in costed)

    labels = {"facebook": "Facebook", "google": "Google", "other": "Other online (tagged)", "untagged": "Online, source not tagged"}
    channel_rows = []
    for key in ("facebook", "google", "other", "untagged"):
        ids = online.get(key, set())
        cost = spend_between(start, end, key) if key != "untagged" else None
        if ids or (cost and cost > 0):
            channel_rows.append(dict(key=key, label=labels[key], **summarize(ids, cost if key != "untagged" else None)))
    all_online = set().union(*online.values()) if online else set()
    online_cost = spend_between(start, end)
    unknown = {r["pk"] for r in rows} - all_event_ids - all_online
    event_total = summarize(all_event_ids, event_cost, events_complete)
    if costed_ids != all_event_ids:
        priced = summarize(costed_ids, event_cost, events_complete)
        event_total.update(per_person=priced["per_person"], per_qualified=priced["per_qualified"], per_hire=priced["per_hire"])
    event_total.update(costed_events=len(costed), all_events=len(event_rows), costed_people=len(costed_ids))
    totals = [
        dict(key="event", label="Events", **event_total),
        dict(key="online", label="Online (all)", **summarize(all_online, online_cost)),
    ]
    if unknown:
        totals.append(dict(key="unknown", label="Not recorded", **summarize(unknown)))
    return dict(rules=rules, totals=totals, channels=channel_rows, events=event_rows,
                everyone=summarize({r["pk"] for r in rows}), spend_rows=MarketingSpend.objects.filter(starts_on__lte=end, ends_on__gte=start).count())


# ------------------------------------------------------------------ hiring speed and effort

def hiring(actor, start, end):
    from apps.customers.models import WorkforceNeedRevision
    from apps.crm.models import Interaction
    from apps.recruiting.models import CandidateDisclosure, CandidateOpportunity, EmployerCandidateFeedback
    lo, hi = _bounds(start, end)
    first_approved = dict(WorkforceNeedRevision.objects.filter(state="approved", approved_at__isnull=False)
                          .values("need_id").annotate(at=Min("approved_at")).values_list("need_id", "at"))
    hired_rows = [h for h in hires(actor) if lo <= h.confirmed_on < hi]
    by_need = defaultdict(list)
    for h in hired_rows:
        by_need[h.opportunity.need_id].append(h)
    days_to_fill = []
    for need_id, rows in by_need.items():
        approved = first_approved.get(need_id)
        if approved:
            days_to_fill.append((min(r.confirmed_on for r in rows) - approved).days)
    shared_per_hire, touches_per_hire, days_to_hire = [], [], []
    for need_id, rows in by_need.items():
        shared = CandidateDisclosure.objects.filter(need_id=need_id).values("participant_id").distinct().count()
        shared_per_hire.append(shared / len(rows))
    for h in hired_rows:
        touches = Interaction.objects.filter(Q(candidate=h) | Q(participant_id=h.participant_id),
                                             occurred_at__gte=h.created_at, occurred_at__lte=h.confirmed_on).count()
        touches_per_hire.append(touches)
        days_to_hire.append((h.confirmed_on - h.created_at).days)
    # How quickly customers answer after we share someone.
    shared_in_period = CandidateDisclosure.objects.filter(created_at__gte=lo, created_at__lt=hi)
    first_reply = dict(EmployerCandidateFeedback.objects.filter(disclosure__in=shared_in_period)
                       .values("disclosure_id").annotate(at=Min("created_at")).values_list("disclosure_id", "at"))
    reply_days = [(first_reply[d.pk] - d.created_at).total_seconds() / 86400 for d in shared_in_period if d.pk in first_reply]
    waiting = shared_in_period.count() - len(reply_days)
    # Funnel: candidates added in the period and how far they got.
    added = CandidateOpportunity.objects.filter(created_at__gte=lo, created_at__lt=hi, merged_into__isnull=True)
    added_ids = list(added.values_list("pk", flat=True))
    shared_ids = set(CandidateDisclosure.objects.filter(candidate_id__in=added_ids).values_list("candidate_id", flat=True))
    kinds = defaultdict(set)
    for cid, kind in EmployerCandidateFeedback.objects.filter(disclosure__candidate_id__in=added_ids).values_list("disclosure__candidate_id", "kind"):
        kinds[kind].add(cid)
    hired_ids = {h.pk for h in hires(actor)} & set(added_ids)
    reached_interview = kinds["interview"] | kinds["interview_scheduled"] | kinds["interviewed"] | kinds["offer_made"] | hired_ids
    funnel = [("Added to a position", len(added_ids)), ("Shared with the customer", len(shared_ids)),
              ("Customer interested", len(kinds["interested"] | reached_interview)),
              ("Interviewed or scheduled", len(reached_interview)),
              ("Offer made", len(kinds["offer_made"] | hired_ids)), ("Hired (BTW confirmed)", len(hired_ids))]
    top = funnel[0][1] or 0
    funnel = [dict(label=l, count=c, rate=_rate(c, top)) for l, c in funnel]
    return dict(hires=len(hired_rows), positions_filled=len(by_need),
                days_to_fill=_avg(days_to_fill), days_to_fill_median=_mid(days_to_fill),
                days_to_hire=_avg(days_to_hire), shared_per_hire=_avg(shared_per_hire), touches_per_hire=_avg(touches_per_hire),
                reply_days=_avg(reply_days), waiting=waiting, shared=shared_in_period.count(), funnel=funnel,
                small=len(hired_rows) < SMALL)


# ------------------------------------------------------------------ job market

HOURS = {"hour": 1, "day": 8, "week": 40, "month": Decimal("173.33"), "year": 2080}


def hourly(revision):
    lowest, highest = revision.pay_minimum, revision.pay_maximum
    if lowest is None and highest is None or not revision.pay_basis or revision.pay_basis not in HOURS:
        return None
    pay = ((lowest or highest) + (highest or lowest)) / 2
    hours = HOURS[revision.pay_basis]
    if revision.pay_basis == "week" and revision.hours_per_week:
        hours = revision.hours_per_week
    return float(Decimal(pay) / Decimal(hours))


def _phrases(text):
    import re
    for part in re.split(r"[,;\n•]|\band\b", text or ""):
        part = part.strip(" .-–:").lower()
        if 2 < len(part) <= 60:
            yield part


def job_market(start, end):
    from apps.customers.models import WorkforceNeedRevision
    lo, hi = _bounds(start, end)
    revisions = list(WorkforceNeedRevision.objects.filter(state="approved", approved_at__gte=lo, approved_at__lt=hi)
                     .exclude(need__organization__industry="Synthetic preview only")
                     .order_by("need_id", "-approved_at"))
    latest = {}
    for r in revisions:  # one per position: its newest approved version in the period
        latest.setdefault(r.need_id, r)
    rows = list(latest.values())
    pays = [p for p in (hourly(r) for r in rows) if p is not None]
    by_trade = defaultdict(list)
    for r in rows:
        by_trade[(r.trade or "Not given").strip().title()].append(r)
    trades = sorted(([dict(trade=t, positions=len(rs), people=sum(r.worker_quantity or 0 for r in rs),
                           pay=_avg([hourly(r) for r in rs]),
                           low=min([float(hourly(r)) for r in rs if hourly(r) is not None], default=None),
                           high=max([float(hourly(r)) for r in rs if hourly(r) is not None], default=None))
                      for t, rs in by_trade.items()]), key=lambda x: -x["positions"])
    types = Counter(r.get_employment_type_display() if r.employment_type else "Not given" for r in rows)
    shifts = Counter(r.get_shift_display() if r.shift else "Not given" for r in rows)
    states = Counter(r.location_state.strip().upper() if r.location_state else ("Remote" if r.location_mode == "remote" else "Not given") for r in rows)
    skills = Counter(p for r in rows for p in set(_phrases(r.required_skills_details)))
    creds = Counter(p for r in rows for p in set(_phrases(r.required_credentials_details)))
    experience = [float(r.required_experience_years) for r in rows if r.required_experience_years is not None]
    extras = dict(benefits=_rate(sum(1 for r in rows if r.benefits_response == "yes"), len(rows)),
                  overtime=_rate(sum(1 for r in rows if r.overtime_response == "yes"), len(rows)),
                  per_diem=_rate(sum(1 for r in rows if r.per_diem_response == "yes"), len(rows)),
                  travel=_rate(sum(1 for r in rows if r.travel_response == "yes"), len(rows)))
    return dict(positions=len(rows), people=sum(r.worker_quantity or 0 for r in rows), pay=_avg(pays), pay_median=_mid(pays),
                pay_count=len(pays), trades=trades, types=types.most_common(), shifts=shifts.most_common(), states=states.most_common(8),
                skills=skills.most_common(12), credentials=creds.most_common(12), experience=_avg(experience), extras=extras,
                small=len(rows) < SMALL)


# ------------------------------------------------------------------ who we reach

AGE_BANDS = [("Under 18", 0, 18), ("18–24", 18, 25), ("25–34", 25, 35), ("35–44", 35, 45), ("45–54", 45, 55), ("55+", 55, 200)]


def _age(dob, today):
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def _situation(code):
    if not code:
        return "Not recorded"
    return code.replace("_", " ").strip().capitalize()


def breakdowns(actor, start, end):
    from apps.participants.workspace_access import people_for
    lo, hi = _bounds(start, end)
    people = (people_for(actor).filter(acquisition__acquired_at__gte=lo, acquisition__acquired_at__lt=hi)
              .exclude(acquisition__event__leave_out_of_reports=True))
    rows = list(people.values("pk", "date_of_birth", "life_stage", "career_profile__employment_status", "acquisition__channel"))
    judged = evaluate(people)
    qualified = judged["qualified"]
    hired = {h.participant_id for h in hires(actor)}
    today = timezone.localdate()

    def table(key_for, order=None):
        groups = defaultdict(set)
        for r in rows:
            groups[key_for(r)].add(r["pk"])
        keys = order or sorted(groups, key=lambda k: -len(groups[k]))
        out = []
        for k in keys:
            ids = groups.get(k, set())
            if not ids:
                continue
            out.append(dict(label=k, people=len(ids), qualified=len(ids & qualified), qualified_rate=_rate(len(ids & qualified), len(ids)),
                            hired=len(ids & hired), small=len(ids) < SMALL))
        return out

    def band(r):
        if not r["date_of_birth"]:
            return "Not recorded"
        age = _age(r["date_of_birth"], today)
        return next((label for label, a, b in AGE_BANDS if a <= age < b), "Not recorded")

    def situation(r):
        return _situation(r["life_stage"] or r["career_profile__employment_status"])

    total = len(rows)
    with_dob = sum(1 for r in rows if r["date_of_birth"])
    with_situation = sum(1 for r in rows if r["life_stage"] or r["career_profile__employment_status"])
    return dict(total=total, ages=table(band, [b[0] for b in AGE_BANDS] + ["Not recorded"]),
                situations=table(situation)[:12],
                sources=table(lambda r: {"event": "Events", "online": "Online"}.get(r["acquisition__channel"], "Not recorded")),
                dob_rate=_rate(with_dob, total), situation_rate=_rate(with_situation, total))
