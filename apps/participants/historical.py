"""Staff-controlled historical spreadsheet import and export. No tickets or consent are created."""
import csv
import hashlib
import io
import json
import re
import uuid
import zipfile
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from openpyxl import Workbook, load_workbook
from apps.events.models import Event
from apps.events.services import audit_action
from .models import (HistoricalEventRecord, HistoricalImportBatch, HistoricalImportRow,
                     HistoricalSimulatorScore, Participant)
from .normalization import normalize_email, normalize_phone

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_XLSX_EXPANDED = 30 * 1024 * 1024
MAX_ROWS = 10000
MAX_COLUMNS = 100
PROFILE_IMPORT_FIELDS = ("participant_type", "found_us", "employment_status", "looking_for_work", "work_desired", "trades_wanted",
                         "willing_to_travel", "skills", "years_experience", "education", "staff_note")
IMPORT_FIELDS = ("identity_uuid", "full_name", "first_name", "last_name", "preferred_name", "email", "phone",
                 "date_of_birth", "address_line_1", "address_line_2", "city", "state", "postal_code", *PROFILE_IMPORT_FIELDS, "event_uuid", "event_name",
                 "event_date", "group_name", "signed_up_on", "marketing_opt_in", "simulator_score", "score_method", "score_source", "scored_at", "trivia_score", "trivia_topics",
                 "consent_agreed", "consent_at")
# Plain names, grouped the way the participant profile shows them.
IMPORT_GROUPS = (
    ("Contact", (("full_name", "Full name (when first and last are in one column)"), ("first_name", "First name"), ("last_name", "Last name"), ("preferred_name", "Preferred name"),
                 ("email", "Email"), ("phone", "Phone"), ("address_line_1", "Street address"),
                 ("address_line_2", "Address line 2"), ("city", "City"), ("state", "State"), ("postal_code", "ZIP code"),
                 ("date_of_birth", "Date of birth"))),
    ("Details", (("participant_type", "Participant type"), ("found_us", "How they found us"), ("signed_up_on", "Signed up on"),
                 ("marketing_opt_in", "Said yes to job and event news emails"))),
    ("Work preferences", (("employment_status", "Current job status"), ("looking_for_work", "Looking for work"), ("work_desired", "Work desired"),
                          ("trades_wanted", "Trades they want to work in"), ("willing_to_travel", "Willing to travel"))),
    ("Qualifications", (("skills", "Skills they have"), ("years_experience", "Years of work experience"),
                        ("education", "School and training"))),
    ("Staff notes", (("staff_note", "Staff note"),)),
    ("Past event (optional)", (("event_name", "Event name"), ("event_date", "Event date"), ("group_name", "Group"),
                               ("event_uuid", "BTW event ID"))),
    ("Past Simulator score (optional)", (("simulator_score", "Simulator score"), ("score_method", "How it was scored"),
                                         ("score_source", "Where the score came from"), ("scored_at", "Scored on"))),
    ("Past trivia score (optional)", (("trivia_score", "Trivia score"), ("trivia_topics", "Trivia scores by topic"))),
    ("Consent (optional)", (("consent_agreed", "Agreed to the terms"), ("consent_at", "When they agreed"))),
    ("BTW records", (("identity_uuid", "BTW participant ID"),)),
)
IMPORT_LABELS = {key: label for _, fields in IMPORT_GROUPS for key, label in fields}
# Extra column names people commonly use, matched without case, spaces or punctuation.
_ALIASES = {"full_name": ("name", "fullname", "participantname", "yourname"),
            "address_line_1": ("address", "address1", "street", "streetaddress", "addressline1"),
            "address_line_2": ("address2", "addressline2", "apt", "unit", "suite"),
            "employment_status": ("jobstatus", "employmentstatus", "currentjobstatus", "workstatus"),
            "first_name": ("first", "firstname", "givenname", "fname"), "last_name": ("last", "lastname", "surname", "familyname", "lname"),
            "preferred_name": ("nickname", "goesby"), "email": ("emailaddress", "contactemail", "e-mail"),
            "phone": ("phonenumber", "mobile", "cell", "cellphone", "contactphone"), "postal_code": ("zip", "zipcode", "postcode", "postalcode"),
            "date_of_birth": ("dob", "birthdate", "birthday"), "participant_type": ("type", "participanttype", "persontype", "role"),
            "found_us": ("source", "leadsource", "howtheyfoundus", "howdidyouhearaboutus", "wheredidyouhearaboutus", "referral", "foundus", "referralsource"),
            "looking_for_work": ("seekingwork", "lookingforwork", "jobseeking", "employmentinterest", "interestedinjobopportunities"),
            "work_desired": ("worktype", "workdesired", "employmenttype", "fullorparttime"),
            "trades_wanted": ("trade", "trades", "tradeinterest", "tradeinterests", "careerinterests", "interests", "industry",
                              "whatindustrydoyouworkinwouldliketoworkin", "whatindustrydoyouworkinorwouldliketoworkin"),
            "willing_to_travel": ("travel", "willtravel", "willingtotravel", "areyouwillingtotravelforwork", "willingtotravelforwork"), "skills": ("skills", "skillsinterests", "skillsexperience", "skillsandexperience"),
            "years_experience": ("experience", "yearsofexperience", "yearsexperience", "yearsconstructionexperience"), "education": ("education", "training", "schooling"),
            "staff_note": ("note", "notes", "comments", "staffnote", "workhistory"), "simulator_score": ("score", "simscore"), "trivia_score": ("triviatotalscore", "triviascore", "trivia"),
            "event_name": ("eventname", "event"), "event_date": ("eventdate", "datecaptured"),
            "consent_agreed": ("consenttoterms", "consent", "agreedtoterms", "termsaccepted"),
            "consent_at": ("consentdate", "agreedat", "consentedat"),
            "signed_up_on": ("signedupon", "signupdate", "signedup", "datesubmitted", "entrydate", "datecreated", "submitted"),
            "marketing_opt_in": ("optin", "optedin", "optedintoupdates", "marketingoptin", "emailoptin", "newsoptin", "saidyestojobandeventnewsemails")}

