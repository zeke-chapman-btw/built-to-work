"""Counting what staff working assigned people did: activity, results and profile completeness.

Owner decisions (Dec 2, 2026):
- Paid results for now: Culture Index completed, resume uploaded, certification confirmed.
- A result counts for whoever had the person assigned when it happened. Culture Index is
  the exception: it goes to whoever most recently sent the survey before it was finished.
- A participant uploading their own resume after the call still counts.
- Each result counts once per person (a replaced file doesn't count again); certifications
  count once per certification.
- Activity (calls, conversations, texts, emails, profile updates) is tracked, not paid.
"""
from collections import defaultdict
from datetime import datetime, time, timedelta

from django.db.models import Min, Q
from django.utils import timezone

from .assignment_models import ParticipantAssignment, ParticipantWorkLog
from .assignments import ACTIVITY_DAYS

RESULTS = (("culture_index", "Culture Index completed"), ("resume", "Resume uploaded"),
           ("certification", "Certification confirmed"))
RESULT_LABELS = dict(RESULTS)

CALL_TYPES = ("call", "attempt", "voicemail", "conversation")

# Quick call-log outcomes → touchpoint type. "Talked" outcomes are conversations.
OUTCOMES = (
    ("no_answer", "No answer", "attempt"),
    ("voicemail", "Left voicemail", "voicemail"),
    ("wrong_number", "Wrong number", "attempt"),
    ("talked", "Talked", "conversation"),
    ("not_interested", "Not interested", "conversation"),
    ("call_back", "Call back", "conversation"),
)
OUTCOME_LABELS = {key: label for key, label, _ in OUTCOMES}
OUTCOME_TYPES = {key: kind for key, _, kind in OUTCOMES}

ACTIVITY = (("calls", "Called"), ("talked", "Talked"), ("texts", "Texts"), ("emails", "Emails"), ("profiles", "Profiles"))


def day_bounds(day):
    tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(day, time.min), tz)
    return start, start + timedelta(days=1)


def range_bounds(first, last):
    return day_bounds(first)[0], day_bounds(last)[1]


def local_day(value):
    return timezone.localtime(value).date()


# ---- who gets credit -------------------------------------------------------

def _holders(participant_ids):
    rows = defaultdict(list)
    for row in ParticipantAssignment.objects.filter(participant_id__in=set(participant_ids)).order_by("assigned_at"):
        rows[row.participant_id].append(row)
    return rows


def holder_at(rows, when):
    """Who had this person assigned at that moment (an open row lapses 30 days after its last activity)."""
    for row in reversed(rows):
        if row.assigned_at > when:
            continue
        end = row.ended_at or (row.last_activity_at + timedelta(days=ACTIVITY_DAYS))
        if when < end:
            return row.assigned_to_id
    return None


def _culture_index_marker():
    try:
        from apps.messaging.cultureindex import survey_link
        return survey_link()
    except Exception:
        return ""


def _survey_senders(participant_ids):
    """Every app-sent text/email that carried the Culture Index survey link, oldest first."""
    from apps.crm.models import Interaction
    marker = _culture_index_marker()
    match = Q(notes__icontains="{culture_index_link}") | Q(notes__icontains="culture index")
    if marker:
        match |= Q(notes__contains=marker)
    sends = defaultdict(list)
    for row in (Interaction.objects.filter(participant_id__in=set(participant_ids), audience="btw", source="provider",
                                            direction="outbound", activity_type__in=("sms", "email"))
                .filter(match).order_by("occurred_at").values("participant_id", "created_by_id", "occurred_at")):
        sends[row["participant_id"]].append(row)
    return sends


# ---- results ---------------------------------------------------------------

