"""LLM-assisted extraction of dated events discussed in documents."""

import calendar
import datetime
import json
import logging
import re

import dateparser
from sqlalchemy import delete, or_, select
from unidecode import unidecode

from library import prompt_templates
from library.ai import ai_ask
from library.config_loader import load_config
from library.db.models import DocumentEvent, GeoEventSource, NerTemporalCandidate
from library.llm_usage.report import combine_usage_reports, usage_report
from library.text_functions import detect_chapters
from library.default_models import DEFAULT_LLM_MODEL

logger = logging.getLogger(__name__)

DEFAULT_TIMELINE_MODEL = DEFAULT_LLM_MODEL
MAX_FRAGMENT_CHARS = 10_000
KEPT_EVENTS_MESSAGE = "Odpowiedź modelu była częściowo nieczytelna. Poprzednie wydarzenia zostały bez zmian, ponów analizę."

# Genitive/locative forms come from the article text ("w lutym 2024 r."); the
# nominative ones from the LLM, which often normalizes date_text to "luty 2024 r.".
_MONTHS = {
    "stycznia": 1,
    "styczniu": 1,
    "styczen": 1,
    "lutego": 2,
    "lutym": 2,
    "luty": 2,
    "marca": 3,
    "marcu": 3,
    "marzec": 3,
    "kwietnia": 4,
    "kwietniu": 4,
    "kwiecien": 4,
    "maja": 5,
    "maju": 5,
    "maj": 5,
    "czerwca": 6,
    "czerwcu": 6,
    "czerwiec": 6,
    "lipca": 7,
    "lipcu": 7,
    "lipiec": 7,
    "sierpnia": 8,
    "sierpniu": 8,
    "sierpien": 8,
    "wrzesnia": 9,
    "wrzesniu": 9,
    "wrzesien": 9,
    "pazdziernika": 10,
    "pazdzierniku": 10,
    "pazdziernik": 10,
    "listopada": 11,
    "listopadzie": 11,
    "listopad": 11,
    "grudnia": 12,
    "grudniu": 12,
    "grudzien": 12,
}
_MONTH_PATTERN = "|".join(sorted(_MONTHS, key=len, reverse=True))
_WEEKDAYS = {"poniedzialek": 0, "wtorek": 1, "srode": 2, "czwartek": 3, "piatek": 4, "sobote": 5, "niedziele": 6}
_TIME_OF_DAY_RE = re.compile(
    r"(?:\s+(?:wieczorem|rano|w nocy|po poludniu|przed poludniem))?(?:\s+czasu (?:miejscowego|lokalnego))?$"
)
_PAST = r"(?:miniony|miniona|ubiegly|ubiegla|zeszly|zeszla)"
_LOCATIVE_MONTHS = "|".join(
    name for name in _MONTHS if name.endswith("u") or name in ("lutym", "listopadzie")
)
# Months of a season. Winter spans two calendar years and "zimą 2026" does not say which, so it keeps the whole year.
_SEASON_MONTHS = {
    **dict.fromkeys(("wiosna", "wiosny", "wiosnie"), (3, 5)),
    **dict.fromkeys(("lato", "latem", "lecie"), (6, 8)),
    **dict.fromkeys(("jesien", "jesienia", "jesieni"), (9, 11)),
    **dict.fromkeys(("zima", "zimy", "zimie"), (1, 12)),
}
_SEASON_RE = re.compile(
    rf"\s*(?:(?:w|we)\s+)?({'|'.join(_SEASON_MONTHS)})\s+(\d{{4}})\s*(?:r\.?|roku)?\s*"
)
_DECADE_WORDS = {
    "dziesiate": 10,
    "dwudzieste": 20,
    "trzydzieste": 30,
    "czterdzieste": 40,
    "piecdziesiate": 50,
    "szescdziesiate": 60,
    "siedemdziesiate": 70,
    "osiemdziesiate": 80,
    "dziewiecdziesiate": 90,
}
_ERA_PATTERNS = (
    (re.compile(r"\bpo\s+ii\s+wojnie\s+swiatowej\b", re.IGNORECASE), 1945),
    (re.compile(r"\bpo\s+i\s+wojnie\s+swiatowej\b", re.IGNORECASE), 1918),
    (re.compile(r"\bprzed\s+ii\s+wojna\s+swiatowa\b", re.IGNORECASE), 1939),
    (re.compile(r"\b(?:w\s+)?okresie\s+prl\b", re.IGNORECASE), 1945),
    (re.compile(r"\b(?:podczas|w\s+czasie)\s+zimnej\s+wojny\b", re.IGNORECASE), 1947),
)
# The dash class needs a + because unidecode turns an em dash into "--";
# the prefix covers "w latach"/"latach"/"lata" spellings of a year range.
_YEAR_RANGE_RE = re.compile(r"(?:(?:w\s+)?lat(?:ach|a)\s+)?(\d{3,4})\s*[-‐‑‒–—−]+\s*(\d{3,4})")
_TYPOGRAPHY_TRANSLATION = str.maketrans({
    **dict.fromkeys("‐‑‒–—−", "-"),
    **dict.fromkeys("“”„‟«»", '"'),
    **dict.fromkeys("‘’‚‛", "'"),
})


def _date_result(
    precision: str,
    sort_year: int | None,
    start: datetime.date | None = None,
    end: datetime.date | None = None,
) -> dict:
    return {
        "event_date": start,
        "event_date_end": end,
        "date_precision": precision,
        "sort_year": sort_year,
    }


def _roman_to_int(value: str) -> int | None:
    values = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
    total = previous = 0
    for character in reversed(value.upper()):
        current = values.get(character)
        if current is None:
            return None
        total += -current if current < previous else current
        previous = max(previous, current)
    return total or None


def _day_range(first: int, last: int, month: int, year: int | None, reference: datetime.date | None) -> dict | None:
    if year is None and reference is None:
        return None
    try:
        start = datetime.date(year or reference.year, month, first)
        if year is None and start > reference:
            start = start.replace(year=start.year - 1)
        end = datetime.date(start.year, month, last)
    except ValueError:
        return None
    return _date_result("day", start.year, start, end) if start <= end else None


