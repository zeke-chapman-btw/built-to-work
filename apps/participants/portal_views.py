"""A distinct participant boundary; never infer the target person from a URL or POST."""
from functools import wraps
from pathlib import Path
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import ValidationError, PermissionDenied
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST, require_http_methods
from django.views.decorators.cache import never_cache
from apps.events.models import EventRegistration, QrTicket
from .models import (ParticipantCareerProfile, ParticipantDocument, ParticipantDocumentAudit,
                     PortalInvitation, ParticipantEventInterest, ConsentAcceptance)
from .forms import SetPasswordForm, PasswordResetRequestForm
from .portal_forms import PortalProfileForm, PortalCareerForm, PortalDocumentForm
from .portal_accounts import (read_invitation, activate, throttle, queue_invitation,
                              process_deliveries, active_account)
from .portal_services import (own_account, profile_revision, save_profile, visible_documents,
    document_manageable, upload_document, archive_document, public_events, contract_hash,
    event_contract, previous_event_answers, current_registration, record_interest, register_for_event)
from .identity import identity_members


def participant_view(view=None, *, allow_identity_review=False):
    if view is None:
        return lambda actual:participant_view(actual,allow_identity_review=allow_identity_review)
    @never_cache
    @login_required(login_url='participants:login')
    @wraps(view)
    def secured(request, *args, **kwargs):
        from .portal_preview import participant_context
        with participant_context(request):
            if allow_identity_review:
                from apps.recruiting.jobs import account_for
                request.portal_account = account_for(request.user)
            else:
                request.portal_account = own_account(request.user)
            response = view(request, *args, **kwargs)
        # Keep same-origin form provenance for Django CSRF checks while
        # preventing private portal paths from leaking to other origins.
        response['Referrer-Policy'] = 'same-origin'
        return response
    return secured


@participant_view
@require_GET
def home(request):
    from .portal_home import home_context
    return render(request, 'participants/portal/home.html', {
        'account': request.portal_account, 'section': 'home',
        **home_context(request.user, request.portal_account, preview=bool(getattr(request, 'portal_preview', None)))})


@participant_view
@require_http_methods(['GET', 'POST'])
def profile(request):
    account = request.portal_account
    person = account.participant
    career = ParticipantCareerProfile.objects.filter(participant=person).first() or ParticipantCareerProfile(participant=person)
    revision = profile_revision(person, career)
    from .intake_workspace import workspace_intake_context
    intake_context = workspace_intake_context(request.user, person, identity_members(person.pk), career)
    form = PortalProfileForm(request.POST if request.method == 'POST' else None,
                             instance=person, initial={'revision': revision})
    if getattr(request, 'portal_preview', None):
        for field in ('first_name', 'last_name', 'contact_email', 'contact_phone'):
            form.fields[field].disabled = True
    career_initial = {'career_interests': career.career_interests or intake_context['current_interests']}
    if career.willing_to_travel is None and intake_context['current_travel'] in ['Yes', 'No']:
        career_initial['willing_to_travel'] = intake_context['current_travel'] == 'Yes'
    career_form = PortalCareerForm(request.POST if request.method == 'POST' else None, instance=career, initial=career_initial)
    if request.method == 'POST' and form.is_valid() and career_form.is_valid():
        try:
            fields = set(form.Meta.fields) | set(career_form.Meta.fields)
            values = {key: form.cleaned_data[key] if key in form.Meta.fields else career_form.cleaned_data[key] for key in fields}
            save_profile(request.user, values, form.cleaned_data['revision'])
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, 'Your profile is up to date.')
            return redirect('participants:profile')
    documents = list(visible_documents(account.participant))
    for document in documents:
        document.can_manage = document_manageable(document, request.user)
    from .models import ParticipantQualification
    qualifications = ParticipantQualification.objects.filter(participant_id__in=identity_members(account.participant_id), is_active=True).select_related('catalog_entry').prefetch_related(
        'verification_records__evidence_document', 'verification_records__document', 'verification_records__reviewer', 'document_links')
    # Reuse evidence-aware status. Only a rejection reason is shown to the participant;
    # reviewer identity and other internal notes stay private.
    from .verification_services import qualification_verification_summary
    for qualification in qualifications:
        qualification._workspace_verifications = list(qualification.verification_records.all())
        summary = qualification_verification_summary(qualification)
        qualification.portal_status = summary['label']
        qualification.portal_rejection_reason = summary.get('reason', '') if summary.get('status') == 'rejected' else ''
    from .portal_profile_services import profile_sections
    sections = profile_sections(request.user, person, qualifications)
    from .portal_assessments import profile_assessment_results, profile_identity
    assessment_context = profile_assessment_results(request.user, request.GET.get('assessment_page', 1))
    identity_context = profile_identity(person, sections['work_entries'], intake_context['current_interests'])
    return render(request, 'participants/portal/profile.html', {'account': account, 'form': form,
        'career_form': career_form, 'documents': documents, 'qualifications': qualifications, 'section': 'profile',
        'intake_rows': intake_context['intake_profile_rows'], 'hands_on_entries': intake_context['hands_on_entries'],
        'career': career, 'current_interests': intake_context['current_interests'], 'current_travel': intake_context['current_travel'], **sections, **assessment_context, **identity_context})