# A mapping value is a column name, or one of these:
FIXED = "__fixed__:"   # the same typed value for every row
COLUMNS = "__cols__:"  # several columns combined (Yes/No columns become a list of their names)


def fixed_spec(value):
    return FIXED + value


def columns_spec(columns):
    return COLUMNS + json.dumps(list(columns))


def spec_columns(spec):
    """The spreadsheet columns a mapping value reads."""
    if not spec or spec.startswith(FIXED):
        return []
    if spec.startswith(COLUMNS):
        try:
            value = json.loads(spec[len(COLUMNS):])
        except ValueError:
            return []
        return [str(item) for item in value] if isinstance(value, list) else []
    return [spec]


def _column_label(header, prefix=""):
    text = header[len(prefix):] if prefix and header.startswith(prefix) and len(header) > len(prefix) else header
    text = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|(?<=[A-Za-z])(?=\d{2,})", " ", text.replace("_", " "))
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"\s*Free Text$", "", text) or text  # "Other Free Text" (a typed-in answer) reads as "Other"


def _combined(raw, columns, *, lines=False):
    prefix = ""
    if len(columns) > 1:
        prefix = columns[0]
        for column in columns[1:]:
            while prefix and not column.startswith(prefix):
                prefix = prefix[:-1]
        # Cut back to the start of a word so "TopIndustryCarpenter"/"TopIndustryConcrete" share "TopIndustry".
        shortest = min(len(column) for column in columns)
        prefix = prefix[:max(shortest - 1, 0)]
        first = columns[0]
        while prefix and not (first[len(prefix)].isupper() or first[len(prefix)].isdigit() or first[len(prefix) - 1] in "_ "):
            prefix = prefix[:-1]
    parts = []
    for column in columns:
        value = _cell(raw.get(column, ""))
        if not value or _key(value) in _NO or _key(value) in ("none", "na", "nan"):
            continue
        label = _column_label(column, prefix)
        parts.append(label if _key(value) in _YES else f"{label}: {value}")
    return ("\n" if lines else ", ").join(parts)


def _read_spec(raw, field, spec):
    if spec.startswith(FIXED):
        return spec[len(FIXED):].strip()
    if spec.startswith(COLUMNS):
        return _combined(raw, spec_columns(spec), lines=field in ("staff_note", "education", "skills"))
    return _cell(raw.get(spec, ""))


def _key(text):
    return "".join(ch for ch in str(text).casefold() if ch.isalnum())


def guess_mapping(headers):
    """Suggest a column for each field from the spreadsheet's own header names."""
    by_key = {}
    for header in headers:
        by_key.setdefault(_key(header), header)
    result = {}
    for field in IMPORT_FIELDS:
        for candidate in (field, IMPORT_LABELS.get(field, ""), *_ALIASES.get(field, ())):
            header = by_key.get(_key(candidate))
            if header and header not in result.values():
                result[field] = header
                break
    if result.get("first_name") and result.get("last_name"):
        result.pop("full_name", None)
    licences = [h for h in headers if _key(h) in ("licensescertifications", "licenses", "certifications", "licensesandcertifications")]
    if licences and licences[0] not in result.values():  # add licences/certifications to School and training
        result["education"] = columns_spec([result["education"], licences[0]]) if result.get("education") else licences[0]
    if result.get("consent_agreed") and not result.get("consent_at") and result.get("event_date"):
        result["consent_at"] = result["event_date"]  # the sign-up time is when they agreed
    return result


_YES = {"yes", "y", "true", "1", "seeking", "seekingwork"}
_NO = {"no", "n", "false", "0", "notseeking", "notseekingwork"}
_MAYBE = {"maybe", "open", "unsure", "possibly", "opentoopportunities"}


def _choice(value, choices, label):
    wanted = _key(value)
    for stored, shown in choices:
        if stored and wanted in (_key(stored), _key(shown)):
            return stored
    raise ValidationError(f"{label} \"{value}\" is not one of the choices.")


def _job_status_type(word):
    """Answers like "Unemployed and looking for work" become a participant type."""
    if "student" in word or word in ("highschool", "college", "tradeschool", "university") or "school" in word:
        return "student"
    if "unemployed" in word or "lookingforwork" in word or "employed" in word or "working" in word or "workforce" in word:
        return "workforce"
    if "teacher" in word or "instructor" in word:
        return "teacher_instructor"
    if "retired" in word or word == "other":
        return "other"
    return ""


def _years(value):
    """A number of years, or a range like "1-3 years", "Less than 1 year", "8+ years" (lowest value kept)."""
    text = value.strip().lower()
    if re.match(r"^(less than|under|<)\s*1\b", text):
        return Decimal("0")
    match = re.match(r"^(\d+(?:\.\d+)?)", text.replace("years", "").replace("year", "").strip())
    if match and not re.match(r"^\d+(\.\d+)?$", text):
        return Decimal(match.group(1))
    return Decimal(value)


