import uuid
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from apps.participants.models import Participant


from django.core.validators import MinValueValidator, MaxValueValidator

class Event(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        UPCOMING = "upcoming", "Upcoming"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"
        ARCHIVED = "archived", "Archived"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200)
    simulator_qualification_threshold = models.DecimalField(max_digits=5, decimal_places=2, default=50, db_default=50, validators=[MinValueValidator(0), MaxValueValidator(100)])
    code = models.CharField(max_length=40, unique=True, null=True, blank=True)
    description = models.TextField(blank=True)
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()
    timezone_name = models.CharField(max_length=64, default="America/New_York")
    location_name = models.CharField(max_length=200, blank=True)
    address_line_1 = models.CharField(max_length=200, blank=True)
    address_line_2 = models.CharField(max_length=200, blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    postal_code = models.CharField(max_length=24, blank=True)
    country = models.CharField(max_length=100, blank=True)
    # Optional exact map pin. When blank, mileage uses the ZIP code (or city) instead.
    map_latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True, validators=[MinValueValidator(-90), MaxValueValidator(90)])
    map_longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True, validators=[MinValueValidator(-180), MaxValueValidator(180)])
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    allow_station_auto_check_in = models.BooleanField(default=False)
    registration_opens_at = models.DateTimeField(null=True, blank=True)
    registration_closes_at = models.DateTimeField(null=True, blank=True)
    registration_deadline_at = models.DateTimeField(null=True, blank=True)
    registration_capacity = models.PositiveIntegerField(null=True, blank=True)
    group_mode = models.CharField(max_length=12, choices=(("disabled", "Disabled"), ("optional", "Optional"), ("required", "Required")), default="disabled")
    group_label = models.CharField(max_length=80, default="Group")
    public_registration_status = models.CharField(max_length=10, choices=(("disabled", "Disabled"), ("open", "Open"), ("paused", "Paused"), ("closed", "Closed")), default="disabled")
    public_consent_document = models.ForeignKey("participants.ConsentDocumentVersion", null=True, blank=True, on_delete=models.PROTECT, related_name="public_events")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="created_events")
    managed_in_base44 = models.BooleanField(
        "Managed outside of this app", default=False, db_default=False,
        help_text="No reminders or to-dos are sent for this event. Untick once the event is run from this app.")
    leave_out_of_reports = models.BooleanField(
        "Leave out of lead and cost reports", default=False, db_default=False,
        help_text="For events like parent-company or internal days. Staff pay still goes through payroll as normal; "
                  "its sign-ups, participants and costs aren't counted in Reports or Insights.")
    report_note = models.CharField("Why it's left out", max_length=200, blank=True, default="", db_default="",
                                   help_text="For example: Parent company event.")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class EventType(models.TextChoices):
        NASCAR = "nascar", "NASCAR race"
        RODEO = "rodeo", "Rodeo"
        SKILLS = "skills_challenge", "Skills challenge"
        TRADESHOW = "tradeshow", "Tradeshow"
        JOB_FAIR = "job_fair", "Job fair"
        OTHER = "other", "Other"

    event_type = models.CharField(max_length=24, choices=EventType.choices, blank=True, db_index=True)
    event_type_other = models.CharField(max_length=100, blank=True)
    setup_date = models.DateField(null=True, blank=True)
    staff_arrival_time = models.TimeField(null=True, blank=True)
    daily_start_time = models.TimeField(null=True, blank=True)
    daily_end_time = models.TimeField(null=True, blank=True)
    return_date = models.DateField(null=True, blank=True)
    contact_name = models.CharField(max_length=160, blank=True)
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=40, blank=True)
    housing_information = models.TextField(blank=True)
    logistics_instructions = models.TextField(blank=True)
    staff_published_at = models.DateTimeField(null=True, blank=True, editable=False)
    staff_published_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="published_staff_events", editable=False)
    details_finalized_at = models.DateTimeField(null=True, blank=True, editable=False)
    details_finalized_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="finalized_event_details", editable=False)

    class Purpose(models.TextChoices):
        GENERAL = "general", "General"
        CUSTOMER = "customer", "Customer"
        CAMPAIGN = "campaign", "Campaign"

    # Purpose records who an event is for. It grants no customer access by itself;
    # a Campaign event connects the people it reached to that Campaign.
    purpose = models.CharField(max_length=12, choices=Purpose.choices, default=Purpose.GENERAL, db_default=Purpose.GENERAL)
    customer = models.ForeignKey("customers.CustomerOrganization", null=True, blank=True, on_delete=models.PROTECT, related_name="events")
    campaign = models.ForeignKey("customers.Campaign", null=True, blank=True, on_delete=models.PROTECT, related_name="events")

    @property
    def event_type_label(self):
        return self.event_type_other if self.event_type == self.EventType.OTHER and self.event_type_other else self.get_event_type_display()

    @property
    def details_status(self):
        return "Details finalized" if self.details_finalized_at else "Details in progress"

    class Meta:
        ordering = ("start_at", "name")
        constraints = [models.CheckConstraint(condition=Q(end_at__gte=F("start_at")), name="event_end_at_or_after_start"), models.CheckConstraint(condition=Q(simulator_qualification_threshold__gte=0, simulator_qualification_threshold__lte=100), name="event_sim_threshold_range")]
        indexes = [models.Index(fields=("status", "start_at"), name="event_status_start_idx")]

    def clean(self):
        super().clean()
        try:
            ZoneInfo(self.timezone_name)
        except (ZoneInfoNotFoundError, TypeError):
            raise ValidationError({"timezone_name": "Enter a valid IANA timezone, such as America/Chicago."})
        if self.start_at and self.end_at and self.end_at < self.start_at:
            raise ValidationError({"end_at": "Event end must be at or after event start."})
        errors = {}
        if self.start_at and self.end_at:
            start_day, end_day = self.local_start_at.date(), self.local_end_at.date()
            if self.setup_date and self.setup_date > start_day:
                errors["setup_date"] = "Setup cannot be after the event starts."
            if self.return_date and self.return_date < end_day:
                errors["return_date"] = "Arrival home cannot be before the event ends."
            if self.staff_arrival_time and (not self.setup_date or self.setup_date == start_day) and self.staff_arrival_time > self.local_start_at.time():
                errors["staff_arrival_time"] = "Staff arrival must be at or before the event starts on that day."
        if bool(self.daily_start_time) != bool(self.daily_end_time):
            errors["daily_end_time"] = "Enter both daily operating times, or leave both blank."
        elif self.daily_start_time and self.daily_end_time <= self.daily_start_time:
            errors["daily_end_time"] = "Daily closing must be after daily opening. Use the event window for overnight events."
        if self.start_at and self.end_at and self.daily_start_time and self.daily_end_time:
            if self.daily_start_time < self.local_start_at.time():
                errors["daily_start_time"] = "Daily opening cannot be before the first event window starts."
            if self.daily_end_time > self.local_end_at.time():
                errors["daily_end_time"] = "Daily closing cannot be after the final event window ends."
        if errors:
            raise ValidationError(errors)

    @property
    def registration_is_open(self):
        now = timezone.now()
        return ((self.registration_opens_at is None or now >= self.registration_opens_at)
                and (self.registration_closes_at is None or now <= self.registration_closes_at)
                and (self.registration_deadline_at is None or now <= self.registration_deadline_at))

    @property
    def is_current(self):
        now = timezone.now()
        return self.status == self.Status.UPCOMING and self.start_at <= now <= self.end_at

    @property
    def local_start_at(self):
        return timezone.localtime(self.start_at, ZoneInfo(self.timezone_name))

    @property
    def local_end_at(self):
        return timezone.localtime(self.end_at, ZoneInfo(self.timezone_name))

    @property
    def first_day(self):
        """Setup day when there is one, otherwise the first event day."""
        start = self.local_start_at.date()
        return min(self.setup_date, start) if self.setup_date else start

    @property
    def last_day(self):
        """Arrive-home day when it is after the event, otherwise the last event day."""
        end = self.local_end_at.date()
        return max(self.return_date, end) if self.return_date else end

    @property
    def date_span(self):
        """Short range covering setup, event and travel home days: 'Dec 9–12', 'Dec 30 – Jan 2, 2027'."""
        a, b = self.first_day, self.last_day
        year = timezone.localdate().year
        tail = "" if b.year == year and a.year == year else f", {b.year}"
        if a == b:
            return a.strftime("%b ") + str(a.day) + tail
        if (a.year, a.month) == (b.year, b.month):
            return f"{a:%b} {a.day}\u2013{b.day}{tail}"
        if a.year == b.year:
            return f"{a:%b} {a.day} \u2013 {b:%b} {b.day}{tail}"
        return f"{a:%b} {a.day}, {a.year} \u2013 {b:%b} {b.day}, {b.year}"

    @property
    def year(self):
        """The year the event happened in, shown as a chip beside its name."""
        return self.first_day.year

    @property
    def name_with_year(self):
        """For lists with no room for a chip (pickers, exports): 'Talladega · 2026'."""
        return f"{self.name} \u00b7 {self.year}"

    def __str__(self):
        return self.name


