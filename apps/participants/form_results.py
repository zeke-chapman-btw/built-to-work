"""A form's Results: how many finished, where people stop, how long it takes, every submission, and a download.

Finished sign-ups are RegistrationSubmission rows for the form's versions. Starts come from IntakeSession,
which records the last step reached; trailer tablets save offline, so their sign-ups count as finished but
can't show where people stopped.
"""
import csv
import statistics
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache

from .intake_models import IntakeSession
from .models import RegistrationSubmission

EASTERN = ZoneInfo("America/New_York")
SOURCES = {"online": "Website", "event": "Event sign-up", "staff": "Staff tablet", "trailer": "Trailer tablet"}
IMPORTED = "imported"  # people brought in from spreadsheets: shown only when asked for
# The sign-up's saved steps: personal information and consent share the first one.
STEPS = {1: "Personal information", 2: "Education and employment", 3: "Trade interests", 4: "Career preferences"}


def _day(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def filters(request):
    return {"start": _day(request.GET.get("from")), "end": _day(request.GET.get("to")),
            "event": request.GET.get("event", ""), "source": request.GET.get("source", "")}


def _window(qs, field, f):
    if f["start"]:
        qs = qs.filter(**{field + "__gte": datetime.combine(f["start"], time.min, EASTERN)})
    if f["end"]:
        qs = qs.filter(**{field + "__lt": datetime.combine(f["end"] + timedelta(days=1), time.min, EASTERN)})
    return qs


def submissions(form, f):
    qs = RegistrationSubmission.objects.filter(form_version__form=form, status="submitted").select_related(
        "participant", "event", "form_version")
    qs = _window(qs, "submitted_at", f).exclude(intake_session__test_run=True)
    if f["event"].isdigit():
        qs = qs.filter(event_id=int(f["event"]))
    if f["source"] == IMPORTED:
        qs = qs.filter(source="historical_import")
    else:
        qs = qs.exclude(source="historical_import")
        if f["source"] in SOURCES:
            qs = qs.filter(intake_metadata__channel=f["source"])
    return qs.order_by("-submitted_at")


def sessions(form, f, *, include_tests=False):
    qs = IntakeSession.objects.filter(form_version__form=form)
    if not include_tests:
        qs = qs.filter(test_run=False)
    qs = _window(qs, "created_at", f)
    if f["event"].isdigit():
        qs = qs.filter(event_id=int(f["event"]))
    if f["source"] in SOURCES:
        qs = qs.filter(channel=f["source"])
    return qs


def summary(form, f):
    done = submissions(form, f)
    now = timezone.localtime(timezone.now(), EASTERN)
    today = datetime.combine(now.date(), time.min, EASTERN)
    week = today - timedelta(days=now.weekday())
    started = list(sessions(form, f).values("current_step", "state", "created_at", "submission__submitted_at"))
    funnel = []
    if started:
        total = len(started)
        for step, name in STEPS.items():
            reached = sum(1 for s in started if s["state"] == "submitted" or s["current_step"] >= step)
            funnel.append({"label": "Started" if step == 1 else f"Reached {name}", "count": reached, "percent": round(100 * reached / total)})
        finished = sum(1 for s in started if s["state"] == "submitted")
        funnel.append({"label": "Finished", "count": finished, "percent": round(100 * finished / total), "finish": True})
    minutes = [(s["submission__submitted_at"] - s["created_at"]).total_seconds() / 60 for s in started
               if s["state"] == "submitted" and s["submission__submitted_at"]]
    minutes = [m for m in minutes if 0 < m < 180]  # ignore people who left it open for hours
    typical = statistics.median(minutes) if minutes else None
    stopped = sum(1 for s in started if s["state"] != "submitted")
    return {"total": done.count(), "stopped": stopped, "reminder": reminder_summary(form, f), "this_week": done.filter(submitted_at__gte=week).count(),
            "today": done.filter(submitted_at__gte=today).count(), "started": len(started), "funnel": funnel,
            "typical_minutes": round(typical) if typical is not None and typical >= 1 else (1 if typical else None),
            "timed": len(minutes)}


def reminder_summary(form, f):
    """How well the finish-your-sign-up email works, for sign-ups started in the chosen dates and place."""
    from apps.messaging.finish_signup import config
    from apps.messaging.models import FinishSignupReminder
    reminded = FinishSignupReminder.objects.filter(session__in=sessions(form, f), status=FinishSignupReminder.Status.SENT)
    sent = reminded.count()
    online = sessions(form, f).filter(channel="online", event__isnull=True).exists()
    if not sent and not online:
        return None  # an event-only form: the email never applies
    came_back = reminded.filter(resumed_at__isnull=False).count()
    finished = reminded.filter(session__state="submitted").count()
    return {"on": bool(config().get("enabled")), "sent": sent, "came_back": came_back, "finished": finished,
            "came_back_percent": round(100 * came_back / sent) if sent else None,
            "finished_percent": round(100 * finished / sent) if sent else None}


def _questions(form):
    """Every question asked on any version of the form, in the latest version's order."""
    seen, order = set(), []
    for version in form.versions.order_by("-version"):
        for q in (version.snapshot or {}).get("questions", []):
            items = [q] + [dict(c, label=q["label"] + " · " + c["label"]) for c in q.get("children", [])] if q["type"] == "repeat_group" else [q]
            for item in items:
                if item["type"] in {"repeat_group", "consent"} or item["key"] in seen:
                    continue
                seen.add(item["key"])
                order.append(item)
    return order


def _show(value, options):
    labels = {o["value"]: o["label"] for o in options or []}
    if isinstance(value, list):
        return "; ".join(str(labels.get(v, v)) for v in value)
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return str(labels.get(value, value)) if value not in (None, "") else ""


def _row_answers(submission, questions):
    answers = submission.answers or {}
    own = {q["key"]: q for q in (submission.answer_snapshot or {}).get("contract", {}).get("questions", [])}
    out = []
    for q in questions:
        options = (own.get(q["key"]) or q).get("options", [])
        value = answers.get(q["key"])
        if value is None:  # a question inside the work experience list
            rows = answers.get("experiences") or []
            if isinstance(rows, list) and rows and isinstance(rows[0], dict) and q["key"] in rows[0]:
                value = " | ".join(_show(r.get(q["key"]), q.get("options")) for r in rows)
                out.append(value)
                continue
        out.append(_show(value, options))
    return out


def source_label(submission):
    if submission.source == "historical_import":
        return "Imported"
    return SOURCES.get((submission.intake_metadata or {}).get("channel"), "")


@never_cache
def results(request, form_id):
    from apps.events.models import Event
    from .intake_config_views import _form, require_admin
    require_admin(request.user)
    form = _form(form_id)
    f = filters(request)
    qs = submissions(form, f)
    if request.GET.get("download") == "1":
        return download(form, qs)
    if request.GET.get("download") == "stopped":
        return download_stopped(form, f)
    rows = [{"submission": s, "source": source_label(s), "when": timezone.localtime(s.submitted_at, EASTERN)} for s in qs[:200]]
    event_ids = RegistrationSubmission.objects.filter(form_version__form=form).exclude(event=None).values("event_id")
    events = Event.objects.filter(pk__in=event_ids).order_by("-start_at")
    return render(request, "participants/form_results.html", {
        "intake_form": form, "page_title": form.name + " · Results", "stats": summary(form, f), "rows": rows,
        "shown": len(rows), "f": f, "events": events, "sources": list(SOURCES.items()) + [(IMPORTED, "Imported from spreadsheets")],
        "query": request.GET.urlencode(), "filtered": any((f["start"], f["end"], f["event"], f["source"]))})


def _staff_names_and_emails():
    from django.contrib.auth import get_user_model
    names, emails = set(), set()
    for first, last, email in get_user_model().objects.filter(is_active=True, is_staff=True).values_list("first_name", "last_name", "email"):
        if first and last:
            names.add(f"{first} {last}".strip().lower())
        if email:
            emails.add(email.strip().lower())
    return names, emails


def _looks_like_test(answers, staff_names, staff_emails):
    first, last = str(answers.get("first_name", "")).strip(), str(answers.get("last_name", "")).strip()
    email = str(answers.get("email", "")).strip().lower()
    if f"{first} {last}".lower() in staff_names:
        return "Same name as a staff member"
    if email and email in staff_emails:
        return "A staff member's email"
    blob = " ".join(str(v) for v in answers.values() if isinstance(v, str)).lower()
    if any(word in blob.split() for word in ("test", "testing", "asdf")) or email.startswith("test") or "example." in email:
        return "Says \"test\""
    return ""


@never_cache
def attempts(request, form_id):
    """Every start of this form, finished or not, so staff test runs can be marked and left out of the numbers."""
    from django.contrib import messages
    from django.shortcuts import redirect
    from apps.core.audit import record_audit
    from .intake_config_views import _form, require_admin
    require_admin(request.user)
    form = _form(form_id)
    f = filters(request)
    if request.method == "POST":
        mark = request.POST.get("action") == "mark"
        ids = request.POST.getlist("session")
        rows = list(IntakeSession.objects.filter(form_version__form=form, pk__in=ids, test_run=not mark))
        now = timezone.now()
        for row in rows:
            IntakeSession.objects.filter(pk=row.pk).update(test_run=mark, test_marked_at=now if mark else None,
                                                           test_marked_by=request.user if mark else None)
            record_audit(actor=request.user, action="participants.intake_session.test_run" if mark else "participants.intake_session.not_test_run",
                         instance=row, source="form_results", old_data={"test_run": not mark}, new_data={"test_run": mark},
                         reason="Marked as a staff test run" if mark else "Unmarked as a test run")
        messages.success(request, f"{len(rows)} marked as test runs." if mark else f"{len(rows)} counted again.")
        return redirect(request.get_full_path())
    staff_names, staff_emails = _staff_names_and_emails()
    from apps.messaging.models import FinishSignupReminder
    qs = sessions(form, f, include_tests=True).select_related("event").order_by("-created_at")[:400]
    sent = set(FinishSignupReminder.objects.filter(session__in=[s.pk for s in qs], status=FinishSignupReminder.Status.SENT).values_list("session_id", flat=True))
    rows = []
    for s in qs:
        answers = s.answers or {}
        rows.append({"session": s, "started": timezone.localtime(s.created_at, EASTERN),
                     "name": " ".join(x for x in (str(answers.get("first_name", "")).strip(), str(answers.get("last_name", "")).strip()) if x),
                     "email": answers.get("email", ""), "finished": s.state == "submitted",
                     "step": "Finished" if s.state == "submitted" else STEPS.get(s.current_step, ""),
                     "where": SOURCES.get(s.channel, s.channel), "event": s.event, "emailed": s.pk in sent,
                     "hint": "" if s.test_run else _looks_like_test(answers, staff_names, staff_emails)})
    return render(request, "participants/form_attempts.html", {
        "intake_form": form, "page_title": form.name + " · Sign-up attempts", "rows": rows, "f": f,
        "query": request.GET.urlencode(), "tests": sum(1 for r in rows if r["session"].test_run),
        "suggested": sum(1 for r in rows if r["hint"])})


def _csv(form, suffix):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    name = "".join(ch if ch.isalnum() else "-" for ch in form.name.lower()).strip("-") or "form"
    response["Content-Disposition"] = f'attachment; filename="{name}-{suffix}.csv"'
    response["Cache-Control"] = "no-store"
    response.write("\ufeff")  # opens cleanly in Excel
    return response, csv.writer(response)


def _when(value):
    return timezone.localtime(value, EASTERN).strftime("%Y-%m-%d %I:%M %p") if value else ""


def _minutes(start, end):
    if not (start and end) or end < start:
        return ""
    return max(1, round((end - start).total_seconds() / 60))


def download(form, qs):
    questions = _questions(form)
    response, writer = _csv(form, "submissions")
    writer.writerow(["Submitted (Eastern)", "Started (Eastern)", "Minutes to finish", "Participant ID", "Where", "Event",
                     "Form version"] + [q["label"] for q in questions])
    started = dict(IntakeSession.objects.filter(submission__in=qs).values_list("submission_id", "created_at"))
    for s in qs.iterator(chunk_size=500):
        began = started.get(s.pk)  # trailer tablets save offline, so they have no start time here
        cells = [_when(s.submitted_at), _when(began), _minutes(began, s.submitted_at), s.participant_id or "",
                 source_label(s), s.event.name if s.event else "", s.form_version.version]
        writer.writerow([_safe(c) for c in cells + _row_answers(s, questions)])
    return response


def download_stopped(form, f):
    """People who started the form and haven't finished it, with how far they got."""
    from apps.messaging.models import FinishSignupReminder
    rows = sessions(form, f).exclude(state="submitted").select_related("event").order_by("-created_at")
    reminders = {r.session_id: r for r in FinishSignupReminder.objects.filter(session__in=rows)}
    response, writer = _csv(form, "stopped-partway")
    writer.writerow(["Started (Eastern)", "Last activity (Eastern)", "Minutes spent", "Got as far as", "Where", "Event",
                     "First name", "Last name", "Email", "Phone", "Finish-sign-up email sent", "Came back from the email"])
    for row in rows.iterator(chunk_size=500):
        answers = row.answers or {}
        reminder = reminders.get(row.pk)
        sent = _when(reminder.created_at) if reminder and reminder.status == FinishSignupReminder.Status.SENT else ""
        cells = [_when(row.created_at), _when(row.updated_at), _minutes(row.created_at, row.updated_at),
                 STEPS.get(row.current_step, ""), SOURCES.get(row.channel, row.channel), row.event.name if row.event else "",
                 answers.get("first_name", ""), answers.get("last_name", ""), answers.get("email", ""), answers.get("phone", ""),
                 sent or "No", _when(reminder.resumed_at) if reminder and reminder.resumed_at else ""]
        writer.writerow([_safe(c) for c in cells])
    return response


def _safe(value):
    """Spreadsheet apps run text starting with = + - @ as a formula; keep it as plain text."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text
