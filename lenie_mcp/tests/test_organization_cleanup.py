import asyncio
import json
import re

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from lenie_mcp.client import LenieClient
from lenie_mcp.config import load_settings
from lenie_mcp.organization_reads import get_organization, list_document_entities, list_organizations
from lenie_mcp.proposals import ProposalError
from lenie_mcp.server import build_server
from lenie_mcp.service import LenieService

KEY = "test-service-key-not-for-output"


def alias(identifier, name):
    return {"id": identifier, "alias": name, "alias_kind": "manual", "created_by": "test"}


def organization(identifier, name, aliases=None):
    return {
        "id": identifier,
        "canonical_name": name,
        "aliases": aliases or [],
        "organization_type": None,
        "ambiguous_with": [],
        "document_count": 0,
    }


class Backend:
    def __init__(self):
        self.orgs = {
            1: organization(1, "NATO", [alias(10, "Atlantycki Sojusz")]),
            2: organization(2, "North Atlantic Treaty Organization", [alias(20, "Alliance")]),
        }
        self.entities = {
            "orgName": [
                {"id": 9, "text": "Natko", "variants": ["Natka"], "count": 2},
                {"id": 10, "text": "NATO", "variants": [], "count": 1, "organization_id": 1},
            ]
        }
        self.doc = {
            "id": 5,
            "uuid": "test-uuid",
            "byline": "Test channel",
            "is_private": False,
            "text_md": "Here is North Atlantic Council, also known as NATO.",
            "text": "Other",
        }
        self.documents = []
        self.glossary = []
        self.writes = []
        self.reject = None
        self.move_result_org = 2

    @staticmethod
    def ok(**data):
        return httpx.Response(200, json={"status": "success", **data})

    def __call__(self, request):
        assert request.headers["x-api-key"] == KEY
        path, method, params = request.url.path, request.method, request.url.params
        if method != "GET":
            payload = json.loads(request.content) if request.content else {}
            self.writes.append((method, path, payload))
            if path == self.reject:
                return httpx.Response(409, json={"message": f"Protected source data ({KEY})"})
            return self.write(path, payload)

        if path == "/organizations":
            query = re.compile(re.escape(params.get("q", "")).replace("%", ".*"), re.IGNORECASE)
            rows = [
                {**org, "aliases": [row["alias"] for row in org["aliases"]]}
                for org in self.orgs.values()
                if query.search(org["canonical_name"]) or any(query.search(row["alias"]) for row in org["aliases"])
            ]
            if params.get("type") == "none":
                rows = [org for org in rows if org["organization_type"] is None]
            offset, limit = int(params["offset"]), int(params["limit"])
            return self.ok(offset=offset, limit=limit, total=len(rows), entries=rows[offset : offset + limit])
        if path.startswith("/organizations/"):
            identifier = int(path.split("/")[2])
            if identifier not in self.orgs:
                return httpx.Response(404, json={"message": "Organization not found"})
            if path.endswith("/countries"):
                return self.ok(countries=[], relations={}, suggestions=[])
            if path.endswith("/documents"):
                return self.ok(documents=self.documents)
            if path.endswith("/relations"):
                return self.ok(relations=[])
            if path.endswith("/merge_preview"):
                return self.ok(
                    source={"id": identifier},
                    target={"id": int(params["target_id"])},
                    effects={"alias_added": self.orgs[identifier]["canonical_name"], "aliases_moved": ["Alliance"]},
                )
            return self.ok(**self.orgs[identifier])
        if path == "/organization_types":
            return self.ok(types=[{"code": "media"}])
        if path == "/countries":
            return self.ok(countries=[{"slug": "polska", "name_pl": "Polska"}])
        if path == "/information_sources":
            return self.ok(total=0, entries=[])
        if path == "/document/5/information_sources":
            return self.ok(entries=[{"source_id": 12, "organization_id": 1, "canonical_name": "NATO"}])
        if path == "/website_get":
            assert params["id"] == "5"
            return self.doc_response(params)
        if path == "/website_entities":
            assert params["id"] == "5"
            return self.ok(entities=self.entities)
        if path == "/ner_channel_glossary":
            return self.ok(
                entries=[row for row in self.glossary if params.get("author", row["author"]) == row["author"]],
                authors=["Test channel"],
            )
        if path == "/ner_exclusions":
            return self.ok(exclusions=[])
        raise AssertionError(f"Unexpected GET {path}")

    def doc_response(self, params):
        document = self.doc.copy()
        if params.get("include_text") == "0":
            document.pop("text")
            document.pop("text_md")
        return httpx.Response(200, json=document)

    def write(self, path, payload):
        if path == "/organizations/1":
            org = self.orgs[1]
            if "canonical_name" in payload:
                org["aliases"].append(alias(30, org["canonical_name"]))
                org.update(payload)
            elif payload:
                org.update(payload)
            else:
                del self.orgs[1]
            return self.ok(id=1)
        if path == "/organizations/2/merge":
            self.orgs[1]["aliases"].extend(self.orgs.pop(2)["aliases"])
            if payload["make_global_alias"]:
                self.orgs[1]["aliases"].append(alias(21, "North Atlantic Treaty Organization"))
            return self.ok(organization_id=1, source_organization_deleted=True)
        if path == "/website_entities/10/to_product":
            source = next(row for row in self.entities["orgName"] if row["id"] == 10)
            self.entities["orgName"].remove(source)
            self.entities["productName"] = [
                {"id": 80, "text": source["text"], "variants": source["variants"], "count": source["count"]}
            ]
            return self.ok(entity_id=80, product_name=source["text"], removed_tag=None)
        if path == "/website_entities/80/from_product":
            source = self.entities["productName"].pop()
            org = self.orgs[self.move_result_org]
            org["aliases"].append(alias(81, source["text"]))
            target = next((row for row in self.entities["orgName"] if row["text"] == org["canonical_name"]), None)
            if target is None:
                target = {
                    "id": 82,
                    "text": org["canonical_name"],
                    "variants": [],
                    "count": 0,
                    "organization_id": org["id"],
                }
                self.entities["orgName"].append(target)
            target["count"] += source["count"]
            target["variants"] = list(dict.fromkeys([*target["variants"], source["text"], *source["variants"]]))
            return self.ok(
                entity_id=target["id"],
                entity_type="orgName",
                entity_text=org["canonical_name"],
                organization_id=org["id"],
                linked=[],
            )
        if path == "/organizations/1/aliases/10":
            self.orgs[1]["aliases"] = [row for row in self.orgs[1]["aliases"] if row["id"] != 10]
            return self.ok(deleted_alias_id=10)
        if path == "/document/5/entities/add_mention":
            self.orgs[1]["aliases"].append(alias(31, payload["text"]))
            return self.ok(entity_id=10, organization_id=1)
        if path == "/website_entities/9/transcription_error":
            row = next((row for row in self.glossary if row["canonical_name"] == "NATO"), None)
            if row:
                row["aliases"].append("Natko")
            else:
                self.glossary.append(
                    {
                        "id": 40,
                        "author": self.doc["byline"],
                        "canonical_name": "NATO",
                        "aliases": ["Natko"],
                        "fuzzy": False,
                        "created_by": "ner-review",
                    }
                )
            return self.ok(entity_id=10, glossary=True)
        if path == "/ner_channel_glossary/40":
            self.glossary = [row for row in self.glossary if row["id"] != 40]
            return self.ok(deleted_entry_id=40)
        if path in {
            "/organizations/1/countries",
            "/website_entities/9",
            "/website_entities/9/to_product",
            "/website_entities/9/to_person",
            "/website_entities/9/to_place",
            "/ner_exclusions",
        }:
            return self.ok(id=77)
        if path == "/website_entities/9/split_organization":
            self.orgs[1]["aliases"].append(alias(51, "Natko"))
            return self.ok(entity_ids=[55, 56], parts=payload["parts"], organization_ids=[1, 2])
        raise AssertionError(f"Unexpected write {path}")