class EventPublicSlug(models.Model):
    """One globally unique slug per current or historical public Event URL."""
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="public_slugs")
    slug = models.SlugField(max_length=100, unique=True)
    is_current = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("event",), condition=Q(is_current=True), name="one_current_public_slug_per_event")]


class EventGroup(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="groups")
    name = models.CharField(max_length=160)
    is_active = models.BooleanField(default=True)
    capacity = models.PositiveIntegerField(null=True, blank=True)
    registration_deadline_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("name",)
        constraints = [models.UniqueConstraint(fields=("event", "name"), name="event_group_unique_name")]

    def __str__(self):
        return self.name

    @property
    def registration_count(self):
        return self.registrations.filter(status=EventRegistration.Status.ACTIVE).count()


class EventRegistrationQuestion(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="registration_questions")
    key = models.SlugField(max_length=80)
    label = models.CharField(max_length=200)
    field_type = models.CharField(max_length=20, choices=(("short_text", "Short text"), ("long_text", "Long text"), ("single_choice", "Single choice"), ("yes_no", "Yes / no")), default="short_text")
    options = models.JSONField(default=list, blank=True)
    is_required = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("position", "id")
        constraints = [models.UniqueConstraint(fields=("event", "key"), name="event_registration_question_unique_key")]

    def __str__(self):
        return self.label


