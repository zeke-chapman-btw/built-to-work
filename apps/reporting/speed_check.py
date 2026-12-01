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


@login_required
@require_GET
def speed_check(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    from apps.participants.identity import identity_context
    part = request.GET.get("part", "")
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
