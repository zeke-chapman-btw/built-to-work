"""Staff changes to marketing email consent, Mailchimp setup and its webhook."""
import hmac

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse, HttpResponseNotFound
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST

from apps.internal_ui.record_editors import editor_response, editor_success, local_return
from apps.participants.models import Participant

from . import mailchimp, marketing
from .connections import _admin
from .models import MARKETING_WORDING, MarketingConsent


class ConsentForm(forms.Form):
    status = forms.ChoiceField(label="Marketing email", widget=forms.RadioSelect,
                               choices=[("on", "On — they agreed to job and event news by email"), ("off", "Off")])
    note = forms.CharField(label="How did they agree, or why is it changing?", max_length=300, required=False,
                           help_text="Required when turning it on, for example “Paper sign-up form at the Augusta event, Nov 12”.")

    def clean(self):
        data = super().clean()
        if data.get("status") == "on" and not (data.get("note") or "").strip():
            self.add_error("note", "Say how they agreed, so there's a record.")
        return data


def _can_edit(user, participant):
    if not (user.is_active and user.is_staff):
        return False
    return user.has_perm("participants.change_participant") or user.has_perm("participants.add_participantnote")


@login_required(login_url="/admin/login/")
@require_http_methods(["GET", "POST"])
def edit_consent(request, participant_id):
    participant = get_object_or_404(Participant, pk=participant_id, archived_at__isnull=True)
    if not _can_edit(request.user, participant):
        raise PermissionDenied
    profile = reverse("participants:staff-profile", args=[participant.pk])
    back = request.POST.get("return_to") or request.GET.get("return_to") or profile
    back = back if back.startswith(profile) else profile
    row = marketing.current(participant)
    form = ConsentForm(request.POST or None, initial={"status": "on" if row and row.status == "on" else "off"})
    if request.method == "POST" and form.is_valid():
        status = form.cleaned_data["status"]
        marketing.set_status(participant=participant, status=status, source=MarketingConsent.Source.STAFF,
                             actor=request.user, note=form.cleaned_data["note"],
                             wording=MARKETING_WORDING if status == "on" else "")
        messages.success(request, "Marketing email turned " + ("on." if status == "on" else "off."))
        return editor_success(request, back)
    return editor_response(request, template="messaging/connection_edit_page.html", panel="messaging/consent_panel.html", context={
        "form": form, "page_title": "Marketing email", "save_label": "Save", "back": back,
        "editor_context": f"{participant.first_name} {participant.last_name} · {participant.contact_email or 'no email on file'}",
        "fields_template": "messaging/consent_fields.html", "row": row, "history": marketing.history(participant),
        "wording": MARKETING_WORDING})


class MailchimpKeyForm(forms.Form):
    api_key = forms.CharField(label="Mailchimp API key", max_length=200, widget=forms.PasswordInput(render_value=False),
                              help_text="In Mailchimp: Profile → Extras → API keys → Create a key.")


class MailchimpAudienceForm(forms.Form):
    audience_id = forms.ChoiceField(label="Audience to use", widget=forms.RadioSelect)


