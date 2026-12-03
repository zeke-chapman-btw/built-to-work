"""Recruiting → Job email: pick open jobs and make the monthly job email as a Mailchimp draft."""
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.views.decorators.http import require_http_methods

from apps.accounts.roles import manager
from apps.messaging import job_email, mailchimp
from .views import staff, page

DEFAULT_SUBJECT = "👷 New jobs this month that fit your skills"
DEFAULT_PREVIEW = "Openings near you, with pay. Tap View job to see the details."


@staff
@require_http_methods(["GET", "POST"])
def job_email_page(request):
    if not manager(request.recruiting_actor):
        raise PermissionDenied
    jobs = job_email.open_jobs()
    cards = {c["id"]: c for c in (job_email.card(item, request) for item in jobs)}
    picked = request.POST.getlist("jobs") if request.method == "POST" else []
    mode = request.POST.get("mode", "match")
    subject = (request.POST.get("subject") or DEFAULT_SUBJECT).strip()
    preview_text = (request.POST.get("preview_text") or DEFAULT_PREVIEW).strip()
    chosen = [cards[i] for i in picked if i in cards]
    context = {"cards": list(cards.values()), "picked": set(picked), "mode": mode, "modes": job_email.MODES,
               "subject": subject, "preview_text": preview_text, "connected": mailchimp.connected()}
    if request.method == "POST":
        if not chosen:
            messages.error(request, "Choose at least one job.")
        elif mode not in job_email.MODES:
            messages.error(request, "Choose who gets it.")
        elif request.POST.get("step") == "create":
            try:
                url, count = job_email.create_draft(actor=request.user, cards=chosen, mode=mode,
                                                    subject=subject, preview_text=preview_text)
            except mailchimp.MailchimpError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, f"Draft made in Mailchimp for {count} people. Nothing has been sent. "
                                          "Open it in Mailchimp to check it and press Send.")
                request.session["job_email_last_draft"] = url
                return redirect("recruiting:job-email")
        else:
            context["preview_count"] = len(job_email.recipients(chosen, mode))
            context["preview_html"] = job_email.render(chosen)
            context["states"] = sorted({c["state"] for c in chosen if c["state"]})
            context["missing_state"] = [c["title"] for c in chosen if not c["state"]]
    context["last_draft"] = request.session.get("job_email_last_draft")
    return page(request, "recruiting/job_email.html", page_title="Job email", **context)
