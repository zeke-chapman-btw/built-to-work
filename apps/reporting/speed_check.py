"""Admin-only: time each part of the Highlights report on its own, to find what's slow on the live data.

Open /reports/speed-check/?part=events (or cost, finalized, participants, want, recruiting, hires, customers).
Read-only. Each part runs alone so one slow part can't hold the whole page.
"""
import time

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.http import HttpResponse
from django.test.utils import CaptureQueriesContext
from django.views.decorators.http import require_GET


def _parts(actor):
    from . import metrics, presentation
    filters = {}
    events = lambda: metrics.event_cohort(actor, filters)
    return {
        "events": lambda: presentation.event_summary(actor, events(), filters),
        "cost": lambda: presentation.recorded_cost(events()),
        "finalized": lambda: presentation.finalized_ratios(events()),
        "participants": lambda: metrics.participant_projection(actor, filters),
        "want": lambda: presentation.what_people_want(metrics.participant_projection(actor, filters)[0]),
        "recruiting": lambda: metrics.recruiting_metrics(actor, filters)[2],
        "hires": lambda: metrics.confirmed_hires(actor, filters).count(),
        "customers": lambda: metrics.customer_projection(actor, filters)[2],
    }


FACETS = [("channel", "event"), ("state", "ga"), ("employment", "seeking"), ("experience", "1_4"), ("interest", "welding"),
          ("acquisition_month", "2026-02"), ("completeness", "complete"), ("completeness", "partial"), ("qualification", "1"),
          ("verification", "verified"), ("verification", "none"), ("document", "present"), ("document", "none"),
          ("participation", "registered"), ("participation", "activity"), ("participation", "none"),
          ("assessment", "simulator"), ("assessment", "quiz")]


def _facets(request, grouped=False):
    """Time one participant-chart group count at a time (stops after ~20 seconds)."""
    from apps.participants.discovery import discover, segment_criteria, apply_facet
    from apps.reporting.metrics import _participant_population
    population = _participant_population(request.user, {})[0] if grouped else None
    lines, spent = [], 0.0
    only = request.GET.get("facet")
    for dimension, bucket in FACETS:
        if only and dimension != only:
            continue
        if spent > 20:
            lines.append(f"stopped before {dimension}")
            break
        start = time.monotonic()
        try:
            if grouped:
                n = apply_facet(population, dimension, bucket, request.user).count()
            else:
                form, people, _ = discover(request.user, segment_criteria({}, dimension, bucket), strict=True)
                n = people.count() if form.is_valid() else "invalid"
        except Exception as exc:
            n = f"error: {exc.__class__.__name__}"
        took = time.monotonic() - start
        spent += took
        lines.append(f"{dimension}={bucket}: {took:.2f}s ({n})")
    return HttpResponse("\n".join(lines), content_type="text/plain")


def _blocks(request):
    """Time the summary pieces of the participant report one by one (stops after ~20 seconds)."""
    from django.db.models import Count
    from django.db.models.functions import Lower, Trim, TruncMonth
    from apps.participants.discovery import discover, segment_criteria, current_interest_expression, assessment_queryset
    from apps.participants.identity import member_ids, canonical_records
    from apps.event_reports.activity import activity_sources
    user = request.user
    base = lambda d: discover(user, segment_criteria({}, d), strict=True)[1]
    population = discover(user, {}, strict=True)[1]
    holder = {}
    steps = [
        ("population count", lambda: population.count()),
        ("geography", lambda: list(base("state").annotate(key=Lower(Trim("state"))).values("key").annotate(n=Count("pk", distinct=True))[:10])),
        ("interests", lambda: list(base("interest").annotate(key=Lower(Trim(current_interest_expression()))).values("key").annotate(n=Count("pk", distinct=True)).order_by("-n")[:12])),
        ("months", lambda: list(base("acquisition_month").filter(acquisition__acquired_at__isnull=False).annotate(month=TruncMonth("acquisition__acquired_at")).values("month").annotate(n=Count("pk", distinct=True))[:24])),
        ("member ids", lambda: holder.setdefault("m", member_ids(population)) and len(holder["m"])),
        ("activity sources", lambda: holder.setdefault("s", activity_sources()) and "ok"),
        ("registrations", lambda: holder["s"]["registrations"].filter(participant_id__in=holder["m"]).count()),
        ("registered people", lambda: canonical_records(holder["s"]["registrations"].filter(participant_id__in=holder["m"])).values("_canonical_person").distinct().count()),
        ("sessions", lambda: len(list(canonical_records(holder["s"]["sessions"].filter(participant_id__in=holder["m"])).values_list("_canonical_person", flat=True)))),
        ("attendance", lambda: len(list(canonical_records(holder["s"]["attendance"].filter(participant_id__in=holder["m"])).values_list("_canonical_person", flat=True)))),
    ]
    for kind in ("quiz", "simulator", "game"):
        def run(kind=kind):
            records, field = assessment_queryset(kind)
            records = records.filter(**{field + "__in": holder["m"]})
            return (records.count(), canonical_records(records, field).values("_canonical_person").distinct().count())
        steps.append((f"assessments {kind}", run))
    lines, spent = [], 0.0
    for name, fn in steps:
        if spent > 20:
            lines.append(f"stopped before {name}")
            break
        start = time.monotonic()
        try:
            result = fn()
        except Exception as exc:
            result = f"error: {exc.__class__.__name__}: {str(exc)[:120]}"
        took = time.monotonic() - start
        spent += took
        lines.append(f"{name}: {took:.2f}s ({result if not isinstance(result, list) else len(result)})")
    return HttpResponse("\n".join(lines), content_type="text/plain")


