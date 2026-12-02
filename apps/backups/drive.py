"""Google Drive for backups: a robot (service account) uploads into a Shared Drive folder.

Plain HTTPS calls, no Google libraries. Robot accounts have no storage of their
own, so the folder must be in a Shared Drive the robot is a member of.
"""
from __future__ import annotations

import base64
import json
import re
import time
from datetime import timedelta
from urllib import error, parse, request

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from django.utils import timezone

from .archive import EASTERN, PREFIX, name_date

API = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
SCOPE = "https://www.googleapis.com/auth/drive"
PIECE = 8 * 1024 * 1024  # upload in 8 MB pieces (must be a multiple of 256 KB)
KEEP_DAILY_DAYS = 30
KEEP_MONTHLY_MONTHS = 12
TIMEOUT = 60


class DriveError(Exception):
    pass


def folder_id_from(text):
    """Accept a folder link or a bare id."""
    text = (text or "").strip()
    match = re.search(r"/folders/([A-Za-z0-9_-]{10,})", text) or re.search(r"[?&]id=([A-Za-z0-9_-]{10,})", text)
    if match:
        return match.group(1)
    return text if re.fullmatch(r"[A-Za-z0-9_-]{10,}", text) else ""


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=")


def token(key):
    now = int(time.time())
    header = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    claims = _b64(json.dumps({"iss": key["client_email"], "scope": SCOPE, "aud": key["token_uri"],
                              "iat": now, "exp": now + 3600}).encode())
    try:
        private = serialization.load_pem_private_key(key["private_key"].encode(), password=None)
    except (ValueError, TypeError) as exc:
        raise DriveError("The Google key file's private key can't be read. Download a new JSON key.") from exc
    signature = _b64(private.sign(header + b"." + claims, padding.PKCS1v15(), hashes.SHA256()))
    body = parse.urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                            "assertion": (header + b"." + claims + b"." + signature).decode()}).encode()
    data = _call("POST", key["token_uri"], body=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
    if not data.get("access_token"):
        raise DriveError("Google didn't accept the robot account's key.")
    return data["access_token"]


def _explain(code, text):
    try:
        info = json.loads(text)
        message = (info.get("error") or {}).get("message") if isinstance(info.get("error"), dict) else info.get("error_description") or info.get("error")
    except ValueError:
        message = ""
    message = message or text[:200] or "no details"
    if code == 404:
        return "Google Drive can't find that folder. Check the link, and that the robot account was added to the Shared Drive."
    if code in (401, 403) and "storageQuota" in text:
        return "The folder is in someone's My Drive. Backups must go in a Shared Drive folder."
    if code in (401, 403):
        return f"Google Drive refused: {message}. Check the robot account was added to the Shared Drive as a Content manager."
    return f"Google Drive error {code}: {message}"


def _call(method, url, *, access=None, body=None, headers=None, raw=False):
    headers = dict(headers or {})
    if access:
        headers["Authorization"] = f"Bearer {access}"
    if isinstance(body, (dict, list)):
        body = json.dumps(body).encode()
        headers.setdefault("Content-Type", "application/json; charset=UTF-8")
    req = request.Request(url, data=body, method=method, headers=headers)
    for attempt in range(4):
        try:
            with request.urlopen(req, timeout=TIMEOUT) as response:
                payload = response.read()
                if raw:
                    return response
                return json.loads(payload) if payload else {}
        except error.HTTPError as exc:
            text = exc.read().decode("utf-8", "replace")
            if exc.code in (429, 500, 502, 503, 504) and attempt < 3:
                time.sleep(2 ** attempt * 2)
                continue
            raise DriveError(_explain(exc.code, text)) from exc
        except (error.URLError, TimeoutError, OSError) as exc:
            if attempt < 3:
                time.sleep(2 ** attempt * 2)
                continue
            raise DriveError(f"Couldn't reach Google Drive ({exc}).") from exc
    raise DriveError("Couldn't reach Google Drive.")


def folder(key, folder_id, access=None):
    access = access or token(key)
    info = _call("GET", f"{API}/files/{parse.quote(folder_id)}?" + parse.urlencode(
        {"supportsAllDrives": "true", "fields": "id,name,mimeType,driveId,trashed,capabilities(canAddChildren)"}), access=access)
    if info.get("mimeType") != "application/vnd.google-apps.folder" or info.get("trashed"):
        raise DriveError("That link isn't a Google Drive folder.")
    if not info.get("driveId"):
        raise DriveError("That folder is in someone's My Drive. Backups must go in a folder inside a Shared Drive.")
    if not (info.get("capabilities") or {}).get("canAddChildren"):
        raise DriveError("The robot account can see the folder but can't add files. Make it a Content manager on the Shared Drive.")
    return info


def test(key, folder_id):
    """Upload and remove a tiny file. Returns the folder name."""
    access = token(key)
    info = folder(key, folder_id, access)
    created = _call("POST", f"{UPLOAD}?uploadType=multipart&supportsAllDrives=true&fields=id", access=access,
                    body=_multipart({"name": "btw-backup-test.txt", "parents": [folder_id]}, b"Built to Work backup test."),
                    headers={"Content-Type": f"multipart/related; boundary={BOUNDARY}"})
    _trash(access, created["id"])
    return info.get("name", "")


BOUNDARY = "btw-backup-boundary"


def _multipart(meta, content):
    return (f"--{BOUNDARY}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps(meta)}\r\n"
            f"--{BOUNDARY}\r\nContent-Type: text/plain\r\n\r\n").encode() + content + f"\r\n--{BOUNDARY}--".encode()


def upload(key, folder_id, path, *, description=""):
    """Upload a backup in pieces. Returns the Drive file id."""
    access = token(key)
    folder(key, folder_id, access)
    size = path.stat().st_size
    start = request.Request(f"{UPLOAD}?uploadType=resumable&supportsAllDrives=true&fields=id,size", method="POST",
                            data=json.dumps({"name": path.name, "parents": [folder_id], "mimeType": "application/zip",
                                             "description": description}).encode(),
                            headers={"Authorization": f"Bearer {access}", "Content-Type": "application/json; charset=UTF-8",
                                     "X-Upload-Content-Type": "application/zip", "X-Upload-Content-Length": str(size)})
    try:
        with request.urlopen(start, timeout=TIMEOUT) as response:
            session = response.headers["Location"]
    except error.HTTPError as exc:
        raise DriveError(_explain(exc.code, exc.read().decode("utf-8", "replace"))) from exc
    except (error.URLError, OSError) as exc:
        raise DriveError(f"Couldn't reach Google Drive ({exc}).") from exc
    offset, result = 0, None
    with open(path, "rb") as handle:
        while offset < size:
            handle.seek(offset)
            piece = handle.read(PIECE)
            end = offset + len(piece) - 1
            put = request.Request(session, data=piece, method="PUT", headers={
                "Content-Length": str(len(piece)),
                "Content-Range": f"bytes {offset}-{end}/{size}"})
            for attempt in range(5):
                try:
                    with request.urlopen(put, timeout=TIMEOUT * 2) as response:
                        result = json.loads(response.read() or b"{}")
                    offset = size
                    break
                except error.HTTPError as exc:
                    if exc.code == 308:  # piece received, keep going
                        received = exc.headers.get("Range", "")
                        offset = int(received.rsplit("-", 1)[1]) + 1 if received else offset
                        break
                    if exc.code in (429, 500, 502, 503, 504) and attempt < 4:
                        time.sleep(2 ** attempt * 2)
                        continue
                    raise DriveError(_explain(exc.code, exc.read().decode("utf-8", "replace"))) from exc
                except (error.URLError, TimeoutError, OSError) as exc:
                    if attempt < 4:
                        time.sleep(2 ** attempt * 2)
                        continue
                    raise DriveError(f"Lost the connection to Google Drive while uploading ({exc}).") from exc
    if not result or not result.get("id"):
        raise DriveError("Google Drive didn't confirm the upload.")
    if result.get("size") and int(result["size"]) != size:
        raise DriveError("The copy in Google Drive is a different size from the backup.")
    return result["id"]


def _trash(access, file_id):
    _call("PATCH", f"{API}/files/{parse.quote(file_id)}?supportsAllDrives=true", access=access, body={"trashed": True})


def listing(key, folder_id, access=None):
    access = access or token(key)
    files, page = [], None
    query = f"'{folder_id}' in parents and trashed = false and name contains '{PREFIX}'"
    while True:
        params = {"q": query, "supportsAllDrives": "true", "includeItemsFromAllDrives": "true", "corpora": "allDrives",
                  "pageSize": "1000", "fields": "nextPageToken,files(id,name,size)"}
        if page:
            params["pageToken"] = page
        data = _call("GET", f"{API}/files?" + parse.urlencode(params), access=access)
        files.extend(data.get("files", []))
        page = data.get("nextPageToken")
        if not page:
            return files


def to_remove(names, now=None):
    """Keep every backup from the last 30 days and the first backup of each of the last 12 months."""
    now = timezone.localtime(now or timezone.now(), EASTERN)
    dated = sorted(((name_date(n), n) for n in names if name_date(n)), key=lambda pair: pair[0])
    if not dated:
        return []
    keep = {dated[-1][1]}  # never remove the newest
    months_seen = set()
    for when, name in dated:
        if when >= now - timedelta(days=KEEP_DAILY_DAYS):
            keep.add(name)
        month = (when.year, when.month)
        if month not in months_seen:
            months_seen.add(month)
            if (now.year * 12 + now.month) - (when.year * 12 + when.month) < KEEP_MONTHLY_MONTHS:
                keep.add(name)
    return [name for _when, name in dated if name not in keep]


def prune(key, folder_id, now=None):
    """Move backups past the keep rules to the Shared Drive's trash. Returns how many."""
    access = token(key)
    files = listing(key, folder_id, access)
    remove = set(to_remove([f["name"] for f in files], now))
    for item in files:
        if item["name"] in remove:
            _trash(access, item["id"])
    return len(remove)
