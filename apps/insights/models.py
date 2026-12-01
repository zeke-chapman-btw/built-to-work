from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models


class QualificationRules(models.Model):
    """What counts as a qualified participant. One row, edited in Settings → Insights."""
    SCORE_USE = [("note", "Show it as a strength, but don't require it"),
                 ("alternative", "A high score qualifies someone on its own"),
                 ("required", "Required as well as the other conditions")]
    require_interest = models.BooleanField(default=True, verbose_name="Interested in work")
    interest_values = models.JSONField(default=list, blank=True)
    require_intake = models.BooleanField(default=True, verbose_name="Sign-up form complete")
    require_trade = models.BooleanField(default=True, verbose_name="At least one trade interest")
    simulator_threshold = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("50"),
                                              validators=[MinValueValidator(Decimal("0"))], verbose_name="Simulator score above")
    simulator_use = models.CharField(max_length=12, choices=SCORE_USE, default="note", verbose_name="How the simulator score counts")
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    @classmethod
    def current(cls):
        return cls.objects.filter(pk=1).first() or cls(pk=1, interest_values=["seeking", "open"])

    def summary(self):
        parts = []
        if self.require_interest:
            names = {"seeking": "Yes", "open": "Maybe", "not_seeking": "No"}
            parts.append("interested in work (" + " or ".join(names.get(v, v) for v in self.interest_values or []) + ")")
        if self.require_intake:
            parts.append("sign-up form complete")
        if self.require_trade:
            parts.append("at least one trade interest")
        text = ", ".join(parts) or "everyone"
        score = f"simulator score above {self.simulator_threshold.normalize():f}"
        if self.simulator_use == "required":
            text += ", and " + score
        elif self.simulator_use == "alternative":
            text = f"({text}) or {score}"
        return text[:1].upper() + text[1:]


class MarketingSpend(models.Model):
    """Money spent on online ads for a period (entered by hand or uploaded from Facebook/Google)."""
    CHANNELS = [("facebook", "Facebook"), ("google", "Google"), ("other", "Other online")]
    channel = models.CharField(max_length=20, choices=CHANNELS)
    starts_on = models.DateField(verbose_name="From")
    ends_on = models.DateField(verbose_name="To")
    amount = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0"))])
    campaign = models.CharField(max_length=200, blank=True)
    note = models.CharField(max_length=300, blank=True)
    upload_batch = models.CharField(max_length=40, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    class Meta:
        ordering = ("-starts_on", "channel", "campaign")
        constraints = [models.CheckConstraint(condition=models.Q(ends_on__gte=models.F("starts_on")), name="insights_spend_dates_in_order")]

    def __str__(self):
        return f"{self.get_channel_display()} {self.starts_on}–{self.ends_on}: ${self.amount}"