@participant_view
@require_http_methods(['GET', 'POST'])
def document_upload(request):
    form = PortalDocumentForm(request.POST if request.method == 'POST' else None, request.FILES or None)
    if getattr(request, 'portal_preview', None):
        form.fields['file'].help_text = 'Upload a synthetic test file only. PDF, PNG or JPEG, up to 20 MB.'
    if request.method == 'POST' and form.is_valid():
        try:
            upload_document(request.user, form)
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, 'File uploaded. Authorized BTW staff can review it.')
            return redirect('participants:profile')
    return render(request, 'participants/portal/profile_editor.html', {'title': 'Add a supporting document', 'form': form,
        'multipart': True, 'section': 'profile', 'submit_label': 'Upload document',
        'intro': 'Upload a resume, certificate, license or another supporting file.',
        'cancel_url': '/participants/profile/#documents'})


@participant_view
@require_POST
def document_archive(request, document_uuid):
    try:
        archive_document(request.user, document_uuid)
    except ParticipantDocument.DoesNotExist:
        raise Http404
    messages.success(request, 'File archived. Its history is retained for BTW staff.')
    return redirect('participants:profile')


@participant_view
@require_GET
def document_download(request, document_uuid):
    document = get_object_or_404(visible_documents(request.portal_account.participant), uuid=document_uuid)
    try:
        handle = document.file.open('rb')
    except (OSError, ValueError):
        raise Http404('This file is temporarily unavailable. Please contact BTW.')
    ParticipantDocumentAudit.objects.create(document=document, actor=request.user, action='downloaded', reason='Participant self-service download')
    response = FileResponse(handle, as_attachment=True, filename=Path(document.original_filename).name,
                            content_type='application/octet-stream')
    response['Content-Security-Policy'] = "sandbox; default-src 'none'"
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@never_cache
@require_http_methods(['GET', 'POST'])
def activate_account(request, token):
    from .portal_preview import block_account_changes
    block_account_changes(request)
    invitation = read_invitation(token)
    if not invitation:
        return render(request, 'participants/portal/message.html', {'title': 'Let’s get you a fresh link',
            'message': 'This invitation is expired, already used, or needs staff review. Request a new link below.',
            'recovery': True}, status=400)
    form = SetPasswordForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        if not throttle('activation', invitation.pk, limit=10):
            form.add_error(None, 'Please wait 15 minutes before trying again.')
        else:
            try:
                activate(token, form.cleaned_data['password1'])
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                messages.success(request, 'Your participant portal is ready. Sign in to get started.')
                return redirect('participants:login')
    response = render(request, 'participants/portal/form.html', {'title': 'Your next opportunity starts here',
        'intro': 'Set a password to access your existing Built to Work profile.', 'form': form,
        'submit_label': 'Activate my portal'})
    response['Referrer-Policy'] = 'same-origin'
    return response


