"""Lets recruiters edit the people assigned to them, without changing their role.

How it works: for a short list of participant pages (profile, card editors,
documents, certifications), this middleware works out which participant the page
is about. If the signed-in recruiter may work that person (assigned to them, or
their "Edit every participant" setting is on), the permission backend below grants
the profile/document/certification editing permissions for that one request.
Everywhere else nothing changes.

The same middleware counts activity: a successful save, text, email or touchpoint
by the assigned person restarts their 30-day clock.
"""
from contextvars import ContextVar

from django.contrib.auth.backends import ModelBackend

_scope = ContextVar("participant_assignment_scope", default=None)

# Granted only on the pages below, only for a person the recruiter may work.
GRANTED = frozenset({
    "participants.change_participant",
    "participants.view_participantdocument",
    "participants.manage_participant_documents",
    "participants.manage_qualification_document_links",
    "participants.view_participantqualification",
    "participants.add_participantqualification",
    "participants.change_participantqualification",
})

GRANT_VIEWS = frozenset({
    "participants:staff-profile",
    "participants:profile-card-edit",
    "participants:staff-edit",
    "participants:work-add",
    "participants:work-edit",
    "participants:reference-add",
    "participants:reference-edit",
    "participants:record-archive",
    "participants:record-restore",
    "participants:staff-participant-documents",
    "participants:staff-document-download",
    "participants:staff-document-edit",
    "participants:staff-document-replace",
    "participants:staff-document-qualification-link",
    "participants:staff-participant-qualifications",
    "participants:staff-participant-qualification-edit",
})

# Saves on these pages count as activity for the assigned person.
ACTIVITY_VIEWS = GRANT_VIEWS - {"participants:staff-profile", "participants:staff-document-download"} | {
    "messaging:email-participant",
    "messaging:text-participant",
    "crm:participant-new",
    "participants:quick-call",
}

_model_backend = ModelBackend()


def _participant_for(kwargs):
    if "participant_id" in kwargs:
        try:
            return int(kwargs["participant_id"])
        except (TypeError, ValueError):
            return None
    if "document_uuid" in kwargs:
        from .participant_document_models import ParticipantDocument
        return ParticipantDocument.objects.filter(uuid=kwargs["document_uuid"]).values_list("participant_id", flat=True).first()
    return None


def via_assignment(user, perm):
    """True when this request's permission comes only from the assignment, not the user's role."""
    return bool(_scope.get() == getattr(user, "pk", None) and perm in GRANTED
                and not user.is_superuser and not _model_backend.has_perm(user, perm))


class AssignedPeopleBackend:
    """Permission-only backend; never signs anyone in."""

    def authenticate(self, request, **credentials):
        return None

    def get_user(self, user_id):
        return None

    def has_perm(self, user_obj, perm, obj=None):
        scope = _scope.get()
        return bool(scope is not None and perm in GRANTED and getattr(user_obj, "pk", None) == scope
                    and user_obj.is_active and user_obj.is_staff)

    def has_module_perms(self, user_obj, app_label):
        return False


class AssignmentScopeMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request._assignment_participant = None
        try:
            response = self.get_response(request)
        finally:
            token = getattr(request, "_assignment_token", None)
            if token is not None:
                _scope.reset(token)
                request._assignment_token = None
        pid = request._assignment_participant
        if (pid and request.method == "POST" and _succeeded(response)
                and getattr(request, "user", None) is not None and request.user.is_authenticated):
            from .assignments import touch
            touch(request.user, pid)
            kind = _work_kind(request.resolver_match.view_name)
            if kind:
                from django.utils import timezone
                from .assignment_models import ParticipantWorkLog
                from .identity import canonical_id
                ParticipantWorkLog.objects.create(participant_id=canonical_id(pid), staff_id=request.user.pk, kind=kind, at=timezone.now())
        return response

    def process_view(self, request, view_func, view_args, view_kwargs):
        match = getattr(request, "resolver_match", None)
        user = getattr(request, "user", None)
        if not match or user is None or not user.is_authenticated or not user.is_staff:
            return None
        name = match.view_name
        if name not in GRANT_VIEWS and name not in ACTIVITY_VIEWS:
            return None
        pid = _participant_for(view_kwargs)
        if pid is None:
            return None
        if name in ACTIVITY_VIEWS:
            request._assignment_participant = pid
        if name in GRANT_VIEWS and not user.is_superuser and not _model_backend.has_perm(user, "participants.change_participant"):
            from .assignments import can_work_person
            if can_work_person(user, pid):
                request._assignment_token = _scope.set(user.pk)
        return None


def _work_kind(view_name):
    if "document" in view_name:
        return "document"
    if "qualification" in view_name:
        return "certification"
    if view_name.startswith("participants:") and view_name != "participants:quick-call":
        return "profile"
    return ""


def _succeeded(response):
    if 300 <= response.status_code < 400:
        return True
    return response.status_code == 200 and response.get("Content-Type", "").startswith("application/json")
