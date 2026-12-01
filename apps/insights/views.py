import uuid
from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import metrics, spend_import
from .models import MarketingSpend, QualificationRules
from .qualification import evaluate

VIEWS = [("sources", "Lead sources & cost"), ("hiring", "Hiring speed"), ("market", "Job market"), ("people", "Who we reach")]


def _allowed(user):
    from apps.accounts.roles import manager
    if not (user.is_authenticated and user.is_staff and (user.is_superuser or manager(user))):
        raise PermissionDenied


def _range(request):
    today = timezone.localdate()
    try:
        start = date.fromisoformat(request.GET.get("start", ""))
    except ValueError:
        start = date(2023, 1, 1)
    try:
        end = date.fromisoformat(request.GET.get("end", ""))
    except ValueError:
        end = today
    if end < start:
        start, end = end, start
    return start, end


def _chips(request, view):
    today = timezone.localdate()
    options = [("Last 30 days", today - timedelta(days=29), today), ("Last 90 days", today - timedelta(days=89), today),
               ("This year", today.replace(month=1, day=1), today), ("Last 12 months", today - timedelta(days=364), today)]
    current = (request.GET.get("start", ""), request.GET.get("end", ""))
    rows = [dict(label=l, url="?" + urlencode({"view": view, "start": a.isoformat(), "end": b.isoformat()}),
                 active=current == (a.isoformat(), b.isoformat())) for l, a, b in options]
    rows.append(dict(label="All time", url="?" + urlencode({"view": view}), active=not any(current)))
    return rows


def _context(request, **extra):
    from apps.internal_ui.views import _staff_context
    from apps.reporting.views import tabs_for
    return _staff_context(request, page_title="Reports & Analytics", report_tabs=tabs_for(request.user, "insights"), **extra)


@login_required
@require_GET
@never_cache
def insights(request):
    _allowed(request.user)
    from apps.participants.identity import identity_context
    view = request.GET.get("view") if request.GET.get("view") in dict(VIEWS) else "sources"
    start, end = _range(request)
    with identity_context():
        data = {"sources": lambda: metrics.lead_sources(request.user, start, end),
                "hiring": lambda: metrics.hiring(request.user, start, end),
                "market": lambda: metrics.job_market(start, end),
                "people": lambda: metrics.breakdowns(request.user, start, end)}[view]()
    rng = urlencode({k: request.GET[k] for k in ("start", "end") if request.GET.get(k)})
    return render(request, "insights/insights.html", _context(
        request, views=[dict(key=k, label=l, url="?" + urlencode({"view": k, **({"start": request.GET["start"]} if request.GET.get("start") else {}),
                                                              **({"end": request.GET["end"]} if request.GET.get("end") else {})}),
                             active=k == view) for k, l in VIEWS],
        view=view, data=data, start=start, end=end, chips=_chips(request, view), range_query=rng,
        rules=QualificationRules.current()))


@login_required
@require_GET
@never_cache
def market_share(request):
    """A clean page of job market numbers to print or share with schools and partners (no company names)."""
    _allowed(request.user)
    start, end = _range(request)
    return render(request, "insights/market_share.html", {"data": metrics.job_market(start, end), "start": start, "end": end,
                                                          "today": timezone.localdate()})


# ------------------------------------------------------------------ marketing spend

class SpendForm(forms.ModelForm):
    class Meta:
        model = MarketingSpend
        fields = ("channel", "starts_on", "ends_on", "amount", "campaign", "note")
        widgets = {"starts_on": forms.DateInput(attrs={"type": "date"}), "ends_on": forms.DateInput(attrs={"type": "date"})}
        labels = {"amount": "Amount spent ($)", "campaign": "Campaign (optional)", "note": "Note (optional)"}

    def clean(self):
        data = super().clean()
        if data.get("starts_on") and data.get("ends_on") and data["ends_on"] < data["starts_on"]:
            self.add_error("ends_on", "The end date is before the start date.")
        return data


class UploadForm(forms.Form):
    channel = forms.ChoiceField(choices=[("", "Work it out from the file")] + MarketingSpend.CHANNELS, required=False, label="Ad account")
    file = forms.FileField(label="Spreadsheet from Facebook Ads Manager or Google Ads (.csv or .xlsx)")


