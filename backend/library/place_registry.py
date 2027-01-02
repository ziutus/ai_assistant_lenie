"""Cross-document view of places: browse, Wikipedia link and alias profile.

Places are stored per document (``document_entities``); this module groups them by case-folded name and
joins the curated ``place_profiles`` row (matched by canonical name or alias). Nothing here writes to
``document_entities``.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from sqlalchemy import and_, case, func, literal, or_, select

from library.coordinated_geo_features import mention_count_expression
from library.db.models import Document, DocumentEntity, DocumentFacility, Facility, GeocodeCache, InfraGeometry, PlaceProfile
from library.facility_service import BASE_TYPES

PLACE_TYPES = ("geogName", "placeName")
MAX_ALIASES = 20
PLACE_KINDS = {"place", "pipeline", *BASE_TYPES}
# Country codes and final address components used by the Polish/English geocoder.
EUROPE_CODES = frozenset("""
    al ad at by be ba bg hr cy cz dk ee fi fr de gr hu is ie it xk lv li lt lu mt md mc me nl
    mk no pl pt ro sm rs sk si es se ch ua gb va
""".split())
EUROPE_NAMES = frozenset(name.strip() for name in """
    Albania|Andora|Andorra|Austria|Białoruś|Belarus|Belgia|Belgium|Belgique|België|Bośnia i Hercegowina|
    Bosnia and Herzegovina|Bułgaria|Bulgaria|Chorwacja|Croatia|Cypr|Cyprus|Czechy|Czechia|
    Czech Republic|Dania|Denmark|Estonia|Finlandia|Finland|Francja|France|Niemcy|Germany|
    Grecja|Greece|Węgry|Hungary|Islandia|Iceland|Irlandia|Ireland|Włochy|Italy|Kosowo|Kosovo|
    Łotwa|Latvia|Liechtenstein|Litwa|Lithuania|Luksemburg|Luxembourg|Malta|Mołdawia|Moldova|
    Monako|Monaco|Czarnogóra|Montenegro|Holandia|Niderlandy|Netherlands|Macedonia Północna|
    North Macedonia|Norwegia|Norway|Polska|Poland|Portugalia|Portugal|Rumunia|Romania|San Marino|
    Serbia|Słowacja|Slovakia|Słowenia|Slovenia|Hiszpania|Spain|Szwecja|Sweden|Szwajcaria|Switzerland|
    Ukraina|Ukraine|Wielka Brytania|Zjednoczone Królestwo|United Kingdom|Watykan|Vatican City