def results_between(start, end):
    """Every paid result in [start, end): dicts with kind, participant_id, at, staff_id (None = nobody credited)."""
    from apps.messaging.models import CultureIndexResult
    from .participant_document_models import ParticipantDocument
    from .verification_models import ParticipantVerificationRecord
    from .identity import canonical_id
    found = []

    # Culture Index: first finished survey per person.
    surveys = (CultureIndexResult.objects.filter(participant__isnull=False)
               .values("participant_id").annotate(first=Min("taken_at"), synced=Min("synced_at")))
    firsts = [(row["participant_id"], row["first"] or row["synced"]) for row in surveys]
    firsts = [(pid, at) for pid, at in firsts if at and start <= at < end]
    senders = _survey_senders([pid for pid, _ in firsts])
    for pid, at in firsts:
        before = [s for s in senders.get(pid, []) if s["occurred_at"] <= at]
        found.append(dict(kind="culture_index", key=f"culture_index:{canonical_id(pid)}", participant_id=canonical_id(pid), at=at,
                          staff_id=before[-1]["created_by_id"] if before else None))

    # Resume: first resume file per person, whoever uploaded it.
    resumes = (ParticipantDocument.objects.filter(category__slug="resume")
               .values("participant_id").annotate(first=Min("uploaded_at")))
    resumes = [(canonical_id(r["participant_id"]), r["first"]) for r in resumes if start <= r["first"] < end]

    # Certification: first confirmation per certification (or per file when no certification is linked).
    # Only licenses and certifications count, not skills or training.
    credential = (Q(qualification__catalog_entry__kind__in=("license", "certification"))
                  | Q(qualification__catalog_entry__isnull=True, qualification__reported_kind="credential"))
    confirmed = (ParticipantVerificationRecord.objects.filter(status="verified", qualification__isnull=False).filter(credential)
                 .values("participant_id", "qualification_id", "document_id")
                 .annotate(first=Min("reviewed_at"), made=Min("created_at")))
    certs = []
    for row in confirmed:
        at = row["first"] or row["made"]
        if row["qualification_id"] is None:
            # A plain file confirmation only counts when it is a certification-type file.
            continue
        if at and start <= at < end:
            certs.append((canonical_id(row["participant_id"]), at, f"q{row['qualification_id']}"))
    doc_certs = (ParticipantVerificationRecord.objects.filter(status="verified", qualification__isnull=True,
                                                                document__category__slug__in=("certification", "certifications", "license", "licenses"))
                 .values("participant_id", "document_id").annotate(first=Min("reviewed_at"), made=Min("created_at")))
    for row in doc_certs:
        at = row["first"] or row["made"]
        if at and start <= at < end:
            certs.append((canonical_id(row["participant_id"]), at, f"d{row['document_id']}"))

    holders = _holders([pid for pid, _ in resumes] + [pid for pid, _, _ in certs])
    for pid, at in resumes:
        found.append(dict(kind="resume", key=f"resume:{pid}", participant_id=pid, at=at, staff_id=holder_at(holders.get(pid, []), at)))
    for pid, at, which in certs:
        found.append(dict(kind="certification", key=f"certification:{pid}:{which}", participant_id=pid, at=at,
                          staff_id=holder_at(holders.get(pid, []), at)))
    return sorted(found, key=lambda r: r["at"])


# ---- activity --------------------------------------------------------------

def activity_rows(start, end, staff_ids=None):
    """Touchpoints and profile saves by staff in [start, end)."""
    from apps.crm.models import Interaction
    rows = []
    touch = Interaction.objects.filter(audience="btw", participant__isnull=False, archived_at__isnull=True,
                                       occurred_at__gte=start, occurred_at__lt=end)
    if staff_ids is not None:
        touch = touch.filter(created_by_id__in=staff_ids)
    for row in touch.values("participant_id", "created_by_id", "activity_type", "direction", "occurred_at"):
        kind = row["activity_type"]
        if kind in CALL_TYPES:
            rows.append(dict(kind="calls", participant_id=row["participant_id"], staff_id=row["created_by_id"], at=row["occurred_at"]))
            if kind == "conversation":
                rows.append(dict(kind="talked", participant_id=row["participant_id"], staff_id=row["created_by_id"], at=row["occurred_at"]))
        elif kind == "sms" and row["direction"] != "inbound":
            rows.append(dict(kind="texts", participant_id=row["participant_id"], staff_id=row["created_by_id"], at=row["occurred_at"]))
        elif kind == "email" and row["direction"] != "inbound":
            rows.append(dict(kind="emails", participant_id=row["participant_id"], staff_id=row["created_by_id"], at=row["occurred_at"]))
    logs = ParticipantWorkLog.objects.filter(at__gte=start, at__lt=end)
    if staff_ids is not None:
        logs = logs.filter(staff_id__in=staff_ids)
    for row in logs.values("participant_id", "staff_id", "at"):
        rows.append(dict(kind="profiles", **row))
    return rows


def scorecard(staff_id, first, last):
    """Per-day counts for one staff member, plus totals. Profiles and calls count people, not clicks."""
    start, end = range_bounds(first, last)
    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    per_day = {d: {key: set() for key, _ in ACTIVITY} | {key: 0 for key, _ in RESULTS} for d in days}
    totals = {key: set() for key, _ in ACTIVITY} | {key: 0 for key, _ in RESULTS}
    for row in activity_rows(start, end, [staff_id]):
        d = local_day(row["at"])
        if d not in per_day:
            continue
        # Calls, conversations and profile updates count people (per day); texts and emails count messages.
        key = row["participant_id"] if row["kind"] in ("calls", "talked", "profiles") else (row["participant_id"], row["at"])
        per_day[d][row["kind"]].add(key)
        totals[row["kind"]].add((d, key))
    results = [r for r in results_between(start, end) if r["staff_id"] == staff_id]
    for row in results:
        d = local_day(row["at"])
        per_day[d][row["kind"]] += 1
        totals[row["kind"]] += 1
    def flat(values):
        return {key: (len(v) if isinstance(v, set) else v) for key, v in values.items()}
    return dict(days=[dict(day=d, **flat(per_day[d])) for d in reversed(days)], totals=flat(totals), results=results)


# ---- profile completeness --------------------------------------------------

