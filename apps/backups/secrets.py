"""The backup password and Google key, stored encrypted (never shown again once saved)."""
import json
import os

from apps.messaging.crypto import decrypt, encrypt

PURPOSE = "backups"
MIN_PASSWORD = 12


def backup_password():
    from .models import BackupSetup
    row = BackupSetup.objects.filter(pk=1).first()
    saved = decrypt(row.password_encrypted, PURPOSE) if row else ""
    return saved or os.environ.get("BACKUP_PASSWORD", "")


def lock(value):
    return encrypt(value, PURPOSE)


def drive_key():
    from .models import BackupSetup
    row = BackupSetup.objects.filter(pk=1).first()
    raw = decrypt(row.drive_key_encrypted, PURPOSE) if row else ""
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def read_key_file(text):
    """Check an uploaded Google key file. Returns (key dict, error message)."""
    try:
        key = json.loads(text)
    except ValueError:
        return None, "That isn't a Google key file (it should end in .json)."
    if not isinstance(key, dict) or key.get("type") != "service_account":
        return None, "That file isn't a service account key. In Google Cloud, create a key for the backup robot account and choose JSON."
    for field in ("client_email", "private_key", "token_uri"):
        if not key.get(field):
            return None, f"That key file is missing {field}. Download a new JSON key."
    return key, ""