@login_required(login_url="/admin/login/")
@require_http_methods(["GET", "POST"])
def mailchimp_setup(request):
    _admin(request)
    home = reverse("messaging:connections") + "#mailchimp"
    pending = request.session.get("btw_mailchimp_key", "")
    if request.method == "POST" and request.POST.get("step") == "audience" and pending:
        from . import crypto
        api_key = crypto.decrypt(pending, "mailchimp-pending")
        try:
            options = mailchimp.audiences(api_key)
        except mailchimp.MailchimpError as exc:
            options = []
            messages.error(request, str(exc))
        form = MailchimpAudienceForm(request.POST)
        form.fields["audience_id"].choices = [(i, f"{n} ({c} contacts)") for i, n, c in options]
        if form.is_valid():
            try:
                mailchimp.connect(api_key=api_key, audience_id=form.cleaned_data["audience_id"], actor=request.user, request=request)
            except mailchimp.MailchimpError as exc:
                form.add_error(None, str(exc))
            else:
                request.session.pop("btw_mailchimp_key", None)
                messages.success(request, "Mailchimp connected. People with marketing email On will sync within a few minutes.")
                return editor_success(request, home)
        return editor_response(request, template="messaging/connection_edit_page.html", panel="messaging/connection_edit_panel.html",
            context={"form": form, "page_title": "Choose the Mailchimp audience", "save_label": "Connect", "back": home,
                     "editor_context": "People who said yes to marketing email will be added here.",
                     "fields_template": "messaging/audience_fields.html"})
    if request.method == "GET" and request.GET.get("step") == "audience" and pending:
        from . import crypto
        try:
            options = mailchimp.audiences(crypto.decrypt(pending, "mailchimp-pending"))
        except mailchimp.MailchimpError as exc:
            options = []
            messages.error(request, str(exc))
        if options:
            audience = MailchimpAudienceForm(initial={"audience_id": options[0][0]})
            audience.fields["audience_id"].choices = [(i, f"{n} ({c} contacts)") for i, n, c in options]
            return editor_response(request, template="messaging/connection_edit_page.html",
                panel="messaging/connection_edit_panel.html", context={
                    "form": audience, "page_title": "Choose the Mailchimp audience", "save_label": "Connect",
                    "back": home, "editor_context": "People who said yes to marketing email will be added here.",
                    "fields_template": "messaging/audience_fields.html"})
    form = MailchimpKeyForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        api_key = form.cleaned_data["api_key"].strip()
        try:
            options = mailchimp.audiences(api_key)
        except mailchimp.MailchimpError as exc:
            form.add_error("api_key", str(exc))
        else:
            if not options:
                form.add_error("api_key", "That account has no audiences yet. Create one in Mailchimp first.")
            else:
                from . import crypto
                request.session["btw_mailchimp_key"] = crypto.encrypt(api_key, "mailchimp-pending")
                step_url = reverse("messaging:mailchimp-setup") + "?step=audience"
                if request.headers.get("X-BTW-Editor") == "1":
                    from django.http import JsonResponse
                    response = JsonResponse({"next": step_url})
                    response["X-BTW-Editor"] = "1"
                    response["Cache-Control"] = "no-store"
                    return response
                return redirect(step_url)
    return editor_response(request, template="messaging/connection_edit_page.html", panel="messaging/connection_edit_panel.html",
        context={"form": form, "page_title": "Connect Mailchimp", "save_label": "Next", "back": home,
                 "editor_context": "The key is stored encrypted and never shown again.",
                 "fields_template": "internal/ui/form_fields.html"})


@login_required(login_url="/admin/login/")
@require_POST
def mailchimp_sync_now(request):
    _admin(request)
    if request.POST.get("full") == "1":
        mailchimp.mark_all_for_sync()
    try:
        done = mailchimp.sync_pending(limit=500)
    except mailchimp.MailchimpError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Synced {done} contact(s) with Mailchimp.")
    return redirect(reverse("messaging:connections") + "#mailchimp")


@login_required(login_url="/admin/login/")
@require_POST
def mailchimp_disconnect(request):
    _admin(request)
    from . import store
    store.save(key="mailchimp", values={}, actor=request.user, new_secret="")
    messages.success(request, "Mailchimp disconnected. Nothing more will sync. Contacts already in Mailchimp stay there.")
    return redirect(reverse("messaging:connections") + "#mailchimp")


@csrf_exempt
@require_http_methods(["GET", "POST"])
def mailchimp_webhook(request, secret):
    row = mailchimp.settings_row()
    expected = (row.values.get("webhook_secret") if row else "") or ""
    if not expected or not hmac.compare_digest(expected, secret):
        return HttpResponseNotFound()
    if request.method == "GET":
        return HttpResponse("ok")  # Mailchimp checks the address before saving the webhook.
    mailchimp.handle_webhook(request.POST)
    return HttpResponse("ok")


@login_required(login_url="/admin/login/")
@require_POST
def bounce_clear(request, participant_id):
    """Staff say a bounced address is fixed (or worth trying again)."""
    from apps.crm import access as crm_access
    from apps.participants.models import Participant
    from .bounces import clear
    participant = get_object_or_404(Participant, pk=participant_id)
    user = crm_access.internal_context(request.user, participant=participant, write=True)
    clear(participant.contact_email, user)
    messages.success(request, "Automatic emails to this address will be sent again.")
    return redirect(reverse("participants:staff-profile", args=[participant.pk]))