_RELATIVE_YEAR_RE = re.compile(r"(?:w\s+)?(tym|biezacym|ubieglym|zeszlym|minionym|poprzednim)\s+roku")


def _relative_date(plain: str, reference: datetime.date) -> dict | None:
    """Expressions counted back from the publication date: "we wtorek", "w listopadzie", "w zeszłym tygodniu".

    Only whole expressions match, so "w przyszły wtorek" stays undated. A news text is assumed to report the past.
    """
    days_back = {"dzis": 0, "dzisiaj": 0, "wczoraj": 1, "przedwczoraj": 2}.get(plain)
    weekday = re.fullmatch(rf"(?:w|we)\s+(?:{_PAST}\s+)?({'|'.join(_WEEKDAYS)})", plain)
    if weekday:
        days_back = (reference.weekday() - _WEEKDAYS[weekday.group(1)]) % 7
        if days_back == 0 and re.search(_PAST, plain):
            days_back = 7
    if days_back is not None:
        day = reference - datetime.timedelta(days=days_back)
        return _date_result("day", day.year, day, day)

    if re.fullmatch(r"(?:w\s+)?(?:zeszlym|ubieglym|minionym)\s+tygodniu", plain):
        start = reference - datetime.timedelta(days=reference.weekday() + 7)
        return _date_result("day", start.year, start, start + datetime.timedelta(days=6))

    if re.fullmatch(r"(?:w\s+)?(?:zeszlym|ubieglym|minionym|poprzednim)\s+miesiacu", plain):
        last_day = reference.replace(day=1) - datetime.timedelta(days=1)
        return _date_result("month", last_day.year, last_day.replace(day=1), last_day)

    if plain.endswith((" br.", " br")):
        plain = re.sub(r" br\.?$", " biezacego roku", plain)

    month_match = re.fullmatch(
        rf"(?:(?:w\s+)?({_LOCATIVE_MONTHS})|od\s+({_MONTH_PATTERN}))"
        r"(\s+(?:tego|biezacego|ubieglego|zeszlego|minionego)\s+roku)?",
        plain,
    )
    if month_match:
        month = _MONTHS[month_match.group(1) or month_match.group(2)]
        qualifier = (month_match.group(3) or "").split()
        if qualifier:
            year = reference.year - (qualifier[0] not in ("tego", "biezacego"))
        else:
            year = reference.year - (month > reference.month)
        return _date_result(
            "month", year, datetime.date(year, month, 1),
            datetime.date(year, month, calendar.monthrange(year, month)[1]),
        )
    year_match = _RELATIVE_YEAR_RE.fullmatch(plain)
    if year_match:
        year = reference.year - (year_match.group(1) not in ("tym", "biezacym"))
        return _date_result("year", year, datetime.date(year, 1, 1), datetime.date(year, 12, 31))
    return None