def _profile_values(data):
    from .identifier_definitions import PrimaryIdentifier
    from .models import ParticipantCareerProfile
    if data.get("participant_type"):
        aliases = {"jobseeker": "workforce", "jobseekers": "workforce", "employee": "workforce", "employed": "workforce",
                   "workingorlookingforwork": "workforce", "working": "workforce", "teacher": "teacher_instructor",
                   "instructor": "teacher_instructor"}
        word = _key(data["participant_type"])
        data["participant_type"] = (aliases.get(word) or _job_status_type(word)
                                    or _choice(data["participant_type"], PrimaryIdentifier.choices, "Participant type"))
    if data.get("looking_for_work"):
        word = _key(data["looking_for_work"])
        data["looking_for_work"] = "seeking" if word in _YES else "not_seeking" if word in _NO else "open" if word in _MAYBE else _choice(
            data["looking_for_work"], ParticipantCareerProfile._meta.get_field("employment_interest").choices, "Looking for work")
    if data.get("work_desired"):
        aliases = {"fulltime": "full_time", "ft": "full_time", "parttime": "part_time", "pt": "part_time", "either": "any", "anything": "any"}
        data["work_desired"] = aliases.get(_key(data["work_desired"])) or _choice(
            data["work_desired"], ParticipantCareerProfile._meta.get_field("preferred_work_type").choices, "Work desired")
    if data.get("willing_to_travel"):
        word = _key(data["willing_to_travel"])
        if word not in _YES | _NO | _MAYBE:
            raise ValidationError("Willing to travel must be Yes, Maybe or No.")
        data["willing_to_travel"] = "yes" if word in _YES else "no" if word in _NO else "maybe"
    if data.get("years_experience"):
        try:
            years = _years(data["years_experience"])
            if not years.is_finite() or years < 0 or years > 80:
                raise InvalidOperation
            data["years_experience"] = str(years.quantize(Decimal("0.1")))
        except InvalidOperation as exc:
            raise ValidationError("Years of work experience must be a number from 0 to 80.") from exc
    for field in ("staff_note", "skills", "education", "trades_wanted", "found_us"):  # form fillers' "N/A" / "Other" say nothing
        if _key(data.get(field, "")) in ("na", "none", "nan", "other", "nothing"):
            data[field] = ""
    if field_value := data.get("education"):
        data["education"] = "\n".join(line for line in field_value.split("\n")
                                      if _key(line.split(":", 1)[-1]) not in ("na", "none", "other"))
    if len(data.get("staff_note", "")) > 4000:  # long work histories are kept as a note, cut to fit
        data["staff_note"] = data["staff_note"][:3990].rstrip() + " …"
    for field, limit in (("employment_status", 100), ("address_line_1", 200), ("address_line_2", 200), ("found_us", 240), ("trades_wanted", 4000), ("skills", 4000), ("education", 4000), ("staff_note", 4000)):
        if len(data.get(field, "")) > limit:
            raise ValidationError(f"{IMPORT_LABELS[field]} is too long.")
EXPORT_FIELDS = ("identity_uuid", "first_name", "last_name", "preferred_name", "email", "phone",
                 "date_of_birth", "city", "state", "postal_code", "event_name", "event_date",
                 "group_name", "registration_source", "simulator_score", "score_method", "score_source")


def _cell(value):
    if value is None:
        return ""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value).strip()


def _read_rows(batch):
    with batch.source_file.open("rb") as stream:
        data = stream.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ValidationError("Spreadsheet exceeds the 5 MB limit.")
    suffix = Path(batch.original_filename).suffix.lower()
    if suffix == ".csv":
        try:
            reader = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""))
            table = list(reader)
        except (UnicodeError, csv.Error) as exc:
            raise ValidationError("Invalid UTF-8 CSV file.") from exc
    elif suffix == ".xlsx":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if len(archive.infolist()) > 250 or sum(item.file_size for item in archive.infolist()) > MAX_XLSX_EXPANDED:
                    raise ValidationError("Excel workbook exceeds the safe expanded-size limit.")
            workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
            try:
                table = [[_cell(value) for value in row] for row in workbook.active.iter_rows(values_only=True)]
            finally:
                workbook.close()
        except (zipfile.BadZipFile, OSError, ValueError, KeyError) as exc:
            raise ValidationError("Invalid Excel workbook.") from exc
    else:
        raise ValidationError("Upload a CSV or .xlsx file.")
    if not table:
        raise ValidationError("Spreadsheet is empty.")
    if len(table) - 1 > MAX_ROWS or max(map(len, table)) > MAX_COLUMNS:
        raise ValidationError("Spreadsheet exceeds the row or column limit.")
    headers = [_cell(value) for value in table[0]]
    if not all(headers) or len(headers) != len(set(headers)):
        raise ValidationError("Headers must be present and unique.")
    rows = []
    for row_number, values in enumerate(table[1:], 2):
        if any(_cell(value) for value in values):
            raw = dict(zip(headers, (_cell(value) for value in values)))
            # Exports often stop a row early when its last answers are blank; those just count as blank.
            # A row with MORE values than headers is still a problem: something shifted.
            if len(values) > len(headers):
                raw["__row_error__"] = "This row has more values than the file has columns."
            for header in headers[len(values):]:
                raw[header] = ""
            rows.append((row_number, raw))
    return headers, rows


