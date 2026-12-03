"""Where a US city is, and how far apart two places are. Works offline from a bundled city list.

Profiles store city and state (no ZIP), so distance is measured city to city. A city that
isn't in the list (a typo, a blank, a very small place) simply can't be placed.
"""
from __future__ import annotations

import csv
import math
import re
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data" / "us_cities.csv"
_PREFIXES = (("st ", "saint "), ("ste ", "sainte "), ("ft ", "fort "), ("mt ", "mount "), ("pt ", "point "))


def _key(city):
    text = re.sub(r"[.'’]", "", (city or "").casefold())
    text = re.sub(r"[^a-z0-9]+", " ", text).strip()
    for short, full in _PREFIXES:
        if text.startswith(short):
            text = full + text[len(short):]
    return text


@lru_cache(maxsize=1)
def _cities():
    places = {}
    with DATA.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            places.setdefault((row["state"], _key(row["city"])), (float(row["lat"]), float(row["lon"])))
    return places


def locate(city, state):
    """(lat, lon) for a city and state, or None."""
    from .mailchimp import state_code
    code = state_code(state)
    key = _key(city)
    if not key or len(code) != 2:
        return None
    places = _cities()
    found = places.get((code, key))
    if found is None and key.endswith(" city"):
        found = places.get((code, key[:-5]))
    return found


def miles(a, b):
    """Straight-line miles between two (lat, lon) points."""
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))