""".casefold().split("|"))


def place_mentions():
    """Common projection for the place list and its document drill-down."""
    base_counts = (
        select(DocumentFacility.place_entity_id.label("place_id"), func.sum(DocumentFacility.mention_count).label("count"))
        .join(Facility, Facility.id == DocumentFacility.facility_id)
        .where(Facility.facility_type.in_(BASE_TYPES))
        .group_by(DocumentFacility.place_entity_id)
        .subquery()
    )
    visible = or_(DocumentEntity.place_verification_status.is_(None),
                  DocumentEntity.place_verification_status != "rejected")
    remaining = mention_count_expression() - func.coalesce(base_counts.c.count, 0)
    places = (
        select(DocumentEntity.entity_text.label("name"), DocumentEntity.document_id,
               remaining.label("mentions"), DocumentEntity.geocode_id.is_not(None).label("located"),
               case((InfraGeometry.id.is_not(None), "pipeline"), else_="place").label("kind"),
               case((or_(DocumentEntity.place_verification_status.is_(None),
                         DocumentEntity.place_verification_status == "confirmed"), DocumentEntity.geocode_id))
               .label("country_geocode_id"))
        .outerjoin(base_counts, base_counts.c.place_id == DocumentEntity.id)
        .outerjoin(InfraGeometry, (InfraGeometry.query == DocumentEntity.entity_text)
                   & InfraGeometry.resolved.is_(True) & (InfraGeometry.kind == "pipeline"))
        .where(DocumentEntity.entity_type.in_(PLACE_TYPES), visible,
               or_(base_counts.c.place_id.is_(None), remaining > 0))
    )
    bases = (
        select(Facility.canonical_name, DocumentFacility.document_id, DocumentFacility.mention_count,
               literal(False), Facility.facility_type,
               case((or_(DocumentEntity.place_verification_status.is_(None),
                         DocumentEntity.place_verification_status == "confirmed"), DocumentEntity.geocode_id)))
        .select_from(DocumentFacility)
        .join(Facility, Facility.id == DocumentFacility.facility_id)
        .join(DocumentEntity, DocumentEntity.id == DocumentFacility.place_entity_id)
        .where(Facility.facility_type.in_(BASE_TYPES), visible,
               DocumentEntity.document_id == DocumentFacility.document_id)
    )
    return places.union_all(bases).subquery()



def name_key(name: str) -> str:
    return re.sub(r"\s+", " ", name or "").strip().casefold()


def normalize_wikipedia_url(url: str | None) -> str | None:
    """Return an https ``*.wikipedia.org/wiki/...`` URL, None for an empty value, ValueError otherwise."""
    value = (url or "").strip()
    if not value:
        return None
    parsed = urlparse(value if "://" in value else f"https://{value}")
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not (host == "wikipedia.org" or host.endswith(".wikipedia.org")):
        raise ValueError("Adres musi wskazywać artykuł Wikipedii (np. https://pl.wikipedia.org/wiki/Janbu).")
    if not parsed.path.startswith("/wiki/") or len(parsed.path) <= len("/wiki/"):
        raise ValueError("Adres musi wskazywać artykuł Wikipedii (ścieżka /wiki/…).")
    return parsed._replace(scheme="https", fragment="").geturl()


def profile_index(session) -> dict[str, PlaceProfile]:
    """Every profile reachable by its canonical key or any alias key."""
    index: dict[str, PlaceProfile] = {}
    for profile in session.scalars(select(PlaceProfile)).all():
        index[profile.name_key] = profile
    for profile in session.scalars(select(PlaceProfile)).all():
        for alias in profile.aliases or []:
            index.setdefault(name_key(alias), profile)
    return index


def profile_to_dict(profile: PlaceProfile | None) -> dict | None:
    if profile is None:
        return None
    return {"id": profile.id, "canonical_name": profile.canonical_name, "wikipedia_url": profile.wikipedia_url,
            "aliases": list(profile.aliases or []), "note": profile.note}


def upsert_profile(session, name: str, *, wikipedia_url: str | None = None, aliases: list[str] | None = None,
                   note: str | None = None, set_fields: set[str]) -> PlaceProfile:
    """Create or update the profile named ``name``; only ``set_fields`` are written (others are kept)."""
    clean = re.sub(r"\s+", " ", name or "").strip()
    if not clean or len(clean) > 500:
        raise ValueError("Nazwa miejsca musi mieć od 1 do 500 znaków.")
    key = name_key(clean)
    profile = session.scalar(select(PlaceProfile).where(PlaceProfile.name_key == key))
    if profile is None:
        # Writing under an alias of an existing profile edits that profile instead of forking a second one.
        profile = profile_index(session).get(key)
    if profile is None:
        profile = PlaceProfile(canonical_name=clean, name_key=key, aliases=[])
        session.add(profile)
    if "wikipedia_url" in set_fields:
        profile.wikipedia_url = normalize_wikipedia_url(wikipedia_url)
    if "aliases" in set_fields:
        cleaned: list[str] = []
        for alias in aliases or []:
            alias = re.sub(r"\s+", " ", alias or "").strip()
            if alias and name_key(alias) != profile.name_key and alias.casefold() not in {a.casefold() for a in cleaned}:
                cleaned.append(alias)
        if len(cleaned) > MAX_ALIASES:
            raise ValueError(f"Najwyżej {MAX_ALIASES} aliasów.")
        profile.aliases = cleaned
    if "note" in set_fields:
        profile.note = (note or "").strip() or None
    session.flush()
    return profile


def list_places(session, *, query: str = "", only_with_wikipedia: bool = False, limit: int = 50, offset: int = 0,
                kind: str = "", region: str = ""):
    if kind and kind not in PLACE_KINDS:
        raise ValueError("Nieznany typ miejsca.")
    if region not in {"", "europe"}:
        raise ValueError("Nieznany region.")
    mentions = place_mentions().c
    key = func.lower(mentions.name)
    statement = (
        select(key.label("key"), func.min(mentions.name).label("name"), mentions.kind,
               func.count(func.distinct(mentions.document_id)).label("documents"),
               func.sum(mentions.mentions).label("mentions"), func.bool_or(mentions.located).label("located"))
        .group_by(key, mentions.kind)
    )
    if kind:
        statement = statement.where(mentions.kind == kind)
    if region:
        country_code = func.lower(GeocodeCache.raw["address"]["country_code"].astext)
        country_name = func.lower(func.btrim(func.regexp_replace(GeocodeCache.display_name, r"^.*,", "")))
        statement = statement.join(GeocodeCache, GeocodeCache.id == mentions.country_geocode_id).where(
            GeocodeCache.resolved.is_(True),
            or_(country_code.in_(EUROPE_CODES), and_(country_code.is_(None), country_name.in_(EUROPE_NAMES))),
        )
    needle = (query or "").strip().replace("%", "").replace("_", "")
    if needle:
        statement = statement.where(func.unaccent(mentions.name).ilike(func.unaccent(f"%{needle}%")))
    index = profile_index(session)
    if only_with_wikipedia:
        keys = [k for k, p in index.items() if p.wikipedia_url]
        statement = statement.where(key.in_(keys or [""]))
    total = session.scalar(select(func.count()).select_from(statement.subquery())) or 0
    rows = session.execute(statement.order_by(func.count(func.distinct(mentions.document_id)).desc(), key, mentions.kind)
                           .limit(limit).offset(offset)).all()
    from library.country_gazetteer import canonical_country_name

    items = []
    for row in rows:
        items.append({
            "key": row.key, "name": row.name, "kind": row.kind, "documents": row.documents, "mentions": int(row.mentions or 0),
            "located": bool(row.located), "is_country": canonical_country_name(row.name) is not None,
            "profile": profile_to_dict(index.get(row.key)),
        })
    return items, total


def place_detail(session, name: str, *, document_limit: int = 200, kind: str = "") -> dict:
    """Profile (if any) and documents mentioning the place under its name or any alias."""
    key = name_key(name)
    profile = profile_index(session).get(key)
    keys = {key}
    if profile is not None:
        keys |= {profile.name_key, *(name_key(a) for a in profile.aliases or [])}
    if kind and kind not in PLACE_KINDS:
        raise ValueError("Nieznany typ miejsca.")
    source = place_mentions()
    mentions = source.c
    statement = (
        select(Document.id, Document.title, Document.document_type,
               func.sum(mentions.mentions).label("mentions"),
               func.array_agg(func.distinct(mentions.name)).label("forms"))
        .join(source, mentions.document_id == Document.id)
        .where(func.lower(mentions.name).in_(keys))
        .group_by(Document.id)
        .order_by(func.sum(mentions.mentions).desc(), Document.id.desc())
        .limit(document_limit)
    )
    if kind:
        statement = statement.where(mentions.kind == kind)
    rows = session.execute(statement).all()
    return {
        "name": profile.canonical_name if profile is not None else name,
        "profile": profile_to_dict(profile),
        "documents": [{"id": r.id, "title": r.title, "document_type": r.document_type,
                       "mentions": int(r.mentions or 0), "forms": sorted(r.forms or [])} for r in rows],
    }
