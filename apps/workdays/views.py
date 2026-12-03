from datetime import date
from django import forms
from django.urls import reverse
from zoneinfo import ZoneInfo
from django.contrib import messages
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from apps.core.models import AuditLog
from apps.events.models import Event
from apps.events.services import audit_action
from apps.staffing.models import StaffProfile, AssignmentDay
from apps.staffing.calendar import event_days
from apps.staffing.views import staff_view
from . import services as svc, reports
from .models import StaffRole, CompensationRate, Workday, MileageTrip, EventMileage, ORIGIN
from .forms import CheckinForm, WorkdayForm, RoleForm, RateForm, DistanceForm, TripForm, RevisionForm

def page(request,template,**context):
    from apps.accounts.roles import has_role
    context["can_self_checkin"]=has_role(request.user,"event_staff")
    context.update(can_manage=svc.manager(request.user),can_configure=svc.administrator(request.user))
    query=request.GET.copy();query.pop('page',None);query.pop('export',None);context['pagination_query']=query.urlencode()
    query=request.GET.copy();query.pop('trip_page',None);query.pop('export',None);context['trip_pagination_query']=query.urlencode()
    response=render(request,'workdays/'+template+'.html',context)
    response['Cache-Control']='private, no-store'
    return response

def shown(value):
    return value if value is not None else 'Needs review'

def readonly(request):
    if request.method!='GET':raise PermissionDenied

def form_page(request,title,form,back,event=None,summary=""):
    return page(request,'form',page_title=title,form=form,back=back,event=event,summary=summary)

def history(obj):
    return AuditLog.objects.filter(content_type=ContentType.objects.get_for_model(obj),object_id=str(obj.pk)).select_related('actor')[:100]

@staff_view
def index(request):
    svc.require_manager(request.user);readonly(request)
    q=request.GET.get('q','').strip()[:200]
    from django.db.models import Count,Q as DQ,OuterRef,Subquery,IntegerField,Value
    from django.db.models.functions import Coalesce
    def _count(model,**flt):
        sub=model.objects.filter(event=OuterRef('pk'),**flt).values('event').annotate(n=Count('pk')).values('n')
        return Coalesce(Subquery(sub,output_field=IntegerField()),Value(0))
    events=Event.objects.annotate(wd_total=_count(Workday,is_active=True),
        wd_pending=_count(Workday,is_active=True,approval='pending'),trips_pending=_count(MileageTrip,status='pending'))
    if q:events=events.filter(name__icontains=q)
    show=request.GET.get('show','')
    if show=='review':events=events.filter(DQ(wd_pending__gt=0)|DQ(trips_pending__gt=0))
    elif show=='worked':events=events.filter(wd_total__gt=0)
    tiles={'days':Workday.objects.filter(is_active=True,approval='pending').count(),'trips':MileageTrip.objects.filter(status='pending').count(),
        'events':Workday.objects.filter(is_active=True,approval='pending').values('event').distinct().count()}
    return page(request,'index',page_title='Workdays',events=Paginator(events.order_by('-start_at','pk'),25).get_page(request.GET.get('page')),q=q,show=show,tiles=tiles)

@staff_view
def mine(request):
    readonly(request);staff=svc.person(request.user)
    if not staff:raise PermissionDenied
    days=Workday.objects.filter(staff=staff).select_related('event','role','updated_by')
    from apps.staffing.my_views import my_tabs
    return page(request,'mine',page_title='My stuff',my_tabs=my_tabs(request,'workdays'),days=Paginator(days,40).get_page(request.GET.get('page')))