# ---- Stay-in-touch email ------------------------------------------------------------------------

class StayInTouchForm(forms.Form):
    subject = forms.CharField(label="Subject", max_length=150)
    body = forms.CharField(label="Email", widget=forms.Textarea(attrs={"rows": 14}),
                           help_text="{first_name} becomes their first name. {event} becomes the event we met them at, like “at Talladega in April 2026” "
                                     "(or “at one of our events” if we don't know). {link} becomes their personal link. "
                                     "Why they're getting it is added at the bottom, and the company signature (with our address) under that.")
    per_day = forms.IntegerField(label="Send at most this many per day", min_value=1, max_value=2000)


@login_required(login_url="/admin/login/")
@require_http_methods(["GET", "POST"])
def stay_in_touch_admin(request):
    from . import stay_in_touch as sit
    _admin(request)
    here = reverse("messaging:stay-in-touch-admin")
    values = sit.config()
    form = StayInTouchForm(initial={k: values[k] for k in ("subject", "body", "per_day")})
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "save":
            form = StayInTouchForm(request.POST)
            if form.is_valid():
                sit.save_config(request.user, **form.cleaned_data)
                messages.success(request, "Saved. Nothing has been sent.")
                return redirect(here)
        elif action == "test":
            address = (request.user.email or "").strip()
            if not address:
                messages.error(request, "Your staff account has no email address to send the test to.")
            else:
                try:
                    sit.send_test(address, base=request.build_absolute_uri("/"))
                    messages.success(request, f"Test sent to {address}. Only you got it.")
                except Exception as exc:
                    messages.error(request, f"The test couldn't be sent: {exc}")
            return redirect(here)
        elif action == "start" and values["state"] in ("draft", "done"):
            if request.POST.get("confirm") != "yes":
                messages.error(request, "Tick the box to confirm before starting.")
            else:
                count = sit.start(request.user, values["per_day"])
                messages.success(request, f"Started. {count} emails are queued and will go out up to {values['per_day']} a day.")
            return redirect(here)
        elif action == "pause" and values["state"] == "sending":
            sit.pause(request.user)
            messages.success(request, "Paused. No more emails will go out until you resume.")
            return redirect(here)
        elif action == "resume" and values["state"] == "paused":
            sit.resume(request.user)
            messages.success(request, "Resumed.")
            return redirect(here)
    subject, body = sit.compose("Jordan", "https://app.builttoworkusa.com/messaging/stay-in-touch/…", values, "at Talladega in April 2026")
    from . import signatures, store
    return render(request, "messaging/stay_in_touch_admin.html", {
        "form": form, "values": values, "stats": sit.stats(), "preview_subject": subject, "preview_body": body,
        "sending_on": store.automatic_sending_enabled(), "signature_html": signatures.company(), "email_ready": bool(store.email_settings().get("source")),
        "back": reverse("messaging:automations"),
    })


def _stay_page(request, ask, *, preview=False):
    from . import stay_in_touch as sit
    saved, account_url = False, ""
    if request.method == "POST" and not preview:
        choice = request.POST.get("choice")
        if choice not in ("email", "text", "both", "none"):
            return _stay_render(request, ask, preview, missing=True)
        sit.record_answer(ask, wants_email=choice in ("email", "both"), wants_texts=choice in ("text", "both"))
        saved = True
        account_url = sit.account_after_answer(ask)
    elif request.method == "POST":
        if request.POST.get("choice") not in ("email", "text", "both", "none"):
            return _stay_render(request, ask, preview, missing=True)
        saved = True
        account_url = "#preview"
    return _stay_render(request, ask, preview, saved=saved, account_url=account_url)


def _stay_render(request, ask, preview, saved=False, missing=False, account_url=""):
    from .models import TEXT_MARKETING_WORDING
    choice = request.POST.get("choice", "")
    person = ask.participant if ask else None
    return render(request, "messaging/stay_in_touch_page.html", {"missing": missing, "account_url": account_url,
        "name": ((person.preferred_name or person.first_name).strip().title() if person else "") or "there",
        "ask": ask, "saved": saved, "preview": preview, "has_phone": preview or bool(ask and Participant.objects.filter(contact_email__iexact=ask.address).exclude(contact_phone="").exists()),
        "email_wording": MARKETING_WORDING, "text_wording": TEXT_MARKETING_WORDING,
        "answer": {"email": choice in ("email", "both"), "texts": choice in ("text", "both")} if saved else None,
    })


