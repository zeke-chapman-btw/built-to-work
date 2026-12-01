"""Who counts as a qualified participant, using the editable rules in Settings → Insights."""
from django.db.models import Max

from .models import QualificationRules


def _canonical(ids):
    from apps.participants.identity import resolved_identity_map
    mapping = resolved_identity_map()
    return {mapping.get(pk, pk) for pk in ids}


def high_scores(threshold):
    """Participant ids whose best simulator score is above the threshold (event captures and imported scores)."""
    from apps.participants.models import HistoricalSimulatorScore
    from apps.simulators.models import SimulatorCapture
    imported = (HistoricalSimulatorScore.objects.filter(kind="simulator").values("participant_id")
                .annotate(best=Max("raw_score")).filter(best__gt=threshold).values_list("participant_id", flat=True))
    captured = (SimulatorCapture.objects.filter(participant__isnull=False, voided_at__isnull=True, total_score__isnull=False)
                .values("participant_id").annotate(best=Max("total_score")).filter(best__gt=threshold)
                .values_list("participant_id", flat=True))
    return _canonical(set(imported) | set(captured))


def intake_done():
    from apps.participants.models import RegistrationSubmission
    return _canonical(set(RegistrationSubmission.objects.filter(status="submitted").values_list("participant_id", flat=True)))


def evaluate(people, rules=None):
    """{"qualified": set of ids, "high_score": set of ids} for this group of participants."""
    from apps.participants.intake_discovery import current_interest_expression
    from django.db.models.functions import Trim
    rules = rules or QualificationRules.current()
    qs = people
    if rules.require_interest:
        qs = qs.filter(career_profile__employment_interest__in=rules.interest_values or ["seeking", "open"])
    if rules.require_trade:
        qs = qs.annotate(_insight_interest=Trim(current_interest_expression())).exclude(_insight_interest="")
    ids = set(qs.values_list("pk", flat=True))
    if rules.require_intake:
        ids &= intake_done()
    everyone = set(people.values_list("pk", flat=True))
    strong = high_scores(rules.simulator_threshold) & everyone
    if rules.simulator_use == "required":
        ids &= strong
    elif rules.simulator_use == "alternative":
        ids |= strong
    return {"qualified": ids, "high_score": strong}
