"""Settings → Backups (administrators only)."""
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from apps.core.audit import record_audit
from apps.internal_ui.record_editors import editor_response, editor_success

from . import drive, service
from .archive import local_root
from .models import BackupDownload, BackupRun, BackupSetup
from .secrets import MIN_PASSWORD, lock, read_key_file


def _admin(request):
    user = request.user
    if not (user.is_authenticated and user.is_active and user.is_staff and user.is_superuser):
        raise PermissionDenied("Backups are managed by an administrator.")


def _home():
    return reverse("backups:settings")


def _audit(request, action, summary, instance=None):
    try:
        record_audit(actor=request.user, action=f"backups.{action}", instance=instance or BackupSetup.current(),
                     source="backups", new_data={"summary": summary})
    except Exception:  # noqa: BLE001 - the audit log must never block a backup action
        pass


def _size(n):
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024


def _drive_status(setup):
    if not setup.has_drive:
        return ("Not set up", "")
    if setup.drive_test_ok is False:
        return ("Not working", "r")
    if setup.drive_test_ok:
        return ("Connected", "g")
    return ("Saved · not tested", "y")


@login_required(login_url="/admin/login/")
def settings_page(request):
    _admin(request)
    setup = BackupSetup.current()
    current = service.running()
    runs = list(BackupRun.objects.select_related("started_by")[:15])
    for run in runs:
        run.size_label = _size(run.size_bytes) if run.size_bytes else ""
    good = service.last_good()
    download = service.downloadable()
    last_download = BackupDownload.objects.select_related("downloaded_by").first()
    context = {
        "page_title": "Settings",
        "production": service.is_production(),
        "setup": setup,
        "drive_status": _drive_status(setup),
        "current": current,
        "runs": runs,
        "good": good,
        "good_size": _size(good.size_bytes) if good else "",
        "download": download,
        "download_size": _size(download.size_bytes) if download else "",
        "last_download": last_download,
        "download_overdue": bool(setup.has_password and (not last_download or last_download.downloaded_at < timezone.now() - timezone.timedelta(days=30))),
        "problem": service.problem(),
        "nightly_hour": service.NIGHTLY_HOUR,
        "keep_days": drive.KEEP_DAILY_DAYS,
        "keep_months": drive.KEEP_MONTHLY_MONTHS,
    }
    return render(request, "backups/settings.html", context)


# ------------------------------------------------------------------ password

class PasswordForm(forms.Form):
    password = forms.CharField(label="Backup password", widget=forms.PasswordInput(render_value=False),
                               help_text=f"At least {MIN_PASSWORD} characters. A short sentence is easy to type and hard to guess.")
    confirm = forms.CharField(label="Type it again", widget=forms.PasswordInput(render_value=False))
    saved_it = forms.BooleanField(label="I've saved this password in our password manager (or another safe place outside the app)",
                                  help_text="Without it, no one can open the backups, including Built to Work.")

    def clean(self):
        data = super().clean()
        password, confirm = data.get("password") or "", data.get("confirm") or ""
        if password and len(password) < MIN_PASSWORD:
            self.add_error("password", f"Use at least {MIN_PASSWORD} characters.")
        elif password and password != confirm:
            self.add_error("confirm", "The two passwords don't match.")
        return data


@login_required(login_url="/admin/login/")
@require_http_methods(["GET", "POST"])
def edit_password(request):
    _admin(request)
    setup = BackupSetup.current()
    form = PasswordForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        changed = setup.has_password
        setup.password_encrypted = lock(form.cleaned_data["password"])
        setup.password_set_at, setup.password_set_by = timezone.now(), request.user
        setup.save(update_fields=["password_encrypted", "password_set_at", "password_set_by"])
        _audit(request, "password", "Changed the backup password" if changed else "Set the backup password")
        messages.success(request, "Backup password saved. Older backups still open with the password they were made with."
                         if changed else "Backup password saved. Backups will now run every night.")
        return editor_success(request, _home())
    context_line = ("Backups are locked with this password. It's stored encrypted and never shown again."
                    + (" Changing it only affects new backups: older ones still need the old password, so keep that too."
                       if setup.has_password else ""))
    return editor_response(request, template="messaging/connection_edit_page.html", panel="messaging/connection_edit_panel.html", context={
        "form": form, "page_title": "Change backup password" if setup.has_password else "Set backup password",
        "editor_context": context_line, "save_label": "Save password", "back": _home(), "back_label": "Backups",
        "fields_template": "internal/ui/form_fields.html"})


# ------------------------------------------------------------------ Google Drive

class DriveForm(forms.Form):
    key_file = forms.FileField(label="Robot account key file (.json)", required=False,
                               help_text="From Google Cloud → IAM & Admin → Service accounts → the backup account → Keys → Add key → JSON.")
    folder = forms.CharField(label="Shared Drive folder link", max_length=500,
                             help_text="Open the backup folder in the Shared Drive and copy the address from the browser.")

    def clean_folder(self):
        folder_id = drive.folder_id_from(self.cleaned_data["folder"])
        if not folder_id:
            raise forms.ValidationError("That doesn't look like a Google Drive folder link.")
        return folder_id