class EventRegistration(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        VOID = "void", "Voided"

    class Source(models.TextChoices):
        PUBLIC = "public", "Public registration"
        ONLINE = "online", "Online pre-registration"
        STAFF = "staff", "Staff registration"
        WALK_IN = "walk_in", "Walk-in"
        IMPORT = "import", "Import"
        SYSTEM = "system", "System"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="registrations")
    participant = models.ForeignKey(Participant, on_delete=models.PROTECT, related_name="event_registrations")
    group = models.ForeignKey(EventGroup, null=True, blank=True, on_delete=models.PROTECT, related_name="registrations")
    custom_answers = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE)
    source = models.CharField(max_length=12, choices=Source.choices, default=Source.STAFF)
    ticket_email_opt_in = models.BooleanField(default=False)
    ticket_sms_opt_in = models.BooleanField(default=False)
    ticket_communication_opt_in_at = models.DateTimeField(null=True, blank=True)
    registered_at = models.DateTimeField(default=timezone.now)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="created_event_registrations")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-registered_at",)
        constraints = [models.UniqueConstraint(fields=("event", "participant"), condition=Q(status="active"), name="one_active_event_registration")]
        indexes = [models.Index(fields=("event", "status"), name="event_reg_status_idx")]

    def clean(self):
        super().clean()
        if self.group_id and self.event_id != self.group.event_id:
            raise ValidationError({"group": "The group must belong to this Event."})

    @property
    def is_walk_in(self):
        return self.source == self.Source.WALK_IN

    def __str__(self):
        return f"{self.participant} — {self.event}"


