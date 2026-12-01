"""Highlights and Events tabs, built on the same people and the same editable "qualified" rule as Insights,
so every number in Reports & Analytics agrees. Finished event reports keep the numbers they were finished with."""
from collections import defaultdict
from datetime import date
from zoneinfo import ZoneInfo

from django.db.models import Count, Q
from django.db.models.functions import TruncMonth
from django.urls import reverse
from django.utils import timezone

EASTERN = ZoneInfo("America/New_York")


def _range(filters):
    start = filters.get("start") or date(2023, 1, 1)
    end = filters.get("end") or timezone.localdate()
    return start, end


def _money(value):
    return value


def highlights(actor, filters, card, chart, allowed=()):
    """Returns (main cards, more cards, charts). Participant numbers need participant access."""
    if "participants" not in allowed:
        return [], [], []
    from apps.insights import metrics as insight
    from apps.insights.models import QualificationRules
    start, end = _range(filters)
    sources = insight.lead_sources(actor, start, end)
    everyone = sources["everyone"]
    totals = {r["key"]: r for r in sources["totals"]}
    events, online = totals.get("event", {}), totals.get("online", {})
    insights_url = reverse("insights:insights")
    rules = QualificationRules.current()
    cards = [
        card("New participants", everyone["people"], f"{events.get('people', 0):,} from events · {online.get('people', 0):,} online", insights_url),
        card("Qualified", everyone["qualified"], f"{everyone['qualified_rate'] or 0}% of new participants. " + rules.summary() + ".", reverse("insights:rules")),
        card("Shared with employers", everyone["shared"], "New participants we've put forward to a customer.", insights_url + "?view=hiring"),
        card("Hired", everyone["hired"], "Hires confirmed by Built to Work.", insights_url + "?view=hiring"),
    ]
    more = []
    if events.get("per_qualified") is not None:
        more.append(card("Event cost per qualified lead", events["per_qualified"], "Events with costs recorded in the app only.", insights_url, "money"))
    if events.get("per_person") is not None:
        more.append(card("Event cost per participant", events["per_person"], "Events with costs recorded in the app only.", insights_url, "money"))
    if online.get("per_qualified") is not None:
        more.append(card("Online cost per qualified lead", online["per_qualified"], "From the ad spend entered in Insights.", insights_url, "money"))
    from apps.customers.models import CustomerOrganization, WorkforceNeed
    more.append(card("Open positions", WorkforceNeed.objects.filter(status="active").exclude(organization__industry="Synthetic preview only").count(),
                     "Approved positions still being filled.", reverse("internal:reports") + "?tab=recruiting"))
    more.append(card("Active customers", CustomerOrganization.objects.filter(status="active").exclude(industry="Synthetic preview only").count(),
                     "Customers marked active.", reverse("internal:reports") + "?tab=customers"))
    # New participants by month, events vs online.
    from apps.participants.workspace_access import people_for
    from datetime import datetime, time, timedelta
    lo = datetime.combine(start, time.min, EASTERN)
    hi = datetime.combine(end + timedelta(days=1), time.min, EASTERN)
    months = (people_for(actor).filter(acquisition__acquired_at__gte=lo, acquisition__acquired_at__lt=hi)
              .exclude(acquisition__event__leave_out_of_reports=True)
              .annotate(month=TruncMonth("acquisition__acquired_at", tzinfo=EASTERN)).values("month")
              .annotate(n=Count("pk", distinct=True), online=Count("pk", distinct=True, filter=Q(acquisition__channel="online")))
              .order_by("month"))
    rows = list(months)[-24:]
    charts = [
        chart("New participants by month", [{"label": r["month"].strftime("%b %Y"), "count": r["n"]} for r in rows],
              "When people first came to us, from events or online."),
        chart("Events vs online", [{"label": "Events", "count": events.get("people", 0)}, {"label": "Online", "count": online.get("people", 0)}]
              + ([{"label": "Not recorded", "count": totals["unknown"]["people"]}] if "unknown" in totals else []),
              "Where new participants in this period came from."),
    ]
    return cards, more, charts


def events(actor, filters, request, export, card, chart, page_rows):
    """One row per event: new participants, qualified, cost, using the same rules as Insights."""
    from apps.insights import metrics as insight
    from apps.events.models import Event
    start, end = _range(filters)
    sources = insight.lead_sources(actor, start, end)
    rows = sources["events"]
    if filters.get("event"):
        rows = [r for r in rows if r["event"].pk == filters["event"].pk]
    if filters.get("region"):
        rows = [r for r in rows if (r["event"].state or "").strip().lower() == filters["region"].strip().lower()]
    totals = {r["key"]: r for r in sources["totals"]}
    ev = totals.get("event", {})
    lo_events = Event.objects.filter(admin_preview_fixture__isnull=True, leave_out_of_reports=False)
    if filters.get("start"):
        lo_events = lo_events.filter(start_at__date__gte=filters["start"])
    if filters.get("end"):
        lo_events = lo_events.filter(start_at__date__lte=filters["end"])
    held = lo_events.filter(Q(status="completed") | Q(status="archived", execution__actual_ended_at__isnull=False))
    cards = [
        card("Events held", held.count(), "Events marked complete in this period."),
        card("New participants from events", ev.get("people", 0), "People whose first contact with us was at an event."),
        card("Qualified", ev.get("qualified", 0), f"{ev.get('qualified_rate') or 0}% of them."),
    ]
    if ev.get("per_qualified") is not None:
        cards.append(card("Cost per qualified lead", ev["per_qualified"], f"Across the {ev.get('costed_events', 0)} events with costs in the app.", None, "money"))
    report_rows = []
    for r in sorted(rows, key=lambda x: x["event"].start_at, reverse=True):
        e = r["event"]
        report_rows.append({"event": e.name, "start": e.start_at.astimezone(EASTERN).strftime("%b %d, %Y"), "people": r["people"],
                            "qualified": r["qualified"], "rate": r["qualified_rate"], "high": r["high_score"],
                            "cost": r["cost"], "per_qualified": r["per_qualified"], "url": reverse("reporting:event", args=[e.pk])})
    columns = [("event", "Event", "text"), ("start", "Date", "text"), ("people", "New participants", "number"),
               ("qualified", "Qualified", "number"), ("rate", "% qualified", "number"), ("high", "Simulator score above threshold", "number"),
               ("cost", "Cost", "money"), ("per_qualified", "Cost per qualified", "money")]
    monthly = defaultdict(lambda: [0, 0])
    for r in rows:
        key = r["event"].start_at.astimezone(EASTERN).strftime("%Y-%m")
        monthly[key][0] += r["people"]
        monthly[key][1] += r["qualified"]
    charts = [chart("Event participants by month", [{"label": k, "count": v[0]} for k, v in sorted(monthly.items())[-24:]],
                    "New participants from events, by the month the event started."),
              chart("Qualified from events by month", [{"label": k, "count": v[1]} for k, v in sorted(monthly.items())[-24:]],
                    "Using the qualified rule in Settings → Insights.")]
    notes = ["Cost is staff pay (approved work days and mileage), per diem, gift cards and expenses recorded on each event. "
             "Events with no costs in the app show a dash. Open an event to see its full report."]
    return cards, charts, columns, report_rows, notes