def normalize_date_text(date_text: str, reference_date: datetime.date | None = None) -> dict | None:
    """Normalize Polish exact and coarse date expressions for storage and sorting."""
    original = " ".join((date_text or "").split())
    if not original:
        return None
    plain = unidecode(original).casefold()

    # ISO spelling the model sometimes returns instead of the text's own wording: "2012-12", "2026-02-14".
    iso_match = re.fullmatch(r"\s*(\d{4})-(0[1-9]|1[0-2])(?:-(0[1-9]|[12]\d|3[01]))?\s*", plain)
    if iso_match:
        year, month = int(iso_match.group(1)), int(iso_match.group(2))
        try:
            if iso_match.group(3):
                parsed = datetime.date(year, month, int(iso_match.group(3)))
                return _date_result("day", year, parsed, parsed)
            return _date_result(
                "month", year, datetime.date(year, month, 1),
                datetime.date(year, month, calendar.monthrange(year, month)[1]),
            )
        except ValueError:
            return None

    # Stored with "year" precision (there is no season one); the dates narrow it to the season's months.
    season_match = _SEASON_RE.fullmatch(plain)
    if season_match:
        (first, last), year = _SEASON_MONTHS[season_match.group(1)], int(season_match.group(2))
        if not 500 <= year <= 2100:
            return None
        return _date_result(
            "year", year, datetime.date(year, first, 1),
            datetime.date(year, last, calendar.monthrange(year, last)[1]),
        )

    compact_day_match =re.fullmatch(r"\s*([0-3]?\d)[./-]([01]?\d)[.]?\s*", plain)
    if compact_day_match and reference_date is not None:
        day, month = int(compact_day_match.group(1)), int(compact_day_match.group(2))
        try:
            parsed = datetime.date(reference_date.year, month, day)
        except ValueError:
            return None
        return _date_result("day", parsed.year, parsed, parsed)

    plain_without_time = _TIME_OF_DAY_RE.sub("", plain)
    range_match = re.fullmatch(
        rf"(?:(?:od|miedzy)\s+)?([0-3]?\d)\s*(?:do|a|-+)\s*([0-3]?\d)\s+({_MONTH_PATTERN})(?:\s+(\d{{4}}))?(?:\s+r\.?)?",
        plain_without_time,
    )
    if range_match:
        first, last, month_name, year_text = range_match.groups()
        return _day_range(
            int(first), int(last), _MONTHS[month_name], int(year_text) if year_text else None, reference_date,
        )

    century_match = re.search(r"\b([ivxlcdm]+)\s+(?:wiek|wieku|w\.)\b", plain, re.IGNORECASE)
    if century_match:
        century = _roman_to_int(century_match.group(1))
        if century and 1 <= century <= 30:
            first_year = (century - 1) * 100 + 1
            last_year = century * 100
            return _date_result(
                "century",
                first_year + 49,
                datetime.date(first_year, 1, 1),
                datetime.date(last_year, 12, 31),
            )

    decade_match = re.search(r"\blata\s+(\d{2})\.?\b", plain)
    if decade_match:
        first_year = 1900 + int(decade_match.group(1))
        return _date_result(
            "decade",
            first_year,
            datetime.date(first_year, 1, 1),
            datetime.date(first_year + 9, 12, 31),
        )
    word_decade_match = re.search(r"\blata\s+([a-z]+)\b", plain)
    if word_decade_match and word_decade_match.group(1) in _DECADE_WORDS:
        first_year = 1900 + _DECADE_WORDS[word_decade_match.group(1)]
        return _date_result(
            "decade",
            first_year,
            datetime.date(first_year, 1, 1),
            datetime.date(first_year + 9, 12, 31),
        )

    for pattern, sort_year in _ERA_PATTERNS:
        if pattern.search(plain):
            return _date_result("era", sort_year)

    day_match = re.search(rf"\b([0-3]?\d)\s+({_MONTH_PATTERN})\s+(\d{{4}})(?:\s*r\.?\b)?", plain)
    if day_match:
        day, month, year = int(day_match.group(1)), _MONTHS[day_match.group(2)], int(day_match.group(3))
        try:
            parsed = datetime.date(year, month, day)
        except ValueError:
            return None
        return _date_result("day", year, parsed, parsed)

    month_match = re.search(rf"\b(?:w\s+)?({_MONTH_PATTERN})\s+(\d{{4}})(?:\s*r\.?\b)?", plain)
    if month_match:
        month, year = _MONTHS[month_match.group(1)], int(month_match.group(2))
        return _date_result(
            "month",
            year,
            datetime.date(year, month, 1),
            datetime.date(year, month, calendar.monthrange(year, month)[1]),
        )

    # "22 listopada" with no year: the year comes from the reference date (publication/ingestion date). A day that
    # would fall after the reference date belongs to the previous year (an article from January about "22 listopada").
    day_month_match = re.fullmatch(rf"\s*(?:w\s+dniu\s+)?([0-3]?\d)\s+({_MONTH_PATTERN})(?:\s+r\.?)?\s*", plain_without_time)
    if day_month_match and reference_date is not None:
        day, month = int(day_month_match.group(1)), _MONTHS[day_month_match.group(2)]
        year = reference_date.year
        try:
            parsed = datetime.date(year, month, day)
            if parsed > reference_date:
                parsed = datetime.date(year - 1, month, day)
        except ValueError:
            return None
        return _date_result("day", parsed.year, parsed, parsed)

    year_range_match = re.fullmatch(rf"\s*{_YEAR_RANGE_RE.pattern}\s*", plain)
    if year_range_match:
        first_year, last_year = int(year_range_match.group(1)), int(year_range_match.group(2))
        if first_year > last_year:
            return None
        try:
            start = datetime.date(first_year, 1, 1)
            end = datetime.date(last_year, 12, 31)
        except ValueError:
            return None
        return _date_result("year", first_year, start, end)

    year_match = re.fullmatch(r"\s*(?:w\s+)?(\d{3,4})\s*(?:r\.?|roku|rok)?\s*", plain)
    if year_match:
        year = int(year_match.group(1))
        try:
            start = datetime.date(year, 1, 1)
            end = datetime.date(year, 12, 31)
        except ValueError:
            return None
        return _date_result("year", year, start, end)

    if reference_date is not None:
        relative = _relative_date(plain_without_time, reference_date)
        if relative is not None:
            return relative

    parsed = dateparser.parse(
        original,
        languages=["pl"],
        settings={"DATE_ORDER": "DMY", "REQUIRE_PARTS": ["year"], "STRICT_PARSING": True},
    )
    if parsed is None:
        return None
    value = parsed.date()
    if not 500 <= value.year <= 2100:
        return None
    if re.search(rf"(?<!\d){value.year}(?!\d)", plain) is None:
        return None
    return _date_result("unknown", value.year, value, value)


# "Miesiąc później", "dwa lata wcześniej": counted from another date of the same text, not from the publication date.
_OFFSET_NUMBERS = {
    "jeden": 1, "jedna": 1, "dwa": 2, "dwie": 2, "trzy": 3, "cztery": 4, "piec": 5, "szesc": 6, "siedem": 7,
    "osiem": 8, "dziewiec": 9, "dziesiec": 10, "jedenascie": 11, "dwanascie": 12,
}
_OFFSET_UNITS = {
    "dzien": "day", "dni": "day", "tydzien": "week", "tygodnie": "week", "tygodni": "week",
    "miesiac": "month", "miesiace": "month", "miesiecy": "month", "rok": "year", "lata": "year", "lat": "year",
}
_OFFSET_RE = re.compile(
    rf"(?:(?:a|okolo|mniej wiecej|niespelna|niecaly|ponad)\s+)?(?:(\d{{1,3}}|{'|'.join(_OFFSET_NUMBERS)})\s+)?"
    rf"({'|'.join(_OFFSET_UNITS)})\s+(pozniej|wczesniej)"
)


def _parse_offset(date_text: str) -> tuple[int, str] | None:
    """``(signed count, unit)`` of a whole "X później/wcześniej" expression; vague counts ("kilka") do not match."""
    match = _OFFSET_RE.fullmatch(" ".join(unidecode(date_text or "").casefold().split()).rstrip("."))
    if not match:
        return None
    number, unit, direction = match.groups()
    count = 1 if number is None else _OFFSET_NUMBERS.get(number) or int(number)
    return (count if direction == "pozniej" else -count), _OFFSET_UNITS[unit]


def _shift_months(value: datetime.date, months: int) -> datetime.date:
    year, month = divmod(value.year * 12 + value.month - 1 + months, 12)
    return datetime.date(year, month + 1, min(value.day, calendar.monthrange(year, month + 1)[1]))


