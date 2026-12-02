"""Fill the profile's work-preference facts from the current sign-up form's answers.

The form asks "When could you start?", "What best describes you right now?" and "What are you
looking for?". The profile card and the "qualified" rule read older fields (interest in work,
employment status, hours). This copies the answers across, only where those fields are empty,
so nothing staff entered is ever replaced.
"""

TIMELINE_INTEREST = {"asap": "seeking", "1_3_months": "seeking", "3_6_months": "seeking",
                     "over_6_months": "open", "after_education": "open", "exploring": "open"}
TIMELINE_LABEL = {"asap": "ASAP", "1_3_months": "1–3 months", "3_6_months": "3–6 months",
                  "over_6_months": "More than 6 months", "after_education": "After finishing school", "exploring": "Just exploring"}
SITUATION_LABEL = {"high_school": "High school student", "college": "College student", "trade_school": "Trade school student",
                   "employed_trade": "Employed in construction or a skilled trade", "employed_other": "Employed in another industry",
                   "unemployed": "Unemployed", "retired": "Retired", "other": "Other"}


def work_type(opportunities):
    chosen = set(opportunities or [])
    if {"full_time", "part_time"} <= chosen:
        return "any"
    if "full_time" in chosen:
        return "full_time"
    if "part_time" in chosen:
        return "part_time"
    return ""


def signup_label(person, destination, value):
    """The wording of an answer on the form the person actually filled in (forms can be edited)."""
    if not person or value in (None, ""):
        return ""
    sub = person.registration_submissions.filter(status="submitted", intake_operation_id__isnull=False) \
        .select_related("form_version").order_by("-submitted_at", "-pk").first() if hasattr(person, "registration_submissions") else None
    for question in ((sub.form_version.snapshot or {}).get("questions", []) if sub else []):
        if question.get("destination") == destination:
            for option in question.get("options") or []:
                if isinstance(option, dict) and option.get("value") == value:
                    return option.get("label") or ""
    return ""


def derive(career, person=None):
    """Set empty fields from intake answers. Returns the names changed."""
    data = career.intake_data or {}
    changed = []
    timeline = data.get("career_timeline")
    if not career.employment_interest and timeline in TIMELINE_INTEREST:
        career.employment_interest = TIMELINE_INTEREST[timeline]
        changed.append("employment_interest")
    if not career.work_availability and timeline in TIMELINE_LABEL:
        career.work_availability = TIMELINE_LABEL[timeline]
        changed.append("work_availability")
    kind = work_type(data.get("opportunity_types"))
    if not career.preferred_work_type and kind:
        career.preferred_work_type = kind
        changed.append("preferred_work_type")
    situation = data.get("current_situation") or (getattr(person, "life_stage", "") if person else "")
    if not career.employment_status and situation:
        label = SITUATION_LABEL.get(situation) or signup_label(person, "current_situation", situation)
        if label:
            career.employment_status = label[:100]
            changed.append("employment_status")
    return changed


PAY_LABEL = {"under_15": "Under $15/hr", "15_19": "$15–19/hr", "20_24": "$20–24/hr", "25_29": "$25–29/hr",
             "30_34": "$30–34/hr", "35_39": "$35–39/hr", "40_plus": "$40+/hr", "open": "Not sure / open"}

CERT_LABEL = {"osha10": "OSHA 10", "osha30": "OSHA 30", "cpr": "CPR/First Aid", "nccer": "NCCER", "aws": "Welding/AWS",
              "forklift": "Forklift", "equipment": "Heavy Equipment", "other": "Other"}


def said_certifications(career):
    values = (career.intake_data or {}).get("certification_choices") if career else None
    return [CERT_LABEL.get(v, str(v).replace("_", " ").title()) for v in values or [] if v != "none"]