@staff_view
def checkin(request,event_id):
    from apps.accounts.roles import has_role
    if not has_role(request.user,'event_staff'):raise PermissionDenied
    event=get_object_or_404(Event,pk=event_id);staff=svc.person(request.user)
    if not staff:raise PermissionDenied
    assigned=AssignmentDay.objects.filter(assignment__event=event,assignment__staff=staff,assignment__status='confirmed').order_by('date')
    own=Workday.objects.filter(event=event,staff=staff).select_related('role')
    if not assigned.exists() and not own.exists():raise PermissionDenied
    if event.status=='draft':raise PermissionDenied
    today=timezone.localdate(timezone.now(),ZoneInfo(event.timezone_name))
    already=own.filter(work_date=today,is_active=True).first()
    eligible=assigned.filter(date=today).exists() and today in event_days(event) and event.status not in ('draft','archived','cancelled')
    form=CheckinForm(initial={'work_date':today})
    if request.method=='POST':
        saved,form=svc.checkin(actor=request.user,event_id=event.pk,data=request.POST)
        if saved:
            messages.success(request,'You\'re checked in for today.')
            return redirect('workdays:checkin',event_id=event.pk)
    return page(request,'checkin',page_title='Daily Check-In',event=event,today=today,already=already,eligible=eligible,form=form,assigned_days=assigned,days=own[:100])

@staff_view
def event_roster(request,event_id):
    svc.require_manager(request.user);readonly(request)
    event=get_object_or_404(Event,pk=event_id);calendar=event_days(event)
    try:selected=date.fromisoformat(request.GET.get('date',''))
    except ValueError:selected=timezone.localdate(timezone.now(),ZoneInfo(event.timezone_name))
    if selected not in calendar:selected=calendar[0]
    active=Workday.objects.filter(event=event,work_date=selected,is_active=True)
    recorded=set(active.values_list('staff_id',flat=True))
    assignments=AssignmentDay.objects.filter(assignment__event=event,assignment__status='confirmed',date=selected).select_related('assignment__staff')
    roster=[{'staff':a.assignment.staff,'recorded':a.assignment.staff_id in recorded} for a in assignments]
    days=Workday.objects.filter(event=event,work_date=selected).select_related('staff','role')
    trips=MileageTrip.objects.filter(event=event).select_related('staff','rate','approved_by')
    from collections import Counter
    scheduled=Counter(AssignmentDay.objects.filter(assignment__event=event,assignment__status='confirmed').values_list('date',flat=True))
    checked=Counter(Workday.objects.filter(event=event,is_active=True).values_list('work_date',flat=True))
    day_tabs=[{'date':d,'scheduled':scheduled.get(d,0),'checked':checked.get(d,0)} for d in calendar]
    checked_in=[d for d in days if d.is_active]
    missing=[row for row in roster if not row['recorded']]
    approved=[d for d in checked_in if d.approval=='approved']
    from decimal import Decimal
    day_totals={'pay':sum((d.pay_amount or Decimal('0')) for d in approved),'per_diem':sum((d.per_diem_amount or Decimal('0')) for d in approved),'count':len(checked_in)}
    current=EventMileage.objects.filter(event=event).first()
    if current and current.destination!=svc.destination(event):current=None
    trip_by_staff={t.staff_id:t for t in trips if t.status!='void'}
    for d in days:d.event_trip=trip_by_staff.get(d.staff_id) if d.drove else None
    return page(request,'event',page_title=event.name,mileage=current,estimate=svc.automatic_miles(event),event=event,calendar=calendar,selected=selected,roster=roster,days=days,trips=trips,day_tabs=day_tabs,checked_in=checked_in,missing=missing,day_totals=day_totals,distance=EventMileage.objects.filter(event=event).first(),origin=ORIGIN,totals=reports.totals(Workday.objects.filter(event=event),trips))