@pytest.fixture
def setup():
    backend = Backend()
    settings = load_settings({"LENIE_API_KEY": KEY, "LENIE_MCP_ORG_WRITE": "1"})
    client = LenieClient(settings, httpx.MockTransport(backend))
    return backend, client, LenieService(settings, client).organization_cleanup


def test_read_contract_and_paging(setup):
    backend, client, _ = setup
    backend.documents = [{"id": 5, "link_id": 3, "title": "Article", "mention_count": 1}]
    page = list_organizations(client, "", "none", 0, 1)
    assert page["total"] == 2 and page["next_offset"] == 1
    assert page["items"][0]["organization_type"] is None
    org = get_organization(client, 1, 0, 1)
    assert org["documents"]["items"][0]["id"] == 5
    assert org["aliases"]["items"][0]["id"] == 10
    assert org["information_source"]["source_id"] == 12
    entities = list_document_entities(client, 5, 0, 1, False)
    assert entities["next_offset"] == 1
    assert entities["items"][0]["id"] == 9
    assert entities["items"][0]["entity_type"] == "orgName"
    assert entities["items"][0]["variants"] == ["Natka"]
    assert backend.writes == []


def test_rename_propose_commit_and_one_time_use(setup):
    backend, _, cleanup = setup
    op = {"op": "rename", "organization_id": 1, "canonical_name": "New NATO"}
    proposal = cleanup.propose([op])
    assert backend.writes == []
    assert "old name remains a global alias" in proposal["operations"][0]["warnings"][0]
    op["canonical_name"] = "Unapproved name"
    report = cleanup.commit(proposal["proposal_id"])
    assert backend.writes == [("PATCH", "/organizations/1", {"canonical_name": "New NATO"})]
    assert report["done"][0]["alias_diff"]["added"] == [{"organization_id": 1, **alias(30, "NATO")}]
    with pytest.raises(ProposalError, match="already used"):
        cleanup.commit(proposal["proposal_id"])