def _rest(request):
    """The remaining participant-report pieces, timed one at a time (stops after ~20 seconds)."""
    from django.db.models import Count
    from django.db.models.functions import Lower, Trim, TruncMonth
    from apps.participants.discovery import discover, segment_criteria, current_interest_expression
    from apps.participants.intake_discovery import filter_travel
    from apps.reporting.metrics import _participant_population
    population, criteria = _participant_population(request.user, {})
    steps = [("travel " + v, (lambda v=v: filter_travel(population, v).count())) for v in ("yes", "maybe", "no", "unknown")]
    steps += [
        ("geography on group", lambda: len(list(population.order_by().annotate(key=Lower(Trim("state"))).values("key").annotate(n=Count("pk", distinct=True))[:10]))),
        ("interests on group", lambda: len(list(population.order_by().annotate(key=Lower(Trim(current_interest_expression()))).values("key").annotate(n=Count("pk", distinct=True)).order_by("-n")[:12]))),
        ("months on group", lambda: len(list(population.order_by().filter(acquisition__acquired_at__isnull=False).annotate(month=TruncMonth("acquisition__acquired_at")).values("month").annotate(n=Count("pk", distinct=True))[:24]))),
    ]
    for kind, lo, hi in (("simulator", "50", "74.999999"), ("quiz", "0", "9")):
        def band(kind=kind, lo=lo, hi=hi):
            candidate = dict(segment_criteria(criteria, "assessment"), assessment=kind, score_min=lo, score_max=hi)
            form, people, _ = discover(request.user, candidate, strict=True)
            return people.filter(pk__in=population.values("pk")).count() if form.is_valid() else "invalid"
        steps.append((f"score band {kind}", band))
    return _run(steps)


def _run(steps):
    """Each step gets at most 8 seconds of database time, so a slow one is reported, never left running."""
    from django.db import transaction
    lines, spent = [], 0.0
    for name, fn in steps:
        if spent > 20:
            lines.append(f"stopped before {name}")
            break
        start = time.monotonic()
        try:
            with transaction.atomic():
                if connection.vendor == "postgresql":
                    with connection.cursor() as cursor:
                        cursor.execute("SET LOCAL statement_timeout = '8s'")
                result = fn()
        except Exception as exc:
            result = f"error: {exc.__class__.__name__}: {str(exc)[:120]}"
        took = time.monotonic() - start
        spent += took
        lines.append(f"{name}: {took:.2f}s ({result})")
    return HttpResponse("\n".join(lines), content_type="text/plain")


@login_required
@require_GET
def speed_check(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    from apps.participants.identity import identity_context
    part = request.GET.get("part", "")
    if part in ("facets", "blocks", "grouped", "rest"):
        with identity_context():
            if part == "grouped":
                return _facets(request, grouped=True)
            if part == "rest":
                return _rest(request)
            return (_facets if part == "facets" else _blocks)(request)
    parts = _parts(request.user)
    if part not in parts:
        return HttpResponse("parts: " + ", ".join(parts), content_type="text/plain")
    start = time.monotonic()
    with CaptureQueriesContext(connection) as queries, identity_context():
        parts[part]()
    slow = sorted(queries.captured_queries, key=lambda q: -float(q.get("time") or 0))[:3]
    lines = [f"{part}: {time.monotonic() - start:.2f}s, {len(queries.captured_queries)} queries"]
    lines += [f"  {float(q.get('time') or 0):.2f}s  {q['sql'][:300]}" for q in slow]
    return HttpResponse("\n".join(lines), content_type="text/plain")
