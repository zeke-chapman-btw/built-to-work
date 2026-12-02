import hashlib,json
from datetime import timedelta
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from .db_expressions import IsMonday
from apps.core.models import UUIDModel,TimestampedModel

def snapshot_hash(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),default=str).encode()).hexdigest()

class FrozenQuerySet(models.QuerySet):
    def update(self,**kwargs):raise ValidationError("Report versions are immutable. Create a corrected version.")
    def delete(self):raise ValidationError("Report history must be retained.")
    def bulk_update(self,*args,**kwargs):raise ValidationError("Report history is immutable.")

class FrozenRecord(UUIDModel):
    objects=FrozenQuerySet.as_manager()
    class Meta:abstract=True
    def save(self,*args,**kwargs):
        if not self._state.adding:raise ValidationError("Report history is immutable. Create a corrected version.")
        return super().save(*args,**kwargs)
    def delete(self,*args,**kwargs):raise ValidationError("Report history must be retained.")

class EventReport(TimestampedModel):
    event=models.OneToOneField("events.Event",primary_key=True,on_delete=models.PROTECT,related_name="analytics_report")
    state=models.CharField(max_length=16,default="draft",choices=[("draft","Draft"),("finalized","Finalized"),("reopened","Reopened"),("refinalized","Refinalized")])
    revision=models.PositiveIntegerField(default=0)
    current_version=models.ForeignKey("EventReportVersion",null=True,blank=True,on_delete=models.PROTECT,related_name="current_for")
    class Meta:
        permissions=[("finalize_event_reports","Can finalize event reports"),("export_reports","Can export authorized Reports and Analytics")]

class EventReportVersion(FrozenRecord):
    event=models.ForeignKey("events.Event",on_delete=models.PROTECT,related_name="analytics_report_versions")
    number=models.PositiveIntegerField()
    snapshot=models.JSONField()
    content_hash=models.CharField(max_length=64)
    finalized_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name="finalized_analytics_reports")
    finalized_at=models.DateTimeField(auto_now_add=True)
    reason=models.CharField(max_length=500)
    class Meta:
        ordering=["-number"]
        constraints=[models.UniqueConstraint(fields=["event","number"],name="reporting_event_version_unique")]

class ManualBusinessFigure(UUIDModel,TimestampedModel):
    event=models.ForeignKey("events.Event",on_delete=models.PROTECT,related_name="manual_business_figures")
    label=models.CharField(max_length=120)
    value=models.DecimalField(max_digits=14,decimal_places=2)
    unit=models.CharField(max_length=40)
    source_note=models.CharField(max_length=500)
    reason=models.CharField(max_length=500)
    recorded_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    is_active=models.BooleanField(default=True)
    revision=models.PositiveIntegerField(default=0)

class CompensationAdjustment(UUIDModel,TimestampedModel):
    event=models.ForeignKey("events.Event",on_delete=models.PROTECT,related_name="compensation_adjustments")
    staff=models.ForeignKey("staffing.StaffProfile",on_delete=models.PROTECT,related_name="compensation_adjustments")
    workday=models.ForeignKey("workdays.Workday",null=True,blank=True,on_delete=models.PROTECT)
    occurred_on=models.DateField()
    kind=models.CharField(max_length=16,choices=[("incentive","Contractor incentive"),("adjustment","Compensation adjustment")])
    amount=models.DecimalField(max_digits=14,decimal_places=2)
    reason=models.CharField(max_length=500)
    reference=models.CharField(max_length=200)
    operation_id=models.UUIDField(unique=True)
    recorded_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    is_active=models.BooleanField(default=True)
    revision=models.PositiveIntegerField(default=0)
    class Meta:
        constraints=[models.CheckConstraint(condition=Q(kind="adjustment")|Q(kind="incentive",amount__gte=0),name="reporting_valid_adjustment")]
        indexes=[models.Index(fields=["occurred_on","is_active"],name="reporting_adjustment_date")]

class PayrollPeriod(TimestampedModel):
    starts_on=models.DateField(primary_key=True)
    state=models.CharField(max_length=16,default="draft",choices=[("draft","Draft"),("compiled","Compiled"),("approved","Approved"),("reopened","Reopened")])
    current_version=models.ForeignKey("PayrollVersion",null=True,blank=True,on_delete=models.PROTECT,related_name="current_for")
    revision=models.PositiveIntegerField(default=0)
    correction_reason=models.CharField(max_length=500,blank=True)
    @property
    def ends_on(self):return self.starts_on+timedelta(days=6)
    def clean(self):
        if self.starts_on and self.starts_on.weekday()!=0:raise ValidationError("Payroll periods start Monday and end Sunday, America/New_York.")
    def save(self,*args,**kwargs):
        self.clean();return super().save(*args,**kwargs)
    class Meta:
        ordering=["-starts_on"]
        constraints=[models.CheckConstraint(condition=IsMonday("starts_on"),name="reporting_payroll_monday")]
        permissions=[("approve_weekly_payroll","Can approve weekly contractor payroll")]

class PayrollVersion(FrozenRecord):
    period=models.ForeignKey(PayrollPeriod,on_delete=models.PROTECT,related_name="versions")
    number=models.PositiveIntegerField()
    snapshot=models.JSONField()
    content_hash=models.CharField(max_length=64)
    source_fingerprint=models.CharField(max_length=64)
    compiled_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    compiled_at=models.DateTimeField(auto_now_add=True)
    reason=models.CharField(max_length=500)
    class Meta:
        ordering=["-number"]
        constraints=[models.UniqueConstraint(fields=["period","number"],name="reporting_payroll_version_unique")]