def test_stale_batch_refuses_before_first_write(setup):
    backend, _, cleanup = setup
    proposal = cleanup.propose(
        [
            {"op": "change_type", "organization_id": 2, "organization_type": "media"},
            {"op": "delete_alias", "organization_id": 1, "alias_id": 10},
        ]
    )
    backend.orgs[1]["aliases"][0]["alias"] = "Changed alias"
    result = cleanup.commit(proposal["proposal_id"])
    assert result["error"]["state"] == "stale"
    assert result["error"]["operation"] == 2
    assert len(result["not_done"]) == 2
    assert backend.writes == []


def test_expired_proposal(setup, monkeypatch):
    backend, _, cleanup = setup
    monkeypatch.setattr("lenie_mcp.organization_cleanup.time.monotonic", lambda: 10)
    proposal = cleanup.propose([{"op": "delete_alias", "organization_id": 1, "alias_id": 10}])
    monkeypatch.setattr("lenie_mcp.organization_cleanup.time.monotonic", lambda: 1810)
    with pytest.raises(ProposalError, match="expired"):
        cleanup.commit(proposal["proposal_id"])
    assert backend.writes == []


def test_partial_failure_stops_and_redacts_reflected_key(setup):
    backend, _, cleanup = setup
    proposal = cleanup.propose(
        [
            {"op": "delete_alias", "organization_id": 1, "alias_id": 10},
            {"op": "delete_organization", "organization_id": 2},
            {"op": "add_ner_exclusion", "entity_text": "junk", "entity_type": "orgName", "scope": "global"},
        ]
    )
    backend.reject = "/organizations/2"
    result = cleanup.commit(proposal["proposal_id"])
    assert len(backend.writes) == 2
    assert result["done"][0]["alias_diff"]["removed"][0]["id"] == 10
    assert [item["op"] for item in result["not_done"]] == ["delete_organization", "add_ner_exclusion"]
    assert "HTTP 409" in result["error"]["message"] and KEY not in str(result)


