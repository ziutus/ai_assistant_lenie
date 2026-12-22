"""Birth and death dates of registry persons, stored with the precision that is actually known.

A date is text: ``1946`` (year), ``1946-06`` (month) or ``1946-06-14`` (day); a leading ``-`` marks BCE.
NULL means unknown - for ``death_date`` it also covers people who are alive.
"""

import calendar
import re

_LIFE_DATE = re.compile(r"(-?)(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?")
FORMAT_ERROR = "Data ma postać RRRR, RRRR-MM albo RRRR-MM-DD (przed naszą erą z minusem, np. -0100)."


def normalize_life_date(raw) -> str | None:
    """Validate a hand-entered date; empty -> None. Raises ValueError with a Polish message."""
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError(FORMAT_ERROR)
    value = raw.strip()
    if not value:
        return None
    match = _LIFE_DATE.fullmatch(value)
    if not match:
        raise ValueError(FORMAT_ERROR)
    _, year, month, day = match.groups()
    if int(year) == 0 or (month and not 1 <= int(month) <= 12):
        raise ValueError(FORMAT_ERROR)
    if day and not 1 <= int(day) <= calendar.monthrange(int(year), int(month))[1]:
        raise ValueError(FORMAT_ERROR)
    return value


def _sort_key(value: str) -> tuple:
    sign, year, month, day = _LIFE_DATE.fullmatch(value).groups()
    return (-int(year) if sign else int(year), *(int(part) for part in (month, day) if part))


def check_order(birth: str | None, death: str | None) -> None:
    """Death must not precede birth, compared on the precision both dates have."""
    if not birth or not death:
        return
    first, second = _sort_key(birth), _sort_key(death)
    common = min(len(first), len(second))
    if second[:common] < first[:common]:
        raise ValueError("Data śmierci nie może być wcześniejsza niż data urodzenia.")


def fill_life_dates(person, dates: dict) -> bool:
    """Fill only the empty dates of ``person`` from ``{birth_date, death_date}``; True when something changed."""
    changed = False
    for field in ("birth_date", "death_date"):
        if dates.get(field) and not getattr(person, field):
            setattr(person, field, dates[field])
            changed = True
    return changed