class PayrollApproval(FrozenRecord):
    version=models.OneToOneField(PayrollVersion,on_delete=models.PROTECT,related_name="approval")
    approved_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    approved_at=models.DateTimeField(auto_now_add=True)
    reason=models.CharField(max_length=500)

class PayrollSubmission(FrozenRecord):
    version=models.ForeignKey(PayrollVersion,on_delete=models.PROTECT,related_name="submissions")
    submitted_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    submitted_at=models.DateTimeField(auto_now_add=True)
    reference=models.CharField(max_length=200)
    reason=models.CharField(max_length=500)
    operation_id=models.UUIDField(unique=True)

class ContractorStatement(FrozenRecord):
    approval=models.ForeignKey(PayrollApproval,on_delete=models.PROTECT,related_name="statements")
    staff=models.ForeignKey("staffing.StaffProfile",on_delete=models.PROTECT,related_name="earnings_statements")
    snapshot=models.JSONField()
    content_hash=models.CharField(max_length=64)
    class Meta:
        constraints=[models.UniqueConstraint(fields=["approval","staff"],name="reporting_statement_owner_unique")]
        indexes=[models.Index(fields=["staff","approval"],name="reporting_statement_owner")]

class CompensationLedgerLock(models.Model):
    id=models.PositiveSmallIntegerField(primary_key=True,default=1)


class UsageSignIn(models.Model):
    """One sign-in, kept 12 months, for the Usage report."""
    AUDIENCES=[("staff","Staff"),("customer","Customer"),("participant","Participant")]
    user=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.CASCADE,related_name="usage_sign_ins")
    audience=models.CharField(max_length=12,choices=AUDIENCES)
    at=models.DateTimeField(db_index=True)
    class Meta:
        indexes=[models.Index(fields=["audience","at"],name="usage_signin_aud_at")]


class UsageAreaDay(models.Model):
    """How many pages a person opened in one area of the app on one day (Eastern)."""
    user=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.CASCADE,related_name="usage_days")
    audience=models.CharField(max_length=12,choices=UsageSignIn.AUDIENCES)
    day=models.DateField(db_index=True)
    area=models.CharField(max_length=60)
    views=models.PositiveIntegerField(default=0)
    class Meta:
        constraints=[models.UniqueConstraint(fields=["user","day","area"],name="usage_area_day_unique")]
        indexes=[models.Index(fields=["audience","day"],name="usage_day_aud_day")]


RESULT_KINDS=[("culture_index","Culture Index completed"),("resume","Resume uploaded"),("certification","Certification confirmed")]


class ResultPayRate(models.Model):
    """What one confirmed result pays (recruiters/interns paid on results). Blank = not set yet."""
    kind=models.CharField(max_length=20,choices=RESULT_KINDS,unique=True)
    amount=models.DecimalField(max_digits=8,decimal_places=2,null=True,blank=True)
    updated_by=models.ForeignKey(settings.AUTH_USER_MODEL,null=True,blank=True,on_delete=models.SET_NULL,related_name="+")
    updated_at=models.DateTimeField(auto_now=True)
    class Meta:
        default_permissions=()
        constraints=[models.CheckConstraint(condition=Q(amount__isnull=True)|Q(amount__gte=0),name="reporting_result_rate_positive")]


class ResultsPayApproval(UUIDModel,TimestampedModel):
    """A manager's approval of one staff member's results for one Monday–Sunday week."""
    staff=models.ForeignKey("staffing.StaffProfile",on_delete=models.PROTECT,related_name="results_pay_approvals")
    week_start=models.DateField()
    approved_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name="+")
    approved_at=models.DateTimeField()
    removed=models.JSONField(default=list,blank=True,help_text="Result keys the approver took out (not paid).")
    is_active=models.BooleanField(default=True)
    undone_by=models.ForeignKey(settings.AUTH_USER_MODEL,null=True,blank=True,on_delete=models.PROTECT,related_name="+")
    undone_at=models.DateTimeField(null=True,blank=True)
    class Meta:
        default_permissions=()
        constraints=[models.UniqueConstraint(fields=["staff","week_start"],condition=Q(is_active=True),name="reporting_one_results_approval_week"),
                     models.CheckConstraint(condition=IsMonday("week_start"),name="reporting_results_week_monday")]


class ResultsPayLine(UUIDModel):
    """One paid result inside an approval. A result is paid at most once (key is unique while active)."""
    approval=models.ForeignKey(ResultsPayApproval,on_delete=models.CASCADE,related_name="lines")
    staff=models.ForeignKey("staffing.StaffProfile",on_delete=models.PROTECT,related_name="+")
    kind=models.CharField(max_length=20,choices=RESULT_KINDS)
    key=models.CharField(max_length=80)
    participant=models.ForeignKey("participants.Participant",on_delete=models.PROTECT,related_name="+")
    occurred_at=models.DateTimeField()
    occurred_on=models.DateField(db_index=True)
    amount=models.DecimalField(max_digits=8,decimal_places=2)
    is_active=models.BooleanField(default=True)
    updated_at=models.DateTimeField(auto_now=True)
    class Meta:
        default_permissions=()
        constraints=[models.UniqueConstraint(fields=["key"],condition=Q(is_active=True),name="reporting_result_paid_once"),
                     models.CheckConstraint(condition=Q(amount__gte=0),name="reporting_result_line_positive")]
