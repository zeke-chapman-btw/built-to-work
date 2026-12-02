"""Which staff member is working a participant right now (intern / recruiter call lists)."""
from django.conf import settings
from django.db import models
from django.db.models import Q


class ParticipantAssignment(models.Model):
    """One person, one staff member at a time.

    An assignment ends when a manager releases or reassigns it, or on its own after
    30 days with no activity by the assigned staff member. Ended rows are kept so past
    work stays credited to the right person.
    """

    class EndReason(models.TextChoices):
        RELEASED = "released", "Released"
        REASSIGNED = "reassigned", "Reassigned"
        EXPIRED = "expired", "No activity for 30 days"

    participant = models.ForeignKey("participants.Participant", on_delete=models.PROTECT, related_name="assignments")
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="participant_assignments")
    assigned_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    assigned_at = models.DateTimeField()
    last_activity_at = models.DateTimeField(help_text="Starts at the assignment time; any call, text, email or profile change by the assigned person moves it forward.")
    ended_at = models.DateTimeField(null=True, blank=True)
    ended_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    end_reason = models.CharField(max_length=16, choices=EndReason.choices, blank=True)

    class Meta:
        default_permissions = ("view",)
        ordering = ("-assigned_at", "-pk")
        constraints = [models.UniqueConstraint(fields=("participant",), condition=Q(ended_at__isnull=True),
                                               name="participants_one_open_assignment")]
        indexes = [models.Index(fields=("assigned_to", "ended_at"), name="participant_assign_staff_idx")]

    def __str__(self):
        return f"{self.participant} → {self.assigned_to}"


class ParticipantWorkLog(models.Model):
    """One successful profile, document or certification save by a staff member.

    Written by the assignment middleware so the scorecard can count "profiles updated"
    without reading every audit source. Calls, texts and emails are already in the
    touchpoint history (crm.Interaction) and are not copied here.
    """

    class Kind(models.TextChoices):
        PROFILE = "profile", "Profile details"
        DOCUMENT = "document", "Document"
        CERTIFICATION = "certification", "Certification"

    participant = models.ForeignKey("participants.Participant", on_delete=models.PROTECT, related_name="+")
    staff = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=16, choices=Kind.choices)
    at = models.DateTimeField(db_index=True)

    class Meta:
        default_permissions = ()
        ordering = ("-at", "-pk")
        indexes = [models.Index(fields=("staff", "at"), name="participant_worklog_staff_idx")]
