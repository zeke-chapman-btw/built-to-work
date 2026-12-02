"""One-time change to the live sign-up forms (Dec 2026): education is required and "Prefer not to answer" goes away."""
from copy import deepcopy


def updated_contract(contract):
    contract = deepcopy(contract)
    changed = False
    for question in contract.get("questions", []):
        if question.get("destination") == "education_level":
            if not question.get("required"):
                question["required"] = True
                changed = True
            kept = [o for o in question.get("options") or [] if o.get("value") != "prefer_not"]
            if len(kept) != len(question.get("options") or []):
                question["options"] = kept
                changed = True
    return contract, changed


def apply(actor):
    """Publish a new version of each form in use (not trailer-only). Skips a form that has an unpublished draft."""
    from .intake_lifecycle import publish, revision, save_draft
    from .intake_models import IntakeFormAssignment
    from .models import RegistrationForm
    done = []
    form_ids = set(IntakeFormAssignment.objects.filter(is_active=True).values_list("form_id", flat=True))
    for form in RegistrationForm.objects.filter(pk__in=form_ids, is_smart_intake=True, is_active=True):
        latest = form.versions.order_by("-version").first()
        if not latest or latest.status != "published":
            continue
        contract, changed = updated_contract(latest.snapshot)
        if not changed:
            continue
        draft = save_draft(actor=actor, form_id=form.pk, contract=contract, expected_revision=revision(latest))
        publish(actor=actor, version_id=draft.pk, expected_revision=revision(draft))
        done.append(form.name)
    return done
