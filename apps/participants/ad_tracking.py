"""Where an online sign-up came from: ad tags (utm_…), Google/Facebook click ids, or the referring site.

The tags are read when someone lands on the app's sign-up, kept in their session and in a signed
hidden field on the form (so it still works when the sign-up is embedded on the website), and saved
on the person's "how they found us" record when the sign-up completes."""
from urllib.parse import urlencode, urlparse

from django.core import signing

KEYS = ("utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term", "gclid", "fbclid", "gbraid", "wbraid")
SESSION_KEY = "btw_ad"
SALT = "btw-ad-tracking"
FACEBOOK = ("facebook", "fb", "instagram", "ig", "meta", "messenger")
GOOGLE = ("google", "youtube", "adwords", "gads")


def _clean(value, size=200):
    return str(value or "").strip()[:size]


def from_request(request):
    """Tags on this request, if any (plus the referring site)."""
    data = {k: _clean(request.GET.get(k)) for k in KEYS if request.GET.get(k)}
    referrer = urlparse(request.META.get("HTTP_REFERER", "") or "").netloc.lower()
    host = request.get_host().lower() if hasattr(request, "get_host") else ""
    if referrer and referrer != host:
        data["referrer"] = referrer[:120]
    return data


def capture(request):
    """Keep the newest ad tags seen on a sign-up page in the session."""
    data = from_request(request)
    if any(k in data for k in KEYS):
        request.session[SESSION_KEY] = data
    elif data.get("referrer") and SESSION_KEY not in request.session:
        request.session[SESSION_KEY] = data
    return request.session.get(SESSION_KEY) or {}


def token(request):
    data = request.session.get(SESSION_KEY) or from_request(request)
    return signing.dumps(data, salt=SALT, compress=True) if data else ""


def from_post(request):
    """Ad tags for a sign-up being started: the signed form field first, then the session."""
    raw = request.POST.get("btw_ad", "")
    if raw:
        try:
            data = signing.loads(raw, salt=SALT, max_age=60 * 60 * 24 * 30)
            if isinstance(data, dict):
                return {k: _clean(v) for k, v in data.items() if k in KEYS + ("referrer",)}
        except signing.BadSignature:
            pass
    return dict(request.session.get(SESSION_KEY) or {})


def passthrough(request):
    """The tags as a query string, to keep them when redirecting."""
    data = {k: request.GET[k] for k in KEYS if request.GET.get(k)}
    return urlencode(data)


def channel(data):
    """facebook / google / other / "" for these tags."""
    data = data or {}
    source = (data.get("utm_source") or "").lower()
    if data.get("fbclid") or any(word in source for word in FACEBOOK):
        return "facebook"
    if data.get("gclid") or data.get("gbraid") or data.get("wbraid") or any(word in source for word in GOOGLE):
        return "google"
    if source:
        return "other"
    referrer = (data.get("referrer") or "").lower()
    if any(word in referrer for word in ("facebook.", "instagram.", "fb.", "l.facebook", "lm.facebook")):
        return "facebook"
    if "google." in referrer:
        return "google"
    return "other" if referrer else ""


def describe(data):
    """Short text for "how they found us", e.g. "Facebook ad · Spring welders"."""
    kind = channel(data)
    if not kind:
        return ""
    paid = (data.get("utm_medium") or "").lower() in {"paid", "cpc", "ppc", "paid_social", "paidsocial", "ad", "ads"} \
        or bool(data.get("gclid") or data.get("fbclid") or data.get("gbraid") or data.get("wbraid"))
    name = {"facebook": "Facebook", "google": "Google", "other": (data.get("utm_source") or data.get("referrer") or "Other").title()}[kind]
    text = name + (" ad" if paid else "")
    if data.get("utm_campaign"):
        text += " · " + data["utm_campaign"]
    return text[:240]
