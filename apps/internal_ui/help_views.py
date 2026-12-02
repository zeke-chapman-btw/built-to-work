"""Help → a plain-language staff guide, showing the parts for each person's role first."""
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import render


@login_required(login_url="/accounts/login/")
def guide(request):
    user = request.user
    if not user.is_staff:
        raise PermissionDenied
    from apps.accounts.roles import has_role, manager
    mine = {"start"}
    if has_role(user, "event_staff"):
        mine.add("event")
    if has_role(user, "recruiter"):
        mine.add("recruit")
    if manager(user):
        mine.update({"recruit", "event", "manage"})
    show_all = request.GET.get("all") == "1"
    from apps.training.access import audiences_for, done_ids, guides_for
    from apps.training.models import STAFF_AUDIENCES
    guides = guides_for(STAFF_AUDIENCES if show_all else audiences_for(user))
    finished = done_ids(user)
    for g in guides:
        g.is_done = g.pk in finished
    return render(request, "internal/help.html", {"page_title": "Help", "mine": mine, "show_all": show_all,
                                                  "is_manager": manager(user), "guides": guides})


def _mine(user):
    from apps.accounts.roles import has_role, manager
    mine = {"start"}
    if has_role(user, "event_staff"):
        mine.add("event")
    if has_role(user, "recruiter"):
        mine.add("recruit")
    if manager(user):
        mine.update({"recruit", "event", "manage"})
    return mine


@login_required(login_url="/accounts/login/")
def basics(request):
    """Quick answers: short how-tos for signing in, events, recruiting and admin jobs."""
    user = request.user
    if not user.is_staff:
        raise PermissionDenied
    from apps.accounts.roles import manager
    return render(request, "internal/help_basics.html", {"page_title": "Help", "mine": _mine(user),
                                                         "show_all": request.GET.get("all") == "1", "is_manager": manager(user)})


@login_required(login_url="/accounts/login/")
def search(request):
    """Search guides, handbook sections and quick answers the person can see."""
    import html as html_lib
    import re
    from django.template.loader import render_to_string
    from django.urls import reverse
    from django.utils.html import escape, strip_tags
    from django.utils.safestring import mark_safe
    from apps.accounts.roles import manager
    from apps.training.access import audiences_for, guides_for
    from apps.training.views import sections_for
    user = request.user
    if not user.is_staff:
        raise PermissionDenied
    query = (request.GET.get("q") or "").strip()[:100]
    terms = [t for t in re.findall(r"[\w'-]+", query.lower()) if len(t) > 1][:8]
    results = []

    def plain(text):
        text = re.sub(r"\[\[diagram:[^\]]*\]\]", " ", text or "")
        return re.sub(r"\s+", " ", html_lib.unescape(strip_tags(text.replace("**", "")))).strip()

    def add(kind, title, url, text, extra=""):
        hay_title, hay = title.lower(), (title + " " + extra + " " + text).lower()
        if not all(t in hay for t in terms):
            return
        score = sum(hay.count(t) for t in terms) + 10 * sum(t in hay_title for t in terms)
        body = text
        start = max(0, (text.lower().find(terms[0]) if terms and terms[0] in text.lower() else 0) - 80)
        snippet = ("…" if start else "") + body[start:start + 240] + ("…" if len(body) > start + 240 else "")
        marked = escape(snippet)
        for t in terms:
            marked = re.sub("(" + re.escape(escape(t)) + ")", r"<mark>\1</mark>", marked, flags=re.I)
        results.append({"kind": kind, "title": title, "url": url, "snippet": mark_safe(marked), "score": score})

    if terms:
        for g in guides_for(audiences_for(user)):
            steps = " ".join(f"{st.title}. {st.body}" for st in g.steps.all())
            add("Guide", g.title, reverse("training:guide", args=[g.slug]), plain(g.summary + " " + steps))
        for s in sections_for(user):
            add("Handbook", s.title, reverse("training:handbook") + "#" + s.slug, plain(s.summary + " " + s.body))
        page = render_to_string("internal/help_basics.html", {"mine": _mine(user), "show_all": False,
                                                              "is_manager": manager(user), "request": request}, request=request)
        for section_id, chunk in re.findall(r'<section class="cp3-card" id="([a-z]+)">(.*?)</section>', page, flags=re.S):
            for heading, body in re.findall(r"<h3>(.*?)</h3>(.*?)(?=<h3>|</div>)", chunk, flags=re.S):
                add("Quick answer", plain(heading), reverse("security:help-basics") + "#" + section_id, plain(body))
    results.sort(key=lambda r: -r["score"])
    return render(request, "internal/help_search.html", {"page_title": "Help", "help_query": query, "results": results[:30],
                                                         "searched": bool(terms)})


def _handbook_count(user):
    from apps.training.views import sections_for
    return len(sections_for(user))


def _help_questions(user):
    from apps.training.help_requests import open_count
    return open_count(user)