@staff_view
def workday_edit(request,event_id=None,record_id=None):
    svc.require_manager(request.user)
    obj=get_object_or_404(Workday,pk=record_id) if record_id else None
    event=get_object_or_404(Event,pk=obj.event_id if obj else event_id)
    with timezone.override(ZoneInfo(event.timezone_name)):
        try:start_day=date.fromisoformat(request.GET.get('date',''))
        except ValueError:start_day=event.local_start_at.date()
        initial={'work_date':start_day,'per_diem':'review','drove':'no'}
        if request.GET.get('staff'):initial['staff']=request.GET.get('staff')
        role=StaffRole.objects.filter(name='Staff',is_active=True).first()
        if role:initial['role']=role.pk
        form=WorkdayForm(record=obj,initial=initial)
        if request.method=='POST':
            saved,form=svc.save_workday(actor=request.user,event_id=event.pk,record_id=record_id,data=request.POST)
            if saved:
                messages.success(request,'Work day saved.')
                from apps.internal_ui.record_editors import editor_success
                if request.headers.get('X-BTW-Editor')=='1':return editor_success(request,reverse('workdays:event',args=[event.pk])+'?date='+saved.work_date.isoformat())
                return redirect('workdays:record',record_id=saved.pk)
        title='Edit work day' if obj else 'Add missed work day'
        if request.headers.get('X-BTW-Editor')=='1':
            return wd_editor(request,title,form,(f'{obj.staff} · {obj.work_date:%a, %b %-d}' if obj else event.name),reverse('workdays:event',args=[event.pk]))
        return form_page(request,title,form,('workdays:event',event.pk),event)

@staff_view
def record(request,record_id):
    readonly(request);obj=get_object_or_404(Workday.objects.select_related('event','staff','role','created_by','updated_by','approved_by'),pk=record_id)
    manage=svc.manager(request.user)
    if not manage and obj.staff_id!=getattr(svc.person(request.user),'pk',None):raise PermissionDenied
    return page(request,'record',page_title='Workday record',record=obj,event=obj.event,history=history(obj) if manage else [])

@staff_view
def record_action(request,record_id,action):
    svc.require_manager(request.user);obj=get_object_or_404(Workday,pk=record_id)
    if action not in ('approve','reopen','void'):raise Http404
    form=RevisionForm(initial={'revision':obj.updated_at.isoformat()})
    if request.method=='POST':
        saved,form=svc.workday_action(actor=request.user,record_id=obj.pk,data=request.POST,action=action)
        if saved:
            messages.success(request,'Workday '+action+' recorded; history retained.')
            return redirect('workdays:record',record_id=obj.pk)
    return form_page(request,action.title()+' workday',form,('workdays:record',obj.pk),obj.event,summary=f'{obj.staff} · {obj.work_date} · {obj.role_name}. Daily pay snapshot: {shown(obj.pay_amount)} USD. Per diem: {obj.per_diem} · {shown(obj.per_diem_amount)} USD. Approval retains these reviewed amounts; correct the record first to refresh configuration.')

@staff_view
def distance_edit(request,event_id):
    svc.require_manager(request.user);event=get_object_or_404(Event,pk=event_id)
    obj=EventMileage.objects.filter(event=event).first()
    form=DistanceForm(initial={'revision':obj.updated_at.isoformat() if obj else 'new','one_way_miles':obj.one_way_miles if obj else None})
    if request.method=='POST':
        saved,form=svc.save_distance(actor=request.user,event_id=event.pk,data=request.POST)
        if saved:
            messages.success(request,'Mileage saved. Trips already approved keep their miles.')
            from apps.internal_ui.record_editors import editor_success
            if request.headers.get('X-BTW-Editor')=='1':return editor_success(request,reverse('workdays:event',args=[event.pk]))
            return redirect('workdays:event',event_id=event.pk)
    est=svc.automatic_miles(event)
    if obj and obj.method=='manager' and obj.destination==svc.destination(event):form.initial['one_way_miles']=obj.one_way_miles
    else:form.initial['one_way_miles']=None
    if est:form.fields['one_way_miles'].help_text=f"Worked out: {est['straight_line']} mi straight line (by {est['based_on']}) + 10% = {est['one_way']} each way, {est['round_trip']} round trip. Leave blank to use this."
    if request.headers.get('X-BTW-Editor')=='1':return wd_editor(request,'Change mileage',form,svc.destination(event),reverse('workdays:event',args=[event.pk]))
    return form_page(request,'Change mileage',form,('workdays:event',event.pk),event,summary=f'From {ORIGIN} to {svc.destination(event)}.')

