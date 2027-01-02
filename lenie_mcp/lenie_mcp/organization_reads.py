"""Registry projections and REST reads shared by the cleanup tools."""

from __future__ import annotations

from .client import LenieClient, LenieError

PAGE_LIMIT = 25
_LIST_FIELDS = ("id", "canonical_name", "organization_type", "document_count")
_ORG_FIELDS = (
    *_LIST_FIELDS,
    "description",
    "website",
    "wikipedia_url",
    "headquarters_address",
    "obsidian_note_path",
    "primary_note_document_id",
    "founded_on",
    "dissolved_on",
)
_DOCUMENT_FIELDS = (
    "id",
    "link_id",
    "title",
    "byline",
    "document_type",
    "raw_mention",
    "mention_count",
    "review_status",
)
_ENTITY_FIELDS = ("id", "text", "count", "organization_id", "organization_review_status", "person_id")


def select_fields(row: dict, fields: tuple[str, ...], text_limit: int = 250) -> dict:
    return {
        key: value[:text_limit] if isinstance(value, str) else value
        for key in fields
        if (value := row.get(key)) is not None
    }


def page(rows: list, offset: int, limit: int, total: int | None = None) -> dict:
    total = len(rows) if total is None else total
    end = offset + len(rows)
    return {
        "items": rows,
        "total": total,
        "offset": offset,
        "limit": limit,
        "next_offset": end if rows and end < total else None,
    }


def local_page(rows: list, offset: int, limit: int) -> dict:
    return page(rows[offset : offset + limit], offset, limit, len(rows))


def document_entities(client: LenieClient, document_id: int) -> list[dict]:
    data = client.get("/website_entities", id=document_id)
    return sorted(
        ({**row, "entity_type": kind} for kind, rows in data["entities"].items() for row in rows),
        key=lambda row: row["id"],
    )


def list_organizations(client: LenieClient, query: str, organization_type: str | None, offset: int, limit: int) -> dict:
    limit, offset = min(max(1, limit), PAGE_LIMIT), max(0, offset)
    result = client.get("/organizations", q=query[:250], type=organization_type, offset=offset, limit=limit)
    rows = [
        {
            **select_fields(row, _LIST_FIELDS),
            "organization_type": row["organization_type"],
            "aliases": [alias[:250] for alias in row["aliases"][:5]],
            "alias_count": len(row["aliases"]),
        }
        for row in result["entries"]
    ]
    return page(rows, result["offset"], result["limit"], result["total"])


def get_organization(client: LenieClient, organization_id: int, offset: int, limit: int) -> dict:
    limit, offset = min(max(1, limit), PAGE_LIMIT), max(0, offset)
    path = f"/organizations/{organization_id}"
    org = client.get(path)
    countries = client.get(f"{path}/countries")["countries"]
    documents = client.get(f"{path}/documents")["documents"]
    aliases = sorted(org["aliases"], key=lambda row: row["id"])
    countries = sorted(countries, key=lambda row: row["id"])
    documents.sort(key=lambda row: (-row["mention_count"], row["link_id"]))
    source = None
    # The per-organization GET omits the binding. Document provenance exposes it by organization_id.
    # Probe the first linked document, if any. An absent result does not establish that no source is bound.
    if documents:
        links = client.get(f"/document/{documents[0]['id']}/information_sources", include_rejected=1)["entries"]
        source = next(
            (
                select_fields(link, ("source_id", "canonical_name", "source_type", "domain"))
                for link in links
                if link["organization_id"] == organization_id
            ),
            None,
        )
    return {
        **select_fields(org, _ORG_FIELDS, text_limit=500),
        "organization_type": org["organization_type"],
        "aliases": local_page([select_fields(row, ("id", "alias", "alias_kind")) for row in aliases], offset, limit),
        "countries": local_page(
            [select_fields(row, ("id", "country_slug", "name_pl", "relation", "note")) for row in countries],
            offset,
            limit,
        ),
        "documents": local_page([select_fields(row, _DOCUMENT_FIELDS) for row in documents], offset, limit),
        "information_source": source,
        "information_source_lookup": "First linked document's provenance; a missing result is inconclusive.",
    }


def list_document_entities(client: LenieClient, document_id: int, offset: int, limit: int, allow_private: bool) -> dict:
    limit, offset = min(max(1, limit), PAGE_LIMIT), max(0, offset)
    doc = client.get("/website_get", id=document_id, include_text=0)
    if doc.get("is_private") and not allow_private:
        raise LenieError("Private document: obtain explicit user approval before setting allow_private=true.")
    rows = [
        {
            **select_fields(row, (*_ENTITY_FIELDS, "entity_type")),
            "variants": [v[:200] for v in row["variants"][:8]],
            "variant_count": len(row["variants"]),
        }
        for row in document_entities(client, document_id)
    ]
    return {"document_id": document_id, **local_page(rows, offset, limit)}