class TicketAllocationBlock(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=32, unique=True)
    start_number = models.BigIntegerField(unique=True)
    end_number = models.BigIntegerField()
    next_number = models.BigIntegerField()
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering = ("start_number",)
    def clean(self):
        super().clean()
        if self.start_number < 0 or self.end_number > 9999999999 or self.start_number > self.end_number:
            raise ValidationError("Ticket allocation block must contain ten-digit values.")
        if not self.start_number <= self.next_number <= self.end_number + 1:
            raise ValidationError("Ticket allocation counter is outside the block.")
        overlap = type(self).objects.exclude(pk=self.pk).filter(
            start_number__lte=self.end_number, end_number__gte=self.start_number
        ).exists()
        if overlap:
            raise ValidationError("Ticket allocation blocks cannot overlap.")

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)
    def __str__(self):
        return self.name


class QrTicket(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    registration = models.ForeignKey(EventRegistration, on_delete=models.PROTECT, related_name="tickets")
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    ticket_number = models.CharField(max_length=10, unique=True, null=True, blank=True)
    is_current = models.BooleanField(default=True)
    issued_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    superseded_by = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="supersedes")
    issued_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="issued_event_tickets")
    reissue_reason = models.CharField(max_length=240, blank=True)

    class Meta:
        ordering = ("-issued_at",)
        constraints = [models.UniqueConstraint(fields=("registration",), condition=Q(is_current=True), name="one_current_qr_ticket_per_registration")]
        indexes = [models.Index(fields=("token", "is_current"), name="qr_ticket_token_current_idx")]

    def __str__(self):
        return f"Ticket for registration {self.registration_id}"


class Attendance(models.Model):
    class Source(models.TextChoices):
        STAFF = "staff", "Staff"
        QR_SCAN = "qr_scan", "QR scan"
        STATION = "station", "Station auto check-in"
        SYSTEM = "system", "System"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="attendance_records")
    registration = models.ForeignKey(EventRegistration, on_delete=models.PROTECT, related_name="attendance_records")
    participant = models.ForeignKey(Participant, on_delete=models.PROTECT, related_name="attendance_records")
    checked_in_at = models.DateTimeField(default=timezone.now)
    source = models.CharField(max_length=16, choices=Source.choices, default=Source.STAFF)
    checked_in_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="event_check_ins")
    is_void = models.BooleanField(default=False)
    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="voided_event_check_ins")
    void_reason = models.CharField(max_length=240, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-checked_in_at",)
        constraints = [models.UniqueConstraint(fields=("registration",), condition=Q(is_void=False), name="one_active_attendance_per_registration")]
        indexes = [models.Index(fields=("event", "checked_in_at"), name="attendance_event_time_idx")]

    def clean(self):
        super().clean()
        if self.registration_id and (self.event_id != self.registration.event_id or self.participant_id != self.registration.participant_id):
            raise ValidationError("Attendance event and participant must match its registration.")

    def __str__(self):
        return f"Check-in for registration {self.registration_id}"


class TrailerInstance(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    identity = models.CharField(max_length=120, unique=True)
    display_name = models.CharField(max_length=160)
    is_active = models.BooleanField(default=True)
    credential_hash = models.CharField(max_length=256, blank=True)
    credential_revoked_at = models.DateTimeField(null=True, blank=True)
    credential_rotated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.display_name


class OfflineEventPreparation(models.Model):
    class Status(models.TextChoices):
        PREPARED = "prepared", "Prepared"
        ACTIVE = "active", "Active"
        CLOSED = "closed", "Closed"
        BLOCKED = "blocked", "Blocked"
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="offline_preparations")
    trailer = models.ForeignKey(TrailerInstance, on_delete=models.PROTECT, related_name="event_preparations")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PREPARED)
    consent_document = models.ForeignKey("participants.ConsentDocumentVersion", on_delete=models.PROTECT, null=True, blank=True)
    consent_hash = models.CharField(max_length=64, blank=True)
    sync_identity = models.CharField(max_length=120, blank=True)
    last_readiness_check_at = models.DateTimeField(null=True, blank=True)
    activated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("event", "trailer"), name="offline_prep_event_trailer_unique")]