@never_cache
@require_http_methods(['GET', 'POST'])
def recover_invitation(request):
    from .portal_preview import block_account_changes
    block_account_changes(request)
    form = PasswordResetRequestForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        email = form.cleaned_data['email'].strip().lower()
        if throttle('invite-recovery', email, limit=3) and throttle('invite-ip', request.META.get('REMOTE_ADDR', ''), limit=12):
            # No contact-based creation or claiming here: only resend an already intake-bound invitation.
            invitation = PortalInvitation.objects.select_related('participant').filter(email__iexact=email, activated_at__isnull=True).first()
            if invitation:
                queue_invitation(invitation.participant, resend=True)
            else:
                from .models import Participant
                candidates = Participant.objects.filter(contact_email__iexact=email, kind='person', archived_at__isnull=True)
                if candidates.count() == 1:
                    queue_invitation(candidates.get(), resend=True)
        return render(request, 'participants/portal/public_message.html', {'page_title': 'Request received',
            'message': "If we have your email on file, we've sent you a new sign-up link. Already set up your account? Reset your password instead. Need help? Contact the BTW team."})
    return render(request, 'participants/portal/public_form.html', {'page_title': 'Need a sign-up link?', 'form': form,
        'intro': "Enter the email you used when you signed up with BTW and we'll send you a link to set up your account.", 'submit_label': 'Send me a link',
        'back_label': 'Already set up your account? Sign in'})


@participant_view
@require_GET
def events(request):
    items = list(public_events())
    for event in items:
        event.my_registration = current_registration(request.portal_account.participant, event)
        event.interested = ParticipantEventInterest.objects.filter(participant=request.portal_account.participant, event=event).exists()
    return render(request, 'participants/portal/events.html', {'events': items, 'section': 'events'})


@participant_view(allow_identity_review=True)
@require_GET
def jobs(request):
    from apps.recruiting.job_views import directory_content
    return directory_content(request)