@staff_view
def trip_edit(request,event_id=None,trip_id=None):
    svc.require_manager(request.user);obj=get_object_or_404(MileageTrip,pk=trip_id) if trip_id else None
    event=get_object_or_404(Event,pk=obj.event_id if obj else event_id)
    form=TripForm(record=obj)
    if request.method=='POST':
        saved,form=svc.save_trip(actor=request.user,event_id=event.pk,data=request.POST,trip_id=trip_id)
        if saved:
            messages.success(request,'Individual mileage trip saved for manager review; no payment was issued.')
            return redirect('workdays:event',event_id=event.pk)
    return form_page(request,'Edit mileage trip' if obj else 'Add individual round trip',form,('workdays:event',event.pk),event)

@staff_view
def trip_action(request,trip_id,action):
    svc.require_manager(request.user);obj=get_object_or_404(MileageTrip.objects.select_related('event','staff'),pk=trip_id)
    if action not in ('verify','approve','reopen','void','history'):raise Http404
    if action=='history':
        readonly(request)
        return page(request,'trip',page_title='Mileage trip history',trip=obj,event=obj.event,history=history(obj))
    form=RevisionForm(initial={'revision':obj.updated_at.isoformat()})
    if request.method=='POST':
        saved,form=svc.trip_action(actor=request.user,trip_id=obj.pk,data=request.POST,action=action)
        if saved:
            messages.success(request,'Mileage '+action+' recorded. Approval records a reimbursement amount; it does not issue payment.')
            return redirect('workdays:event',event_id=obj.event_id)
    return form_page(request,action.title()+' mileage claim',form,('workdays:event',obj.event_id),obj.event,summary=f'{obj.staff} · {obj.get_status_display()}. Round trip: {shown(obj.round_trip_miles)} miles (worked out automatically unless a manager changed it). Approving locks in the miles and the current per-mile rate.')

@staff_view
def settings(request):
    svc.require_admin(request.user);readonly(request)
    today=timezone.localdate()
    from .forms import ROLE_ORDER
    roles=list(StaffRole.objects.order_by('-is_active',*ROLE_ORDER))
    for role in roles:role.current_rate=svc.rate_for('role',today,role)
    rates=CompensationRate.objects.select_related('role','created_by')
    from apps.reporting.results_pay import rates as result_rates
    from apps.reporting.models import RESULT_KINDS
    current=result_rates()
    results=[dict(label=label,amount=current.get(key)) for key,label in RESULT_KINDS]
    return page(request,'settings',page_title='Pay',roles=roles,rates=Paginator(rates,40).get_page(request.GET.get('page')),per_diem=svc.rate_for('per_diem',today),mileage=svc.rate_for('mileage',today),origin=ORIGIN,result_rates=results)

@staff_view
def role_edit(request,role_id=None):
    svc.require_admin(request.user);obj=get_object_or_404(StaffRole,pk=role_id) if role_id else None
    initial={'revision':obj.updated_at.isoformat(),'name':obj.name,'is_active':obj.is_active,'per_diem_eligible':{True:'yes',False:'no',None:'unknown'}[obj.per_diem_eligible]} if obj else {'per_diem_eligible':'unknown'}
    form=RoleForm(initial=initial)
    if request.method=='POST':
        saved,form=svc.save_role(actor=request.user,data=request.POST,role_id=role_id)
        if saved:
            messages.success(request,'Role saved. Days already worked keep their pay.')
            from apps.internal_ui.record_editors import editor_success
            return editor_success(request,reverse('workdays:settings'))
    if request.headers.get('X-BTW-Editor')=='1':return pay_editor(request,'Edit role' if obj else 'Add role',form,obj.name if obj else '')
    return form_page(request,'Edit role' if obj else 'Add role',form,('workdays:settings',None))