class OfflineTicketRange(models.Model):
    class Kind(models.TextChoices):
        PRIMARY = "primary", "Primary"
        BACKUP = "backup", "Backup"
    preparation = models.ForeignKey(OfflineEventPreparation, on_delete=models.PROTECT, related_name="ticket_ranges")
    kind = models.CharField(max_length=8, choices=Kind.choices)
    start_number = models.BigIntegerField()
    end_number = models.BigIntegerField()
    next_number = models.BigIntegerField()
    is_exhausted = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("preparation", "kind"), name="offline_range_kind_unique")]

    def clean(self):
        if not (0 <= self.start_number <= self.end_number <= 9999999999):
            raise ValidationError("Offline ranges must contain ten-digit values.")
        if not self.start_number <= self.next_number <= self.end_number + 1:
            raise ValidationError("Offline range counter is outside the range.")


class SyncOutboxItem(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        IN_FLIGHT = "in_flight", "In flight"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    preparation = models.ForeignKey(OfflineEventPreparation, on_delete=models.PROTECT, related_name="sync_outbox")
    operation_key = models.CharField(max_length=160, unique=True)
    operation_type = models.CharField(max_length=60)
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=timezone.now)
    last_error = models.TextField(blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=("status", "next_attempt_at"), name="sync_outbox_ready_idx")]


class OfflineRegistrationEnvelope(models.Model):
    class Status(models.TextChoices):
        LOCAL = "local", "Local"
        SYNCED = "synced", "Synced"
        REVIEW = "review", "Needs review"
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    preparation = models.ForeignKey(OfflineEventPreparation, on_delete=models.PROTECT, related_name="registrations")
    participant_identity = models.UUIDField()
    registration_id = models.UUIDField(null=True, blank=True)
    ticket_number = models.CharField(max_length=10)
    consent_document_version = models.PositiveIntegerField()
    consent_hash = models.CharField(max_length=64)
    group_name = models.CharField(max_length=160, blank=True)
    custom_answers = models.JSONField(default=dict, blank=True)
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.LOCAL)
    created_at = models.DateTimeField(auto_now_add=True)
    synced_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("preparation", "ticket_number"), name="offline_ticket_unique_per_prep")]


class TicketDelivery(models.Model):
    class Channel(models.TextChoices):
        EMAIL = "email", "Email"
        SMS = "sms", "Text"
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"
        UNCERTAIN = "uncertain", "Uncertain"
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    registration = models.ForeignKey(EventRegistration, on_delete=models.PROTECT, related_name="deliveries")
    channel = models.CharField(max_length=8, choices=Channel.choices)
    destination_hash = models.CharField(max_length=64)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.QUEUED)
    provider_reference = models.CharField(max_length=160, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=100, blank=True)
    last_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("registration", "channel", "destination_hash"), name="delivery_destination_unique")]


class ParticipantMatchReview(models.Model):
    established_person_review = models.BooleanField(default=False, db_default=False, editable=False)
    class Status(models.TextChoices):
        OPEN = "open", "Open"
        LATER = "later", "Review later"
        RESOLVED = "resolved", "Resolved"
        REJECTED = "rejected", "Rejected"
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    envelope = models.ForeignKey(OfflineRegistrationEnvelope, null=True, blank=True, on_delete=models.PROTECT, related_name="match_reviews")
    source_submission = models.OneToOneField("participants.RegistrationSubmission", null=True, blank=True, on_delete=models.PROTECT, related_name="identity_review")
    source_participant = models.ForeignKey(Participant, null=True, blank=True, on_delete=models.PROTECT, related_name="intake_identity_reviews")
    candidates = models.JSONField(default=list, blank=True)
    conflict_reasons = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(null=True, blank=True)
    candidate_participant = models.ForeignKey(Participant, on_delete=models.PROTECT, null=True, blank=True)
    evidence = models.JSONField(default=dict)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    resolution_note = models.CharField(max_length=240, blank=True)


    class Meta:
        constraints = [models.CheckConstraint(
            condition=(Q(established_person_review=False, envelope__isnull=False, source_submission__isnull=True)
                       | Q(established_person_review=False, envelope__isnull=True, source_submission__isnull=False, source_participant__isnull=False)
                       | Q(established_person_review=True, envelope__isnull=True, source_submission__isnull=True, source_participant__isnull=False)),
            name="participant_review_exact_source")]


