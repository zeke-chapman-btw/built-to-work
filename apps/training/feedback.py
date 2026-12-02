"""Help → Feedback: anyone on staff can send ideas and problems; admins and managers work through them."""
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from .models import Feedback


class FeedbackForm(forms.ModelForm):
    class Meta:
        model = Feedback
        fields = ("kind", "message", "page")
        labels = {"kind": "What kind of feedback?", "message": "Tell us about it", "page": "Which page or area? (optional)"}
        widgets = {"kind": forms.RadioSelect, "message": forms.Textarea(attrs={"rows": 5}),
                   "page": forms.TextInput(attrs={"placeholder": "Like “Payroll” or “the sign-up form”"})}


def can_review(user):
    if user.is_superuser:
        return True
    from apps.accounts.roles import manager
    return manager(user)


@login_required(login_url="/accounts/login/")
@require_http_methods(["GET", "POST"])
def feedback(request):
    if not request.user.is_staff:
        raise PermissionDenied
    form = FeedbackForm(request.POST or None, initial={"kind": "idea"})
    if request.method == "POST" and form.is_valid():
        row = form.save(commit=False)
        row.user = request.user
        row.name = request.user.get_full_name() or request.user.get_username()
        row.save()
        messages.success(request, "Thanks! Your feedback was sent to the team.")
        return redirect("training:feedback")
    reviewer = can_review(request.user)
    show = request.GET.get("show", "new")
    everyone = Feedback.objects.select_related("done_by")
    rows = (everyone.filter(done_at__isnull=True) if show == "new" else everyone.filter(done_at__isnull=False)[:100]) if reviewer else None
    return render(request, "training/feedback.html", {
        "page_title": "Help", "form": form, "reviewer": reviewer, "rows": rows, "show": show,
        "new_count": everyone.filter(done_at__isnull=True).count() if reviewer else 0,
        "mine": Feedback.objects.filter(user=request.user)[:20]})


@login_required(login_url="/accounts/login/")
@require_POST
def feedback_done(request, pk):
    if not can_review(request.user):
        raise PermissionDenied
    row = get_object_or_404(Feedback, pk=pk)
    if request.POST.get("reopen"):
        row.done_at, row.done_by = None, None
    else:
        row.done_at, row.done_by = timezone.now(), request.user
        row.response = (request.POST.get("response") or "").strip()[:2000]
    row.save(update_fields=["done_at", "done_by", "response"])
    from django.urls import reverse
    return redirect(reverse("training:feedback") + ("?show=done" if row.done_at else ""))
