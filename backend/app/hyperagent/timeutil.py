"""Timezone helpers (stdlib zoneinfo; requires the ``tzdata`` package on slim images)."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TIMEZONE = "Asia/Kolkata"

# Common names -> IANA identifiers. Anything else must already be a valid IANA id.
TIMEZONE_ALIASES = {
    "india": "Asia/Kolkata", "ist": "Asia/Kolkata", "delhi": "Asia/Kolkata",
    "mumbai": "Asia/Kolkata", "kolkata": "Asia/Kolkata", "rohtak": "Asia/Kolkata",
    "utc": "UTC", "gmt": "UTC",
    "london": "Europe/London", "uk": "Europe/London",
    "paris": "Europe/Paris", "berlin": "Europe/Berlin",
    "new york": "America/New_York", "nyc": "America/New_York", "est": "America/New_York",
    "chicago": "America/Chicago", "los angeles": "America/Los_Angeles",
    "san francisco": "America/Los_Angeles", "pst": "America/Los_Angeles",
    "tokyo": "Asia/Tokyo", "japan": "Asia/Tokyo", "singapore": "Asia/Singapore",
    "dubai": "Asia/Dubai", "sydney": "Australia/Sydney",
}

_TZ_PHRASE = re.compile(r"\b(?:time|date)\s+(?:in|at|for)\s+([A-Za-z_/ ]+?)\s*[?.!]*$", re.I)


def extract_timezone_phrase(text: str) -> Optional[str]:
    m = _TZ_PHRASE.search(text.strip())
    return m.group(1).strip() if m else None


def resolve_timezone(name: Optional[str]) -> ZoneInfo:
    """Resolve a user phrase or IANA id to a ZoneInfo, or raise ValueError."""
    raw = (name or "").strip() or DEFAULT_TIMEZONE
    key = raw.lower()
    candidate = TIMEZONE_ALIASES.get(key, raw)
    try:
        return ZoneInfo(candidate)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ValueError(f"Unknown timezone '{raw}'. Use an IANA id such as 'Asia/Kolkata'.") from None


def current_time_text(tz_name: Optional[str] = None, now: Optional[datetime] = None) -> str:
    tz = resolve_timezone(tz_name)
    moment = now.astimezone(tz) if now else datetime.now(tz)
    return moment.strftime("%A, %d %B %Y, %H:%M:%S %Z (UTC%z)") + f" [{tz.key}]"