def resolve_offset_date(
    date_text: str, anchor_text: str, quote: str, fragment: str, reference_date: datetime.date | None = None,
) -> dict | None:
    """Date of "X później/wcześniej" counted from ``anchor_text``, which must stand in the text before the quote ends.

    The result is never more exact than the anchor or the unit, and an anchor too coarse for the unit ("dwa dni
    później" after a month) leaves the entry undated.
    """
    offset = _parse_offset(date_text)
    anchor_plain = _comparable_quote_text(anchor_text or "")
    if offset is None or not anchor_plain:
        return None
    haystack = _comparable_quote_text(fragment)
    needle = _comparable_quote_text(quote)
    quote_start = haystack.find(needle)
    if quote_start < 0 or anchor_plain not in haystack[:quote_start + len(needle)]:
        return None
    anchor = normalize_date_text(anchor_text, reference_date)
    if anchor is None or anchor["event_date"] is None:
        return None
    count, unit = offset
    start, end, precision = anchor["event_date"], anchor["event_date_end"], anchor["date_precision"]
    try:
        if unit in ("day", "week"):
            if precision not in ("day", "unknown") or start != end:
                return None
            day = start + datetime.timedelta(days=count * (7 if unit == "week" else 1))
            return _date_result("day", day.year, day, day)
        if precision in ("day", "month", "unknown") and (start.year, start.month) == (end.year, end.month):
            month = _shift_months(start.replace(day=1), count * (12 if unit == "year" else 1))
            last = month.replace(day=calendar.monthrange(month.year, month.month)[1])
            return _date_result("month", month.year, month, last)
        if precision == "year" and unit == "year" and start.year == end.year:
            year = start.year + count
            return _date_result("year", year, datetime.date(year, 1, 1), datetime.date(year, 12, 31))
    except (ValueError, OverflowError):
        return None
    return None


# "W marcowej rozmowie": a month given as an adjective (doc #11355). The same adjectives live in proper names
# ("powstanie listopadowe", "rewolucja październikowa", "wydarzenia marcowe"), so one dates an entry only when it
# qualifies a noun from a closed list of ordinary occurrences.
_MONTH_ADJECTIVES = {
    "stycznio": 1, "lutow": 2, "marcow": 3, "kwietniow": 4, "majow": 5, "czerwcow": 6,
    "lipcow": 7, "sierpniow": 8, "wrzesniow": 9, "pazdziernikow": 10, "listopadow": 11, "grudniow": 12,
}
_MONTH_ADJECTIVE = rf"({'|'.join(_MONTH_ADJECTIVES)})(?:y|a|e|ej|ym|ego|ych|ymi|emu)"
_DATED_NOUN = (
    r"(?:rozmow|wywiad|wystapieni|przemowieni|oswiadczeni|konferencj|spotkani|posiedzeni|szczyt|szczyci|wizyt|"
    r"glosowani|debat|debaci|wyrok|orzeczeni|decyzj|atak|nalot|uderzeni|raport|sondaz|publikacj|wpis|protes|"
    r"demonstracj|wybor|referendum)[a-z]*"
)
_MONTH_ADJECTIVE_PREPOSITION = r"(?:w|we|na|po|podczas|w trakcie|w czasie)"
_MONTH_ADJECTIVE_YEAR = r"(?:(tegoroczn|ubiegloroczn|zeszloroczn)[a-z]+ )?"
_MONTH_ADJECTIVE_DATE_RE = re.compile(
    rf"(?:{_MONTH_ADJECTIVE_PREPOSITION} )?{_MONTH_ADJECTIVE_YEAR}{_MONTH_ADJECTIVE}(?: {_DATED_NOUN})?"
)


def resolve_month_adjective_date(date_text: str, quote: str, reference_date: datetime.date | None) -> dict | None:
    """Month of "marcowej" in "w marcowej rozmowie"; the year follows the reference date as for "w marcu"."""
    if reference_date is None:
        return None
    match = _MONTH_ADJECTIVE_DATE_RE.fullmatch(" ".join(unidecode(date_text or "").casefold().split()).rstrip("."))
    if not match:
        return None
    stem = match.group(2)
    used = re.search(
        rf"\b{_MONTH_ADJECTIVE_PREPOSITION} {_MONTH_ADJECTIVE_YEAR}{stem}[a-z]+ (?:[a-z-]+ ){{0,2}}?{_DATED_NOUN}\b",
        " ".join(unidecode(_comparable_quote_text(quote)).casefold().split()),
    )
    if not used:
        return None
    month, qualifier = _MONTH_ADJECTIVES[stem], match.group(1) or used.group(1)
    if qualifier:
        year = reference_date.year - (qualifier != "tegoroczn")
    else:
        year = reference_date.year - (month > reference_date.month)
    return _date_result(
        "month", year, datetime.date(year, month, 1),
        datetime.date(year, month, calendar.monthrange(year, month)[1]),
    )


def _complete_array_prefix(raw: str) -> str | None:
    """Return a JSON array containing all complete top-level objects in a truncated array."""
    array_start = raw.find("[")
    if array_start < 0:
        return None

    in_string = escaped = False
    array_depth = object_depth = 0
    last_complete_object = None
    for position, character in enumerate(raw[array_start:], start=array_start):
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
            continue
        if character == '"':
            in_string = True
        elif character == "[":
            array_depth += 1
        elif character == "]":
            array_depth -= 1
        elif character == "{":
            object_depth += 1
        elif character == "}":
            object_depth -= 1
            if array_depth == 1 and object_depth == 0:
                last_complete_object = position

    if last_complete_object is None:
        return None
    return raw[array_start:last_complete_object + 1].rstrip().rstrip(",") + "]"


def _readable_objects(raw: str) -> list[dict]:
    """Every event object that parses on its own, from an answer that is not valid JSON as a whole.

    The model sometimes breaks a single object (``"type": "event": "event"``) or is cut off in the middle of one.
    """
    decoder = json.JSONDecoder()
    found = []
    start = raw.find("{")
    while start >= 0:
        try:
            item, end = decoder.raw_decode(raw, start)
        except json.JSONDecodeError:
            start = raw.find("{", start + 1)
            continue
        if "date_text" in item or "quote" in item:
            found.append(item)
        start = raw.find("{", end)
    return found


def _parse_events_response(raw_response: str) -> tuple[list[dict], bool]:
    """Parse an event list and report whether the original JSON was invalid."""
    raw = (raw_response or "").strip()
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", raw, re.IGNORECASE | re.DOTALL)
    if fence:
        raw = fence.group(1).strip()
    invalid_json = False
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        invalid_json = True
        payload = _readable_objects(raw)
        if not payload:
            logger.warning("timeline LLM returned invalid JSON that could not be recovered")
            return [], True
    if isinstance(payload, dict):
        payload = payload.get("events", payload.get("wydarzenia", []))
    if not isinstance(payload, list):
        return [], invalid_json
    return [item for item in payload if isinstance(item, dict)], invalid_json