COMPLETENESS = (("working", "Working now"), ("seeking", "Seeking work"), ("pay", "Pay hoped for"),
                ("trades", "Trade interest"), ("start", "Availability"), ("travel", "Travel"),
                ("culture_index", "Culture Index"), ("resume", "Resume"))


def completeness(participant):
    """Which key details are on file. Returns dict(done=[keys], missing=[labels], percent=int)."""
    from apps.recruiting.preferences import current_preferences
    from .models import ParticipantCareerProfile
    prefs = current_preferences(participant)
    career = ParticipantCareerProfile.objects.filter(participant=participant).first()
    availability = prefs["availability"]["value"] if isinstance(prefs.get("availability"), dict) else ""
    have = {
        "working": bool(prefs.get("working")),
        "seeking": prefs.get("interest") not in (None, "", "Not recorded"),
        "pay": bool(prefs.get("pay")),
        "trades": bool(career and career.career_interests.strip()),
        "start": bool(prefs.get("start")) or availability not in ("", "Not recorded", "Unknown"),
        "travel": prefs.get("travel") not in (None, "", "Not recorded"),
        "culture_index": participant.culture_index_results.exists(),
        "resume": participant.documents.filter(category__slug="resume").exists(),
    }
    done = [key for key, _ in COMPLETENESS if have[key]]
    return dict(done=done, missing=[label for key, label in COMPLETENESS if not have[key]],
                percent=round(100 * len(done) / len(COMPLETENESS)), have=have)


def has_confirmed_certification(participant):
    from .verification_models import ParticipantVerificationRecord
    credential = (Q(qualification__catalog_entry__kind__in=("license", "certification"))
                  | Q(qualification__catalog_entry__isnull=True, qualification__reported_kind="credential"))
    return ParticipantVerificationRecord.objects.filter(participant=participant, status="verified").filter(credential).exists()


def team_totals(first, last):
    """Week (or any range) totals for every staff member, in one pass. {staff_id: {key: count}}."""
    start, end = range_bounds(first, last)
    people = defaultdict(lambda: defaultdict(set))
    for row in activity_rows(start, end):
        d = local_day(row["at"])
        key = row["participant_id"] if row["kind"] in ("calls", "talked", "profiles") else (row["participant_id"], row["at"])
        people[row["staff_id"]][row["kind"]].add((d, key))
    totals = defaultdict(lambda: {k: 0 for k, _ in ACTIVITY + RESULTS})
    for staff_id, kinds in people.items():
        for kind, values in kinds.items():
            totals[staff_id][kind] = len(values)
    for row in results_between(start, end):
        if row["staff_id"]:
            totals[row["staff_id"]][row["kind"]] += 1
    return totals


LOG_KINDS = (("calls", "Calls"), ("talked", "Conversations"), ("texts", "Texts"), ("emails", "Emails"),
             ("profiles", "Profile updates"), ("results", "Results"))
WORK_LABELS = {"profile": "Updated profile", "document": "Uploaded or changed a document", "certification": "Added or changed a certification"}
TYPE_LABELS = {"call": "Call", "attempt": "Call attempt", "voicemail": "Voicemail", "conversation": "Conversation",
               "sms": "Text sent", "email": "Email sent"}


def activity_log(staff_id, first, last, show=""):
    """Every action by one staff member in the range, newest first: touchpoints, profile saves and results."""
    from apps.crm.models import Interaction
    start, end = range_bounds(first, last)
    entries = []
    if show in ("", "calls", "talked", "texts", "emails"):
        types = {"calls": CALL_TYPES, "talked": ("conversation",), "texts": ("sms",), "emails": ("email",)}.get(show, CALL_TYPES + ("sms", "email"))
        rows = (Interaction.objects.filter(audience="btw", participant__isnull=False, archived_at__isnull=True, created_by_id=staff_id,
                                           occurred_at__gte=start, occurred_at__lt=end, activity_type__in=types)
                .exclude(activity_type__in=("sms", "email"), direction="inbound")
                .values("participant_id", "activity_type", "summary", "outcome", "occurred_at"))
        for row in rows:
            detail = row["outcome"] or row["summary"]
            entries.append(dict(kind=row["activity_type"], label=TYPE_LABELS.get(row["activity_type"], row["activity_type"].title()),
                                detail=detail[:160], participant_id=row["participant_id"], at=row["occurred_at"]))
    if show in ("", "profiles"):
        for row in ParticipantWorkLog.objects.filter(staff_id=staff_id, at__gte=start, at__lt=end).values("participant_id", "kind", "at"):
            entries.append(dict(kind="profile", label=WORK_LABELS.get(row["kind"], "Updated profile"), detail="",
                                participant_id=row["participant_id"], at=row["at"]))
    if show in ("", "results"):
        for row in results_between(start, end):
            if row["staff_id"] == staff_id:
                entries.append(dict(kind="result", label=RESULT_LABELS[row["kind"]], detail="Result", participant_id=row["participant_id"], at=row["at"]))
    entries.sort(key=lambda e: e["at"], reverse=True)
    return entries