@staff_view
def rate_edit(request,kind):
    svc.require_admin(request.user)
    if kind not in ('role','per_diem','mileage'):raise Http404
    role=get_object_or_404(StaffRole,pk=request.GET.get('role')) if kind=='role' else None
    latest=CompensationRate.objects.filter(kind=kind,role=role).order_by('-created_at','-pk').first()
    initial={'kind':kind,'role':role,'effective_from':timezone.localdate(),'revision':latest.updated_at.isoformat() if latest else 'new'}
    form=RateForm(initial=initial)
    if request.method=='POST':
        data=request.POST.copy();data['kind']=kind;data['role']=str(role.pk) if role else ''
        saved,form=svc.save_rate(actor=request.user,data=data)
        if saved:
            messages.success(request,'New rate saved. Days already approved keep their old rate.')
            from apps.internal_ui.record_editors import editor_success
            return editor_success(request,reverse('workdays:settings'))
    # Kind and role are fixed by the link that opened the form, so they aren't shown as questions.
    form.fields['kind'].disabled=True;form.fields['kind'].initial=kind;form.fields['kind'].widget=forms.HiddenInput()
    form.fields['role'].disabled=True;form.fields['role'].initial=role;form.fields['role'].widget=forms.HiddenInput()
    form.fields['amount'].label={'role':'Daily pay ($)','per_diem':'Per diem per day ($)','mileage':'Dollars per mile'}[kind]
    current=svc.rate_for(kind,timezone.localdate(),role) if kind=='role' else svc.rate_for(kind,timezone.localdate())
    if current:
        shown_amount=str(current.amount.normalize()) if kind=='mileage' else f'{current.amount:,.2f}'
        form.fields['amount'].help_text='Now: $'+shown_amount+(' per mile' if kind=='mileage' else ' a day')+' since '+current.effective_from.strftime('%b %-d, %Y')+'.'
    title={'role':'Set daily pay','per_diem':'Set per diem','mileage':'Set mileage rate'}[kind]
    if request.headers.get('X-BTW-Editor')=='1':return pay_editor(request,title,form,str(role) if role else '')
    return form_page(request,title+(' · '+str(role) if role else ''),form,('workdays:settings',None))


def wd_editor(request,title,form,context_line,back):
    from apps.internal_ui.record_editors import editor_response
    return editor_response(request,template='workdays/form.html',panel='internal/ui/record_form_panel.html',context={
        'form':form,'page_title':title,'editor_context':context_line,'back':back,'save_label':'Save',
        'fields_template':'internal/ui/section_fields.html','full_page_editor':False})

def pay_editor(request,title,form,context_line):
    from apps.internal_ui.record_editors import editor_response
    return editor_response(request,template='workdays/form.html',panel='internal/ui/record_form_panel.html',context={
        'form':form,'page_title':title,'editor_context':context_line,'back':reverse('workdays:settings'),'save_label':'Save changes',
        'fields_template':'internal/ui/section_fields.html','full_page_editor':False})

@staff_view
def report(request):
    svc.require_manager(request.user);readonly(request)
    form=reports.ReportFilter(request.GET)
    days,trips=reports.querysets(form.cleaned_data if form.is_valid() else {})
    if not form.is_valid():days=days.none();trips=trips.none()
    if request.GET.get('export')=='csv' and form.is_valid():
        audit_action(actor=request.user,action='workdays.report.exported',instance=request.user,new_data={'filters':request.GET.dict()})
        return reports.csv_export(days,trips)
    query=request.GET.copy();query.pop('page',None);query.pop('trip_page',None);query['export']='csv'
    return page(request,'report',page_title='Workday report',form=form,days=Paginator(days,40).get_page(request.GET.get('page')),trips=Paginator(trips,40).get_page(request.GET.get('trip_page')),totals=reports.totals(days,trips),csv_query=query.urlencode())
