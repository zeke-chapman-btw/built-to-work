import uuid

from django.conf import settings
from django.db import models


class GmailConnection(models.Model):
    """One staff member's permission for the app to send email as them.

    Only the long-lived refresh token is kept, encrypted with a key derived from the
    deployment secret. Disconnecting revokes it at Google and clears it here.
    """
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="gmail_connection")
    google_email = models.EmailField()
    refresh_token_encrypted = models.TextField(blank=True)
    scopes = models.CharField(max_length=500, blank=True)
    connected_at = models.DateTimeField(auto_now_add=True)
    last_sent_at = models.DateTimeField(null=True, blank=True)
    needs_reconnect = models.BooleanField(default=False)
    last_error = models.CharField(max_length=240, blank=True)
    # Only used when an administrator turns on "Email replies" and the person granted read access.
    track_replies = models.BooleanField(default=True)

    class Meta:
        default_permissions = ()

    def __str__(self):
        return f"{self.user} · {self.google_email}"

    @property
    def can_read(self):
        return "gmail.readonly" in (self.scopes or "")

    @property
    def active(self):
        return bool(self.refresh_token_encrypted) and not self.needs_reconnect


class SentEmail(models.Model):
    """One staff-written email, claimed before sending so a double click cannot send twice."""

    class Status(models.TextChoices):
        SENDING = "sending", "Sending"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"
        UNCERTAIN = "uncertain", "Unconfirmed"

    operation_id = models.UUIDField(unique=True, default=uuid.uuid4, editable=False)
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sent_emails")
    from_address = models.EmailField()
    participant = models.ForeignKey("participants.Participant", null=True, blank=True, on_delete=models.PROTECT, related_name="app_emails")
    contact = models.ForeignKey("customers.CustomerContact", null=True, blank=True, on_delete=models.PROTECT, related_name="app_emails")
    to_address = models.EmailField()
    subject = models.CharField(max_length=200)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.SENDING)
    provider_reference = models.CharField(max_length=160, blank=True)
    error = models.CharField(max_length=240, blank=True)
    interaction = models.ForeignKey("crm.Interaction", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    thread_id = models.CharField(max_length=80, blank=True)
    replies_checked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        default_permissions = ()
        ordering = ("-created_at",)


class TextDeliveryResult(models.Model):
    """What EZ Texting reports after it accepted a text: delivered, failed, or still waiting."""

    class Result(models.TextChoices):
        PENDING = "pending", "Waiting for carrier"
        DELIVERED = "delivered", "Delivered"
        FAILED = "failed", "Not delivered"

    provider_reference = models.CharField(max_length=160, unique=True)
    result = models.CharField(max_length=12, choices=Result.choices, default=Result.PENDING)
    checks = models.PositiveSmallIntegerField(default=0)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    checked_at = models.DateTimeField(null=True, blank=True)
    detail = models.CharField(max_length=160, blank=True)

    class Meta:
        default_permissions = ()


class ConnectionSetting(models.Model):
    """Administrator-managed sign-in for a shared service (texting, automatic email).

    Secrets are stored encrypted and are never shown again once saved. When no
    setting is saved here, the app falls back to the Render environment values.
    """

    class Key(models.TextChoices):
        EZTEXTING = "eztexting", "Texting (EZ Texting)"
        EMAIL = "email", "Automatic email"
        SENDING = "sending", "Automatic messages"
        REPLIES = "replies", "Text replies"
        GMAIL_REPLIES = "gmail_replies", "Email replies"
        SIGNATURE = "signature", "Company email signature"
        STATEMENT_NOTICES = "statement_notices", "Pay statement emails"
        CULTURE_INDEX = "cultureindex", "Culture Index"
        STAY_IN_TOUCH = "stay_in_touch", "Stay-in-touch email"
        SIGNUP_THANKS = "signup_thanks", "Thank-you email after online sign-up"
        TEXT_NEWS = "text_news", "Text news group (EZ Texting)"
        EVENT_THANKS = "event_thanks", "Thank-you email after an event"
        FINISH_SIGNUP = "finish_signup", "Finish-your-sign-up email"
        EVENT_REMINDER = "event_reminder", "Event reminder the day before"

    key = models.CharField(max_length=20, choices=Key.choices, unique=True)
    values = models.JSONField(default=dict, blank=True)
    secret_encrypted = models.TextField(blank=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)
    last_test_ok = models.BooleanField(null=True, blank=True)
    last_test_at = models.DateTimeField(null=True, blank=True)
    last_test_detail = models.CharField(max_length=240, blank=True)

    class Meta:
        default_permissions = ()

    def __str__(self):
        return self.get_key_display()


MARKETING_WORDING = ("Send me job openings, training and event news from Built to Work by email. "
                     "I can unsubscribe at any time.")


class MarketingConsent(models.Model):
    """Whether a participant agreed to marketing email, with proof of what they agreed to.

    Separate from the required sign-up consent and from ticket messages. Mailchimp
    (when connected) only ever receives people whose status is ``on``.
    """

    class Status(models.TextChoices):
        ON = "on", "On"
        OFF = "off", "Off"
        UNSUBSCRIBED = "unsubscribed", "Unsubscribed"
        BOUNCED = "bounced", "Email bounced"

    class Source(models.TextChoices):
        SIGNUP = "signup", "Sign-up form"
        STAFF = "staff", "Staff"
        PORTAL = "portal", "Participant portal"
        MAILCHIMP = "mailchimp", "Mailchimp"
        EMAIL_ASK = "email_ask", "Stay-in-touch email"

    participant = models.OneToOneField("participants.Participant", on_delete=models.CASCADE, related_name="marketing_consent")
    status = models.CharField(max_length=14, choices=Status.choices, default=Status.OFF)
    source = models.CharField(max_length=12, choices=Source.choices, default=Source.STAFF)
    wording = models.TextField(blank=True)
    note = models.CharField(max_length=300, blank=True)
    changed_at = models.DateTimeField()
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    submission = models.ForeignKey("participants.RegistrationSubmission", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # Mailchimp bookkeeping
    needs_sync = models.BooleanField(default=True, db_index=True)
    synced_email = models.EmailField(blank=True)
    synced_at = models.DateTimeField(null=True, blank=True)
    sync_error = models.CharField(max_length=240, blank=True)
    # Marketing texts are agreed to separately from email.
    texts = models.BooleanField(default=False)
    texts_changed_at = models.DateTimeField(null=True, blank=True)
    texts_wording = models.TextField(blank=True)
    texts_needs_sync = models.BooleanField(default=False, db_index=True)
    texts_synced_phone = models.CharField(max_length=15, blank=True)  # in the EZ Texting news group under this number
    texts_sync_error = models.CharField(max_length=240, blank=True)

    class Meta:
        default_permissions = ()

    def __str__(self):
        return f"{self.participant} · {self.get_status_display()}"


TEXT_MARKETING_WORDING = ("Send me job openings, training and event news from Built to Work by text. "
                          "Message frequency varies. Message and data rates may apply. Reply STOP to opt out.")


class StayInTouchAsk(models.Model):
    """One "do you want to hear from us?" email to an address, and the answer if they gave one."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Waiting to send"
        SENT = "sent", "Sent"
        FAILED = "failed", "Couldn't send"
        SKIPPED = "skipped", "Skipped"

    address = models.EmailField(unique=True)
    participant = models.ForeignKey("participants.Participant", on_delete=models.CASCADE, related_name="+")
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.QUEUED, db_index=True)
    detail = models.CharField(max_length=240, blank=True)
    queued_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    answered_at = models.DateTimeField(null=True, blank=True)
    wants_email = models.BooleanField(null=True)
    wants_texts = models.BooleanField(null=True)

    class Meta:
        default_permissions = ()
        ordering = ("queued_at", "pk")

    def __str__(self):
        return f"Stay-in-touch · {self.address}"


class TextMessage(models.Model):
    """A one-to-one text: sent by staff from the app, or a reply that came in.

    Replies are routed to whoever the latest staff text said replies should go to,
    otherwise to the default reply owner chosen in Settings → Connections.
    """

    class Direction(models.TextChoices):
        OUT = "out", "Sent"
        IN = "in", "Received"

    class State(models.TextChoices):
        SENT = "sent", "Sent"
        FAILED = "failed", "Not sent"
        NEW = "new", "New"
        DONE = "done", "Handled"

    direction = models.CharField(max_length=3, choices=Direction.choices)
    phone = models.CharField(max_length=16, db_index=True)  # last 10 digits
    participant = models.ForeignKey("participants.Participant", null=True, blank=True, on_delete=models.SET_NULL, related_name="text_messages")
    contact = models.ForeignKey("customers.CustomerContact", null=True, blank=True, on_delete=models.SET_NULL, related_name="text_messages")
    body = models.TextField(max_length=1600)
    sent_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    replies_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                   help_text="Outgoing: who replies should go to. Incoming: who it was routed to.")
    state = models.CharField(max_length=8, choices=State.choices)
    provider_reference = models.CharField(max_length=160, blank=True)
    error = models.CharField(max_length=240, blank=True)
    operation_id = models.UUIDField(null=True, blank=True, unique=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    handled_at = models.DateTimeField(null=True, blank=True)
    handled_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    interaction = models.ForeignKey("crm.Interaction", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        default_permissions = ()
        ordering = ("-created_at",)


class TextOptOut(models.Model):
    """A number that replied STOP. Texts to it are blocked until it replies START."""
    phone = models.CharField(max_length=16, unique=True)
    opted_out_at = models.DateTimeField(auto_now_add=True)
    note = models.CharField(max_length=120, blank=True)

    class Meta:
        default_permissions = ()


class EmailReply(models.Model):
    """A reply that arrived in a staff member's Gmail to an email they sent from the app."""
    sent_email = models.ForeignKey(SentEmail, on_delete=models.CASCADE, related_name="replies")
    gmail_message_id = models.CharField(max_length=80, unique=True)
    from_address = models.CharField(max_length=254, blank=True)
    subject = models.CharField(max_length=200, blank=True)
    body = models.TextField(blank=True)
    received_at = models.DateTimeField()
    interaction = models.ForeignKey("crm.Interaction", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        default_permissions = ()
        ordering = ("-received_at",)


class EmailSignature(models.Model):
    """A staff member's own signature, added to emails they send from the app."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="email_signature")
    html = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        default_permissions = ()


class EmailBounce(models.Model):
    """An address that automatic email could not be delivered to. Sending to it pauses until staff fix it."""
    address = models.EmailField(unique=True)
    reason = models.CharField(max_length=240, blank=True)
    bounced_at = models.DateTimeField()
    cleared_at = models.DateTimeField(null=True, blank=True)
    cleared_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        default_permissions = ()


class MessageTemplate(models.Model):
    """Saved wording staff can start an email or text from. {first_name} and similar fill in."""
    class Channel(models.TextChoices):
        BOTH = "both", "Email and text"
        EMAIL = "email", "Email only"
        TEXT = "text", "Text only"

    name = models.CharField(max_length=80)
    channel = models.CharField(max_length=8, choices=Channel.choices, default=Channel.BOTH)
    subject = models.CharField(max_length=200, blank=True)
    body = models.TextField(max_length=6000)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        default_permissions = ()
        ordering = ("name",)

    def __str__(self):
        return self.name


class StatementNotice(models.Model):
    """An email telling a staff member their earnings statement is ready (a link only, never the amounts)."""
    class Status(models.TextChoices):
        SENT = "sent", "Sent"
        FAILED = "failed", "Not sent"
        SKIPPED = "skipped", "Not sent (no email or My pay off)"

    statement = models.OneToOneField("reporting.ContractorStatement", on_delete=models.CASCADE, related_name="notice")
    address = models.CharField(max_length=254, blank=True)
    status = models.CharField(max_length=8, choices=Status.choices)
    detail = models.CharField(max_length=240, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        default_permissions = ()


class CultureIndexResult(models.Model):
    """A finished Culture Index survey copied from Culture Index each night, matched to a participant by email."""
    survey_id = models.CharField(max_length=80, unique=True)
    participant = models.ForeignKey("participants.Participant", null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="culture_index_results")
    email = models.EmailField(max_length=254, blank=True)
    name = models.CharField(max_length=160, blank=True)
    taken_at = models.DateTimeField(null=True, blank=True)
    pattern = models.CharField(max_length=80, blank=True)
    report_link = models.URLField(max_length=500, blank=True)
    pattern_link = models.URLField(max_length=500, blank=True)
    job_matches = models.JSONField(default=list, blank=True)
    traits = models.JSONField(default=dict, blank=True)
    synced_at = models.DateTimeField(auto_now=True)

    class Meta:
        default_permissions = ()
        ordering = ("-taken_at", "-pk")

    def __str__(self):
        return f"Culture Index · {self.name or self.email}"



class SignupThanks(models.Model):
    """The thank-you email after someone finishes the online sign-up form (one per sign-up)."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Waiting to send"
        SENT = "sent", "Sent"
        FAILED = "failed", "Couldn't send"
        SKIPPED = "skipped", "Not sent"

    session = models.OneToOneField("participants.IntakeSession", on_delete=models.CASCADE, related_name="+")
    participant = models.ForeignKey("participants.Participant", on_delete=models.CASCADE, related_name="+")
    address = models.EmailField()
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.QUEUED, db_index=True)
    detail = models.CharField(max_length=240, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        default_permissions = ()
        ordering = ("-created_at", "-pk")

    def __str__(self):
        return f"Sign-up thank-you · {self.address}"



class EventThanks(models.Model):
    """The thank-you email the morning after an event, to each person who checked in (one per person per event)."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Waiting to send"
        SENT = "sent", "Sent"
        FAILED = "failed", "Couldn't send"
        SKIPPED = "skipped", "Not sent"

    event = models.ForeignKey("events.Event", on_delete=models.CASCADE, related_name="+")
    participant = models.ForeignKey("participants.Participant", on_delete=models.CASCADE, related_name="+")
    address = models.EmailField()
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.QUEUED, db_index=True)
    detail = models.CharField(max_length=240, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        default_permissions = ()
        ordering = ("-created_at", "-pk")
        constraints = [models.UniqueConstraint(fields=("event", "participant"), name="one_event_thanks_per_person")]

    def __str__(self):
        return f"Event thank-you · {self.address}"



class FinishSignupReminder(models.Model):
    """One "finish your sign-up" email for an online sign-up that stopped partway."""

    class Status(models.TextChoices):
        SENT = "sent", "Sent"
        FAILED = "failed", "Couldn't send"
        SKIPPED = "skipped", "Not sent"

    session = models.OneToOneField("participants.IntakeSession", on_delete=models.CASCADE, related_name="+")
    address = models.EmailField()
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.SENT)
    detail = models.CharField(max_length=240, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    resumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        default_permissions = ()
        ordering = ("-created_at",)


class EventReminder(models.Model):
    """The day-before reminder for one registration, by one channel."""

    class Status(models.TextChoices):
        SENT = "sent", "Sent"
        FAILED = "failed", "Couldn't send"
        SKIPPED = "skipped", "Not sent"

    registration = models.ForeignKey("events.EventRegistration", on_delete=models.CASCADE, related_name="+")
    channel = models.CharField(max_length=5)  # email · sms
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.SENT)
    detail = models.CharField(max_length=240, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        default_permissions = ()
        ordering = ("-created_at",)
        constraints = [models.UniqueConstraint(fields=("registration", "channel"), name="one_event_reminder_per_channel")]