class ParticipantIdentityLink(models.Model):
    """Reversible same-person link; source records retain their own participant UUID."""

    review = models.OneToOneField(ParticipantMatchReview, on_delete=models.PROTECT, related_name="identity_link")
    source_participant = models.ForeignKey(Participant, on_delete=models.PROTECT, related_name="source_identity_links")
    candidate_participant = models.ForeignKey(Participant, on_delete=models.PROTECT, related_name="candidate_identity_links")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)


class ParticipantMatchDecision(models.Model):
    class Action(models.TextChoices):
        SAME = "same", "Same person"
        SEPARATE = "separate", "Keep separate"
        REVERSE = "reverse", "Reverse link"
        ASSOCIATE_UPDATE = "associate_update", "Associate & Update"
        LINK_ONLY = "link_only", "Link Only"
        LATER = "review_later", "Review Later"

    review = models.ForeignKey(ParticipantMatchReview, on_delete=models.PROTECT, related_name="decisions")
    action = models.CharField(max_length=24, choices=Action.choices)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    reason = models.CharField(max_length=500)
    source_identity = models.UUIDField()
    candidate_identity = models.UUIDField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class OperationalNotificationRule(models.Model):
    """An event row overrides the global rule for the same incident kind."""
    class Kind(models.TextChoices):
        BACKUP_FAILURE = "backup_failure", "Backup failure"
        SYNC_FAILURE = "sync_failure", "Synchronization failure"
        TICKET_EXHAUSTED = "ticket_exhausted", "Ticket range exhausted"
        OTHER = "other", "Other critical issue"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(Event, null=True, blank=True, on_delete=models.CASCADE)
    kind = models.CharField(max_length=24, choices=Kind.choices)
    enabled = models.BooleanField(default=True)
    channels = models.JSONField(default=list, blank=True)
    recipients = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("event", "kind"), condition=Q(event__isnull=False), name="unique_event_alert_rule"),
            models.UniqueConstraint(fields=("kind",), condition=Q(event__isnull=True), name="unique_global_alert_rule"),
        ]

    def clean(self):
        super().clean()
        if not isinstance(self.channels, list) or any(not isinstance(item, str) for item in self.channels) or not set(self.channels) <= {"email", "sms"}:
            raise ValidationError("Choose email and/or SMS channels.")
        if not isinstance(self.recipients, list) or any(not isinstance(item, str) or not item.strip() for item in self.recipients):
            raise ValidationError("Recipients must be nonempty addresses or phone numbers.")
        if self.enabled:
            if not self.channels or not self.recipients:
                raise ValidationError("Enabled rules need channels and recipients.")
            if "email" in self.channels:
                if not any(self._valid_email(item) for item in self.recipients):
                    raise ValidationError("Email alerts need a valid email recipient.")
            if "sms" in self.channels and not any(re.fullmatch(r"\+?[0-9]{10,15}", item.strip()) for item in self.recipients):
                raise ValidationError("SMS alerts need a valid phone recipient.")

    @staticmethod
    def _valid_email(value):
        try:
            validate_email(value.strip())
            return True
        except ValidationError:
            return False


class OperationalIncident(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Open"
        RESOLVED = "resolved", "Resolved"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    fingerprint = models.CharField(max_length=160)
    event = models.ForeignKey(Event, null=True, blank=True, on_delete=models.PROTECT)
    kind = models.CharField(max_length=24, choices=OperationalNotificationRule.Kind.choices)
    summary = models.CharField(max_length=240)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    occurrences = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("fingerprint",), condition=Q(status="open"), name="one_open_operational_incident")]


class OperationalNotificationDelivery(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"
        UNCERTAIN = "uncertain", "Uncertain"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    incident = models.ForeignKey(OperationalIncident, on_delete=models.PROTECT, related_name="deliveries")
    channel = models.CharField(max_length=8, choices=TicketDelivery.Channel.choices)
    destination = models.CharField(max_length=254)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.QUEUED)
    idempotency_key = models.CharField(max_length=100)
    attempts = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=240, blank=True)
    provider_reference = models.CharField(max_length=160, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("incident", "channel", "destination"), name="one_alert_delivery_per_recipient")]