def parse_events_response(raw_response: str) -> list[dict]:
    """Parse a JSON event list, recovering complete objects from a truncated array."""
    events, _invalid_json = _parse_events_response(raw_response)
    return events


def _normalize_quote_typography(value: str) -> str:
    return " ".join(value.translate(_TYPOGRAPHY_TRANSLATION).split())


# Reader markers the cleaner leaves in `text_md`/`text` ("Epstein [link3] przyjechał"). A model quotes the sentence
# without them, so both sides are compared with the marker (and the space before it) removed.
_REFERENCE_MARKER_RE = re.compile(r"\s*\[(?:link|img)\d+\]")


def _comparable_quote_text(value: str) -> str:
    # Markdown bold in the text ("**koncepcję … odstraszania,**") is dropped by the model's quote too.
    return _normalize_quote_typography(_REFERENCE_MARKER_RE.sub("", value).replace("**", ""))


def _quote_is_grounded(quote: str, fragment: str) -> bool:
    return bool(quote.strip()) and _comparable_quote_text(quote) in _comparable_quote_text(fragment)


_QUOTE_WRAPPING = " \"'„“”‟«»‘’‚‛"


def _grounded_quote(quote: str, fragment: str) -> str | None:
    """The quote as the fragment spells it, or ``None``.

    A model often changes the case of the first letter, ends with a period a sentence the text continues, or wraps
    the quote in quotation marks of its own.
    """
    trimmed = quote.rstrip(" .")
    for candidate in (quote, trimmed, trimmed.strip(_QUOTE_WRAPPING).rstrip(" .")):
        for variant in (candidate, candidate[:1].swapcase() + candidate[1:]):
            if _quote_is_grounded(variant, fragment):
                return variant
    return None


def split_timeline_fragments(text: str, max_chars: int = MAX_FRAGMENT_CHARS) -> list[str]:
    """Split long chapters at paragraph boundaries, hard-splitting only oversized paragraphs."""
    paragraphs = re.split(r"\n\s*\n", text.strip())
    fragments: list[str] = []
    current: list[str] = []
    current_length = 0
    for paragraph in paragraphs:
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if len(paragraph) > max_chars:
            if current:
                fragments.append("\n\n".join(current))
                current, current_length = [], 0
            fragments.extend(paragraph[start:start + max_chars] for start in range(0, len(paragraph), max_chars))
            continue
        separator = 2 if current else 0
        if current and current_length + separator + len(paragraph) > max_chars:
            fragments.append("\n\n".join(current))
            current, current_length = [], 0
            separator = 0
        current.append(paragraph)
        current_length += separator + len(paragraph)
    if current:
        fragments.append("\n\n".join(current))
    return fragments


# The same check in code, narrow on purpose: comparison phrases that lead to the date, and a bare "jak" only when the
# date closes the clause - "po tym jak w 2014 roku Rosja zajęła Krym" and "jak w 2014 roku, kiedy ..." are events.
_COMPARISON_BEFORE_DATE_RE = re.compile(
    r"\b(?:na wzor|na miare|w stylu|porownywaln\w* (?:do|z|ze)|przypominajac\w*|niczym) (?:[\w-]+ ){0,4}$"
)
_AS_BEFORE_DATE_RE = re.compile(r"\bjak (?:[\w-]+ ){0,3}$")
_CLAUSE_END_AFTER_DATE_RE = re.compile(r"(?: (?:roku|r\.))?(?:$|[.,;:!?)\"](?! ?(?:kiedy|gdy|gdzie)\b))")


def is_comparison_date(date_text: str, quote: str) -> bool:
    """True when every occurrence of ``date_text`` in ``quote`` only dates something used as a comparison."""
    needle = " ".join(unidecode(date_text).casefold().split())
    haystack = " ".join(unidecode(_normalize_quote_typography(quote)).casefold().split())
    if not needle:
        return False
    found = list(re.finditer(rf"(?<!\w){re.escape(needle)}(?!\w)", haystack))
    return bool(found) and all(
        _COMPARISON_BEFORE_DATE_RE.search(haystack[:match.start()])
        or (_AS_BEFORE_DATE_RE.search(haystack[:match.start()])
            and _CLAUSE_END_AFTER_DATE_RE.match(haystack, match.end()))
        for match in found
    )


# Statements the model still returns although the rule above forbids them. The check is deliberately narrow:
# scientific work and books only (the publication of a report or a law may itself be an event), and either a
# sentence that opens with such a noun and says what it is about / shows / was published, or one that says a
# publication appeared. "Po opublikowaniu badania wybuchły protesty" (an event that follows a study) is kept.
_PUBLICATION_NOUN = (
    r"(?:badani[ae]|studium|metaanaliz\w*|artyku[łl]\s+naukow\w*|prac[aey]\s+naukow\w*|"
    r"publikacj\w*\s+naukow\w*|ksi[ąa][żz]k\w*)"
)
_PUBLISHED_VERB = (
    r"(?:opublikowano|opublikowa[łl]\w*|ukaza[łl]\w*\s+si[ęe]|zosta[łl]\w*\s+opublikowan\w*|wydano)"
)
_PUBLICATION_STATEMENT_RE = re.compile(
    rf"^\W*(?:(?:w\s+)?\d{{4}}\s*(?:r\.?|roku)?\W*)?{_PUBLICATION_NOUN}\b[^.]{{0,200}}?"
    r"\b(?:opublikowa\w*|ukaza\w*|wydan\w*|przedstawi\w*|prezentuj\w*|wykaza\w*|pokaza\w*|wskazuj\w*|"
    r"przeprowadz\w*|na\s+temat|dotycz\w*|poświęcon\w*)"
    rf"|^[^.]{{0,50}}?\b{_PUBLISHED_VERB}\b\s+(?:\w+\s+){{0,3}}?{_PUBLICATION_NOUN}\b",
    re.IGNORECASE,
)


_SOURCE_TYPE_WORDS = {"source", "zrodlo", "źródło", "publication", "publikacja"}


