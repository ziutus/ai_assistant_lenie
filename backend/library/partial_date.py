"""Dates known only to the year or month: "1921", "1921-03", "1921-03-18"."""

import datetime
import re

_PARTIAL_DATE = re.compile(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?")


def clean_partial_date(value) -> str | None:
    """Validated partial ISO date, None for blank; ValueError otherwise."""
    text = str(value or "").strip()
    if not text:
        return None
    match = _PARTIAL_DATE.fullmatch(text)
    if not match:
        raise ValueError("Data ma postać RRRR, RRRR-MM albo RRRR-MM-DD.")
    year, month, day = match.groups()
    try:
        datetime.date(int(year), int(month or 1), int(day or 1))
    except ValueError:
        raise ValueError(f"Nie ma takiej daty: {text}.") from None
    return text


def ends_before_start(start: str | None, end: str | None) -> bool:
    """True when the end is certainly earlier than the start (compared at the shared precision)."""
    if not start or not end:
        return False
    length = min(len(start), len(end))
    return end[:length] < start[:length]