class BackupRecord(models.Model):
    class Status(models.TextChoices):
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        EXPIRED = "expired", "Expired"
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trailer = models.ForeignKey(TrailerInstance, on_delete=models.PROTECT, related_name="backups")
    storage_path = models.CharField(max_length=500)
    ciphertext_hash = models.CharField(max_length=64)
    status = models.CharField(max_length=10, choices=Status.choices)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)


class CentralSyncReceipt(models.Model):
    """Durable central acknowledgement for an offline sync envelope."""
    class Status(models.TextChoices):
        ACCEPTED = "accepted", "Accepted"
        REVIEW = "review", "Needs review"

    operation_key = models.CharField(max_length=200, unique=True)
    trailer_identity = models.CharField(max_length=120)
    event_id = models.UUIDField()
    preparation_id = models.UUIDField(null=True, blank=True)
    participant_identity = models.UUIDField(null=True, blank=True)
    ticket_number = models.CharField(max_length=10, blank=True)
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACCEPTED)
    received_at = models.DateTimeField(auto_now_add=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)

    class Meta:
        indexes = [models.Index(fields=("trailer_identity", "event_id"), name="sync_receipt_scope_idx")]


class CentralEventDownload(models.Model):
    """Durable central-to-trailer snapshot/checkpoint, separate from the outbound queue."""
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        DOWNLOADING = "downloading", "Downloading"
        READY = "ready", "Ready"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trailer_identity = models.CharField(max_length=120)
    event_id = models.UUIDField()
    preparation_id = models.UUIDField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    checkpoint_at = models.DateTimeField(null=True, blank=True)
    snapshot_at = models.DateTimeField(null=True, blank=True)
    next_cursor = models.TextField(blank=True)
    config = models.JSONField(default=dict)
    downloaded_count = models.PositiveIntegerField(default=0)
    central_registration_count = models.PositiveIntegerField(null=True, blank=True)
    central_event_updated_at = models.DateTimeField(null=True, blank=True)
    last_catalog_at = models.DateTimeField(null=True, blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    attempts = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("trailer_identity", "event_id"), name="one_central_download_per_event_trailer")]


class CentralEventDownloadPage(models.Model):
    download = models.ForeignKey(CentralEventDownload, on_delete=models.CASCADE, related_name="pages")
    page_number = models.PositiveIntegerField()
    records = models.JSONField(default=list)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("download", "page_number"), name="unique_central_download_page")]


class EventLodging(models.Model):
    """One place staff stay for an event (hotel, rental, RV park ...)."""

    class Kind(models.TextChoices):
        HOTEL = "hotel", "Hotel"
        MOTEL = "motel", "Motel"
        RENTAL = "rental", "Airbnb / rental house"
        RV = "rv_park", "RV park / campground"
        TRAILER = "trailer", "Staying in the trailer"
        HOST = "host_provided", "Provided by the host"
        OTHER = "other", "Other"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="lodgings")
    kind = models.CharField("Type", max_length=20, choices=Kind.choices, default=Kind.HOTEL)
    name = models.CharField(max_length=160, blank=True, help_text="For example, Hampton Inn Augusta.")
    address_line_1 = models.CharField("Address", max_length=200, blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=40, blank=True)
    postal_code = models.CharField("ZIP code", max_length=20, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    check_in = models.DateField("Check-in", null=True, blank=True)
    check_out = models.DateField("Check-out", null=True, blank=True)
    confirmation_number = models.CharField("Confirmation #", max_length=80, blank=True)
    rooms = models.CharField("Rooms / beds", max_length=120, blank=True, help_text="For example, 2 rooms, 2 queens each.")
    booked_under = models.CharField("Booked under", max_length=120, blank=True)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("check_in", "created_at")

    def clean(self):
        super().clean()
        if self.check_in and self.check_out and self.check_out < self.check_in:
            raise ValidationError({"check_out": "Check-out can't be before check-in."})

    @property
    def display_name(self):
        return self.name or self.get_kind_display()

    @property
    def map_query(self):
        return " ".join(v for v in (self.name, self.address_line_1, self.city, self.state, self.postal_code) if v)

    def __str__(self):
        return self.display_name