def is_publication_statement(description: str) -> bool:
    """True for a description that only reports that a study, report or book appeared."""
    return bool(_PUBLICATION_STATEMENT_RE.search(" ".join((description or "").split())))


YEAR_FROM_REFERENCE_NOTE = " (rok ustalony z daty publikacji dokumentu, nie podany w tekście)"
DATE_FROM_REFERENCE_NOTE = " (data ustalona z daty publikacji dokumentu, nie podana w tekście)"
# A document without ``published_on`` falls back to the day it was ingested (``event_reference_date``); the note must
# not claim a publication date then, because the ingestion day can lie far after the real publication.
YEAR_FROM_INGESTION_NOTE = " (rok ustalony z daty dodania dokumentu do bazy, brak daty publikacji; nie podany w tekście)"
DATE_FROM_INGESTION_NOTE = " (data ustalona z daty dodania dokumentu do bazy, brak daty publikacji; nie podana w tekście)"
REFERENCE_PUBLISHED = "published"
REFERENCE_INGESTED = "ingested"
KNOWLEDGE_YEAR_NOTE =" (rok ustalony przez model z jego wiedzy, nie odczytany z tekstu)"
DATE_ORIGIN_NOTES = (
    YEAR_FROM_REFERENCE_NOTE, DATE_FROM_REFERENCE_NOTE, YEAR_FROM_INGESTION_NOTE, KNOWLEDGE_YEAR_NOTE,
)


def strip_date_origin_note(text: str) -> str:
    """The wording without the remark about where the date came from: it belongs to the entry, not to a title."""
    for note in DATE_ORIGIN_NOTES:
        text = text.replace(note.strip(), "")
    return " ".join(text.split()).replace(" .", ".")
_KNOWLEDGE_MIN_YEAR = 500
_KNOWLEDGE_MAX_YEAR = 2100


def _knowledge_date(candidate: dict) -> dict | None:
    """Date of a candidate whose ``year`` the model supplied from its own knowledge; None when it is unusable."""
    year = candidate.get("year")
    if isinstance(year, bool) or not isinstance(year, (int, str)):
        return None
    try:
        year = int(str(year).strip())
    except ValueError:
        return None
    if not _KNOWLEDGE_MIN_YEAR <= year <= _KNOWLEDGE_MAX_YEAR:
        return None
    return _date_result("year", year, datetime.date(year, 1, 1), datetime.date(year, 12, 31))


def prompt_variables(
    fragment: str,
    temporal_hints: list[dict] | None = None,
    reference_date: datetime.date | None = None,
    knowledge: bool = False,
    reference_source: str = REFERENCE_PUBLISHED,
) -> dict:
    return {
        "fragment": fragment,
        "temporal_hints": temporal_hints or [],
        "reference_date": reference_date.isoformat() if reference_date else "",
        "reference_source": reference_source if reference_date else "",
        "knowledge": knowledge,
    }


def extract_fragment_events(
    fragment: str,
    chapter_position: int | None,
    model: str,
    *,
    document_id: int | None = None,
    temporal_hints: list[dict] | None = None,
    reference_date: datetime.date | None = None,
    knowledge: bool = False,
    reference_source: str = REFERENCE_PUBLISHED,
    template: prompt_templates.ResolvedTemplate | None = None,
) -> tuple[list[dict], dict]:
    """Make one LLM call and retain only grounded events with normalizable dates.

    ``knowledge`` lets the model supply the year of a historical event the text only names (see ``KNOWLEDGE_RULE``).
    """
    task = prompt_templates.TASK_TIMELINE_EVENTS
    variables = prompt_variables(fragment, temporal_hints, reference_date, knowledge, reference_source)
    prompt = prompt_templates.render_with_fallback(
        task, task, template or prompt_templates.load_active_prompt(task, task),
        lambda selected: prompt_templates.render_chapter_prompt(selected, **variables),
    )
    response = ai_ask(
        prompt.user,
        model=model, temperature=0.1, max_token_count=4000,
        operation=task,
        document_id=document_id,
        prompt_version=prompt.label,
    )
    candidates, invalid_json = _parse_events_response(response.response_text)
    events, report = validate_fragment_events(
        candidates, fragment, chapter_position, reference_date=reference_date, knowledge=knowledge,
        reference_source=reference_source,
    )
    for item in events + report["sources"]:
        item["prompt_version"] = prompt.label
    return events, {
        **report,
        "invalid_json": int(invalid_json),
        "ner_hint_count": len(temporal_hints or []),
        **usage_report(response.usage).as_dict(),
    }


_COMPACT_NUMERIC_DATE_RE = re.compile(r"\s*[0-3]?\d[./-][01]?\d[.]?\s*")


def _is_ungrounded_numeric_date(date_text: str, quote: str) -> bool:
    """A bare ``d/m`` date (``2/3``, ``2.03``) that the event's own quote does not contain.

    The model sometimes lifts a fraction from another sentence ("większość 2/3 głosów") as the event's date.
    """
    if not _COMPACT_NUMERIC_DATE_RE.fullmatch(date_text or ""):
        return False
    return date_text.strip().rstrip(".") not in (quote or "")


