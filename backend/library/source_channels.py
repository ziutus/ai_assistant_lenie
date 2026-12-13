"""Knowledge-source channels and capture matching. The caller owns the transaction."""

from urllib.parse import urlsplit

from sqlalchemy import func, select

from library.author_service import get_document_authors
from library.db.models import DiscoverySource, Document, Person, SourceChannel, SourcePerson

PLATFORMS = {"youtube", "spotify", "patronite", "website", "other"}
HOSTS = {
    "youtube": {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"},
    "spotify": {"open.spotify.com"},
}
FIELDS = ("id", "platform", "name", "external_id", "url", "is_paid", "subscribed")


def platform_for_url(url):
    try:
        parsed = urlsplit(url or "")
        if parsed.scheme.lower() not in {"http", "https"}:
            return None
        return next((platform for platform, hosts in HOSTS.items() if parsed.hostname in hosts), None)
    except (ValueError, TypeError):
        return None


def validate_fields(body, *, partial=False):
    if not isinstance(body, dict) or set(body) - set(FIELDS[1:]):
        raise ValueError("Nieprawidłowe pola kanału.")
    if not partial and not {"platform", "name"} <= body.keys():
        raise ValueError("Podaj platformę i nazwę kanału.")
    result = dict(body)
    if "platform" in body and (not isinstance(body["platform"], str) or body["platform"] not in PLATFORMS):
        raise ValueError("Nieznana platforma.")
    if "name" in body and (not isinstance(body["name"], str) or not body["name"].strip()):
        raise ValueError("Podaj nazwę kanału.")
    for field in ("external_id", "url"):
        if field in body:
            value = body[field]
            if value is not None and not isinstance(value, str):
                raise ValueError(f"Nieprawidłowa wartość: {field}.")
            result[field] = value.strip() or None if value is not None else None
    if result.get("external_id") and len(result["external_id"]) > 200:
        raise ValueError("Identyfikator kanału jest za długi.")
    if result.get("url"):
        try:
            parsed = urlsplit(result["url"])
            if parsed.scheme not in {"http", "https"} or not parsed.hostname or any(
                char.isspace() for char in result["url"]
            ):
                raise ValueError
            parsed.port
        except ValueError:
            raise ValueError("Podaj prawidłowy adres HTTP lub HTTPS.") from None
    for field in ("is_paid", "subscribed"):
        if field in body and not isinstance(body[field], bool):
            raise ValueError("Opcje płatności i subskrypcji muszą być wartościami logicznymi.")
    return result


def channel_dict(session, channel):
    count = 0
    if channel.platform in HOSTS:
        # Match the entire authority host, never a hostname occurring in a path or suffix.
        hosts = "|".join(host.replace(".", r"\.") for host in sorted(HOSTS[channel.platform]))
        pattern = rf"^https?://([^/?#]*@)?({hosts})(:[0-9]+)?([/?#]|$)"
        count = session.scalar(select(func.count()).select_from(Document).where(
            func.lower(Document.byline) == channel.name.lower(), Document.url.op("~*")(pattern),
        )) or 0
    return {**{field: getattr(channel, field) for field in FIELDS}, "document_count": count}


def sources_for_person(session, person_id):
    rows = session.execute(select(DiscoverySource, SourcePerson.role).join(
        SourcePerson, SourcePerson.source_id == DiscoverySource.id,
    ).where(SourcePerson.person_id == person_id).order_by(DiscoverySource.name, DiscoverySource.id)).all()
    return [{"id": source.id, "name": source.name, "role": role, "channels": [
        channel_dict(session, channel) for channel in session.scalars(
            select(SourceChannel).where(SourceChannel.source_id == source.id).order_by(SourceChannel.id)
        ).all()
    ]} for source, role in rows]


CREATOR_ROLES = ("author", "host", "instructor")


def creators_for_document(session, document):
    """People to credit on a document page: its own authors, then those behind the channel named in the byline.

    Returns ``[{id, name, role}]``, each person once; a guest of a source is not its creator.
    """
    creators = {row["person_id"]: {"id": row["person_id"], "name": row["name"], "role": "author"}
                for row in get_document_authors(session, document.id)}
    byline = (document.byline or "").strip()
    if byline:
        source_ids = select(SourceChannel.source_id).where(func.lower(SourceChannel.name) == byline.lower())
        rows = session.execute(select(Person, SourcePerson.role).join(
            SourcePerson, SourcePerson.person_id == Person.id,
        ).where(
            SourcePerson.source_id.in_(source_ids), SourcePerson.role.in_(CREATOR_ROLES),
        ).order_by(SourcePerson.id)).all()
        for person, role in rows:
            creators.setdefault(person.id, {"id": person.id, "name": person.canonical_name, "role": role})
    return list(creators.values())


def match_channel(session, url, byline, external_id=None):
    platform = platform_for_url(url)
    if platform is None:
        return None
    if external_id is not None and (not isinstance(external_id, str) or len(external_id) > 200):
        raise ValueError("Invalid channel external id")
    if external_id:
        channel = session.scalars(select(SourceChannel).where(
            SourceChannel.platform == platform, SourceChannel.external_id == external_id,
        )).first()
        if channel is not None:
            return channel
    if not byline:
        return None
    channel = session.scalars(select(SourceChannel).where(
        SourceChannel.platform == platform, func.lower(SourceChannel.name) == byline.lower(),
    ).order_by(SourceChannel.id)).first()
    if channel is not None and not channel.external_id and external_id:
        channel.external_id = external_id
    return channel


def apply_channel_paywall(session, document, external_id=None):
    channel = match_channel(session, document.url, document.byline, external_id)
    if channel is not None and channel.is_paid:
        document.paywall = True
