"""Settings → Connections → Mailchimp → Job email / Event email.

Pick jobs or events in the app, preview the email and who'd get it, then make a Mailchimp
draft. Nothing is sent from the app; staff press Send in Mailchimp.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.accounts.roles import manager
from . import event_email, job_email, mailchimp, newsletter_email

KINDS = {
    "report": {
        "module": newsletter_email, "title": "Monthly report", "noun": "event", "nouns": "events for the Upcoming events section",
        "default_mode": "all",
        "subject": "The Monthly Report: what's coming up at Built to Work",
        "preview": "Upcoming events, a new hire, and one quick way to make your profile stronger.",
        "pick_note": "The next few upcoming events are ticked for you. They fill the Upcoming events section. "
                     "Finish the event highlight, profile tip, news and Hired spotlight in Mailchimp before sending.",
        "empty": "No upcoming events right now. The draft will leave the Upcoming events section out.",
        "who_note": "Goes to everyone who said yes to email news.",
        "allow_none": True,
    },
    "jobs": {
        "module": job_email, "title": "Job email", "noun": "job", "nouns": "jobs", "default_mode": "match",
        "subject": "👷 New jobs this month that fit your skills",
        "preview": "Openings near you, with pay. Tap View job to see the details.",
        "pick_note": "Open jobs that are published to participants. Cards use each job's published details only, never the employer's name.",
        "empty": "No jobs are published right now. Publish a job from its position in Recruiting first.",
        "who_note": "Only people who said yes to email news. States come from each job's location.",
    },
    "events": {
        "module": event_email, "title": "Event announcement", "noun": "event", "nouns": "events", "default_mode": event_email.DEFAULT_MODE,
        "subject": "📍 Built to Work is coming to you",
        "preview": "Try the simulators, meet employers, and sign up free.",
        "pick_note": "Upcoming events. The button says Sign up when the event's public sign-up is open, and Learn more when it isn't.",
        "empty": "No upcoming events right now.",
        "who_note": "Only people who said yes to email news. Distance is measured from the event to each person's city "
                    "(as the crow flies). People already signed up for every event you pick are left out.",
    },
}


def _allowed(user):
    return user.is_active and user.is_staff and (user.is_superuser or manager(user))


def _cards(kind, request):
    if kind == "jobs":
        return [job_email.card(item, request) for item in job_email.open_jobs()]
    return [event_email.card(item, request) for item in event_email.upcoming_events()]


@login_required(login_url="/admin/login/")
@require_http_methods(["GET", "POST"])
def mailchimp_email(request, kind):
    if kind not in KINDS:
        raise PermissionDenied
    if not _allowed(request.user):
        raise PermissionDenied("Mailchimp emails are made by administrators and managers.")
    spec = KINDS[kind]
    module = spec["module"]
    cards = {c["id"]: c for c in _cards(kind, request)}
    if request.method == "POST":
        picked = request.POST.getlist("items")
    elif kind == "report":
        picked = [i for i, c in cards.items() if not c.get("internal")][:newsletter_email.SUGGESTED]
    else:
        picked = []
    mode = request.POST.get("mode", spec["default_mode"])
    subject = (request.POST.get("subject") or spec["subject"]).strip()
    preview_text = (request.POST.get("preview_text") or spec["preview"]).strip()
    chosen = [cards[i] for i in picked if i in cards]
    here = reverse("messaging:mailchimp-email", args=[kind])
    context = {"kind": kind, "spec": spec, "cards": list(cards.values()), "picked": set(picked), "mode": mode,
               "modes": module.MODES, "subject": subject, "preview_text": preview_text,
               "connected": mailchimp.connected(), "back": reverse("messaging:connections") + "#mailchimp"}
    if request.method == "POST":
        if not chosen and not spec.get("allow_none"):
            messages.error(request, f"Choose at least one {spec['noun']}.")
        elif mode not in module.MODES:
            messages.error(request, "Choose who gets it.")
        elif request.POST.get("step") == "create":
            try:
                url, count = module.create_draft(actor=request.user, cards=chosen, mode=mode,
                                                 subject=subject, preview_text=preview_text)
            except mailchimp.MailchimpError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, f"Draft made in Mailchimp for {count} {'person' if count == 1 else 'people'}. "
                                          "Nothing has been sent. Open it in Mailchimp to check it and press Send.")
                request.session[f"mailchimp_last_{kind}_draft"] = url
                return redirect(here)
        else:
            report = {}
            context["preview_count"] = len(module.recipients(chosen, mode, report=report)) if kind == "events" \
                else len(module.recipients(chosen, mode))
            context["unplaced"] = report.get("unplaced", 0)
            context["unplaced_events"] = report.get("unplaced_events", [])
            context["preview_html"] = module.render(chosen)
            context["states"] = sorted({c["state"] for c in chosen if c["state"]})
            if kind != "report":
                context["missing_state"] = [c.get("title") or c.get("name") for c in chosen if not c["state"]]
    context["last_draft"] = request.session.get(f"mailchimp_last_{kind}_draft")
    return render(request, "messaging/mailchimp_email.html", context)
