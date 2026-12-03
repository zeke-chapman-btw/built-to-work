"""{% k "English text" %} shows the Spanish version on the kiosk when Español is picked.

Use {% k_html "..." %} only for literal markup written in the template itself
(for example text with <strong>); never pass it participant or database text.
"""
import json

from django import template
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.urls import reverse

from apps.stations.kiosk_language import SPANISH, is_spanish, translate

register = template.Library()


def _spanish(context):
    request = context.get("request")
    return bool(request and is_spanish(request))


@register.simple_tag(takes_context=True)
def k(context, text, **values):
    # Output is escaped by Django because it isn't marked safe.
    return translate(text, _spanish(context), **values)


@register.simple_tag(takes_context=True)
def k_html(context, text):
    return mark_safe(translate(text, _spanish(context)))


@register.simple_tag(takes_context=True)
def kiosk_lang_code(context):
    return "es" if _spanish(context) else "en"


@register.simple_tag(takes_context=True)
def kiosk_strings_json(context, *keys):
    """A small {English: shown text} map for kiosk scripts."""
    spanish = _spanish(context)
    return json.dumps({key: (SPANISH.get(key, key) if spanish else key) for key in keys})


@register.simple_tag(takes_context=True)
def kiosk_language_switch(context, station_code):
    request = context.get("request")
    if request is None or not station_code:
        return ""
    spanish = is_spanish(request)
    url = reverse("stations:kiosk_language", args=[station_code]) + "?" + ("to=en" if spanish else "to=es")
    from urllib.parse import quote
    url += "&next=" + quote(request.get_full_path(), safe="")
    return format_html(
        '<a class="kiosk-lang-switch" href="{}" lang="{}" data-kiosk-lang-switch>{}</a>',
        url, "en" if spanish else "es", "ENGLISH" if spanish else "ESPAÑOL",
    )