@require_http_methods(["GET", "POST"])
def stay_in_touch(request, token):
    from . import stay_in_touch as sit
    ask = sit.ask_for(token)
    if ask is None:
        return render(request, "messaging/stay_in_touch_page.html", {"expired": True}, status=404)
    response = _stay_page(request, ask)
    response["Cache-Control"] = "no-store"
    response["X-Robots-Tag"] = "noindex"
    return response


@require_http_methods(["GET", "POST"])
def stay_in_touch_preview(request):
    """What people see from the email link. Saves nothing."""
    return _stay_page(request, None, preview=True)


# ---- Thank-you email after online sign-up --------------------------------------------------------

class SignupThanksForm(forms.Form):
    enabled = forms.BooleanField(label="Send it after every online sign-up", required=False)
    subject = forms.CharField(label="Subject", max_length=150)
    body = forms.CharField(label="Email", widget=forms.Textarea(attrs={"rows": 12}),
                           help_text="{first_name} becomes their first name. {account} becomes the “Set up your account” sentence and link "
                                     "(left out if they can't have an account yet). For a link, put the words in [ ] and the web address in ( ) "
                                     "right after, like [Facebook](https://www.facebook.com/BuiltToWorkUSA/). The company signature is added underneath.")


@login_required(login_url="/admin/login/")
@require_http_methods(["GET", "POST"])
def signup_thanks_admin(request):
    from apps.participants.intake_lifecycle import require_admin
    from . import signatures, signup_thanks as st, store
    require_admin(request.user)
    here = reverse("messaging:signup-thanks-admin")
    values = st.config()
    form = SignupThanksForm(initial={k: values[k] for k in ("enabled", "subject", "body")})
    if request.method == "POST":
        if request.POST.get("action") == "test":
            address = (request.user.email or "").strip()
            try:
                if not address:
                    raise RuntimeError("your staff account has no email address")
                st.send_test(address)
                messages.success(request, f"Test sent to {address}.")
            except Exception as exc:
                messages.error(request, f"The test couldn't be sent: {exc}")
            return redirect(here)
        form = SignupThanksForm(request.POST)
        if form.is_valid():
            st.save_config(request.user, **form.cleaned_data)
            messages.success(request, "Saved. " + ("It now goes out after each online sign-up." if form.cleaned_data["enabled"]
                                                   else "It's off, so nothing is sent."))
            return redirect(here)
    subject, body = st.compose("Jordan", values, "https://app.builttoworkusa.com/participants/portal/welcome/…")
    return render(request, "messaging/signup_thanks_admin.html", {
        "heading": "Thank-you email after online sign-up",
        "about": "Goes to everyone who finishes the sign-up form online (on the website or from a shared link), right after "
                 "they finish. It has their link to set up their account. People who sign up at an event get their ticket, "
                 "then the after-event thank-you email instead. It's about their own sign-up, so it goes out whether or not "
                 "they ticked the news boxes.",
        "example_note": "Example for someone named Jordan.",
        "form": form, "values": values, "stats": st.stats(), "preview_subject": subject, "preview_body": body,
        "preview_html": signatures.body_html(body),
        "signature_html": signatures.company(), "sending_on": store.automatic_sending_enabled(),
        "back": "form" if request.GET.get("from") == "form" else "",
    })


class EventThanksForm(forms.Form):
    enabled = forms.BooleanField(label="Send it the morning after each event", required=False)
    subject = forms.CharField(label="Subject", max_length=150, help_text="{event} becomes the event's name.")
    body = forms.CharField(label="Email", widget=forms.Textarea(attrs={"rows": 12}),
                           help_text="{first_name} becomes their first name and {event} the event's name. {account} becomes the "
                                     "“Set up your account” sentence and link (left out if they can't have an account yet). "
                                     "For a link, put the words in [ ] and the web address in ( ) right after.")