def create_batch(*, uploaded_file, actor):
    name = Path(uploaded_file.name).name[:255]
    if Path(name).suffix.lower() not in (".csv", ".xlsx") or uploaded_file.size > MAX_FILE_BYTES:
        raise ValidationError("Upload a CSV or .xlsx file up to 5 MB.")
    digest = hashlib.sha256()
    for chunk in uploaded_file.chunks():
        digest.update(chunk)
    uploaded_file.seek(0)
    batch = HistoricalImportBatch.objects.create(source_file=uploaded_file, original_filename=name,
                                                  source_sha256=digest.hexdigest(), created_by=actor)
    audit_action(actor=actor, action="historical.import.upload", instance=batch,
                 new_data={"sha256": batch.source_sha256})
    return batch


_US_DATE = re.compile(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{2}|\d{4})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?\s*([AaPp][Mm])?)?$")


def _us_datetime(value):
    match = _US_DATE.match((value or "").strip())
    if not match:
        return None
    month, day, year, hour, minute, second, ampm = match.groups()
    year = int(year) + (2000 if len(year) == 2 and int(year) < 50 else 1900 if len(year) == 2 else 0)
    hour = int(hour or 0)
    if ampm:
        hour = hour % 12 + (12 if ampm.lower() == "pm" else 0)
    return datetime(year, int(month), int(day), hour, int(minute or 0), int(second or 0))


def _date(value, field):
    if not value:
        return None
    us = _us_datetime(value)
    if us:
        return us.date()
    try:
        return date.fromisoformat(value[:10])
    except (ValueError, TypeError) as exc:
        raise ValidationError(f"{IMPORT_LABELS.get(field, field)} must be a date like 3/14/2005 or 2005-03-14.") from exc


def _score_timestamp(value):
    try:
        parsed = _us_datetime(value) or datetime.fromisoformat(value)
        return timezone.make_aware(parsed) if timezone.is_naive(parsed) else parsed
    except (ValueError, TypeError) as exc:
        raise ValidationError("Scored on must be a date and time like 11/14/2026 14:00 or 2026-11-14 14:00.") from exc


def _normalize(raw, mapping):
    if raw.get("__row_error__"):
        raise ValidationError(raw["__row_error__"])
    data = {field: _read_spec(raw, field, spec) for field, spec in mapping.items() if spec}
    full = " ".join(data.pop("full_name", "").split())
    if full and not (data.get("first_name") and data.get("last_name")):
        first, _, last = full.rpartition(" ")  # "Mary Ann Smith" → first "Mary Ann", last "Smith"
        if first:
            data["first_name"] = data.get("first_name") or first
            data["last_name"] = data.get("last_name") or last
    if not data.get("first_name") or not data.get("last_name"):
        raise ValidationError("First and last names are required.")
    for field, value in data.items():
        if value.startswith("="):
            raise ValidationError("Spreadsheet formulas are not accepted as participant data.")
    data["email"] = normalize_email(data.get("email", ""))
    data["phone"] = normalize_phone(data.get("phone", ""))
    if data.get("identity_uuid"):
        try:
            data["identity_uuid"] = str(uuid.UUID(data["identity_uuid"]))
        except ValueError as exc:
            raise ValidationError("Invalid participant UUID.") from exc
    if data.get("event_uuid"):
        try:
            data["event_uuid"] = str(uuid.UUID(data["event_uuid"]))
        except ValueError as exc:
            raise ValidationError("Invalid Event UUID.") from exc
        if not Event.objects.filter(pk=data["event_uuid"]).exists():
            raise ValidationError("Event UUID does not exist.")
    for field in ("date_of_birth", "event_date"):
        if data.get(field):
            data[field] = _date(data[field], field).isoformat()
    if data.get("signed_up_on"):
        day = _date(data["signed_up_on"], "signed_up_on")
        if day > timezone.localdate():
            raise ValidationError("Signed up on can't be in the future.")
        data["signed_up_on"] = day.isoformat()
    if data.get("marketing_opt_in"):
        word = _key(data["marketing_opt_in"])
        if word in _YES or word.startswith("yes"):
            data["marketing_opt_in"] = "yes"
        elif word in _NO or word.startswith("no"):
            data["marketing_opt_in"] = "no"
        else:
            raise ValidationError("Said yes to job and event news emails must be Yes or No.")
    if data.get("simulator_score"):
        try:
            score = Decimal(data["simulator_score"])
            if not score.is_finite() or score.as_tuple().exponent < -4 or score.adjusted() >= 10:
                raise InvalidOperation
            data["simulator_score"] = str(score)
        except InvalidOperation as exc:
            raise ValidationError("Invalid simulator score.") from exc
        if not data.get("score_method") or not data.get("score_source"):
            raise ValidationError("Simulator score requires its original method and source.")
    if data.get("trivia_score"):
        try:
            trivia = Decimal(data["trivia_score"])
            if not trivia.is_finite() or trivia.as_tuple().exponent < -4 or trivia.adjusted() >= 10:
                raise InvalidOperation
            data["trivia_score"] = str(trivia)
        except InvalidOperation as exc:
            raise ValidationError("Invalid trivia score.") from exc
        data["trivia_topics"] = re.sub(r" Score(?=:)", "", data.get("trivia_topics") or "")[:500]
    else:
        data.pop("trivia_topics", None)
    if data.get("scored_at"):
        data["scored_at"] = _score_timestamp(data["scored_at"]).isoformat()
    _consent_values(data)
    _profile_values(data)
    return data


def current_consent():
    """The sign-up consent stored in the app (newest approved version)."""
    from .models import ConsentDocumentVersion
    return (ConsentDocumentVersion.objects.filter(key="btw-intake", is_approved=True)
            .order_by("-effective_at", "-version").first())