def validate_fragment_events(
    candidates: list[dict], fragment: str, chapter_position: int | None, *,
    reference_date: datetime.date | None = None, knowledge: bool = False,
    reference_source: str = REFERENCE_PUBLISHED,
) -> tuple[list[dict], dict]:
    """Use the same grounding and date validation for every timeline prompt."""
    events: list[dict] = []
    sources: list[dict] = []
    rejected_quote = rejected_date = rejected_comparison = knowledge_dates = 0
    for candidate in candidates:
        date_text = str(candidate.get("date_text") or "").strip()
        description = str(candidate.get("description") or "").strip()
        quote = str(candidate.get("quote") or "").strip()
        quote = _grounded_quote(quote, fragment)
        if not description or quote is None:
            rejected_quote += 1
            continue
        # The model says what the entry is; the sentence check catches a publication it labelled an event. Such an
        # entry is not dropped: it is kept as an information source (stored for review by the caller).
        declared = str(candidate.get("type") or "").strip().casefold()
        if declared in _SOURCE_TYPE_WORDS or is_publication_statement(description):
            sources.append({
                "chapter_position": chapter_position,
                "date_text": date_text,
                "description": description,
                "anchor_quote": quote,
            })
            continue
        # In the knowledge mode a recalled event ("Monachium 38") is wanted as an entry of its own.
        if not knowledge and is_comparison_date(date_text, quote):
            rejected_comparison += 1
            continue
        if _is_ungrounded_numeric_date(date_text, quote):
            # "2/3" taken from "większości 2/3" is a fraction, not 2 March: a bare d/m must stand in the quote.
            rejected_date += 1
            continue
        relative_to = str(candidate.get("relative_to") or "").strip()
        normalized_date = normalize_date_text(date_text, reference_date)
        counted_from_text = False
        if normalized_date is None:
            normalized_date = resolve_offset_date(date_text, relative_to, quote, fragment, reference_date)
            if normalized_date is not None:
                counted_from_text = True
                description += f" (data wyliczona z tekstu: „{date_text}” względem „{relative_to}”"
                if not re.search(r"\d{4}", relative_to):
                    ingested = reference_source == REFERENCE_INGESTED
                    description += f", rok z daty {'dodania dokumentu do bazy' if ingested else 'publikacji'}"
                description += ")"
        month_adjective = False
        if normalized_date is None:
            normalized_date = resolve_month_adjective_date(date_text, quote, reference_date)
            month_adjective = normalized_date is not None
        if normalized_date is None and knowledge:
            normalized_date = _knowledge_date(candidate)
            if normalized_date is not None:
                knowledge_dates += 1
                description += KNOWLEDGE_YEAR_NOTE
                date_text = date_text or str(normalized_date["sort_year"])
        if normalized_date is None:
            rejected_date += 1
            continue
        from_reference = normalized_date["date_precision"] in ("day", "month") or bool(
            _RELATIVE_YEAR_RE.fullmatch(unidecode(" ".join(date_text.split())).casefold())
        )
        if not counted_from_text and from_reference and not re.search(r"\d{4}", date_text):
            stated = month_adjective or re.search(rf"\d|\b(?:{_MONTH_PATTERN})\b", unidecode(date_text).casefold())
            ingested = reference_source == REFERENCE_INGESTED
            if stated:
                description += YEAR_FROM_INGESTION_NOTE if ingested else YEAR_FROM_REFERENCE_NOTE
            else:
                description += DATE_FROM_INGESTION_NOTE if ingested else DATE_FROM_REFERENCE_NOTE
        events.append({
            "chapter_position": chapter_position,
            "date_text": date_text,
            "description": description,
            "anchor_quote": quote,
            **normalized_date,
        })
    return events, {
        "rejected_without_quote": rejected_quote,
        "rejected_without_date": rejected_date,
        "rejected_comparison_date": rejected_comparison,
        "knowledge_dates": knowledge_dates,
        "publications": len(sources),
        "sources": sources,
    }


def _editor_chapter(doc, position: int) -> dict:
    """One chapter numbered like ``/ner/:id`` does: preamble = 0, each ``##`` chapter 1, 2, ...

    An article without ``##`` headings is one preamble section, so chapter 0 is the whole text.
    """
    from library.transcript_chapter_boundaries import parse_sections

    text = doc.text or doc.text_md or ""
    if not text.strip():
        raise ValueError("document has no usable text")
    number = 0
    for section in parse_sections(text):
        if section.heading:
            number += 1
        elif not section.body.strip():
            continue
        if number == position:
            if not section.body.strip():
                raise ValueError(f"chapter {position} is empty")
            title = section.heading.lstrip("# ").strip() or doc.title or "Dokument"
            return {"position": position, "title": title, "text": section.body}
    raise ValueError(f"chapter {position} not found")


def _chapters_for_document(
    doc, selected_position: int | None = None, *, editor_numbering: bool = False,
) -> list[dict]:
    if editor_numbering and selected_position is not None:
        return [_editor_chapter(doc, selected_position)]
    text = doc.text_md or doc.text or ""
    if not text.strip():
        raise ValueError("document has no usable text")
    chapters = detect_chapters(text)
    if not chapters:
        if selected_position is not None:
            raise ValueError("document has no detectable chapters")
        return [{"position": None, "title": doc.title or "Dokument", "text": text}]
    selected = [chapter for chapter in chapters if selected_position in (None, chapter["position"])]
    if selected_position is not None and not selected:
        raise ValueError(f"chapter {selected_position} not found")
    return [
        {
            "position": chapter["position"],
            "title": chapter["title"],
            "text": text[chapter["char_start"]:chapter["char_end"]],
        }
        for chapter in selected
    ]


def extract_document_events(
    session, doc, model: str | None = None, *, chapter_position: int | None = None, editor_numbering: bool = False,
    knowledge: bool = False,
) -> dict:
    """Extract events without mutating the session; return events and per-chapter reports."""
    selected_model = model or load_config().get("TIMELINE_MODEL") or DEFAULT_TIMELINE_MODEL
    temporal_candidates = load_temporal_candidates(session, doc)
    events: list[dict] = []
    publication_sources: list[dict] = []
    chapter_reports: list[dict] = []
    reference_date = event_reference_date(doc)
    reference_source = event_reference_source(doc)
    task = prompt_templates.TASK_TIMELINE_EVENTS
    template = prompt_templates.load_active_prompt(task, task)
    for chapter in _chapters_for_document(doc, chapter_position, editor_numbering=editor_numbering):
        chapter_events: list[dict] = []
        fragment_reports: list[dict] = []
        for fragment in split_timeline_fragments(chapter["text"]):
            temporal_hints = fragment_temporal_hints(fragment, temporal_candidates)
            extracted, report = extract_fragment_events(
                fragment, chapter["position"], selected_model, document_id=getattr(doc, "id", None),
                temporal_hints=temporal_hints, reference_date=reference_date, knowledge=knowledge,
                reference_source=reference_source, template=template,
            )
            chapter_events.extend(extracted)
            publication_sources.extend(report.get("sources", []))
            fragment_reports.append(report)
        events.extend(chapter_events)
        chapter_reports.append({
            "chapter_position": chapter["position"],
            "chapter_title": chapter["title"],
            "events": len(chapter_events),
            "rejected_without_quote": sum(r["rejected_without_quote"] for r in fragment_reports),
            "rejected_without_date": sum(r["rejected_without_date"] for r in fragment_reports),
            "knowledge_dates": sum(r.get("knowledge_dates", 0) for r in fragment_reports),
            "publications": sum(r.get("publications", 0) for r in fragment_reports),
            "invalid_json": sum(r["invalid_json"] for r in fragment_reports),
            "ner_hint_count": sum(r.get("ner_hint_count", 0) for r in fragment_reports),
            **combine_usage_reports(fragment_reports),
        })
    return {
        "model": selected_model, "events": events, "publication_sources": publication_sources,
        "chapters": chapter_reports,
    }


