from apps.core.optional_reason import OptionalReasonMixin
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django import forms
from django.core.exceptions import ValidationError

from apps.participants.models import Participant
from .models import Event, EventGroup, EventRegistration
from .timezone_choices import timezone_choices

DATETIME_FORMAT = "%Y-%m-%dT%H:%M"


def _local_input_value(value):
    """Native datetime-local supports milliseconds; unchanged edits retain the stored instant."""
    return value.isoformat(timespec="milliseconds" if value.microsecond else "seconds" if value.second else "minutes")


class EventForm(forms.ModelForm):
    start_at = forms.CharField(label="Event start (local time)", widget=forms.DateTimeInput(attrs={"type": "datetime-local", "step": "any"}))
    end_at = forms.CharField(label="Event end (local time)", widget=forms.DateTimeInput(attrs={"type": "datetime-local", "step": "any"}))
    registration_opens_at = forms.CharField(required=False, widget=forms.DateTimeInput(attrs={"type": "datetime-local", "step": "any"}))
    registration_closes_at = forms.CharField(required=False, widget=forms.DateTimeInput(attrs={"type": "datetime-local", "step": "any"}))
    registration_deadline_at = forms.CharField(required=False, widget=forms.DateTimeInput(attrs={"type": "datetime-local", "step": "any"}))
    revision = forms.CharField(required=False, widget=forms.HiddenInput)

    FIELD_GROUPS = (
        ("Basic information", ("name", "event_type", "event_type_other", "description", "simulator_qualification_threshold", "managed_in_base44", "leave_out_of_reports", "report_note")),
        ("Location", ("location_name", "address_line_1", "address_line_2", "city", "state", "postal_code", "country", "map_latitude", "map_longitude")),
        ("Schedule", ("timezone_name", "setup_date", "staff_arrival_time", "start_at", "end_at", "daily_start_time", "daily_end_time", "return_date")),
        ("Contact and logistics", ("contact_name", "contact_email", "contact_phone", "housing_information", "logistics_instructions")),
        ("Participant registration settings", ("registration_opens_at", "registration_closes_at", "registration_deadline_at", "registration_capacity", "group_mode", "group_label")),
        ("Purpose", ("purpose", "customer", "campaign")),
    )

    class Meta:
        model = Event
        fields = tuple(name for title, names in (
            ("basic", ("name", "event_type", "event_type_other", "description", "simulator_qualification_threshold", "managed_in_base44", "leave_out_of_reports", "report_note")),
            ("location", ("location_name", "address_line_1", "address_line_2", "city", "state", "postal_code", "country", "map_latitude", "map_longitude")),
            ("schedule", ("timezone_name", "setup_date", "staff_arrival_time", "start_at", "end_at", "daily_start_time", "daily_end_time", "return_date")),
            ("logistics", ("contact_name", "contact_email", "contact_phone", "housing_information", "logistics_instructions")),
            ("registration", ("registration_opens_at", "registration_closes_at", "registration_deadline_at", "registration_capacity", "group_mode", "group_label")),
            ("purpose", ("purpose", "customer", "campaign")),
        ) for name in names)
        widgets = {
            **{name: forms.DateInput(attrs={"type": "date"}) for name in ("setup_date", "return_date")},
            **{name: forms.TimeInput(attrs={"type": "time"}) for name in ("staff_arrival_time", "daily_start_time", "daily_end_time")},
            **{name: forms.Textarea(attrs={"rows": 3}) for name in ("description", "housing_information", "logistics_instructions")},
        }
        labels = {"location_name": "Venue", "return_date": "Arrival home date", "event_type_other": "Other event type", "timezone_name": "Time zone", "daily_start_time": "Default staff start time", "daily_end_time": "Default staff end time", "contact_name": "Contact person"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["simulator_qualification_threshold"].required = False
        from apps.customers.models import Campaign, CustomerOrganization
        self.fields["purpose"].required = False
        self.fields["purpose"].widget = forms.RadioSelect(choices=Event.Purpose.choices)
        self.fields["customer"].queryset = CustomerOrganization.objects.exclude(status="archived").order_by("name")
        self.fields["customer"].label = "Customer"
        self.fields["campaign"].queryset = Campaign.objects.exclude(status="cancelled").select_related("organization").order_by("organization__name", "name")
        self.fields["campaign"].label_from_instance = lambda c: f"{c.name} · {c.organization.name}"
        if self.instance.customer_id:
            self.fields["customer"].queryset = (self.fields["customer"].queryset | CustomerOrganization.objects.filter(pk=self.instance.customer_id)).distinct()
        if self.instance.campaign_id:
            self.fields["campaign"].queryset = (self.fields["campaign"].queryset | Campaign.objects.filter(pk=self.instance.campaign_id)).distinct()
        self.fields["simulator_qualification_threshold"].help_text = "TOTAL SCORE percent; default 50. Finalized report versions retain their original threshold."
        self._original_timezone = self.instance.timezone_name
        self._original_datetimes = {name: getattr(self.instance, name) for name in ("start_at", "end_at", "registration_opens_at", "registration_closes_at", "registration_deadline_at")}
        self.fields["timezone_name"].widget = forms.Select(choices=timezone_choices(self.data.get("timezone_name") if self.is_bound else self.initial.get("timezone_name")))
        self.fields["timezone_name"].help_text = "All event dates and times use this time zone. Daylight saving changes are automatic."
        self.fields["start_at"].help_text = "The event start and end define the existing QR/kiosk operating window. Setup and travel dates do not extend it."
        self.fields["daily_start_time"].help_text = "Optional defaults for staff assignments with no working times entered. Enter both times; setup days use separate defaults."
        self.fields["event_type_other"].help_text = "Optional description when the type is Other."
        if not self.instance._state.adding:
            self.initial["revision"] = self.instance.updated_at.isoformat()
            zone = ZoneInfo(self.instance.timezone_name)
            for name in ("start_at", "end_at", "registration_opens_at", "registration_closes_at", "registration_deadline_at"):
                value = getattr(self.instance, name)
                local_value = value.astimezone(zone).replace(tzinfo=None) if value else None
                self.initial[name] = _local_input_value(local_value) if local_value else ""
                if local_value and local_value.microsecond % 1000:
                    self.fields[name].help_text += " The picker shows milliseconds; an unchanged value preserves the full stored timestamp."

    @property
    def grouped_fields(self):
        return [(title, [self[name] for name in names]) for title, names in self.FIELD_GROUPS]

    @property
    def editor_groups(self):
        groups = {title: names for title, names in self.FIELD_GROUPS}
        result=[]
        for title in ('Basic information','Purpose','Schedule','Location','Contact and logistics','Participant registration settings'):
            names=groups[title]
            if title == 'Schedule':
                names=('timezone_name','start_at','end_at','daily_start_time','daily_end_time','setup_date','staff_arrival_time','return_date')
            fields=[self[name] for name in names]
            optional=title in ('Purpose','Contact and logistics','Participant registration settings') and not any(f.field.required for f in fields)
            result.append(dict(title=title, fields=fields, optional=optional,
                open=any(f.errors for f in fields) or any(f.value() not in (None,'',False,0,'disabled','Group','general') for f in fields)))
        return result

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("simulator_qualification_threshold") is None:
            cleaned["simulator_qualification_threshold"] = self.instance.simulator_qualification_threshold
        if self.is_bound and "purpose" not in self.data:
            # Forms that don't show Purpose keep what is already recorded.
            cleaned["purpose"] = self.instance.purpose or Event.Purpose.GENERAL
            cleaned["customer"] = self.instance.customer
            cleaned["campaign"] = self.instance.campaign
            return self._clean_rest(cleaned)
        purpose = cleaned.get("purpose") or Event.Purpose.GENERAL
        cleaned["purpose"] = purpose
        if purpose == Event.Purpose.CUSTOMER:
            cleaned["campaign"] = None
            if not cleaned.get("customer"):
                self.add_error("customer", "Choose the customer this event is for.")
        elif purpose == Event.Purpose.CAMPAIGN:
            if not cleaned.get("campaign"):
                self.add_error("campaign", "Choose the campaign this event is for.")
            else:
                cleaned["customer"] = cleaned["campaign"].organization
        else:
            cleaned["customer"] = None
            cleaned["campaign"] = None
        return self._clean_rest(cleaned)

    def _clean_rest(self, cleaned):
        try:
            zone = ZoneInfo(cleaned.get("timezone_name") or "UTC")
        except (ZoneInfoNotFoundError, TypeError, ValueError):
            self.add_error("timezone_name", "Choose a valid time zone.")
            for name in ("start_at", "end_at", "registration_opens_at", "registration_closes_at", "registration_deadline_at"):
                cleaned.pop(name, None)
            return cleaned
        from datetime import UTC
        for name in ("start_at", "end_at", "registration_opens_at", "registration_closes_at", "registration_deadline_at"):
            raw = cleaned.get(name)
            if not raw:
                cleaned[name] = None
                continue
            try:
                value = datetime.fromisoformat(raw)
                if value.tzinfo is None:
                    original = self._original_datetimes.get(name)
                    if original and cleaned.get("timezone_name") == self._original_timezone and value in (original.astimezone(zone).replace(tzinfo=None), datetime.fromisoformat(_local_input_value(original.astimezone(zone).replace(tzinfo=None)))):
                        cleaned[name] = original
                        continue
                    candidates = [value.replace(tzinfo=zone, fold=fold) for fold in (0, 1)]
                    valid = [v for v in candidates if v.astimezone(UTC).astimezone(zone).replace(tzinfo=None) == value]
                    if not valid or len({v.utcoffset() for v in valid}) > 1:
                        raise ValueError
                    value = valid[0]
                cleaned[name] = value
            except (ValueError, TypeError):
                self.add_error(name, "Enter an unambiguous local date and time. This time may fall in a daylight-saving clock change.")
        for name in ("start_at", "end_at"):
            if isinstance(cleaned.get(name), str):
                cleaned.pop(name, None)
        start, end = cleaned.get("start_at"), cleaned.get("end_at")
        if start and end and end < start:
            self.add_error("end_at", "Event end must be at or after event start.")
        opening, closing = cleaned.get("registration_opens_at"), cleaned.get("registration_closes_at")
        if opening and closing and closing < opening:
            self.add_error("registration_closes_at", "Registration closing must be at or after opening.")
        return cleaned


class EventFilterForm(forms.Form):
    view = forms.ChoiceField(choices=(("upcoming", "Upcoming"), ("current", "Current"), ("completed", "Completed"), ("draft", "Draft"), ("cancelled", "Cancelled"), ("archived", "Archived"), ("all", "All events")))
    q = forms.CharField(required=False, max_length=200, label="Event, venue or city")
    event_type = forms.ChoiceField(required=False, label="Type", choices=(("", "Any type"), *Event.EventType.choices))
    date_from = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}), label="From date (UTC)")
    date_to = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}), label="Through date (UTC)")

    location = forms.CharField(required=False,max_length=100,label='Location')
    details = forms.ChoiceField(required=False,label='Details',choices=(('', 'Any details'),('progress','Details in progress'),('finalized','Details finalized')))
    sort = forms.ChoiceField(required=False,label='Sort',choices=(('date','Date'),('name','Name A–Z'),('-name','Name Z–A')))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.label_suffix = ""

    def clean(self):
        data = super().clean()
        if data.get("date_from") and data.get("date_to") and data["date_to"] < data["date_from"]:
            self.add_error("date_to", "The end of the date range must follow its start.")
        return data