def _consent_values(data):
    answer = data.pop("consent_agreed", "")
    when = data.pop("consent_at", "")
    word = _key(answer)
    if not word or word in _NO:
        return
    if word not in _YES:
        raise ValidationError(f"Agreed to the terms must be Yes or No, not \"{answer}\".")
    if not when:
        raise ValidationError("Agreed to the terms needs the date and time they agreed.")
    document = current_consent()
    if document is None:
        raise ValidationError("There is no approved sign-up consent stored in the app to record this against.")
    data["consent"] = {"agreed_at": _score_timestamp(when).isoformat(), "document_id": document.pk,
                       "document_version": document.version, "answer": answer}


def _record_consent(participant, data, row, event=None):
    """Record the sign-up consent they gave at the event, at the time in the spreadsheet."""
    from .models import ConsentAcceptance, ConsentDocumentVersion, RegistrationFormVersion, RegistrationSubmission
    consent = data.get("consent")
    if not consent:
        return None
    key = f"historical-consent-{row.batch_id}-{row.row_number}"[:64]
    existing = RegistrationSubmission.objects.filter(idempotency_key=key).first()
    if existing:
        return existing
    document = ConsentDocumentVersion.objects.get(pk=consent["document_id"])
    form_version = (RegistrationFormVersion.objects.filter(status=RegistrationFormVersion.Status.PUBLISHED)
                    .order_by("-created_at").first())
    if form_version is None:
        raise ValidationError("No published sign-up form exists to file the consent under.")
    agreed_at = datetime.fromisoformat(consent["agreed_at"])
    source = {"historical_import": True, "batch": str(row.batch_id), "file": row.batch.original_filename,
              "row": row.row_number, "spreadsheet_answer": consent["answer"]}
    submission = RegistrationSubmission.objects.create(
        form_version=form_version, participant=participant, event=event, status="submitted", submitted_at=agreed_at,
        source="historical_import", answers={"consent_to_terms": consent["answer"]}, answer_snapshot=source,
        intake_metadata=source, idempotency_key=key)
    acceptance = ConsentAcceptance.objects.create(participant=participant, submission=submission, document=document,
        metadata=dict(source, document_version=document.version, content_hash=document.content_hash,
                      channel="past_event_import"))
    ConsentAcceptance.objects.filter(pk=acceptance.pk).update(accepted_at=agreed_at)
    return submission


def _matches(data):
    query = Q(pk__in=[])
    if data.get("identity_uuid"):
        query |= Q(identity_uuid=data["identity_uuid"])
    if data.get("email"):
        query |= Q(contact_email__iexact=data["email"])
    if data.get("phone"):
        query |= Q(contact_phone=data["phone"])
    if data.get("first_name") and data.get("last_name") and data.get("date_of_birth"):
        query |= Q(first_name__iexact=data["first_name"], last_name__iexact=data["last_name"],
                   date_of_birth=data["date_of_birth"])
    if not any(data.get(field) for field in ("identity_uuid", "email", "phone", "date_of_birth")):
        return []
    return [str(value) for value in Participant.objects.filter(query, kind=Participant.Kind.PERSON)
            .values_list("identity_uuid", flat=True)[:10]]


def preview_batch(batch, mapping, *, actor):
    if batch.status == HistoricalImportBatch.Status.IMPORTED:
        raise ValidationError("An imported batch cannot be remapped.")
    if set(mapping) - set(IMPORT_FIELDS) or not ((mapping.get("first_name") and mapping.get("last_name")) or mapping.get("full_name")):
        raise ValidationError("Map first name and last name (or a full name column) to spreadsheet columns.")
    headers, source_rows = _read_rows(batch)
    if any(column not in headers for spec in mapping.values() for column in spec_columns(spec)):
        raise ValidationError("A mapped column is missing from this spreadsheet.")
    seen = set()
    with transaction.atomic():
        batch.rows.all().delete()
        for number, raw in source_rows:
            try:
                data = _normalize(raw, mapping)
                matches = _matches(data)
                # The same ID, email or phone twice in one file is probably one person (e.g. a form filled in twice).
                keys = {(field, str(data[field]).casefold()) for field in ("identity_uuid", "email", "phone") if data.get(field)}
                if data.get("date_of_birth"):
                    keys.add(("person", data.get("first_name", "").casefold(), data.get("last_name", "").casefold(),
                              data["date_of_birth"]))
                repeated = bool(keys & seen)
                seen |= keys
                status = HistoricalImportRow.Status.REVIEW if matches or repeated else HistoricalImportRow.Status.READY
                error = "Possible duplicate in this file." if repeated else ""
            except ValidationError as exc:
                data, matches, status, error = {}, [], HistoricalImportRow.Status.ERROR, "; ".join(exc.messages)
            HistoricalImportRow.objects.create(batch=batch, row_number=number, raw_data=raw,
                normalized_data=data, status=status, error=error, possible_matches=matches)
        batch.mapping = mapping
        batch.status = HistoricalImportBatch.Status.PREVIEWED
        batch.save(update_fields=("mapping", "status"))
        audit_action(actor=actor, action="historical.import.preview", instance=batch,
                     new_data={"rows": len(source_rows)})
    return batch.rows.all()