def test_timeout_during_write_has_unknown_outcome_and_is_never_retried(setup, monkeypatch):
    backend, _, cleanup = setup
    proposal = cleanup.propose(
        [
            {"op": "delete_alias", "organization_id": 1, "alias_id": 10},
            {"op": "change_type", "organization_id": 2, "organization_type": "media"},
        ]
    )

    def timeout_after_accepting(path, payload):
        assert path == "/organizations/1/aliases/10"
        backend.orgs[1]["aliases"].clear()
        raise httpx.ReadTimeout("Lost response")

    monkeypatch.setattr(backend, "write", timeout_after_accepting)
    report = cleanup.commit(proposal["proposal_id"])
    assert report["error"]["state"] == "write_outcome_unknown"
    assert report["not_done"] == [{"operation": 2, "op": "change_type"}]
    with pytest.raises(ProposalError, match="already used"):
        cleanup.commit(proposal["proposal_id"])
    assert len(backend.writes) == 1


def test_private_entity_preview_requires_opt_in(setup):
    backend, _, cleanup = setup
    backend.doc["is_private"] = True
    op = {"op": "delete_entity", "document_id": 5, "entity_id": 9}
    with pytest.raises(ProposalError, match="Private document"):
        cleanup.propose([op])
    proposal = cleanup.propose([{**op, "allow_private": True}])
    assert cleanup.commit(proposal["proposal_id"])["status"] == "success"
    assert backend.writes == [("DELETE", "/website_entities/9", {})]


@pytest.mark.parametrize("option", [{}, {"make_global_alias": True}])
def test_merge_reports_moved_alias_and_canonical_alias(setup, option):
    backend, _, cleanup = setup
    requested = option.get("make_global_alias", False)
    proposal = cleanup.propose([{"op": "merge", "organization_id": 2, "target_organization_id": 1, **option}])
    assert "bare or generic" in str(proposal)
    assert proposal["operations"][0]["make_global_alias"] is requested
    assert proposal["operations"][0]["effects"]["alias_added"] == (
        "North Atlantic Treaty Organization" if requested else None
    )
    diff = cleanup.commit(proposal["proposal_id"])["done"][0]["alias_diff"]
    assert backend.writes[0][2]["make_global_alias"] is requested
    assert [row["id"] for row in diff["added"]] == ([21] if requested else [])
    assert diff["changed"][0]["before"]["organization_id"] == 2
    assert diff["changed"][0]["after"]["organization_id"] == 1


MOVE = {"op": "move_entity", "document_id": 5, "entity_id": 10, "target_organization_id": 2}


@pytest.fixture
def move_setup(setup):
    backend, client, cleanup = setup
    source = backend.entities["orgName"][1]
    source.update(text="Ministry of Defence", count=4, variants=["Ministry of Defense", "the Ministry of Defence"])
    return backend, client, cleanup


def test_move_preserves_count_and_variants_and_reports_global_alias(move_setup):
    backend, client, cleanup = move_setup
    proposal = cleanup.propose([MOVE])
    assert not backend.writes
    assert proposal["operations"][0]["count"] == 4
    report = cleanup.commit(proposal["proposal_id"])
    assert report["status"] == "success"
    assert backend.writes == [
        ("POST", "/website_entities/10/to_product", {"entity_type": "productName"}),
        (
            "POST",
            "/website_entities/80/from_product",
            {"entity_type": "orgName", "text": "North Atlantic Treaty Organization"},
        ),
    ]
    assert report["done"][0]["alias_diff"]["added"] == [{"organization_id": 2, **alias(81, "Ministry of Defence")}]
    result = report["done"][0]["result"]
    row = next(
        item for item in list_document_entities(client, 5, 0, 15, False)["items"] if item["id"] == result["entity_id"]
    )
    assert row["count"] == 4
    assert row["variants"] == ["Ministry of Defence", "Ministry of Defense", "the Ministry of Defence"]
    assert row["organization_id"] == 2
    assert 1 in backend.orgs


@pytest.mark.parametrize("name", ["Ministry of Defence", "Ministry of Defense", "North Atlantic Treaty Organization"])
def test_move_refuses_conflicting_alias_before_writes(move_setup, name):
    backend, _, cleanup = move_setup
    backend.orgs[1]["aliases"].append(alias(71, name))
    with pytest.raises(ProposalError, match="delete_alias first"):
        cleanup.propose([MOVE])
    assert not backend.writes