@login_required(login_url="/admin/login/")
@require_http_methods(["GET", "POST"])
def event_thanks_admin(request):
    from apps.participants.intake_lifecycle import require_admin
    from . import event_thanks as et, signatures, store
    require_admin(request.user)
    here = reverse("messaging:event-thanks-admin")
    values = et.config()
    form = EventThanksForm(initial={k: values[k] for k in ("enabled", "subject", "body")})
    if request.method == "POST":
        if request.POST.get("action") == "test":
            address = (request.user.email or "").strip()
            try:
                if not address:
                    raise RuntimeError("your staff account has no email address")
                et.send_test(address)
                messages.success(request, f"Test sent to {address}.")
            except Exception as exc:
                messages.error(request, f"The test couldn't be sent: {exc}")
            return redirect(here)
        form = EventThanksForm(request.POST)
        if form.is_valid():
            et.save_config(request.user, **form.cleaned_data)
            messages.success(request, "Saved. " + ("It goes out at 10 AM the morning after each event." if form.cleaned_data["enabled"]
                                                   else "It's off, so nothing is sent."))
            return redirect(here)
    subject, body = et.compose("Jordan", "Talladega", values, "https://app.builttoworkusa.com/participants/portal/welcome/…")
    return render(request, "messaging/signup_thanks_admin.html", {
        "heading": "Thank-you email after an event",
        "about": "Goes out at 10 AM (event's time zone) the morning after an event ends, to everyone who checked in and has an "
                 "email. It thanks them, names the event and has their link to set up their account. Practice events are left out, "
                 "and it's never sent more than 3 days late, so turning it on won't email people from past events.",
        "example_note": "Example for someone named Jordan at Talladega.",
        "form": form, "values": values, "stats": et.stats(), "preview_subject": subject, "preview_body": body,
        "preview_html": signatures.body_html(body), "signature_html": signatures.company(),
        "sending_on": store.automatic_sending_enabled(), "back": "",
    })


# ---- Finish your sign-up ----------------------------------------------------------------------------

@require_http_methods(["GET", "POST"])
def finish_signup(request, token):
    from . import finish_signup as fs
    session = fs.session_for_token(token)
    if session is None:
        response = render(request, "messaging/finish_signup_page.html", {"missing": True}, status=404)
    elif request.method == "POST":
        return redirect(fs.resume(request, session))
    else:
        answers = session.answers or {}
        name = str(answers.get("preferred_name") or answers.get("first_name") or "").strip().title()
        response = render(request, "messaging/finish_signup_page.html", {"name": name})
    response["Cache-Control"] = "no-store"
    response["X-Robots-Tag"] = "noindex"
    return response


def finish_signup_preview(request):
    return render(request, "messaging/finish_signup_page.html", {"name": "Jordan", "preview": True})


class FinishSignupForm(forms.Form):
    enabled = forms.BooleanField(label="Send it to people who stop partway through the online sign-up", required=False)
    subject = forms.CharField(label="Subject", max_length=150)
    body = forms.CharField(label="Email", widget=forms.Textarea(attrs={"rows": 12}),
                           help_text="{first_name} becomes their first name. Put [Finish my sign-up]({link}) where the button "
                                     "link should go (it's added at the end if you leave it out).")


@login_required(login_url="/admin/login/")
@require_http_methods(["GET", "POST"])
def finish_signup_admin(request):
    from apps.participants.intake_lifecycle import require_admin
    from . import finish_signup as fs, signatures, store
    require_admin(request.user)
    here = reverse("messaging:finish-signup-admin")
    values = fs.config()
    form = FinishSignupForm(initial={k: values[k] for k in ("enabled", "subject", "body")})
    if request.method == "POST":
        if request.POST.get("action") == "test":
            address = (request.user.email or "").strip()
            try:
                if not address:
                    raise RuntimeError("your staff account has no email address")
                fs.send_test(address)
                messages.success(request, f"Test sent to {address}.")
            except Exception as exc:
                messages.error(request, f"The test couldn't be sent: {exc}")
            return redirect(here)
        form = FinishSignupForm(request.POST)
        if form.is_valid():
            fs.save_config(request.user, **form.cleaned_data)
            messages.success(request, "Saved. " + ("It goes out about a day after someone stops partway." if form.cleaned_data["enabled"]
                                                   else "It's off, so nothing is sent."))
            return redirect(here)
    subject, body = fs.compose("Jordan", "https://app.builttoworkusa.com/messaging/finish-signup/…", values)
    stats = fs.stats()
    return render(request, "messaging/signup_thanks_admin.html", {
        "heading": "Finish-your-sign-up email",
        "about": "If someone starts the online sign-up form, fills in the first page (name and email) and stops, they get one "
                 f"email about a day later with a link back to where they left off. Only one per sign-up, never more than 5 days "
                 f"later, and not if they've since finished on another phone or computer. Event sign-ups are left out. "
                 f"So far: {stats['resumed']} came back from it, {stats['finished']} finished.",
        "example_note": "Example for someone named Jordan. The link opens this page:",
        "preview_page": reverse("messaging:finish-signup-preview"),
        "form": form, "values": values, "stats": stats, "preview_subject": subject, "preview_body": body,
        "preview_html": signatures.body_html(body), "signature_html": signatures.company(),
        "sending_on": store.automatic_sending_enabled(), "back": "",
    })