def _import_row(row, *, actor, participant=None):
    data = row.normalized_data
    if participant is None:
        fields = {"first_name": data["first_name"], "last_name": data["last_name"],
                  "preferred_name": data.get("preferred_name", ""), "contact_email": data.get("email", ""),
                  "contact_phone": data.get("phone", ""), "city": data.get("city", ""),
                  "address_line_1": data.get("address_line_1", ""), "address_line_2": data.get("address_line_2", ""),
                  "state": data.get("state", ""), "postal_code": data.get("postal_code", "")}
        if data.get("date_of_birth"):
            fields["date_of_birth"] = _date(data["date_of_birth"], "date_of_birth")
        if data.get("identity_uuid"):
            fields["identity_uuid"] = uuid.UUID(data["identity_uuid"])
        if data.get("participant_type"):
            fields["primary_identifier"] = data["participant_type"]
        participant = Participant.objects.create(**fields)
    _import_profile(participant, data, actor=actor, row=row)
    event_record = None
    if any(data.get(field) for field in ("event_name", "event_date", "event_uuid", "group_name")):
        event = Event.objects.filter(pk=data["event_uuid"]).first() if data.get("event_uuid") else None
        event_record, _ = HistoricalEventRecord.objects.get_or_create(source_batch=row.batch,
            source_row_number=row.row_number, defaults={"participant": participant, "event": event,
            "event_name": data.get("event_name") or (event.name if event else "Historical Event"),
            "event_date": _date(data.get("event_date"), "event_date"), "group_name": data.get("group_name", "")})
        if event is not None:
            _event_acquisition(participant, event, event_record.event_date, actor=actor, row=row, heard=data.get("found_us", ""))
    if data.get("simulator_score"):
        HistoricalSimulatorScore.objects.get_or_create(source_batch=row.batch, source_row_number=row.row_number,
            defaults={"participant": participant, "event_record": event_record,
                      "raw_score": Decimal(data["simulator_score"]), "score_method": data["score_method"],
                      "source": data["score_source"], "scored_at": _score_timestamp(data["scored_at"]) if data.get("scored_at") else None})
    if data.get("trivia_score"):
        HistoricalSimulatorScore.objects.get_or_create(source_batch=row.batch, source_row_number=row.row_number, kind="trivia",
            defaults={"participant": participant, "event_record": event_record, "raw_score": Decimal(data["trivia_score"]),
                      "score_method": "Trivia", "details": data.get("trivia_topics", ""),
                      "source": data.get("score_source") or "Imported", "scored_at": _score_timestamp(data["scored_at"]) if data.get("scored_at") else None})
    _record_consent(participant, data, row, event=event_record.event if event_record else None)
    row.participant = participant
    row.status = HistoricalImportRow.Status.IMPORTED
    row.save(update_fields=("participant", "status"))
    audit_action(actor=actor, action="historical.import.row", instance=row,
                 new_data={"participant_uuid": str(participant.identity_uuid), "row": row.row_number})
    return participant


def _event_acquisition(participant, event, day, *, actor, row, heard=""):
    """People brought in from an event's file joined at that event."""
    from datetime import datetime, time as dtime
    from django.utils import timezone
    from .workspace_models import ParticipantAcquisition
    if ParticipantAcquisition.objects.filter(participant=participant).exclude(channel="unknown").exists():
        return
    when = timezone.make_aware(datetime.combine(day, dtime(12))) if day else event.start_at
    if when and when > timezone.now():
        when = timezone.now()
    note = f"Event import: {row.batch.original_filename} row {row.row_number}" + (f" · heard about us: {heard}" if heard else "")
    ParticipantAcquisition.objects.update_or_create(participant=participant, defaults=dict(
        channel="event", event=event, acquired_at=when, online_source="", recorded_by=actor,
        provenance=note[:240], correction_reason="Imported from an event file"))


def _signed_up_at(data):
    """Midday Eastern on the 'Signed up on' date, so it shows as that day."""
    if not data.get("signed_up_on"):
        return None
    from datetime import datetime, time as dtime
    from zoneinfo import ZoneInfo
    return datetime.combine(date.fromisoformat(data["signed_up_on"]), dtime(12), tzinfo=ZoneInfo("America/New_York"))


def _import_marketing(participant, data, when, *, actor, row):
    """Record their yes/no to news emails from the old form. Never changes an answer already on record
    (someone who unsubscribed stays unsubscribed). Having any answer also keeps them out of the
    one-time stay-in-touch email."""
    from apps.messaging import marketing
    from apps.messaging.models import MarketingConsent
    if marketing.current(participant) is not None:
        return
    yes = data["marketing_opt_in"] == "yes"
    marketing.set_status(participant=participant, status=MarketingConsent.Status.ON if yes else MarketingConsent.Status.OFF,
                         source=MarketingConsent.Source.SIGNUP, actor=actor, when=when,
                         wording="Opted in on the Built to Work website sign-up form." if yes else "",
                         note=(f"{'Opted in' if yes else 'Did not opt in'} on the old website form · imported from "
                               f"{row.batch.original_filename} row {row.row_number}")[:300])