def test_move_refuses_alias_added_after_preview(move_setup):
    backend, _, cleanup = move_setup
    proposal = cleanup.propose([MOVE])
    backend.orgs[1]["aliases"].append(alias(71, "Ministry of Defence"))
    report = cleanup.commit(proposal["proposal_id"])
    assert report["status"] == "stopped"
    assert "delete_alias first" in report["error"]["message"]
    assert not backend.writes


@pytest.mark.parametrize("status", [409, 500])
def test_move_reports_intermediate_product_on_second_write_failure(move_setup, monkeypatch, status):
    backend, _, cleanup = move_setup
    proposal = cleanup.propose(
        [MOVE, {"op": "add_ner_exclusion", "entity_text": "junk", "entity_type": "orgName", "scope": "global"}]
    )
    original_write = backend.write

    def reject_second(path, payload):
        if path.endswith("/from_product"):
            return httpx.Response(status, json={"status": "error", "message": "Conversion rejected"})
        return original_write(path, payload)

    monkeypatch.setattr(backend, "write", reject_second)
    report = cleanup.commit(proposal["proposal_id"])
    assert report["error"]["state"] == "move_incomplete"
    assert report["partial"]["product_entity_id"] == 80
    assert report["partial"]["product_state"] == "left_as_productName"
    assert "document entity editor" in report["partial"]["recovery"]
    assert not report["done"]
    assert report["not_done"] == [{"operation": 2, "op": "add_ner_exclusion"}]
    assert len(backend.writes) == 2 and backend.entities["productName"][0]["count"] == 4


def test_move_refuses_alias_added_between_writes(move_setup, monkeypatch):
    backend, _, cleanup = move_setup
    proposal = cleanup.propose([MOVE])
    original_write = backend.write

    def insert_alias_after_first(path, payload):
        assert path.endswith("/to_product")
        result = original_write(path, payload)
        backend.orgs[1]["aliases"].append(alias(71, "Ministry of Defence"))
        return result

    monkeypatch.setattr(backend, "write", insert_alias_after_first)
    report = cleanup.commit(proposal["proposal_id"])
    assert report["error"]["state"] == "move_incomplete"
    assert "delete_alias first" in report["error"]["message"]
    assert report["partial"]["product_entity_id"] == 80
    assert len(backend.writes) == 1


def test_move_stops_on_wrong_target_and_reports_actual_alias_diff(move_setup):
    backend, _, cleanup = move_setup
    backend.move_result_org = 1
    proposal = cleanup.propose([MOVE])
    report = cleanup.commit(proposal["proposal_id"])
    assert report["error"]["state"] == "move_target_mismatch"
    assert not report["done"]
    assert report["partial"]["result"]["organization_id"] == 1
    assert report["partial"]["alias_diff"]["added"] == [{"organization_id": 1, **alias(81, "Ministry of Defence")}]
    assert len(backend.writes) == 2


def test_move_refuses_collision_with_existing_product(move_setup):
    backend, _, cleanup = move_setup
    backend.entities["productName"] = [{"id": 79, "text": "Ministry of Defence", "count": 12, "variants": []}]
    with pytest.raises(ProposalError, match="same-named product"):
        cleanup.propose([MOVE])
    assert not backend.writes


def test_move_preserves_mentions_when_folding_into_linked_target_row(move_setup):
    backend, _, cleanup = move_setup
    target = {
        "id": 88,
        "text": backend.orgs[2]["canonical_name"],
        "variants": ["Alliance"],
        "count": 3,
        "organization_id": 2,
    }
    backend.entities["orgName"].append(target)
    proposal = cleanup.propose([MOVE])
    assert proposal["operations"][0]["target_entity"]["id"] == 88
    report = cleanup.commit(proposal["proposal_id"])
    assert report["done"][0]["result"]["entity_id"] == 88
    assert target["count"] == 7
    assert target["variants"] == ["Alliance", "Ministry of Defence", "Ministry of Defense", "the Ministry of Defence"]