class EventActionForm(OptionalReasonMixin, forms.Form):
    revision = forms.CharField(widget=forms.HiddenInput)
    reason = forms.CharField(required=False, max_length=500, widget=forms.Textarea(attrs={"rows": 2}))
    confirm = forms.BooleanField(label="I confirm this event action.")

class RegistrationForm(OptionalReasonMixin, forms.Form):
    participant = forms.ModelChoiceField(
        queryset=Participant.objects.none(), required=False,
        help_text="Choose an existing participant, or leave blank to find/create by the details below.",
    )
    first_name = forms.CharField(max_length=100, required=False)
    last_name = forms.CharField(max_length=100, required=False)
    contact_email = forms.EmailField(required=False)
    contact_phone = forms.CharField(max_length=40, required=False)
    source = forms.ChoiceField(choices=(
        (EventRegistration.Source.STAFF, "Staff registration"),
        (EventRegistration.Source.WALK_IN, "Walk-in"),
    ), initial=EventRegistration.Source.STAFF)
    group = forms.ModelChoiceField(queryset=EventGroup.objects.none(), required=False)
    override_reason = forms.CharField(max_length=240, required=False, help_text="Required for a deadline or capacity exception.")

    def __init__(self, *args, **kwargs):
        event = kwargs.pop("event", None)
        super().__init__(*args, **kwargs)
        self.fields["participant"].queryset = Participant.objects.filter(archived_at__isnull=True, kind=Participant.Kind.PERSON).order_by("last_name", "first_name")
        if event is not None and event.group_mode != "disabled":
            self.fields["group"].queryset = event.groups.filter(is_active=True).order_by("name")
            self.fields["group"].label = event.group_label
        else:
            self.fields.pop("group")
        self.fields["participant"].label_from_instance = lambda person: f"{person.last_name}, {person.first_name} — {person.contact_email or person.contact_phone or 'no contact'}"

    def clean(self):
        cleaned = super().clean()
        participant = cleaned.get("participant")
        if not participant and not (cleaned.get("first_name") and cleaned.get("last_name")):
            raise ValidationError("Select an existing participant or enter a first and last name.")
        return cleaned


class ReissueTicketForm(OptionalReasonMixin, forms.Form):
    expected_ticket_id = forms.UUIDField(widget=forms.HiddenInput)
    reason = forms.CharField(max_length=240, required=False, widget=forms.TextInput(attrs={"placeholder": "Reason for replacement (optional)"}))


class VoidRegistrationForm(forms.Form):
    reason = forms.CharField(max_length=240, required=False, widget=forms.HiddenInput)

    def clean_reason(self):
        return (self.cleaned_data.get("reason") or "").strip() or "Voided by staff"