@login_required
@require_http_methods(["GET", "POST"])
@never_cache
def spend(request):
    _allowed(request.user)
    form = SpendForm(request.POST if request.POST.get("action") == "add" else None)
    upload = UploadForm(request.POST if request.POST.get("action") == "upload" else None,
                        request.FILES if request.POST.get("action") == "upload" else None)
    if request.method == "POST" and request.POST.get("action") == "add" and form.is_valid():
        item = form.save(commit=False)
        item.created_by = request.user
        item.save()
        messages.success(request, "Spend added.")
        return redirect("insights:spend")
    if request.method == "POST" and request.POST.get("action") == "upload" and upload.is_valid():
        f = upload.cleaned_data["file"]
        if f.size > 5 * 1024 * 1024:
            upload.add_error("file", "That file is too large (5 MB at most).")
        elif not f.name.lower().endswith((".csv", ".txt", ".xlsx", ".xlsm")):
            upload.add_error("file", "Upload a .csv or .xlsx file.")
        else:
            try:
                rows, problems = spend_import.read(f, upload.cleaned_data["channel"])
            except Exception:
                rows, problems = [], ["Couldn't read that file. Export it again as CSV and try once more."]
            if rows:
                batch = uuid.uuid4().hex[:12]
                MarketingSpend.objects.bulk_create([MarketingSpend(upload_batch=batch, created_by=request.user,
                                                                   note=f"Uploaded from {f.name}"[:300], **r) for r in rows])
                total = sum((r["amount"] for r in rows), Decimal("0"))
                messages.success(request, f"Added {len(rows)} rows (${total:,.2f}) from {f.name}.")
            for p in problems[:8]:
                messages.warning(request, p)
            if rows:
                return redirect("insights:spend")
    rows = MarketingSpend.objects.select_related("created_by")
    channel = request.GET.get("channel", "")
    if channel in dict(MarketingSpend.CHANNELS):
        rows = rows.filter(channel=channel)
    totals = {c: metrics.spend_between(date(2000, 1, 1), date(2100, 1, 1), c) for c, _ in MarketingSpend.CHANNELS}
    return render(request, "insights/spend.html", _context(request, form=form, upload=upload, rows=rows[:300], channel=channel,
                                                            totals=[(label, totals[c]) for c, label in MarketingSpend.CHANNELS],
                                                            batches=MarketingSpend.objects.exclude(upload_batch="").values("upload_batch", "note").distinct()[:20]))


@login_required
@require_POST
def spend_delete(request, pk):
    _allowed(request.user)
    get_object_or_404(MarketingSpend, pk=pk).delete()
    messages.success(request, "Spend row removed.")
    return redirect("insights:spend")


@login_required
@require_POST
def spend_undo_upload(request, batch):
    _allowed(request.user)
    count, _ = MarketingSpend.objects.filter(upload_batch=batch).delete()
    messages.success(request, f"Removed {count} uploaded rows.")
    return redirect("insights:spend")


# ------------------------------------------------------------------ qualified rules

class RulesForm(forms.ModelForm):
    interest_values = forms.MultipleChoiceField(choices=[("seeking", "Yes"), ("open", "Maybe"), ("not_seeking", "No")],
                                                widget=forms.CheckboxSelectMultiple, required=False, label="Which answers count")

    class Meta:
        model = QualificationRules
        fields = ("require_interest", "interest_values", "require_intake", "require_trade", "simulator_threshold", "simulator_use")
        widgets = {"simulator_use": forms.RadioSelect}

    def clean(self):
        data = super().clean()
        if data.get("require_interest") and not data.get("interest_values"):
            self.add_error("interest_values", "Pick at least one answer, or untick \"Interested in work\".")
        return data


@login_required
@require_http_methods(["GET", "POST"])
@never_cache
def rules(request):
    _allowed(request.user)
    from apps.internal_ui.views import _staff_context
    from apps.participants.identity import identity_context
    from apps.participants.workspace_access import people_for
    current = QualificationRules.current()
    form = RulesForm(request.POST or None, instance=current)
    preview = None
    if request.method == "POST" and form.is_valid():
        candidate = form.save(commit=False)
        if request.POST.get("action") == "save":
            candidate.pk = 1
            candidate.updated_by = request.user
            candidate.save()
            messages.success(request, "Saved. Every Insights report now uses this definition.")
            return redirect("insights:rules")
        with identity_context():
            people = people_for(request.user)
            preview = dict(rules=candidate, count=len(evaluate(people, candidate)["qualified"]), total=people.count())
    with identity_context():
        people = people_for(request.user)
        judged = evaluate(people, current)
        now = dict(count=len(judged["qualified"]), high=len(judged["high_score"]), total=people.count())
    return render(request, "insights/rules.html", _staff_context(request, page_title="Settings", form=form, rules=current, now=now, preview=preview))