def test_add_mention_reports_actual_global_alias_id(setup):
    backend, _, cleanup = setup
    proposal = cleanup.propose(
        [
            {
                "op": "add_mention",
                "document_id": 5,
                "entity_type": "orgName",
                "text": "North Atlantic Council",
                "name": "NATO",
            }
        ]
    )
    assert "GLOBAL aliases" in str(proposal)
    assert not backend.writes
    diff = cleanup.commit(proposal["proposal_id"])["done"][0]["alias_diff"]
    assert diff["added"] == [{"organization_id": 1, **alias(31, "North Atlantic Council")}]


@pytest.mark.parametrize("existing", [False, True])
def test_transcription_error_reports_added_or_updated_glossary_row(setup, existing):
    backend, _, cleanup = setup
    if existing:
        backend.glossary = [{"id": 40, "author": "Test channel", "canonical_name": "NATO", "aliases": ["Naato"]}]
    proposal = cleanup.propose(
        [{"op": "transcription_error", "document_id": 5, "entity_id": 9, "correct_name": "NATO"}]
    )
    assert proposal["operations"][0]["glossary_author"] == "Test channel"
    diff = cleanup.commit(proposal["proposal_id"])["done"][0]["glossary_diff"]
    row = diff["changed"][0]["after"] if existing else diff["added"][0]
    assert row["id"] == 40 and "Natko" in row["aliases"]
    proposal = cleanup.propose([{"op": "delete_glossary_row", "entry_id": 40}])
    diff = cleanup.commit(proposal["proposal_id"])["done"][0]["glossary_diff"]
    assert diff["removed"] == [row]


@pytest.mark.parametrize(
    ("op", "write"),
    [
        (
            {"op": "add_country", "organization_id": 1, "country_slug": "polska", "relation": "based_in"},
            ("POST", "/organizations/1/countries", {"country_slug": "polska", "relation": "based_in"}),
        ),
        ({"op": "delete_entity", "entity_id": 9, "document_id": 5}, ("DELETE", "/website_entities/9", {})),
        (
            {"op": "retype", "entity_id": 9, "document_id": 5, "target": "to_product", "entity_type": "conceptName"},
            ("POST", "/website_entities/9/to_product", {"entity_type": "conceptName"}),
        ),
        (
            {"op": "retype", "entity_id": 9, "document_id": 5, "target": "to_place", "text": "New place"},
            ("POST", "/website_entities/9/to_place", {"text": "New place"}),
        ),
        (
            {"op": "retype", "entity_id": 9, "document_id": 5, "target": "to_person"},
            ("POST", "/website_entities/9/to_person", {}),
        ),
        (
            {
                "op": "add_ner_exclusion",
                "entity_type": "orgName",
                "scope": "author",
                "document_id": 5,
                "entity_text": "junk",
            },
            (
                "POST",
                "/ner_exclusions",
                {"entity_type": "orgName", "scope": "author", "entity_text": "junk", "document_id": 5},
            ),
        ),
        (
            {"op": "split_organization", "entity_id": 9, "document_id": 5, "parts": ["NATO", "Alliance"]},
            ("POST", "/website_entities/9/split_organization", {"parts": ["NATO", "Alliance"]}),
        ),
        ({"op": "delete_organization", "organization_id": 1}, ("DELETE", "/organizations/1", {})),
    ],
)
def test_allowlisted_operations_have_exact_rest_payloads(setup, op, write):
    backend, _, cleanup = setup
    proposal = cleanup.propose([op])
    assert not backend.writes
    assert cleanup.commit(proposal["proposal_id"])["status"] == "success"
    assert backend.writes == [write]


@pytest.mark.parametrize(
    "op",
    [
        {"op": "arbitrary_post", "url": "/foo"},
        {"op": "delete_alias", "organization_id": 2, "alias_id": 10},
        {"op": "delete_entity", "document_id": 5, "entity_id": 77},
        {"op": "add_mention", "document_id": 5, "entity_type": "orgName", "text": "No such text"},
        {"op": "add_mention", "document_id": 5, "entity_type": "orgName", "text": "NATO"},
        {"op": "transcription_error", "document_id": 5, "entity_id": 9, "correct_name": "Not a target"},
        {"op": "rename", "organization_id": 1, "canonical_name": "Alliance"},
    ],
)
def test_invalid_operations_are_refused_with_no_writes(setup, op):
    backend, _, cleanup = setup
    with pytest.raises(ProposalError):
        cleanup.propose([op])
    assert backend.writes == []