# ---- Event reminder the day before ------------------------------------------------------------------

HOURS = [(h, (f"{h - 12 if h > 12 else h}:00 {'PM' if h >= 12 else 'AM'}")) for h in range(8, 20)]


class EventReminderForm(forms.Form):
    enabled = forms.BooleanField(label="Send it the day before each event", required=False)
    hour = forms.TypedChoiceField(label="Time to send (the event's time zone)", choices=HOURS, coerce=int)
    subject = forms.CharField(label="Email subject", max_length=150, help_text="{event} becomes the event's name.")
    body = forms.CharField(label="Email", widget=forms.Textarea(attrs={"rows": 11}),
                           help_text="{first_name}, {event}, {when} (like “Saturday, Dec 12 at 9:00 AM”), {where} (“ at Waycross, GA”) "
                                     "and {ticket} (the “Open your ticket” link) are filled in.")
    text = forms.CharField(label="Text message", widget=forms.Textarea(attrs={"rows": 3}), max_length=320,
                           help_text="Sent to people who chose their ticket by text. Same fill-ins; {ticket} becomes “Your ticket: link”. "
                                     "Keep “Reply STOP to opt out”.")


@login_required(login_url="/admin/login/")
@require_http_methods(["GET", "POST"])
def event_reminder_admin(request):
    from apps.participants.intake_lifecycle import require_admin
    from . import event_reminder as er, signatures, store
    require_admin(request.user)
    here = reverse("messaging:event-reminder-admin")
    values = er.config()
    form = EventReminderForm(initial={k: values[k] for k in ("enabled", "hour", "subject", "body", "text")})
    if request.method == "POST":
        if request.POST.get("action") == "test":
            address = (request.user.email or "").strip()
            try:
                if not address:
                    raise RuntimeError("your staff account has no email address")
                er.send_test(address)
                messages.success(request, f"Test email sent to {address}.")
            except Exception as exc:
                messages.error(request, f"The test couldn't be sent: {exc}")
            return redirect(here)
        form = EventReminderForm(request.POST)
        if form.is_valid():
            er.save_config(request.user, **form.cleaned_data)
            messages.success(request, "Saved. " + ("Reminders go out the day before each event." if form.cleaned_data["enabled"]
                                                   else "It's off, so nothing is sent."))
            return redirect(here)
    subject, body, text = er.compose("Jordan", "Southeast Georgia Skills Challenge", "Saturday, Dec 12 at 9:00 AM",
                                     " at Waycross, GA", "https://app.builttoworkusa.com/events/ticket/…", values)
    stats = er.stats()
    label = dict(HOURS).get(values["hour"], "4:00 PM")
    return render(request, "messaging/signup_thanks_admin.html", {
        "heading": "Event reminder the day before",
        "about": f"The day before an event, at {label} (event's time zone), everyone signed up for it gets a reminder with "
                 "when, where and their ticket link: by email if they chose their ticket by email, by text if they chose text. "
                 "People who signed up in the last couple of hours, cancelled sign-ups, cancelled events and practice events "
                 f"are left out. So far: {stats['sent']} emails and {stats['texts']} texts.",
        "example_note": "Example for someone named Jordan. The text message reads: “" + text + "”.",
        "form": form, "values": values, "stats": stats, "preview_subject": subject, "preview_body": body,
        "preview_html": signatures.body_html(body), "signature_html": signatures.company(),
        "sending_on": store.automatic_sending_enabled(), "back": "",
    })