def event_reference_date(doc) -> datetime.date | None:
    ingested_at = getattr(doc, "ingested_at", None)
    return getattr(doc, "published_on", None) or (
        ingested_at.date() if isinstance(ingested_at, datetime.datetime) else ingested_at
    )


def event_reference_source(doc) -> str:
    """``published`` when the reference date is the document's publication date, else ``ingested``."""
    return REFERENCE_PUBLISHED if getattr(doc, "published_on", None) else REFERENCE_INGESTED


def load_temporal_candidates(session, doc) -> list:
    if session is None or getattr(doc, "id", None) is None:
        return []
    return list(session.scalars(
        select(NerTemporalCandidate)
        .where(NerTemporalCandidate.document_id == doc.id)
        .order_by(NerTemporalCandidate.char_start, NerTemporalCandidate.id)
    ).all())


def fragment_temporal_hints(fragment: str, candidates: list) -> list[dict]:
    fragment_lower = fragment.casefold()
    return [
        {"entity_type": candidate.entity_type, "raw_text": candidate.raw_text}
        for candidate in candidates if candidate.raw_text.casefold() in fragment_lower
    ][:40]


_MIN_PASSAGE_OVERLAP = 20


def passage_key(value: str | None) -> str:
    """Whitespace-, case- and typography-insensitive form of a quoted passage."""
    return _normalize_quote_typography(value or "").casefold()


def is_ignored_passage(event: dict, ignored_passages: list[str]) -> bool:
    """True when a new proposal quotes a passage the reader dismissed (same text, or one contains the other).

    The model cuts the same sentence differently from run to run, so equality is not enough; a containment of at
    least ``_MIN_PASSAGE_OVERLAP`` characters counts as the same passage.
    """
    quote = passage_key(event.get("anchor_quote") or event.get("description"))
    if not quote:
        return False
    for ignored in ignored_passages:
        if not ignored:
            continue
        if quote == ignored:
            return True
        shorter, longer = sorted((quote, ignored), key=len)
        if len(shorter) >= _MIN_PASSAGE_OVERLAP and shorter in longer:
            return True
    return False


def refresh_document_events(
    session, doc, model: str | None = None, *, chapter_position: int | None = None, editor_numbering: bool = False,
    knowledge: bool = False,
) -> dict:
    """Replace stored derived events for a document, or one explicitly selected chapter.

    ``editor_numbering`` reads ``chapter_position`` as the ``/ner/:id`` editor does (preamble = 0) and stores the
    rows under that number, which is what ``GET /document/<id>/events?chapter_position=`` filters by.
    """
    result = extract_document_events(
        session, doc, model, chapter_position=chapter_position, editor_numbering=editor_numbering,
        knowledge=knowledge,
    )
    return store_document_events(session, doc, result, chapter_position=chapter_position)


def events_run_succeeded(result: dict) -> bool:
    """False when nothing usable came out of the answer."""
    report = (result.get("chapters") or [{}])[0]
    if result.get("kept_previous") or report.get("invalid_json"):
        return False
    rejected = report.get("rejected_without_quote", 0) or report.get("rejected_without_date", 0)
    return bool(result.get("events") or result.get("publication_sources")) or not rejected


def store_document_events(session, doc, result: dict, *, chapter_position: int | None = None) -> dict:
    """Store already validated timeline events and publication sources.

    When part of a model answer was unreadable and there are earlier proposals, nothing is changed
    (``kept_previous``): a partial result must not delete them.
    """
    protected = or_(
        DocumentEvent.ignored_at.is_not(None),
        DocumentEvent.review_requested_at.is_not(None),
        select(GeoEventSource.id).where(GeoEventSource.document_event_id == DocumentEvent.id).exists(),
    )
    scope = [DocumentEvent.document_id == doc.id, ~protected]
    if chapter_position is not None:
        scope.append(DocumentEvent.chapter_position == chapter_position)
    if (any(report.get("invalid_json") for report in result.get("chapters", []))
            and session.scalars(select(DocumentEvent.id).where(*scope).limit(1)).first() is not None):
        logger.warning("timeline doc=%s: unreadable model answer, previous events kept", doc.id)
        result.update(kept_previous=True, events=[], rows=[], publication_names=[], skipped_ignored=0)
        return result
    # Keep dismissed, promoted and flagged proposals and suppress new copies of those passages.
    ignored = session.scalars(select(DocumentEvent).where(
        DocumentEvent.document_id == doc.id, protected,
    )).all()
    ignored_passages = [passage_key(row.anchor_quote or row.description) for row in ignored]
    kept = [event for event in result["events"] if not is_ignored_passage(event, ignored_passages)]
    result["skipped_ignored"] = len(result["events"]) - len(kept)
    result["events"] = kept
    session.execute(delete(DocumentEvent).where(*scope))
    rows = [
        DocumentEvent(document_id=doc.id, **event)
        for event in result["events"]
    ]
    session.add_all(rows)
    result["rows"] = rows
    # A publication the model found is not an event: it is stored as an information source awaiting review.
    from library.document_event_sources import save_detected_publications

    result["publication_names"] = save_detected_publications(session, doc.id, result.get("publication_sources", []))
    doc.enrichment_run_at = datetime.datetime.now()
    logger.info(
        "timeline doc=%s: extracted %d events, %d publications", doc.id, len(rows), len(result["publication_names"]),
    )
    return result