class EventForm(forms.Form):
    contract = forms.CharField(widget=forms.HiddenInput)
    def __init__(self, *args, person, event, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial['contract'] = signing.dumps({'event': str(event.pk), 'person': person.pk,
            'hash': contract_hash(event)}, salt='portal.event.v1')
        prior = previous_event_answers(person, event)
        if event.group_mode != 'disabled':
            self.fields['group'] = forms.ChoiceField(label=event.group_label,
                required=event.group_mode == 'required', choices=[('', 'Choose a group')] +
                [(str(g.pk), g.name) for g in event.groups.filter(is_active=True)])
        for q in event_contract(event)['questions']:
            if prior.get(q['key'], {}).get('answer'):
                continue
            if q['field_type'] in ['single_choice', 'yes_no']:
                options = [{'value': 'yes', 'label': 'Yes'}, {'value': 'no', 'label': 'No'}] if q['field_type'] == 'yes_no' else q['options']
                choices = [('', 'Choose an answer')] + [(str(o.get('value', '')), str(o.get('label', ''))) if isinstance(o, dict) else (str(o), str(o)) for o in options]
                field = forms.ChoiceField(choices=choices, label=q['label'], required=q['is_required'])
            else:
                field = forms.CharField(label=q['label'], required=q['is_required'],
                    max_length=3000 if q['field_type'] == 'long_text' else 500,
                    widget=forms.Textarea(attrs={'rows': 3}) if q['field_type'] == 'long_text' else forms.TextInput)
            self.fields['q_' + q['key']] = field
        self.needs_consent = not ConsentAcceptance.objects.filter(participant_id__in=identity_members(person.pk),
            submission__event=event, document=event.public_consent_document, submission__status='submitted').exists()
        if self.needs_consent:
            self.fields['consent'] = forms.BooleanField(label='I have read and agree to the event consent shown below.')


@participant_view
@require_http_methods(['GET', 'POST'])
def event_detail(request, event_id):
    event = get_object_or_404(public_events(), pk=event_id)
    person = request.portal_account.participant
    if request.method == 'POST' and request.POST.get('action') == 'interest':
        record_interest(request.user, event)
        messages.success(request, 'Interest recorded. Complete the event requirements below to confirm registration.')
        return redirect('participants:portal-event', event_id=event.pk)
    registration = current_registration(person, event)
    form = EventForm(request.POST if request.method == 'POST' else None, person=person, event=event)
    if request.method == 'POST' and form.is_valid():
        try:
            stamp = signing.loads(form.cleaned_data['contract'], salt='portal.event.v1', max_age=3600)
            if stamp['event'] != str(event.pk) or stamp['person'] != person.pk:
                raise ValidationError('Reload the event before registering.')
            registration, _ = register_for_event(request.user, event, form.cleaned_data, stamp['hash'])
        except (signing.BadSignature, KeyError, ValidationError) as exc:
            form.add_error(None, exc if isinstance(exc, ValidationError) else 'This form expired. Reload it to continue.')
        else:
            messages.success(request, 'Registration confirmed. Your event ticket is ready.')
            return redirect('participants:portal-activity')
    doc = event.public_consent_document
    legal_ready = bool(doc and doc.is_approved and doc.body.strip() and (not doc.effective_at or doc.effective_at <= timezone.now()))
    return render(request, 'participants/portal/event.html', {'event': event, 'form': form,
        'registration': registration, 'consent_document': doc if legal_ready else None,
        'registration_available': event.public_registration_status == 'open' and event.registration_is_open and legal_ready,
        'section': 'events'})


@participant_view
@require_GET
def activity(request):
    person = request.portal_account.participant
    registrations = list(EventRegistration.objects.filter(participant_id__in=identity_members(person.pk)).select_related('event').order_by('-event__start_at'))
    visible_event_ids = set(public_events().values_list('pk', flat=True))
    for registration in registrations:
        registration.event_detail_available = registration.event_id in visible_event_ids
        registration.portal_ticket = registration.tickets.filter(is_current=True, revoked_at__isnull=True,
            expires_at__gte=timezone.now()).first() if registration.status == 'active' else None
        registration.is_past = registration.event.end_at < timezone.now()
    confirmed_ids = {r.event_id for r in registrations if r.status == 'active'}
    interests = ParticipantEventInterest.objects.filter(participant=person).exclude(event_id__in=confirmed_ids).select_related('event')
    from apps.event_reports.activity import activity_sources
    sources = activity_sources()
    sessions = sources['sessions'].filter(participant_id__in=identity_members(person.pk)).select_related('event').order_by('-started_at')[:100]
    return render(request, 'participants/portal/activity.html', {'registrations': registrations, 'interests': interests,
        'recorded_sessions': sessions, 'section': 'activity'})


@participant_view
@require_GET
def ticket(request, ticket_id):
    owned = QrTicket.objects.filter(registration__participant_id__in=identity_members(request.portal_account.participant_id),
        registration__status='active', is_current=True, revoked_at__isnull=True, expires_at__gte=timezone.now())
    qr = get_object_or_404(owned.select_related('registration__participant', 'registration__event'), pk=ticket_id)
    if request.GET.get('page') == '1':
        return render(request, 'participants/portal/ticket_page.html', {'section': 'activity', 'ticket': qr,
            'event': qr.registration.event, 'preview': bool(getattr(request, 'portal_preview', None))})
    if getattr(request, 'portal_preview', None) and request.GET.get('image') != '1':
        return render(request, 'participants/portal/preview_ticket.html', {'section':'activity'})
    from apps.events.ticket_renderer import ticket_phone_png_bytes
    response = HttpResponse(ticket_phone_png_bytes(qr), content_type='image/png')
    response['Content-Disposition'] = 'inline; filename="built-to-work-ticket.png"'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@participant_view
@require_http_methods(['GET', 'POST'])
def account(request):
    from apps.messaging import marketing
    from apps.messaging.models import MARKETING_WORDING, MarketingConsent
    person = request.portal_account.participant
    if request.method == 'POST' and request.POST.get('marketing') in ('on', 'off'):
        if getattr(request, 'portal_preview', None):
            messages.info(request, "Preview doesn't change anyone's email choices.")
        else:
            turn_on = request.POST['marketing'] == 'on'
            marketing.set_status(participant=person, status='on' if turn_on else 'off',
                source=MarketingConsent.Source.PORTAL, wording=MARKETING_WORDING if turn_on else '',
                note='Changed by the participant on their Account page.')
            messages.success(request, "You'll get job and event news by email." if turn_on else
                             "You won't get job and event news by email anymore.")
        return redirect('participants:portal-account')
    return render(request, 'participants/portal/account.html', {'account': request.portal_account, 'section': 'account',
        'marketing': marketing.current(person), 'marketing_wording': MARKETING_WORDING})


@never_cache
@login_required(login_url='admin:login')
@require_http_methods(['GET', 'POST'])
def staff_invitations(request):
    if not (request.user.is_active and request.user.is_staff and request.user.has_perms([
            'participants.view_participant', 'participants.manage_portal_invitations'])):
        raise PermissionDenied
    if request.method == 'POST':
        from .models import Participant
        if request.POST.get('participant'):
            person = get_object_or_404(Participant, pk=request.POST['participant'], kind='person', archived_at__isnull=True)
        else:
            invitation = get_object_or_404(PortalInvitation.objects.select_related('participant'), pk=request.POST.get('invitation'))
            person = invitation.participant
        queued = queue_invitation(person, actor=request.user, resend=True)
        messages.success(request, 'An eligible resend is queued. Delivery status below shows configuration or review holds.' if queued else 'No invitation sent. Check identity, communication preference, or existing account.')
        return redirect('participants:portal-invitations')
    from apps.internal_ui.people_editors import people_render
    from .models import Participant
    selected = Participant.objects.filter(pk=request.GET.get('participant')).first() if request.GET.get('participant', '').isdigit() else None
    return people_render(request, 'participants/portal/staff_invitations.html', {
        'invitations': PortalInvitation.objects.select_related('participant').prefetch_related('deliveries').order_by('-created_at')[:200],
        'selected': selected, 'page_title': 'Participant portal invitations'})


@participant_view
@require_http_methods(['GET'])
def help_page(request, slug=''):
    """Help: short how-to guides for participants."""
    from django.urls import reverse
    from apps.training.access import guides_for
    from apps.training.models import Guide, GuideProgress
    guides = guides_for({'participant'})
    if slug:
        guide = next((g for g in guides if g.slug == slug), None)
        if guide is None:
            raise Http404
        done = GuideProgress.objects.filter(user=request.user, guide=guide).first() if not getattr(request, 'portal_preview', None) else None
        return render(request, 'participants/portal/help.html', {'guide': guide, 'steps': guide.steps.all(), 'done': done,
            'steps_url': reverse('training:steps', args=[guide.slug]), 'done_url': reverse('training:done', args=[guide.slug]),
            'portal': 'participant', 'section': 'help', 'title': guide.title})
    from apps.training.views import portal_sections
    return render(request, 'participants/portal/help.html', {'guides': guides, 'section': 'help', 'title': 'Help',
                                                             'handbook_sections': portal_sections('participant')})


def welcome_link(request, token):
    """The set-up link from a thank-you email (good for 30 days): opens a fresh set-up page."""
    from django.shortcuts import redirect
    from .portal_accounts import invite_token, read_welcome
    invitation, state = read_welcome(token)
    if state == 'active':
        return redirect('participants:portal-home')
    if invitation is None:
        return redirect('participants:portal-recover')
    return redirect('participants:portal-activate', token=invite_token(invitation))
