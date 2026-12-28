"""Prepare and execute one-time cleanup proposals over the existing REST API."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
import unicodedata
from dataclasses import dataclass, replace
from threading import Lock

from .client import LenieClient, LenieError
from .organization_reads import document_entities
from .proposals import PROPOSAL_TTL_SECONDS, ProposalError

MAX_OPERATIONS = 25
# Operations on one entity row: several may share a document and an organization in one proposal.
ROW_OPS = {"delete_entity", "retype"}
MAX_PENDING = 64
MAX_SEARCH_MATCHES = 300
PLACES = {"placeName", "geogName"}
PERSON_OR_ORG = {"persName", "orgName"}
REVIEWABLE_TYPES = PLACES | PERSON_OR_ORG
PRODUCT_TYPES = {"productName", "eventName", "conceptName"}

OPERATION_FIELDS = {
    "merge": ("organization_id target_organization_id", "make_global_alias"),
    "rename": ("organization_id canonical_name", ""),
    "change_type": ("organization_id organization_type", ""),
    "add_country": ("organization_id country_slug relation", "note"),
    "delete_organization": ("organization_id", ""),
    "delete_alias": ("organization_id alias_id", ""),
    "delete_entity": ("document_id entity_id", "allow_private"),
    "split_organization": ("document_id entity_id parts", "allow_private"),
    "transcription_error": ("document_id entity_id correct_name", "allow_private"),
    "retype": ("document_id entity_id target", "text entity_type allow_private"),
    "move_entity": ("document_id entity_id target_organization_id", "allow_private"),
    "add_mention": ("document_id text entity_type", "name allow_private"),
    "add_ner_exclusion": ("entity_text entity_type scope", "author document_id note allow_private"),
    "delete_glossary_row": ("entry_id", "author"),
}
REGISTRY_OPS = {"merge", "rename", "change_type", "add_country", "delete_organization", "delete_alias"}


def _text(value, field: str, limit: int = 200) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\x00" in value:
        raise ProposalError(f"{field} must be a non-empty string of at most {limit} characters")
    return value.strip()


def _key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).split()).casefold()


def _choice(value, choices, field: str) -> str:
    if not isinstance(value, str) or value not in choices:
        raise ProposalError(f"{field} must be one of {', '.join(sorted(choices))}")
    return value


def _parse(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise ProposalError("Each operation must be an object")
    kind = _choice(raw.get("op"), OPERATION_FIELDS, "op")
    required, optional = (set(fields.split()) for fields in OPERATION_FIELDS[kind])
    fields = raw.keys() - {"op"}
    if required - fields or fields - (required | optional):
        raise ProposalError(f"{kind}: required fields {sorted(required)}; optional fields {sorted(optional)}")
    op = dict(raw)
    for key in fields:
        value = raw[key]
        if key.endswith("_id"):
            if type(value) is not int or value < 1:
                raise ProposalError(f"{key} must be a positive integer")
        elif key in {"make_global_alias", "allow_private"}:
            if type(value) is not bool:
                raise ProposalError(f"{key} must be a boolean")
        elif key == "parts":
            if not isinstance(value, list) or not 2 <= len(value) <= 6:
                raise ProposalError("parts must contain 2 to 6 distinct names")
            op[key] = [_text(part, "part") for part in value]
            if len({_key(part) for part in op[key]}) != len(op[key]):
                raise ProposalError("parts must contain 2 to 6 distinct names")
        elif key == "organization_type" and value is None:
            continue
        else:
            limit = 500 if key in {"canonical_name", "correct_name", "note"} or kind == "retype" else 200
            op[key] = _text(value, key, limit)
    return op


def _fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _sort(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda row: json.dumps(row, sort_keys=True))


@dataclass(frozen=True)
class PlannedWrite:
    method: str
    path: str
    payload: dict
    preview: dict
    state: dict
    resources: frozenset[tuple[str, int | str]]
    alias_names: tuple[str, ...] = ()
    glossary_author: str | None = None
    # Resources other row operations may also use; anything else must not touch them.
    shared: frozenset[tuple[str, int | str]] = frozenset()
    # What must stay unchanged until the write; the whole ``state`` when not set.
    guard: dict | None = None


@dataclass(frozen=True)
class CleanupProposal:
    expires: float
    operations: tuple[dict, ...]
    fingerprints: tuple[str, ...]


class IncompleteMove(RuntimeError):
    def __init__(self, message: str, partial: dict):
        super().__init__(message)
        self.partial = partial


class OrganizationCleanup:
    def __init__(self, client: LenieClient):
        self.client = client
        self._pending: dict[str, CleanupProposal] = {}
        self._store_lock = Lock()
        self._commit_lock = Lock()

    def propose(self, operations: list[dict]) -> dict:
        if not isinstance(operations, list) or not 1 <= len(operations) <= MAX_OPERATIONS:
            raise ProposalError(f"operations must contain 1 to {MAX_OPERATIONS} items")
        parsed = tuple(_parse(raw) for raw in operations)
        if self.client.redact_data(list(parsed)) != list(parsed):
            raise ProposalError("The cleanup input contains a server credential")
        plans = self._plan_all(parsed)
        preview = [plan.preview for plan in plans]
        if len(json.dumps(preview, ensure_ascii=False)) > 30_000:
            raise ProposalError("Preview is too large; propose fewer or smaller changes")
        token = secrets.token_urlsafe(24)
        with self._store_lock:
            now = time.monotonic()
            self._pending = {key: value for key, value in self._pending.items() if value.expires > now}
            if len(self._pending) >= MAX_PENDING:
                raise ProposalError("Too many pending cleanup proposals")
            self._pending[token] = CleanupProposal(now + PROPOSAL_TTL_SECONDS, parsed, self._fingerprints(plans))
        return {"proposal_id": token, "expires_in_seconds": PROPOSAL_TTL_SECONDS, "operations": preview}

    def commit(self, proposal_id: str) -> dict:
        with self._commit_lock:
            with self._store_lock:
                proposal = self._pending.pop(proposal_id, None)
            if proposal is None or proposal.expires <= time.monotonic():
                raise ProposalError("Cleanup proposal is unknown, expired, or already used")
            return self._commit(proposal)

    def _plan_all(self, operations: tuple[dict, ...]) -> list[PlannedWrite]:
        plans, exclusive, shared = [], set(), set()
        for index, op in enumerate(operations, 1):
            try:
                plan = self._plan(op)
                if clash := (plan.resources & (exclusive | shared)) | (plan.shared & exclusive):
                    names = ", ".join(sorted(f"{kind} {value}" for kind, value in clash))
                    raise ProposalError(
                        f"Operations overlap on {names}; commit the earlier change before proposing this one"
                    )
            except (LenieError, ProposalError) as exc:
                raise ProposalError(f"Operation {index}: {exc}") from None
            exclusive.update(plan.resources)
            shared.update(plan.shared)
            plans.append(plan)
        return plans

    @staticmethod
    def _fingerprints(plans: list[PlannedWrite]) -> tuple[str, ...]:
        return tuple(
            _fingerprint((plan.method, plan.path, plan.payload, plan.state if plan.guard is None else plan.guard))
            for plan in plans
        )

    def _commit(self, proposal: CleanupProposal) -> dict:
        operations = proposal.operations
        report = {"status": "success", "done": [], "not_done": [], "error": None}

        def stop(index: int, state: str, error: str, *, sent: bool = False) -> dict:
            report["status"] = "stopped"
            report["error"] = {"operation": index + 1, "state": state, "message": error}
            report["not_done"] = [
                {"operation": i + 1, "op": op["op"]} for i, op in enumerate(operations) if i >= index + int(sent)
            ]
            return report

        try:
            plans = self._plan_all(operations)
        except ProposalError as exc:
            report.update(
                status="stopped",
                error={"state": "preflight_refused", "message": str(exc)},
                not_done=[{"operation": i, "op": op["op"]} for i, op in enumerate(operations, 1)],
            )
            return report
        current = self._fingerprints(plans)
        for index, expected in enumerate(proposal.fingerprints):
            if current[index] != expected:
                result = stop(0, "stale", "Registry or document state changed since the preview")
                result["error"]["operation"] = index + 1
                return result
        for index, plan in enumerate(plans):
            if index:
                try:
                    plan = self._plan(operations[index])
                except (LenieError, ProposalError) as exc:
                    return stop(index, "preflight_refused", str(exc))
                if self._fingerprints([plan])[0] != proposal.fingerprints[index]:
                    return stop(index, "stale", "Registry or document state changed since the preview")
            try:
                result = self._move_entity(plan) if plan.preview["op"] == "move_entity" else self._write(plan)
            except IncompleteMove as exc:
                report["partial"] = {"operation": index + 1, "op": "move_entity", **exc.partial}
                return stop(index, "move_incomplete", str(exc), sent=True)
            except LenieError as exc:
                rejected = exc.status is not None and 400 <= exc.status < 500
                return stop(index, "rejected" if rejected else "write_outcome_unknown", str(exc), sent=not rejected)
            entry = {"operation": index + 1, "op": operations[index]["op"], "result": result}
            wrong_target = plan.preview["op"] == "move_entity" and (
                result.get("organization_id") != plan.preview["target_organization_id"]
            )
            if wrong_target:
                report["partial"] = entry
            else:
                report["done"].append(entry)
            try:
                entry.update(self._side_effects(plan, result))
            except LenieError as exc:
                if wrong_target:
                    entry["diff_error"] = str(exc)
                else:
                    return stop(index, "write_done_diff_unavailable", str(exc), sent=True)
            if wrong_target:
                return stop(
                    index,
                    "move_target_mismatch",
                    "The second write completed but resolved to a different organization. Review the entity and "
                    "its alias diff before proposing a correction.",
                    sent=True,
                )
        return report

    def _write(self, plan: PlannedWrite) -> dict:
        if plan.method == "DELETE":
            result = self.client.delete(plan.path)
        elif plan.method == "PATCH":
            result = self.client.patch(plan.path, plan.payload)
        else:
            return self._post(plan.path, plan.payload)
        return self._confirmed_write(result)

    def _post(self, path: str, payload: dict) -> dict:
        return self._confirmed_write(self.client.post(path, payload))

    @staticmethod
    def _confirmed_write(result) -> dict:
        if not isinstance(result, dict) or result.get("status") != "success":
            raise LenieError("Backend did not confirm the cleanup write")
        return result

    def _search(self, endpoint: str, query: str) -> list[dict]:
        rows, offset = [], 0
        while True:
            page = self.client.get(endpoint, q=query, limit=100, offset=offset)
            if page["total"] > MAX_SEARCH_MATCHES:
                raise ProposalError("Name matches too many registry entries to verify safely")
            rows.extend(page["entries"])
            offset += len(page["entries"])
            if offset >= page["total"]:
                return rows
            if not page["entries"]:
                raise ProposalError("Registry search changed while reading pages")

    def _org(self, identifier: int, *, missing_ok: bool = False) -> dict | None:
        try:
            org = self.client.get(f"/organizations/{identifier}")
        except LenieError as exc:
            if missing_ok and exc.status == 404:
                return None
            raise
        return {
            **org,
            "aliases": sorted(org["aliases"], key=lambda row: row["id"]),
            "ambiguous_with": _sort(org.get("ambiguous_with", [])),
        }

    def _org_state(self, identifier: int) -> dict:
        path = f"/organizations/{identifier}"
        return {
            "org": self._org(identifier),
            "countries": _sort(self.client.get(f"{path}/countries")["countries"]),
            "documents": _sort(self.client.get(f"{path}/documents")["documents"]),
        }

    def _alias_candidates(self, forms: tuple[str, ...], *, include_inflections: bool = False) -> dict:
        normalized = {unicodedata.normalize("NFC", form) for form in forms}
        prefixes = {
            form[:4].casefold()
            for form in normalized
            if include_inflections and len(form) >= 5 and not re.search(r"[.\s]", form)
        }
        keys = {_key(form) for form in normalized}
        seen = {}
        for query in sorted(normalized | prefixes):
            # The REST search wraps an ILIKE pattern. Escape literal pattern characters.
            pattern = "%".join(re.sub(r"([\\%_])", r"\\\1", word) for word in query.split())
            for hit in self._search("/organizations", pattern):
                names = [hit["canonical_name"], *hit["aliases"]]
                if hit["id"] not in seen and any(
                    _key(name) in keys or name[:4].casefold() in prefixes for name in names
                ):
                    seen[hit["id"]] = self._org(hit["id"])
        return seen

    def _glossary(self, author: str | None) -> list[dict]:
        return _sort(self.client.get("/ner_channel_glossary", author=author)["entries"])

    def _plan(self, op: dict) -> PlannedWrite:
        kind = op["op"]
        if kind in REGISTRY_OPS:
            return self._registry_plan(op)
        if kind == "add_ner_exclusion":
            return self._exclusion_plan(op)
        if kind == "delete_glossary_row":
            row = next((row for row in self._glossary(op.get("author")) if row["id"] == op["entry_id"]), None)
            if row is None:
                raise ProposalError("Glossary row not found")
            return PlannedWrite(
                "DELETE",
                f"/ner_channel_glossary/{row['id']}",
                {},
                {"op": kind, "effect": "Remove this rule for the channel's future NER refreshes.", "row": row},
                {"glossary": [row]},
                frozenset({("glossary", row["author"].lower())}),
                glossary_author=row["author"],
            )
        return self._entity_plan(op)

    def _registry_plan(self, op: dict) -> PlannedWrite:
        kind, identifier = op["op"], op["organization_id"]
        path = f"/organizations/{identifier}"
        org_state = self._org_state(identifier)
        org = org_state["org"]
        preview = {"op": kind, "organization_id": identifier, "organization": org["canonical_name"]}
        state = {"organizations": {identifier: org_state}}
        resources = {("organization", identifier)}
        method, payload = "PATCH", {}
        if kind == "merge":
            target_id = op["target_organization_id"]
            if target_id == identifier:
                raise ProposalError("Choose distinct source and target organizations")
            target_state = self._org_state(target_id)
            target = target_state["org"]
            if org["organization_type"] == "country" and target["organization_type"] != "country":
                raise ProposalError("A country organization cannot be merged into a non-country organization")
            make_alias = op.get("make_global_alias", False)
            if make_alias:
                candidates = self._alias_candidates((org["canonical_name"],))
                if self._alias_owners(candidates, org["canonical_name"]) - {target_id}:
                    raise ProposalError(
                        "The source name already belongs to an alias row; use make_global_alias=false "
                        "to transfer the existing aliases without trying to create that alias"
                    )
                state["name_candidates"] = candidates
            merge = self.client.get(f"{path}/merge_preview", target_id=target_id)
            effects = merge["effects"]
            if not make_alias:
                effects = {**effects, "alias_added": None}
            state["merge_preview"] = merge
            state["organizations"][target_id] = target_state
            resources.add(("organization", target_id))
            preview.update(
                target_organization_id=target_id,
                target=target["canonical_name"],
                make_global_alias=make_alias,
                effects=effects,
                source_summary=merge["source"],
                target_summary=merge["target"],
                warnings=[
                    "Merge only after verifying both rows denote the same real-world organization.",
                    "Existing global aliases move to the target, including bare or generic aliases.",
                    "Linked mentions and countries can be folded and the source row deleted.",
                ],
            )
            method, path = "POST", f"{path}/merge"
            payload = {"target_organization_id": target_id, "make_global_alias": make_alias}
        elif kind == "rename":
            name = " ".join(unicodedata.normalize("NFC", op["canonical_name"]).split())
            if name == org["canonical_name"]:
                raise ProposalError("The organization already has that canonical name")
            candidates = self._alias_candidates((name, org["canonical_name"]))
            conflicts = self._alias_owners(candidates, org["canonical_name"]) - {identifier}
            for owner, row in candidates.items():
                if _key(row["canonical_name"]) == _key(name):
                    conflicts.add(owner)
            conflicts.update(self._alias_owners(candidates, name))
            if conflicts - {identifier}:
                raise ProposalError("The old alias or new canonical name conflicts with another organization")
            state["name_candidates"] = candidates
            sources = [
                row
                for row in self._search("/information_sources", re.sub(r"([\\%_])", r"\\\1", name))
                if row["canonical_name"].lower() == name.casefold()
            ]
            state["matching_sources"] = _sort(sources)
            resources.update({("name", _key(name)), ("name", _key(org["canonical_name"]))})
            preview.update(
                canonical_name=name,
                matching_information_sources=sources,
                warnings=[
                    "The old name remains a global alias. An existing alias for the new name is removed.",
                    "Linked document entities are renamed. A bound source may be renamed or merged.",
                    "A matching source bound to a different organization can cause HTTP 409.",
                ],
            )
            payload = {"canonical_name": name}
        elif kind == "change_type":
            new_type = op["organization_type"]
            if new_type == org["organization_type"]:
                raise ProposalError("The organization already has that type")
            if new_type is not None:
                types = self.client.get("/organization_types")["types"]
                new_type = _choice(new_type, {row["code"] for row in types}, "organization_type")
                state["type_code"] = new_type
            preview.update(old_type=org["organization_type"], organization_type=new_type)
            payload = {"organization_type": new_type}
        elif kind == "add_country":
            slug = op["country_slug"].lower()
            relation = _choice(op["relation"], {"based_in", "operates_in", "linked_to"}, "relation")
            countries = self.client.get("/countries", include_historical=1)["countries"]
            country = next((row for row in countries if row["slug"] == slug), None)
            if country is None:
                raise ProposalError("Country slug is absent from the exposed country dictionary")
            if any(row["country_slug"] == slug and row["relation"] == relation for row in org_state["countries"]):
                raise ProposalError("This country and relation are already assigned")
            state["country"] = country
            method, path = "POST", f"{path}/countries"
            payload = {"country_slug": slug, "relation": relation}
            if "note" in op:
                payload["note"] = op["note"]
            preview.update(**payload, country=country["name_pl"])
        elif kind == "delete_organization":
            if org["organization_type"] == "country" or org["document_count"] or org_state["documents"]:
                raise ProposalError("HTTP 409: a country or an organization with linked documents cannot be deleted")
            relations = self.client.get(f"{path}/relations")["relations"]
            if relations:
                raise ProposalError("HTTP 409: the organization has non-rejected relations")
            state["relations"] = relations
            sources = self._search("/information_sources", org["canonical_name"])
            state["matching_sources"] = _sort(sources)
            preview.update(
                aliases=org["aliases"],
                countries=org_state["countries"],
                warnings=[
                    "The backend returns HTTP 409 for protected source data or new dependencies.",
                    "An unprotected bound information source, its links and aliases may be deleted.",
                ],
            )
            method = "DELETE"
        else:
            alias = next((row for row in org["aliases"] if row["id"] == op["alias_id"]), None)
            if alias is None:
                raise ProposalError("Alias does not belong to this organization")
            preview.update(alias=alias, warnings=["Remove this global alias from future organization resolution."])
            method, path = "DELETE", f"{path}/aliases/{alias['id']}"
        names = {org["canonical_name"], *(row["alias"] for row in org["aliases"])}
        if kind == "merge":
            names.update({target["canonical_name"], *(row["alias"] for row in target["aliases"])})
        resources.update(("name", _key(name)) for name in names)
        resources.update(
            ("document", row["id"])
            for snapshot in state["organizations"].values()
            for row in snapshot["documents"]
            if kind in {"rename", "merge"}
        )
        return PlannedWrite(method, path, payload, preview, state, frozenset(resources))

    @staticmethod
    def _alias_owners(candidates: dict, name: str) -> set[int]:
        return {
            identifier
            for identifier, org in candidates.items()
            if any(_key(row["alias"]) == _key(name) for row in org["aliases"])
        }

    def _entity_plan(self, op: dict) -> PlannedWrite:
        kind, document_id = op["op"], op["document_id"]
        doc = self.client.get("/website_get", id=document_id, include_text=None if kind == "add_mention" else 0)
        if doc.get("is_private") and not op.get("allow_private"):
            raise ProposalError("Private document: obtain explicit user approval before setting allow_private=true.")
        entities = document_entities(self.client, document_id)
        state = {
            "document": {key: doc.get(key) for key in ("id", "uuid", "byline", "tags", "is_private")},
            "entities": entities,
        }
        resources = {("document", document_id)}
        if kind == "add_mention":
            return self._mention_plan(op, doc, entities, state, resources)
        entity_id = op["entity_id"]
        entity = next((row for row in entities if row["id"] == entity_id), None)
        if entity is None:
            raise ProposalError("Entity id does not belong to this document")
        entity_type = entity["entity_type"]
        if org_id := entity.get("organization_id"):
            resources.add(("organization", org_id))
            state["linked_organization"] = self._org(org_id)
        path = f"/website_entities/{entity_id}"
        preview = {
            "op": kind,
            "document_id": document_id,
            "entity_id": entity_id,
            "entity_type": entity_type,
            "entity_text": entity["text"],
            "organization_id": entity.get("organization_id"),
        }
        if kind == "move_entity":
            return self._move_plan(op, path, entity, preview, state, resources)
        if kind == "delete_entity":
            preview["warnings"] = [
                "The decision is audited. Approved organization links are preserved; derived links may be removed.",
                "Deleting a person or place mention may remove a person registry entry or an orphaned place tag.",
            ]
            return self._row_plan(PlannedWrite("DELETE", path, {}, preview, state, frozenset(resources)), entity)
        if kind == "transcription_error":
            if entity_type not in REVIEWABLE_TYPES:
                raise ProposalError("This entity type cannot be marked as a transcription error")
            targets = [
                row
                for row in entities
                if row["id"] != entity_id
                and row["entity_type"] in REVIEWABLE_TYPES
                and row["text"].lower() == op["correct_name"].lower()
            ]
            if len(targets) != 1:
                raise ProposalError("correct_name must identify exactly one eligible entity in the same document")
            target = targets[0]
            author = (doc.get("byline") or "").strip() if len(entity["text"]) >= 3 else ""
            if author:
                state["glossary"] = self._glossary(author)
                resources.add(("glossary", author.lower()))
            preview.update(
                target_entity_id=target["id"],
                correct_name=target["text"],
                glossary_author=author or None,
                warnings=[
                    (
                        "Fold counts and variants into the correct entity and remove the wrong row and "
                        "its registry link. If a channel is shown, create or update its NER glossary rule."
                    ),
                ],
            )
            return PlannedWrite(
                "POST",
                f"{path}/transcription_error",
                {"correct_name": op["correct_name"]},
                preview,
                state,
                frozenset(resources),
                glossary_author=author or None,
            )
        if kind == "split_organization":
            if entity_type != "orgName":
                raise ProposalError("Only an orgName entity can be split")
            parts = op["parts"]
            names_by_part = [[part] for part in parts]
            for form in (entity["text"], *entity["variants"]):
                tokens = [
                    token
                    for token in re.findall(r"[^\s,;/]+", form)
                    if token.casefold() not in {"i", "oraz", "a", "z", "and", "-"}
                ]
                if len(tokens) == len(parts):
                    for names, token in zip(names_by_part, tokens, strict=True):
                        names.append(token)
            forms = tuple(dict.fromkeys(form for names in names_by_part for form in names))
            candidates = self._alias_candidates(forms, include_inflections=True)
            matched = [self._validate_names(candidates, names) for names in names_by_part]
            owner_ids = [identifier for owners in matched for identifier in owners]
            if len(set(owner_ids)) != len(owner_ids):
                raise ProposalError("Multiple parts match the same organization")
            state["name_candidates"] = candidates
            resources.update(("organization", identifier) for identifier in candidates)
            resources.update(("name", _key(form)) for form in forms)
            preview.update(
                parts=parts,
                candidate_names=names_by_part,
                exact_organizations=[self._candidate_labels(candidates, ids) for ids in matched],
                warnings=[
                    (
                        "Replace the original entity and link with manual mentions. The original registry row "
                        "stays. Resolution can reuse or create organizations and global aliases."
                    ),
                ],
            )
            return PlannedWrite(
                "POST",
                f"{path}/split_organization",
                {"parts": parts},
                preview,
                state,
                frozenset(resources),
                alias_names=forms,
            )
        return self._row_plan(self._retype_plan(op, path, entity_type, preview, state, resources), entity)

    @staticmethod
    def _row_plan(plan: PlannedWrite, entity: dict) -> PlannedWrite:
        """Narrow a row operation to its own row, so earlier rows of the same batch do not make it stale.

        Left out of the guard: sibling rows, the organization's document count and the document tags
        (writing another row changes them).
        """
        linked = plan.state.get("linked_organization")
        guard = {
            "entity": entity,
            "document": {key: value for key, value in plan.state["document"].items() if key != "tags"},
            "organization": linked
            and {key: linked[key] for key in ("id", "canonical_name", "organization_type", "aliases")},
        }
        row = ("entity", entity["id"])
        return replace(plan, resources=frozenset({row}), shared=plan.resources, guard=guard)

    def _move_plan(self, op, path, entity, preview, state, resources) -> PlannedWrite:
        target_id = op["target_organization_id"]
        if entity["entity_type"] != "orgName" or entity.get("organization_id") is None:
            raise ProposalError("Only an orgName row linked to a source organization can be moved")
        if entity["organization_id"] == target_id:
            raise ProposalError("This entity already links to the target organization")
        if not entity["count"] or entity.get("scoped_mentions"):
            raise ProposalError("This move cannot preserve a zero count or scoped mention evidence")

        target = self._org(target_id)
        name = " ".join(_text(target["canonical_name"], "target canonical name").split())
        forms = tuple(dict.fromkeys((name, entity["text"], *entity["variants"])))
        candidates = self._move_candidates(target, state["linked_organization"], name, forms)
        other_rows = [row for row in state["entities"] if row["id"] != entity["id"]]
        target_row = self._check_move_rows(other_rows, entity["text"], target_id, target["canonical_name"])

        state["move_target"] = target
        state["move_target_row"] = target_row
        state["name_candidates"] = candidates
        resources.add(("organization", target_id))
        resources.update(("name", _key(form)) for form in forms)
        preview.update(
            target_organization_id=target_id,
            target_canonical_name=target["canonical_name"],
            target_entity=target_row,
            count=entity["count"],
            variants=entity["variants"],
            warnings=[
                "The move uses two writes through productName and keeps the source organization in the registry.",
                "The original document organization link and unreviewed organization-source links can be removed.",
                "An existing correctly linked target row with the target name absorbs these mentions and variants.",
                "The old surface can become a GLOBAL alias of the target. Review the alias diff for generic aliases.",
                "If the second write fails, review the intermediate productName in the document entity editor.",
            ],
        )
        return PlannedWrite(
            "POST",
            f"{path}/to_product",
            {"entity_type": "productName"},
            preview,
            state,
            frozenset(resources),
            alias_names=forms,
        )

    def _move_candidates(self, target: dict, source: dict, name: str, forms: tuple[str, ...]) -> dict:
        candidates = self._alias_candidates(forms)
        target_id = target["id"]
        candidates.update({target_id: target, source["id"]: source})
        keys = {_key(form) for form in forms}
        conflicts = [
            {"organization_id": identifier, "alias_id": row["id"], "alias": row["alias"]}
            for identifier, org in candidates.items()
            if identifier != target_id
            for row in org["aliases"]
            if _key(row["alias"]) in keys
        ]
        if conflicts:
            raise ProposalError(f"Alias conflict with another organization. Propose delete_alias first: {conflicts}")
        if any(
            identifier != target_id and _key(org["canonical_name"]) == _key(name)
            for identifier, org in candidates.items()
        ):
            raise ProposalError("The target canonical name also belongs to another organization")
        return candidates

    @staticmethod
    def _check_move_rows(entities, surface, target_id, name) -> dict | None:
        if any(
            row["entity_type"] == "productName" and row["text"].casefold() == surface.strip().casefold()
            for row in entities
        ):
            raise ProposalError("A same-named product entity already exists; the first write would fold into it")
        target_row = None
        for row in entities:
            if row["entity_type"] != "orgName":
                continue
            same_name = row["text"].casefold() == name.casefold()
            target_link = row.get("organization_id") == target_id
            if same_name != target_link or (target_link and target_row is not None):
                raise ProposalError("The document has a conflicting target name or target organization link")
            if target_link:
                target_row = {key: row[key] for key in ("id", "text", "count", "variants")}
        return target_row

    def _move_entity(self, plan: PlannedWrite) -> dict:
        intermediate = self._write(plan)
        preview = plan.preview
        document_id, product_id = preview["document_id"], intermediate.get("entity_id")
        target_id, surface = preview["target_organization_id"], preview["entity_text"].strip()
        name = " ".join(preview["target_canonical_name"].split())
        partial = {
            "document_id": document_id,
            "product_entity_id": product_id,
            "product_name": surface,
            "product_state": "last_confirmed_as_productName",
            "recovery": "Inspect the document for the intermediate productName. If still present, resolve any alias "
            "conflict and use the document entity editor to convert it to the target organization "
            "after explicit approval. The proposal has been consumed.",
        }
        try:
            rows = document_entities(self.client, document_id)
            products = [
                row
                for row in rows
                if row["id"] == product_id and row["entity_type"] == "productName" and row["text"] == surface
            ]
            expected_variants = {variant for variant in preview["variants"] if variant.casefold() != surface.casefold()}
            if (
                len(products) != 1
                or products[0]["count"] != preview["count"]
                or (set(products[0]["variants"]) != expected_variants)
            ):
                partial["product_state"] = "intermediate_changed_or_missing"
                raise ProposalError("The expected intermediate productName, count or variants could not be verified")
            target_row = self._check_move_rows(
                [row for row in rows if row["id"] != product_id], surface, target_id, preview["target_canonical_name"]
            )
            if target_row != plan.state["move_target_row"]:
                raise ProposalError("The document's target entity changed after the first write")
            target = self._org(target_id)
            if target != plan.state["move_target"]:
                raise ProposalError("Target organization changed after the first write")
            source = self._org(preview["organization_id"])
            self._move_candidates(target, source, name, plan.alias_names)
        except (ProposalError, LenieError) as exc:
            raise IncompleteMove(str(exc), partial) from None
        try:
            result = self._post(
                f"/website_entities/{product_id}/from_product", {"entity_type": "orgName", "text": name}
            )
        except LenieError as exc:
            partial["product_state"] = "second_write_outcome_unknown"
            try:
                if any(
                    row["id"] == product_id and row["entity_type"] == "productName"
                    for row in document_entities(self.client, document_id)
                ):
                    partial["product_state"] = "left_as_productName"
            except LenieError:
                pass
            raise IncompleteMove(str(exc), partial) from None
        return {**result, "intermediate_entity_id": product_id}

    @staticmethod
    def _retype_plan(op, path, entity_type, preview, state, resources) -> PlannedWrite:
        target = _choice(op["target"], {"to_place", "to_person", "to_product"}, "target")
        allowed = {"to_place": PERSON_OR_ORG, "to_person": PLACES | {"orgName"}, "to_product": REVIEWABLE_TYPES}
        if entity_type not in allowed[target]:
            raise ProposalError("The source entity type cannot be converted to this target")
        if ("entity_type" in op and target != "to_product") or ("text" in op and target == "to_person"):
            raise ProposalError("entity_type applies only to to_product; to_person keeps the stored name")
        payload = {"text": op["text"]} if "text" in op else {}
        if target == "to_product":
            payload["entity_type"] = _choice(op.get("entity_type", "productName"), PRODUCT_TYPES, "entity_type")
        notes = {
            "to_place": "The backend may geocode the result or add a country tag.",
            "to_person": "The backend may resolve the person using Wikidata and a context LLM.",
            "to_product": "The backend records the new product, named event or concept type.",
        }
        preview.update(
            target=target,
            new_name=payload.get("text", preview["entity_text"]),
            new_entity_type=payload.get("entity_type") or ("placeName" if target == "to_place" else "persName"),
            warnings=[
                "Replace or fold the entity. Existing registry links or place tags may be removed.",
                notes[target],
            ],
        )
        return PlannedWrite("POST", f"{path}/{target}", payload, preview, state, frozenset(resources))

    def _mention_plan(self, op, doc, entities, state, resources) -> PlannedWrite:
        text = " ".join(op["text"].split())
        name = " ".join(op.get("name", text).split())
        kind = _choice(op["entity_type"], (REVIEWABLE_TYPES - {"geogName"}) | PRODUCT_TYPES, "entity_type")
        content = doc.get("text_md") or doc.get("text") or ""
        count = len(re.findall(re.escape(text), content, flags=re.IGNORECASE))
        if not count:
            raise ProposalError("The selected fragment does not occur in the document")
        if any(
            text.casefold() in {row["text"].casefold(), *(v.casefold() for v in row["variants"])} for row in entities
        ):
            raise ProposalError("The selected fragment is already an entity or a variant in this document")
        state["content_hash"] = _fingerprint(content)
        forms = ()
        warnings = ["Add a manual entity or fold the new mentions into an existing entity with the same name."]
        preview = {
            "op": op["op"],
            "document_id": op["document_id"],
            "text": text,
            "name": name,
            "entity_type": kind,
            "occurrences": count,
            "warnings": warnings,
        }
        if kind == "orgName":
            forms = tuple(dict.fromkeys((name, text)))
            candidates = self._alias_candidates(forms, include_inflections=True)
            owners = self._validate_names(candidates, forms)
            preview["exact_organizations"] = self._candidate_labels(candidates, owners)
            state["name_candidates"] = candidates
            resources.update(("organization", identifier) for identifier in candidates)
            resources.update(("name", _key(form)) for form in forms)
            warnings.append(
                "Organization resolution checks the fragment as well as the name. Both can become "
                "GLOBAL aliases. A bare name such as National Security Council can capture mentions "
                "of other countries' councils. Use a qualified fragment and review the alias diff."
            )
            if not owners:
                warnings.append("No exact registry match. The backend may resolve an inflected name or create a row.")
        elif kind == "placeName":
            warnings.append("The backend may geocode the place or add a country tag.")
        elif kind == "persName":
            warnings.append("The backend may resolve the person using Wikidata and a context LLM.")
        elif kind == "conceptName":
            warnings.append("The backend may link an existing concept with exactly this name.")
        return PlannedWrite(
            "POST",
            f"/document/{op['document_id']}/entities/add_mention",
            {"text": text, "name": name, "entity_type": kind},
            preview,
            state,
            frozenset(resources),
            alias_names=forms,
        )

    def _validate_names(self, candidates: dict, names) -> list[int]:
        owners = set()
        for name in names:
            owners.update(self._alias_owners(candidates, name))
            owners.update(
                identifier for identifier, row in candidates.items() if _key(row["canonical_name"]) == _key(name)
            )
        if len(owners) > 1:
            raise ProposalError("The supplied name or its forms match different organizations")
        if any(
            _key(entry["alias"]) in {_key(name) for name in names}
            for row in candidates.values()
            for entry in row["ambiguous_with"]
        ):
            raise ProposalError("A supplied name is registered as ambiguous between organizations")
        return sorted(owners)

    @staticmethod
    def _candidate_labels(candidates: dict, identifiers: list[int]) -> list[dict]:
        return [
            {"id": identifier, "canonical_name": candidates[identifier]["canonical_name"]} for identifier in identifiers
        ]

    def _exclusion_plan(self, op: dict) -> PlannedWrite:
        scope = _choice(op["scope"], {"global", "author", "document"}, "scope")
        kind = _choice(op["entity_type"], REVIEWABLE_TYPES | {"*"}, "entity_type")
        document_id, author = op.get("document_id"), op.get("author")
        state, resources = {}, {("exclusion", _key(op["entity_text"]))}
        if scope == "document" and (document_id is None or author is not None):
            raise ProposalError("Document exclusions require document_id only")
        if scope == "author" and ((author is None) == (document_id is None)):
            raise ProposalError("Author exclusions require either author or document_id")
        if scope == "global" and (author is not None or document_id is not None):
            raise ProposalError("Global exclusions take no author or document_id")
        if document_id is not None:
            doc = self.client.get("/website_get", id=document_id, include_text=0)
            if doc.get("is_private") and not op.get("allow_private"):
                raise ProposalError(
                    "Private document: obtain explicit user approval before setting allow_private=true."
                )
            state["document"] = {key: doc.get(key) for key in ("id", "uuid", "byline", "is_private")}
            resources.add(("document", document_id))
            if scope == "author":
                author = (doc.get("byline") or "").strip()
                if not author:
                    raise ProposalError("Document has no author to scope the exclusion to")
        rows = self.client.get("/ner_exclusions")["exclusions"]
        matches = [row for row in rows if _key(row["entity_text"]) == _key(op["entity_text"])]
        if any(
            row["entity_type"] in {kind, "*"}
            and (
                row["scope"] == "global"
                or (
                    row["scope"] == scope
                    and row["document_id"] == (document_id if scope == "document" else None)
                    and _key(row["author"] or "") == _key(author or "")
                )
            )
            for row in matches
        ):
            raise ProposalError("An existing exclusion already covers this rule")
        state["exclusions"] = _sort(matches)
        payload = {key: value for key, value in op.items() if key not in {"op", "allow_private"}}
        preview = {
            **op,
            "resolved_author": author,
            "warnings": ["Suppress matching entities on future NER refreshes in the selected scope."],
        }
        return PlannedWrite("POST", "/ner_exclusions", payload, preview, state, frozenset(resources))

    @staticmethod
    def _alias_rows(organizations: dict) -> dict:
        return {
            alias["id"]: {"organization_id": identifier, **alias}
            for identifier, org in organizations.items()
            if org is not None
            for alias in org["aliases"]
        }

    def _side_effects(self, plan: PlannedWrite, result: dict) -> dict:
        alias_diff, glossary_diff = self._diff({}, {}), self._diff({}, {})
        if plan.preview["op"] in {"merge", "rename", "delete_organization", "delete_alias"}:
            before = {identifier: snapshot["org"] for identifier, snapshot in plan.state["organizations"].items()}
            after = {identifier: self._org(identifier, missing_ok=True) for identifier in before}
            alias_diff = self._diff(self._alias_rows(before), self._alias_rows(after))
        if plan.alias_names:
            before = plan.state["name_candidates"]
            identifiers = result.get("organization_ids", [])
            if result.get("organization_id") is not None:
                identifiers = [*identifiers, result["organization_id"]]
            after = {identifier: self._org(identifier) for identifier in identifiers}
            keys = {_key(name) for name in plan.alias_names}
            alias_diff = self._diff(
                {key: row for key, row in self._alias_rows(before).items() if _key(row["alias"]) in keys},
                {key: row for key, row in self._alias_rows(after).items() if _key(row["alias"]) in keys},
                check_removals=False,
            )
        if plan.glossary_author:
            before = {row["id"]: row for row in plan.state["glossary"]}
            after = {row["id"]: row for row in self._glossary(plan.glossary_author)}
            if plan.preview["op"] == "delete_glossary_row":
                after = {identifier: row for identifier, row in after.items() if identifier in before}
            else:
                name = plan.preview["correct_name"].lower()
                before = {
                    identifier: row for identifier, row in before.items() if row["canonical_name"].lower() == name
                }
                after = {identifier: row for identifier, row in after.items() if row["canonical_name"].lower() == name}
            glossary_diff = self._diff(before, after)
        return {"alias_diff": alias_diff, "glossary_diff": glossary_diff}

    @staticmethod
    def _diff(before: dict, after: dict, *, check_removals: bool = True) -> dict:
        return {
            "added": [after[key] for key in sorted(after.keys() - before.keys())],
            "removed": [before[key] for key in sorted(before.keys() - after.keys())] if check_removals else [],
            "changed": [
                {"before": before[key], "after": after[key]}
                for key in sorted(before.keys() & after.keys())
                if before[key] != after[key]
            ],
        }