@login_required(login_url="/admin/login/")
@require_http_methods(["GET", "POST"])
def edit_drive(request):
    _admin(request)
    setup = BackupSetup.current()
    initial = {"folder": f"https://drive.google.com/drive/folders/{setup.drive_folder_id}" if setup.drive_folder_id else ""}
    form = DriveForm(request.POST or None, request.FILES or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        upload = form.cleaned_data.get("key_file")
        key = None
        if upload:
            if upload.size > 20_000:
                form.add_error("key_file", "That file is too big to be a Google key file.")
            else:
                key, problem = read_key_file(upload.read().decode("utf-8", "replace"))
                if problem:
                    form.add_error("key_file", problem)
        elif not setup.drive_key_encrypted:
            form.add_error("key_file", "Choose the key file.")
        if not form.errors:
            import json
            from .secrets import drive_key
            use_key = key or drive_key()
            try:
                name = drive.test(use_key, form.cleaned_data["folder"])
                ok, detail = True, f"Test file saved to “{name}” and removed."
            except drive.DriveError as exc:
                ok, detail, name = False, str(exc), ""
            if key:
                setup.drive_key_encrypted, setup.drive_account = lock(json.dumps(key)), key["client_email"]
            setup.drive_folder_id, setup.drive_folder_name = form.cleaned_data["folder"], name or setup.drive_folder_name
            setup.drive_set_by, setup.drive_set_at = request.user, timezone.now()
            setup.drive_test_ok, setup.drive_test_at, setup.drive_test_detail = ok, timezone.now(), detail[:300]
            setup.save()
            _audit(request, "drive", f"Connected Google Drive for backups ({'working' if ok else 'not working'})")
            (messages.success if ok else messages.error)(request, "Google Drive is connected. Tonight's backup will be saved there."
                                                         if ok else f"Saved, but the test didn't work: {detail}")
            return editor_success(request, _home())
    return editor_response(request, template="messaging/connection_edit_page.html", panel="messaging/connection_edit_panel.html", context={
        "form": form, "page_title": "Google Drive for backups",
        "editor_context": "Heather sets up the robot account and Shared Drive folder (steps on the Backups page). "
                          "The key is stored encrypted and never shown again. Saving sends a test file.",
        "save_label": "Save and test", "back": _home(), "back_label": "Backups", "fields_template": "internal/ui/form_fields.html"})


@login_required(login_url="/admin/login/")
@require_POST
def test_drive(request):
    _admin(request)
    from .secrets import drive_key
    setup = BackupSetup.current()
    if not setup.has_drive:
        messages.error(request, "Connect Google Drive first.")
        return redirect(_home())
    try:
        name = drive.test(drive_key(), setup.drive_folder_id)
        setup.drive_test_ok, setup.drive_test_detail = True, f"Test file saved to “{name}” and removed."
        setup.drive_folder_name = name or setup.drive_folder_name
        messages.success(request, "Google Drive is working.")
    except drive.DriveError as exc:
        setup.drive_test_ok, setup.drive_test_detail = False, str(exc)[:300]
        messages.error(request, f"Google Drive isn't working: {exc}")
    setup.drive_test_at = timezone.now()
    setup.save(update_fields=["drive_test_ok", "drive_test_at", "drive_test_detail", "drive_folder_name"])
    return redirect(_home())


# ------------------------------------------------------------------ making and downloading

@login_required(login_url="/admin/login/")
@require_POST
def backup_now(request):
    _admin(request)
    if not service.is_production():
        messages.error(request, "Backups run on the production app only.")
    elif not service.ready():
        messages.error(request, "Set a backup password first.")
    elif service.start_now(request.user):
        _audit(request, "run", "Started a backup by hand")
        messages.success(request, "Backup started. This page updates when it's done (usually a minute or two).")
    else:
        messages.info(request, "A backup is already running.")
    return redirect(_home())


@login_required(login_url="/admin/login/")
def download(request, pk):
    _admin(request)
    run = BackupRun.objects.filter(pk=pk, status=BackupRun.Status.OK, kept_on_disk=True).first()
    path = local_root() / run.filename if run else None
    if not (path and path.is_file()):
        raise Http404("That backup is no longer on the app. Download the newest one.")
    BackupDownload.objects.create(run=run, filename=run.filename, downloaded_by=request.user)
    _audit(request, "download", f"Downloaded {run.filename} for the hard-drive copy", run)
    response = FileResponse(open(path, "rb"), as_attachment=True, filename=run.filename, content_type="application/zip")
    response["Cache-Control"] = "no-store"
    return response