def _import_profile(participant, data, *, actor, row):
    """Fill profile answers from the sheet. Existing answers on a matched person are never overwritten."""
    from .models import ParticipantCareerProfile, ParticipantNote
    from .workspace_models import ParticipantAcquisition
    if participant is not None and data.get("address_line_1") and not participant.address_line_1:
        Participant.objects.filter(pk=participant.pk, address_line_1="").update(
            address_line_1=data["address_line_1"], address_line_2=data.get("address_line_2", ""))
    career_values = {"employment_status": data.get("employment_status", ""), "employment_interest": data.get("looking_for_work", ""), "preferred_work_type": data.get("work_desired", ""),
                     "career_interests": data.get("trades_wanted", ""), "skills_interests": data.get("skills", ""),
                     "education_training": data.get("education", "")}
    career_values = {key: value for key, value in career_values.items() if value}
    if data.get("years_experience"):
        career_values["years_of_experience"] = Decimal(data["years_experience"])
    travel = data.get("willing_to_travel")  # yes / maybe / no, kept the way the sign-up form keeps it
    if travel and travel != "maybe":
        career_values["willing_to_travel"] = travel == "yes"
    if career_values or travel:
        career, _ = ParticipantCareerProfile.objects.get_or_create(participant=participant)
        blank = {key: value for key, value in career_values.items() if getattr(career, key) in ("", None)}
        if travel and career.willing_to_travel is None and not career.intake_data.get("travel_willingness"):
            career.intake_data = {**career.intake_data, "travel_willingness": travel}
            blank.setdefault("intake_data", career.intake_data)
        if blank:
            for key, value in blank.items():
                setattr(career, key, value)
            career.save()
    if data.get("participant_type") and not participant.primary_identifier:
        Participant.objects.filter(pk=participant.pk, primary_identifier="").update(primary_identifier=data["participant_type"])
    signed_up = _signed_up_at(data)
    if (data.get("found_us") or signed_up) and not data.get("event_uuid") and not ParticipantAcquisition.objects.filter(participant=participant).exists():
        ParticipantAcquisition.objects.create(participant=participant, channel="online", acquired_at=signed_up,
            online_source=data.get("found_us") or "Website sign-up form",
            recorded_by=actor, provenance=f"Spreadsheet import: {row.batch.original_filename} row {row.row_number}"[:240],
            correction_reason="Imported from spreadsheet")
    if data.get("marketing_opt_in"):
        _import_marketing(participant, data, signed_up, actor=actor, row=row)
    if data.get("staff_note"):
        ParticipantNote.objects.create(participant=participant, content=data["staff_note"], author=actor)


def import_ready(batch, *, actor, limit=None):
    """Import ready rows in file order. With a limit, only that many; the rest stay ready for later."""
    if batch.status != HistoricalImportBatch.Status.PREVIEWED:
        raise ValidationError("Preview and map the batch before import.")
    imported = 0
    ready = batch.rows.filter(status=HistoricalImportRow.Status.READY).order_by("row_number")
    for row in (ready[:limit] if limit else ready):
        try:
            with transaction.atomic():
                if _matches(row.normalized_data):
                    row.status = HistoricalImportRow.Status.REVIEW
                    row.error = "Possible participant match appeared after preview."
                    row.save(update_fields=("status", "error"))
                else:
                    _import_row(row, actor=actor)
                    imported += 1
        except (ValidationError, IntegrityError, ValueError) as exc:
            row.status = HistoricalImportRow.Status.ERROR
            row.error = str(exc)[:1000]
            row.save(update_fields=("status", "error"))
    if not batch.rows.filter(status=HistoricalImportRow.Status.READY).exists():
        batch.status = HistoricalImportBatch.Status.IMPORTED
        batch.completed_at = timezone.now()
        batch.save(update_fields=("status", "completed_at"))
    audit_action(actor=actor, action="historical.import.complete", instance=batch,
                 new_data={"imported": imported, "review": batch.rows.filter(status="review").count(),
                           "errors": batch.rows.filter(status="error").count()})
    return imported


def _shared_contact(data):
    """Email and phone that already belong to someone else in the app."""
    shared = []
    if data.get("email") and Participant.objects.filter(contact_email__iexact=data["email"]).exists():
        shared.append("email")
    if data.get("phone") and Participant.objects.filter(contact_phone=data["phone"]).exists():
        shared.append("phone")
    return shared


def resolve_review(row, *, actor, decision, reason, participant=None, drop_shared=False):
    if not reason.strip() or decision not in ("link", "separate", "skip"):
        raise ValidationError("A decision and audit reason are required.")
    with transaction.atomic():
        row = HistoricalImportRow.objects.select_for_update().get(pk=row.pk)
        if row.status != HistoricalImportRow.Status.REVIEW:
            raise ValidationError("This row is no longer awaiting review.")
        if decision == "skip":  # not brought in: a test entry, or already in the app with this event
            row.status = HistoricalImportRow.Status.SKIPPED
            row.review_reason, row.reviewed_by, row.reviewed_at = reason.strip(), actor, timezone.now()
            row.save(update_fields=("status", "review_reason", "reviewed_by", "reviewed_at"))
            audit_action(actor=actor, action="historical.import.resolve", instance=row,
                         new_data={"decision": "skip"}, reason=reason.strip())
            return row
        if decision == "link":
            if participant is None or participant.kind != Participant.Kind.PERSON:
                raise ValidationError("Choose a person to link.")
            source_uuid = row.normalized_data.get("identity_uuid")
            if source_uuid and str(participant.identity_uuid) != source_uuid:
                raise ValidationError("A different source UUID cannot be silently replaced.")
            # Contact details that differ from what the profile already has are kept in a note, not lost.
            data = dict(row.normalized_data)
            other = [f"{label}: {data[key]}" for key, label, current in (
                ("email", "Email", participant.contact_email), ("phone", "Phone", participant.contact_phone))
                if data.get(key) and str(data[key]).strip().lower() != (current or "").strip().lower()]
            if other:
                note = "Other contact details from an import: " + " · ".join(other)
                data["staff_note"] = (data.get("staff_note", "") + "\n" + note).strip()
                row.normalized_data = data
                row.save(update_fields=("normalized_data",))
        else:
            participant = None
            if drop_shared:  # a family member on the same email/phone: the person we had first keeps it
                data = dict(row.normalized_data)
                for key in _shared_contact(data):
                    data.pop(key, None)
                row.normalized_data = data
                row.save(update_fields=("normalized_data",))
            if row.normalized_data.get("identity_uuid") and Participant.objects.filter(
                    identity_uuid=row.normalized_data["identity_uuid"]).exists():
                raise ValidationError("Source UUID already belongs to an existing participant.")
        _import_row(row, actor=actor, participant=participant)
        row.review_reason = reason.strip()
        row.reviewed_by = actor
        row.reviewed_at = timezone.now()
        row.save(update_fields=("review_reason", "reviewed_by", "reviewed_at"))
        audit_action(actor=actor, action="historical.import.resolve", instance=row,
                     new_data={"decision": decision, "participant_uuid": str(row.participant.identity_uuid)},
                     reason=reason.strip())
        return row