@pytest.mark.parametrize(("value", "enabled"), [(None, False), ("0", False), ("true", False), ("1", True)])
def test_env_flag_controls_registration(value, enabled, setup):
    _, client, _ = setup
    env = {"LENIE_API_KEY": KEY}
    if value is not None:
        env["LENIE_MCP_ORG_WRITE"] = value
    server = build_server(LenieService(load_settings(env), client))
    tools = {tool.name: tool for tool in asyncio.run(server.list_tools())}
    for read in ("organization_list", "organization_get", "organization_document_entities"):
        assert tools[read].annotations.read_only_hint
    assert ("organization_propose_cleanup" in tools) is enabled
    assert ("organization_commit_cleanup" in tools) is enabled
    if enabled:
        flags = tools["organization_commit_cleanup"].annotations
        assert (flags.read_only_hint, flags.destructive_hint, flags.idempotent_hint) == (False, True, False)


def row_backend(backend):
    """Two rows of organization 1 in one document; writes drop the row and the organization's document count."""
    backend.orgs[1]["document_count"] = 1
    backend.entities["orgName"] = [
        {"id": 9, "text": "NATO", "variants": [], "count": 2, "organization_id": 1},
        {"id": 10, "text": "Natko", "variants": [], "count": 1, "organization_id": 1},
    ]

    def write(path, payload):
        identifier = int(path.split("/")[2])
        backend.entities["orgName"] = [row for row in backend.entities["orgName"] if row["id"] != identifier]
        backend.orgs[1]["document_count"] = len(backend.entities["orgName"])
        backend.doc["tags"] = f"changed-{identifier}"
        return backend.ok()

    backend.write = write


ROWS = [
    {"op": "delete_entity", "document_id": 5, "entity_id": 9},
    {"op": "retype", "document_id": 5, "entity_id": 10, "target": "to_place"},
]


def test_rows_of_one_document_and_organization_commit_together(setup):
    backend, _, cleanup = setup
    row_backend(backend)
    report = cleanup.commit(cleanup.propose(ROWS)["proposal_id"])
    assert report["status"] == "success" and len(report["done"]) == 2
    assert [path for _, path, _ in backend.writes] == ["/website_entities/9", "/website_entities/10/to_place"]


def test_row_changed_after_preview_is_stale(setup):
    backend, _, cleanup = setup
    row_backend(backend)
    proposal = cleanup.propose(ROWS)
    backend.entities["orgName"][1]["count"] = 7
    report = cleanup.commit(proposal["proposal_id"])
    assert report["error"]["state"] == "stale" and not backend.writes


@pytest.mark.parametrize(
    "second",
    [
        {"op": "delete_entity", "document_id": 5, "entity_id": 9},
        {"op": "rename", "organization_id": 1, "canonical_name": "Pakt"},
    ],
)
def test_same_row_or_registry_change_of_its_organization_overlaps(setup, second):
    backend, _, cleanup = setup
    row_backend(backend)
    with pytest.raises(ProposalError, match="overlap"):
        cleanup.propose([ROWS[0], second])
    assert not backend.writes


def test_refusal_reason_reaches_the_client_without_the_key(setup):
    _, client, _ = setup
    server = build_server(LenieService(load_settings({"LENIE_API_KEY": KEY, "LENIE_MCP_ORG_WRITE": "1"}), client))
    with pytest.raises(ToolError, match="unknown, expired") as raised:
        asyncio.run(server.call_tool("organization_commit_cleanup", {"proposal_id": KEY}))
    assert KEY not in str(raised.value)
    with pytest.raises(ToolError, match="Organization not found"):
        asyncio.run(server.call_tool("organization_get", {"organization_id": 404}))