def safe_spreadsheet_cell(value):
    """Prevent CSV/Excel clients from evaluating imported text as a formula."""
    text = "" if value is None else str(value)
    if text and text.lstrip(" ").startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + text
    return text


def export_participants(*, fields, filters, file_format, actor):
    if file_format not in ("csv", "xlsx") or not fields or set(fields) - set(EXPORT_FIELDS):
        raise ValidationError("Choose supported fields and CSV or Excel format.")
    people = Participant.objects.filter(kind=Participant.Kind.PERSON)
    if filters.get("without_events"):
        people = people.filter(event_registrations__isnull=True, historical_events__isnull=True)
    if filters.get("event_id"):
        try:
            event_id = uuid.UUID(filters["event_id"])
        except ValueError as exc:
            raise ValidationError("Invalid Event filter.") from exc
        people = people.filter(Q(event_registrations__event_id=event_id) | Q(historical_events__event_id=event_id))
    if filters.get("group"):
        people = people.filter(Q(event_registrations__group__name__iexact=filters["group"]) |
                               Q(historical_events__group_name__iexact=filters["group"]))
    if filters.get("registration_source"):
        source = filters["registration_source"]
        if source == "historical":
            people = people.filter(historical_events__isnull=False)
        else:
            people = people.filter(event_registrations__source=source)
    start_date = _date(filters.get("date_from"), "date_from")
    end_date = _date(filters.get("date_to"), "date_to")
    if start_date and end_date and start_date > end_date:
        raise ValidationError("Start date must not follow end date.")
    if start_date:
        people = people.filter(Q(event_registrations__registered_at__date__gte=start_date) |
                               Q(historical_events__event_date__gte=start_date))
    if end_date:
        people = people.filter(Q(event_registrations__registered_at__date__lte=end_date) |
                               Q(historical_events__event_date__lte=end_date))
    people = people.distinct().prefetch_related("event_registrations__event", "event_registrations__group",
                                                "historical_events", "historical_simulator_scores")
    rows = []
    for person in people.iterator(chunk_size=200):
        base = {"identity_uuid": person.identity_uuid, "first_name": person.first_name,
                "last_name": person.last_name, "preferred_name": person.preferred_name,
                "email": person.contact_email, "phone": person.contact_phone,
                "date_of_birth": person.date_of_birth, "city": person.city,
                "state": person.state, "postal_code": person.postal_code}
        histories = list(person.historical_events.all())
        registrations = list(person.event_registrations.all())
        records = []
        for item in histories:
            base_record = {"event_name": item.event_name, "event_date": item.event_date,
                           "group_name": item.group_name, "registration_source": "historical",
                           "_event_id": item.event_id}
            related_scores = [score for score in person.historical_simulator_scores.all()
                              if score.event_record_id == item.pk and score.kind == "simulator"]
            if related_scores:
                for score in related_scores:
                    records.append({**base_record, "simulator_score": score.raw_score,
                                    "score_method": score.score_method, "score_source": score.source})
            else:
                records.append(base_record)
        for item in registrations:
            records.append({"event_name": item.event.name, "event_date": item.event.start_at.date(),
                            "group_name": item.group.name if item.group else "",
                            "registration_source": item.source, "_event_id": item.event_id})
        for score in person.historical_simulator_scores.all():
            if score.event_record_id is None and score.kind == "simulator":
                records.append({"simulator_score": score.raw_score, "score_method": score.score_method,
                                "score_source": score.source})
        if not records:
            records = [{}]
        for record in records:
            if filters.get("event_id") and str(record.get("_event_id")) != str(event_id):
                continue
            if filters.get("group") and record.get("group_name", "").casefold() != filters["group"].casefold():
                continue
            if filters.get("registration_source") and record.get("registration_source") != source:
                continue
            record_date = record.get("event_date")
            if start_date and (record_date is None or record_date < start_date):
                continue
            if end_date and (record_date is None or record_date > end_date):
                continue
            values = {**base, **record}
            rows.append([safe_spreadsheet_cell(values.get(field)) for field in fields])
            if len(rows) > 50000:
                raise ValidationError("Export exceeds 50,000 rows. Narrow the filters.")
    if file_format == "csv":
        text = io.StringIO(newline="")
        writer = csv.writer(text)
        writer.writerow(fields)
        writer.writerows(rows)
        result = text.getvalue().encode("utf-8-sig")
    else:
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Participants"
        sheet.append(list(fields))
        for row in rows:
            sheet.append(row)
        for sheet_row in sheet.iter_rows():
            for cell in sheet_row:
                cell.data_type = "s"
        stream = io.BytesIO()
        workbook.save(stream)
        result = stream.getvalue()
    from .models import HistoricalExportRecord
    record = HistoricalExportRecord.objects.create(created_by=actor, criteria={"fields": list(fields),
                                                   "filters": filters}, row_count=len(rows), format=file_format)
    audit_action(actor=actor, action="historical.export", instance=record,
                 new_data={"rows": len(rows), "format": file_format})
    return result, len(rows)
