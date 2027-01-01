"""Unit tests for the /website_entities endpoints (GET read, POST refresh)."""

from unittest.mock import ANY, MagicMock, patch

import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("flask")

@pytest.fixture(autouse=True)
def research_default():
    with patch("library.entity_research_model.default_model", return_value="research-model"):
        yield


API_HEADERS = {"x-api-key": "test-api-key"}


def _mock_person_rows(session, links=(), rows=()):
    """Answer session.scalars(...).all() for the person-link lookup: links of the document and its other rows."""
    def scalars(statement):
        entity = statement.column_descriptions[0]["entity"].__name__
        result = MagicMock()
        result.all.return_value = list(links if entity == "DocumentPerson" else rows)
        return result
    session.scalars.side_effect = scalars


@pytest.mark.parametrize("kind", ["conceptName", "eventName", "productName"])
@pytest.mark.parametrize("name,variants", [(" New ", ["Old", "Surface"]), ("OLD", ["Surface", "New"])])
def test_manual_entity_rename(client, kind, name, variants):
    from library.db.models import DocumentEntity
    row = DocumentEntity(id=90, document_id=1, entity_type=kind, entity_text="Old", source="manual",
                         variants=["Surface", "surface", "New"], mention_count=4, description="Description")
    session = MagicMock()
    session.get.return_value = row
    session.query.return_value.filter.return_value.first.return_value = None
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.entity_review_audit.record_entity_decision"
    ) as audit:
        response = client.patch("/website_entities/90/name", json={"text": name}, headers=API_HEADERS)
    assert response.status_code == 200
    assert response.get_json() == {"status": "success", "entity_id": 90,
                                   "entity_text": name.strip(), "variants": variants}
    assert row.entity_text == name.strip()
    assert row.variants == variants
    assert row.mention_count == 4 and row.description == "Description"
    audit.assert_called_once_with(
        session, document_id=1, document_entity_id=90, entity_type=kind, entity_text="Old", decision="renamed",
        details={"new_text": name.strip(), "old_variants": ["Surface", "surface", "New"]},
    )
    session.commit.assert_called_once()


@pytest.mark.parametrize("text", [None, 12, "", "  ", "a" * 501])
def test_manual_entity_rename_invalid_name(client, text):
    response = client.patch("/website_entities/90/name", json={"text": text}, headers=API_HEADERS)
    assert response.status_code == 400
    assert response.get_json()["message"] == "Nazwa musi zawierać od 1 do 500 znaków."


@pytest.mark.parametrize("case,status", [("place", 400), ("ner", 400), ("missing", 404), ("failure", 500)])
def test_manual_entity_rename_rejected_or_rolled_back(client, case, status):
    from library.db.models import DocumentEntity
    row = DocumentEntity(id=90, document_id=1, entity_type="placeName" if case == "place" else "conceptName",
                         entity_text="Old", source="ner" if case == "ner" else "manual")
    session = MagicMock()
    session.get.return_value = None if case == "missing" else row
    session.query.return_value.filter.return_value.first.return_value = None
    if case == "failure":
        session.commit.side_effect = RuntimeError("database failure")
    with patch("server.get_scoped_session", return_value=session):
        response = client.patch("/website_entities/90/name", json={"text": "New"}, headers=API_HEADERS)
    assert response.status_code == status
    if case == "failure":
        session.rollback.assert_called_once()
    else:
        session.commit.assert_not_called()


@pytest.mark.parametrize("kind,label", [("conceptName", "pojęcie"), ("eventName", "wydarzenie"),
                                        ("productName", "produkt")])
def test_manual_entity_rename_duplicate(client, kind, label):
    from library.db.models import DocumentEntity
    row = DocumentEntity(id=90, document_id=1, entity_type=kind, entity_text="Old", source="manual")
    duplicate = DocumentEntity(id=91, document_id=1, entity_type=kind, entity_text="New", source="manual")
    session = MagicMock()
    session.get.return_value = row
    session.query.return_value.filter.return_value.first.return_value = duplicate
    with patch("server.get_scoped_session", return_value=session):
        response = client.patch("/website_entities/90/name", json={"text": "New"}, headers=API_HEADERS)
    assert response.status_code == 409
    assert response.get_json()["conflict_entity"] == {"id": 91, "text": "New", "entity_type": kind}
    assert response.get_json()["message"] == f"Takie {label} już istnieje w tym dokumencie."
    assert row.entity_text == "Old"
    session.commit.assert_not_called()


@pytest.mark.parametrize("case,expected", [("success", 200), ("missing", 404), ("no_proposal", 409),
                                           ("not_place", 400), ("selected", 200), ("rollback", 500)])
def test_confirm_place(client, case, expected):
    from library.db.models import Document, DocumentEntity, GeocodeCache, EntityReviewDecision
    proposal = GeocodeCache(id=7, query="Huti", resolved=True, lat=49, lon=24, display_name="Huti, Ukraina")
    selected = GeocodeCache(id=8, query="Huty", resolved=True, lat=50, lon=19, display_name="Huty, Polska")
    entity = DocumentEntity(id=1, document_id=10753, entity_type="placeName", entity_text="Huty",
                            variants=["Huty"], source="ner", geocode=proposal, place_verification_status="needs_review")
    doc = Document(id=10753, tags="topic")
    if case == "not_place":
        entity.entity_type = "orgName"
    if case == "no_proposal":
        entity.geocode = None
    session = MagicMock()
    session.get.side_effect = lambda model, key: (
        (None if case == "missing" else entity) if model is DocumentEntity
        else selected if model is GeocodeCache else doc
    )
    if case == "rollback":
        session.commit.side_effect = RuntimeError("test failure")
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.place_verification._get_or_create_geocode"
    ) as lookup:
        response = client.post("/website_entities/1/confirm_place", headers=API_HEADERS,
                               json={"selected_geocode_id": 8} if case == "selected" else {})
    assert response.status_code == expected
    lookup.assert_not_called()
    if expected == 200:
        assert entity.place_verification_status == "confirmed"
        assert entity.source == "manual"
        assert entity.geocode is (selected if case == "selected" else proposal)
        assert "miejsce-" in doc.tags
        audit = next(call.args[0] for call in session.add.call_args_list
                     if isinstance(call.args[0], EntityReviewDecision))
        assert audit.decision == "place_confirmed"
        assert audit.details["geocode_id"] == entity.geocode.id
        assert audit.details["variants"] == ["Huty"]
        session.commit.assert_called_once()
    elif case == "rollback":
        session.rollback.assert_called_once()
    else:
        session.commit.assert_not_called()

@pytest.mark.parametrize("case,expected", [("success", 200), ("missing", 404), ("not_place", 400),
                                           ("confirmed", 409), ("rollback", 500)])
def test_reject_place(client, case, expected):
    from library.db.models import DocumentEntity, EntityReviewDecision, GeocodeCache
    proposal = GeocodeCache(id=7, query="Huti", resolved=True, lat=49, lon=24, display_name="Huti, Ukraina")
    entity = DocumentEntity(id=1, document_id=10753, entity_type="placeName", entity_text="Huty",
                            variants=["Huty"], source="ner", geocode=proposal,
                            place_verification_status="confirmed" if case == "confirmed" else "needs_review")
    if case == "not_place":
        entity.entity_type = "orgName"
    session = MagicMock()
    session.get.side_effect = lambda model, key: None if case == "missing" else entity
    if case == "rollback":
        session.commit.side_effect = RuntimeError("test failure")
    with patch("server.get_scoped_session", return_value=session):
        response = client.post("/website_entities/1/reject_place", headers=API_HEADERS)
    assert response.status_code == expected
    if expected == 200:
        assert entity.place_verification_status == "rejected"
        assert entity.source == "manual"
        audit = next(call.args[0] for call in session.add.call_args_list
                     if isinstance(call.args[0], EntityReviewDecision))
        assert audit.decision == "place_rejected"
        assert audit.details["geocode_id"] == 7
        session.commit.assert_called_once()
    elif case == "rollback":
        session.rollback.assert_called_once()
    else:
        session.commit.assert_not_called()


@pytest.mark.parametrize("case,expected", [("success", 200), ("missing", 404), ("not_place", 400), ("rollback", 500)])
def test_place_to_organization(client, case, expected):
    from library.db.models import Document, DocumentEntity, EntityReviewDecision, Organization
    entity = DocumentEntity(id=1, document_id=10753, entity_type="placeName", entity_text="Huti",
                            mention_count=3, variants=["Huty"], source="ner")
    if case == "not_place":
        entity.entity_type = "orgName"
    session = MagicMock()
    session.get.side_effect = lambda model, key: (
        (None if case == "missing" else entity) if model is DocumentEntity else Document(id=10753, tags=""))
    session.scalar.return_value = None
    if case == "rollback":
        session.commit.side_effect = RuntimeError("test failure")
    organization = Organization(id=5, canonical_name="Huti")
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.organization_registry.resolve_or_create", return_value=(organization, "canonical_matched")
    ):
        response = client.post("/website_entities/1/to_organization", headers=API_HEADERS)
    assert response.status_code == expected
    if expected == 200:
        added = [call.args[0] for call in session.add.call_args_list]
        org_entity = next(row for row in added if isinstance(row, DocumentEntity))
        assert (org_entity.entity_type, org_entity.entity_text, org_entity.source) == ("orgName", "Huti", "manual")
        assert org_entity.mention_count == 3
        assert org_entity.variants == ["Huty"]
        assert next(row for row in added if isinstance(row, EntityReviewDecision)).decision == "place_to_organization"
        session.delete.assert_called_once_with(entity)
        assert response.get_json()["organization_name"] == "Huti"
        session.commit.assert_called_once()
    elif case == "rollback":
        session.rollback.assert_called_once()
    else:
        session.commit.assert_not_called()


@pytest.mark.parametrize("case,expected", [("success", 200), ("blank_text", 400), ("not_person", 400)])
def test_person_to_organization(client, case, expected):
    # doc #11137: the speech-to-text form "Xie" of "X" (the former Twitter) was tagged persName.
    from library.db.models import Document, DocumentEntity, DocumentPerson, EntityReviewDecision, Organization
    entity = DocumentEntity(id=1, document_id=11137, entity_type="persName", entity_text="Xie",
                            mention_count=2, variants=["Xie"], source="ner")
    if case == "not_person":
        entity.entity_type = "eventName"
    link = DocumentPerson(id=4, document_id=11137, person_id=9, raw_mention="Xie")
    session = MagicMock()
    session.get.side_effect = lambda model, key: entity if model is DocumentEntity else Document(id=11137, tags="")
    session.execute.return_value.scalars.return_value.first.return_value = link
    session.scalar.return_value = None
    _mock_person_rows(session, [link])
    organization = Organization(id=7, canonical_name="X")
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.person_registry.reject_review_link", return_value={"person_deleted": True}
    ) as reject, patch(
        "library.organization_registry.resolve_or_create", return_value=(organization, "canonical_matched")
    ) as resolve:
        response = client.post("/website_entities/1/to_organization", headers=API_HEADERS,
                               json={"text": " "} if case == "blank_text" else {"text": "X"})
    assert response.status_code == expected
    if expected == 200:
        added = [call.args[0] for call in session.add.call_args_list]
        org_entity = next(row for row in added if isinstance(row, DocumentEntity))
        assert (org_entity.entity_type, org_entity.entity_text, org_entity.source) == ("orgName", "X", "manual")
        assert org_entity.mention_count == 2
        assert org_entity.variants == ["Xie"]
        audit = next(row for row in added if isinstance(row, EntityReviewDecision))
        assert (audit.decision, audit.entity_type, audit.details["new_text"]) == ("person_to_organization", "persName", "X")
        assert resolve.call_args.args[1] == "X"
        reject.assert_called_once()
        session.commit.assert_called_once()
    else:
        session.commit.assert_not_called()


@pytest.mark.parametrize("case,expected", [("success", 200), ("no_target", 404), ("blank", 400), ("not_entity", 400)])
def test_transcription_error(client, case, expected):
    # doc #11137: the person "Hutni" is a speech-to-text slip of "Huti".
    from library.db.models import Document, DocumentEntity, DocumentPerson, EntityReviewDecision, NerChannelGlossaryEntry
    entity = DocumentEntity(id=1, document_id=11137, entity_type="persName", entity_text="Hutni",
                            mention_count=1, variants=[], source="ner")
    if case == "not_entity":
        entity.entity_type = "eventName"
    target = DocumentEntity(id=2, document_id=11137, entity_type="orgName", entity_text="Huti",
                            mention_count=3, variants=["Huty"], source="ner")
    link = DocumentPerson(id=4, document_id=11137, person_id=9, raw_mention="Hutni")
    session = MagicMock()
    session.get.side_effect = lambda model, key: entity if model is DocumentEntity else Document(
        id=11137, byline="Kanał Testowy")
    # lookups in order: target entity, glossary row
    session.execute.return_value.scalars.return_value.first.side_effect = [
        None if case == "no_target" else target, None]
    _mock_person_rows(session, [link])
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.person_registry.reject_review_link") as reject, patch(
        "library.person_registry.add_person_alias") as alias:
        response = client.post("/website_entities/1/transcription_error", headers=API_HEADERS,
                               json={"correct_name": " " if case == "blank" else "Huti"})
    assert response.status_code == expected
    if expected == 200:
        reject.assert_called_once()
        alias.assert_not_called()  # no alias of a person name
        assert (target.mention_count, target.variants, target.source) == (4, ["Huty", "Hutni"], "manual")
        added = [c.args[0] for c in session.add.call_args_list]
        glossary = next(row for row in added if isinstance(row, NerChannelGlossaryEntry))
        assert (glossary.author, glossary.canonical_name, glossary.aliases) == ("Kanał Testowy", "Huti", ["Hutni"])
        audit = next(row for row in added if isinstance(row, EntityReviewDecision))
        assert (audit.decision, audit.entity_type, audit.details["target_entity_text"]) == (
            "transcription_error", "persName", "Huti")
        session.delete.assert_called_with(entity)
        assert response.get_json()["glossary"] is True
        session.commit.assert_called_once()
    else:
        session.commit.assert_not_called()


@pytest.mark.parametrize("case,expected", [("success", 200), ("missing", 404), ("bad_qid", 400), ("qid_taken", 409)])
def test_person_update(client, case, expected):
    from library.db.models import Person, PersonAlias
    person = Person(id=8, canonical_name="Łacha Piachu", description=None, wikidata_qid=None)
    person.aliases = [PersonAlias(alias="Piachu"), PersonAlias(alias="Stary")]
    session = MagicMock()
    session.get.return_value = None if case == "missing" else person
    session.execute.return_value.scalars.return_value.first.return_value = (
        Person(id=2, canonical_name="Inny") if case == "qid_taken" else None)
    body = {"canonical_name": "Icchak Herzog", "description": "prezydent Izraela",
            "wikidata_qid": "Q123" if case != "bad_qid" else "123", "aliases": ["Piachu"]}
    with patch("server.get_scoped_session", return_value=session), patch("library.person_registry.add_person_alias") as alias:
        response = client.patch("/persons/8", headers=API_HEADERS, json=body)
    assert response.status_code == expected
    if expected == 200:
        assert (person.canonical_name, person.description, person.wikidata_qid) == (
            "Icchak Herzog", "prezydent Izraela", "Q123")
        assert [c.args[2] for c in alias.call_args_list][0] == "Łacha Piachu"
        assert session.delete.call_args.args[0].alias == "Stary"
        session.commit.assert_called_once()
    else:
        session.commit.assert_not_called()


@pytest.mark.parametrize("case,expected", [("new_person", 200), ("known_person", 200), ("blank", 400),
                                           ("not_person", 400), ("missing", 404)])
def test_person_real_name(client, case, expected):
    # doc #11137: "Łacha Piachu" is a nickname of Icchak Herzog.
    from library.db.models import DocumentEntity, DocumentPerson, Person
    entity = DocumentEntity(id=1, document_id=11137, entity_type="persName", entity_text="Łacha Piachu",
                            mention_count=2, variants=["Łachy Piachu"], source="ner")
    if case == "not_person":
        entity.entity_type = "orgName"
    known = Person(id=8, canonical_name="Icchak Herzog")
    link = DocumentPerson(id=4, document_id=11137, person_id=9, raw_mention="Łacha Piachu")
    session = MagicMock()
    session.get.return_value = None if case == "missing" else entity
    _mock_person_rows(session, [link])
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.person_registry.find_by_alias", return_value=known if case == "known_person" else None
    ), patch("library.person_registry.add_person_alias") as alias, patch(
        "library.person_registry.merge_review_link"
    ) as merge:
        response = client.post("/website_entities/1/real_name", headers=API_HEADERS,
                               json={"name": " " if case == "blank" else "Icchak Herzog"})
    assert response.status_code == expected
    if expected == 200:
        assert response.get_json()["created"] is (case == "new_person")
        assert [c.args[2] for c in alias.call_args_list] == ["Łacha Piachu", "Łachy Piachu"]
        merge.assert_called_once()
        assert merge.call_args.args[1] is link
        session.commit.assert_called_once()
    else:
        session.commit.assert_not_called()


@pytest.mark.parametrize("provided_name", [None, "", "  "])
@pytest.mark.parametrize("proposal", ["Piotr Czajkowski", None, RuntimeError("failed")])
def test_research_draft_proposes_missing_name(client, provided_name, proposal):
    from library.db.models import DocumentEntity

    entity = DocumentEntity(id=1, document_id=42, entity_type="persName", entity_text="Czajkowskiego")
    session = MagicMock()
    session.get.return_value = entity
    body = {"kind": "person", "mention": entity.entity_text, "source": "Materiał."}
    if provided_name is not None:
        body["name"] = provided_name
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.entity_research.linked_person_id", return_value=None,
    ), patch("library.entity_research.draft_person_name") as propose, patch(
        "library.entity_research.draft_description", return_value="Opis.",
    ) as draft:
        if isinstance(proposal, Exception):
            propose.side_effect = proposal
        else:
            propose.return_value = proposal
        response = client.post("/website_entities/1/research_description", headers=API_HEADERS, json=body)
    accepted = proposal if isinstance(proposal, str) else None
    assert response.status_code == 200
    assert response.get_json() == {"status": "success", "description": "Opis.", "name": accepted,
                                   "prompt_versions": {}, "proposal_tokens": {}}
    propose.assert_called_once_with("Czajkowskiego", "Materiał.", model="research-model", provenance=ANY)
    draft.assert_called_once_with("persName", accepted or "Czajkowskiego", "Materiał.", model="research-model", provenance=ANY)
    session.add.assert_not_called()
    session.commit.assert_not_called()


@pytest.mark.parametrize(("position", "kind", "status"), [
    (0, "person", 200), (2, "person", 200), (1, "person", 404), (2, "organization", 200),
])
def test_research_drafts_one_entity_from_stored_text(client, position, kind, status):
    from library.db.models import Document, DocumentEntity, Organization, Person

    name = "Testowa Fundacja" if kind == "organization" else "Anna Nowak"
    entity_type = "orgName" if kind == "organization" else "persName"
    entity = DocumentEntity(id=1, document_id=42, entity_type=entity_type, entity_text=name)
    material = f"{name} prowadzi szkolenia."
    text = f"## Inny\nInna treść.\n## Właściwy\n{material}" if position else material
    session = MagicMock()
    records = {
        DocumentEntity: entity, Document: Document(id=42, text=text),
        Organization: Organization(id=5, canonical_name=name), Person: Person(id=9, canonical_name=name),
    }
    session.get.side_effect = lambda model, _key, **_kwargs: records[model]
    session.scalar.return_value = 5
    body = {"kind": kind, "mention": name, "chapter_position": position}
    body.update({"organization_id": 5} if kind == "organization" else {"person_id": 9})
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.entity_research.linked_person_id", return_value=9,
    ), patch("library.entity_research.draft_description", return_value="Opis.") as draft:
        response = client.post("/website_entities/1/research_description", headers=API_HEADERS, json=body)
    assert response.status_code == status
    if status == 200:
        draft.assert_called_once_with(entity_type, name, material, model="research-model", provenance=ANY)
        assert response.get_json()["description"] == "Opis."
    else:
        draft.assert_not_called()
    session.commit.assert_not_called()


def test_research_appends_approved_organization_description_once(client):
    from library.db.models import DocumentEntity, InformationSource, Organization

    organization = Organization(id=5, canonical_name="Testowa Fundacja", description="Dotychczasowy opis.")
    source = InformationSource(organization_id=5, description=organization.description)
    entity = DocumentEntity(id=1, document_id=42, entity_type="orgName", entity_text=organization.canonical_name)
    session = MagicMock()
    session.get.side_effect = lambda model, _key, **_kwargs: entity if model is DocumentEntity else organization
    session.scalar.side_effect = [5, source, 5, source]
    body = {"kind": "organization", "mention": entity.entity_text, "organization_id": 5, "description": "Dodatek."}
    with patch("server.get_scoped_session", return_value=session):
        for _ in range(2):
            assert client.put("/website_entities/1/research_description", headers=API_HEADERS, json=body).status_code == 200
    assert organization.description == source.description == "Dotychczasowy opis.\n\nDodatek."


@pytest.mark.parametrize("kind", ["typed", "linked", "place", "save"])
def test_research_skips_name_lookup(client, kind):
    from library.db.models import DocumentEntity, Person

    entity = DocumentEntity(id=1, document_id=42, entity_type="placeName" if kind == "place" else "persName",
                            entity_text="Czajkowskiego")
    person = Person(id=9, canonical_name="Piotr Czajkowski")
    session = MagicMock()
    session.get.side_effect = lambda model, key, **kw: person if model is Person else entity
    body = {"kind": "place" if kind == "place" else "person", "mention": entity.entity_text,
            "person_id": 9 if kind == "linked" else None, "source": "Materiał.", "description": "Opis."}
    if kind == "typed":
        body["name"] = "Jan Czajkowski"
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.entity_research.linked_person_id", return_value=body["person_id"],
    ), patch("library.entity_research.draft_person_name") as propose, patch(
        "library.entity_research.draft_description", return_value="Opis.",
    ) as draft:
        response = (client.put if kind == "save" else client.post)(
            "/website_entities/1/research_description", headers=API_HEADERS, json=body)
    assert response.status_code == (400 if kind == "save" else 200)
    propose.assert_not_called()
    session.commit.assert_not_called()
    if kind == "save":
        draft.assert_not_called()
    else:
        assert response.get_json()["name"] is None
        expected = "Jan Czajkowski" if kind == "typed" else person.canonical_name if kind == "linked" else entity.entity_text
        draft.assert_called_once_with(entity.entity_type, expected, "Materiał.", model="research-model", provenance=ANY)


@pytest.mark.parametrize("answer,expected", [
    ("Piotr Czajkowski", "Piotr Czajkowski"), ("BRAK", None), ("", None),
    ("Czajkowski", None), ("Jan Kowalski", None), ("Piotr\nCzajkowski", None),
    ("Piotr\rCzajkowski", None), ("Piotr Czajkowski a b c d e", None),
    ("Piotr Czajkowski " + "a" * 500, None),
])
def test_research_name_validation(answer, expected):
    from library.entity_research import draft_person_name

    with patch("library.ai.ai_ask", return_value=MagicMock(response_text=answer)) as ask, patch(
        "library.article_tagging._tagging_model", return_value="test-model",
    ):
        assert draft_person_name("Czajkowskiego", "Piotr Czajkowski był kompozytorem.") == expected
    assert ask.call_args.kwargs == {"model": "test-model", "temperature": 0.0,
                                    "max_token_count": 100, "operation": "entity_research_name",
                                    "prompt_version": "entity_research_name-builtin"}
    assert '"wzmianka": "Czajkowskiego"' in ask.call_args.args[0]
    assert '"materiał": "Piotr Czajkowski był kompozytorem."' in ask.call_args.args[0]


def test_research_draft_uses_pasted_text_without_writing(client):
    from library.db.models import DocumentEntity

    entity = DocumentEntity(id=1, document_id=42, entity_type="persName", entity_text="Baszkirow")
    session = MagicMock()
    session.get.return_value = entity
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.entity_research.linked_person_id", return_value=None,
    ), patch("library.entity_research.draft_description", return_value="Rzeczniczka gubernatora.") as draft:
        response = client.post("/website_entities/1/research_description", headers=API_HEADERS, json={
            "kind": "person", "mention": "Baszkirow", "person_id": None,
            "name": "Mariam Baszkirowa", "source": "Materiał znaleziony w Google.",
        })
    assert response.status_code == 200
    assert response.get_json()["description"] == "Rzeczniczka gubernatora."
    draft.assert_called_once_with("persName", "Mariam Baszkirowa", "Materiał znaleziony w Google.", model="research-model", provenance=ANY)
    session.add.assert_not_called()
    session.commit.assert_not_called()


@pytest.mark.parametrize("kind", ["person", "place"])
def test_research_save_appends_approved_text_once(client, kind):
    from library.db.models import DocumentEntity, Person, PlaceProfile

    entity_type = "persName" if kind == "person" else "geogName"
    entity = DocumentEntity(id=1, document_id=42, entity_type=entity_type, entity_text="Nazwa")
    person = Person(id=9, canonical_name="Nazwa", long_description="Pierwszy opis.")
    place = PlaceProfile(canonical_name="Nazwa", note="Pierwszy opis.")
    person_id = person.id if kind == "person" else None
    session = MagicMock()
    session.get.side_effect = lambda model, key, **options: person if model is Person else entity
    body = {"kind": kind, "mention": "Nazwa", "person_id": person_id, "description": "Dopisane fakty."}
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.entity_research.linked_person_id", return_value=person_id,
    ), patch("library.place_registry.upsert_profile", return_value=place), patch(
        "library.entity_research.draft_description",
    ) as draft:
        for _ in range(2):
            response = client.put("/website_entities/1/research_description", headers=API_HEADERS, json=body)
            assert response.status_code == 200
    draft.assert_not_called()
    assert (person.long_description if kind == "person" else place.note) == "Pierwszy opis.\n\nDopisane fakty."


def test_research_save_links_unresolved_person_in_the_same_transaction(client):
    from library.db.models import DocumentEntity, Person

    entity = DocumentEntity(id=1, document_id=42, entity_type="persName", entity_text="Baszkirow")
    person = Person(id=9, canonical_name="Mariam Baszkirowa")
    session = MagicMock()
    session.get.return_value = entity
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.entity_research.linked_person_id", return_value=None,
    ), patch("library.person_registry.assign_mention_real_name", return_value=(person, True)) as assign:
        response = client.put("/website_entities/1/research_description", headers=API_HEADERS, json={
            "kind": "person", "mention": "Baszkirow", "person_id": None,
            "name": "Mariam Baszkirowa", "description": "Rzeczniczka gubernatora.",
        })
    assert response.status_code == 200 and response.get_json()["person_id"] == 9
    assign.assert_called_once_with(session, entity, "Mariam Baszkirowa", require_unique=True, prompt_version=None)
    assert person.long_description == "Rzeczniczka gubernatora."
    session.commit.assert_called_once()


def test_research_save_does_not_expose_internal_validation_errors(client):
    from library.db.models import DocumentEntity

    entity = DocumentEntity(id=1, document_id=42, entity_type="placeName", entity_text="Aden")
    session = MagicMock()
    session.get.return_value = entity
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.place_registry.upsert_profile", side_effect=ValueError("wewnętrzny szczegół"),
    ):
        response = client.put("/website_entities/1/research_description", headers=API_HEADERS, json={
            "kind": "place", "mention": "Aden", "person_id": None, "description": "Port.",
        })
    assert response.status_code == 400
    assert response.get_json()["message"] == "Sprawdź nazwę encji i tekst do dopisania."
    session.rollback.assert_called_once()
    session.commit.assert_not_called()


@pytest.mark.parametrize("case,expected", [("success", 200), ("same", 400), ("not_person", 400), ("rollback", 500)])
def test_merge_document_persons(client, case, expected):
    # "Stone" and "Andy Stone" were two person chips of one document.
    from library.db.models import Document, DocumentEntity, DocumentPerson, EntityReviewDecision, Person
    source = DocumentEntity(id=1, document_id=11137, entity_type="persName", entity_text="Stone",
                            mention_count=2, variants=["Stone"], source="ner")
    target = DocumentEntity(id=2, document_id=11137, entity_type="persName", entity_text="Andy Stone",
                            mention_count=3, variants=[], source="ner")
    if case == "not_person":
        source.entity_type = "orgName"
    rows = {1: source, 2: target}
    source_link = DocumentPerson(id=4, document_id=11137, person_id=9, raw_mention="Stone")
    target_link = DocumentPerson(id=5, document_id=11137, person_id=8, raw_mention="Andy Stone")
    session = MagicMock()
    session.get.side_effect = lambda model, key: (
        Document(id=11137) if model is Document else Person(id=key, canonical_name="Andy Stone") if model is Person
        else rows.get(key))
    _mock_person_rows(session, [source_link, target_link])
    if case == "rollback":
        session.commit.side_effect = RuntimeError("test failure")
    with patch("server.get_scoped_session", return_value=session), patch(
        "server.Document.get_by_id", return_value=Document(id=11137)
    ), patch("library.person_registry.merge_review_link") as merge:
        response = client.post("/document/11137/persons/merge", headers=API_HEADERS,
                               json={"source_entity_id": 1, "target_entity_id": 1 if case == "same" else 2})
    assert response.status_code == expected
    if expected == 200:
        assert (target.mention_count, target.variants, target.source) == (5, ["Stone"], "manual")
        merge.assert_called_once()
        assert merge.call_args.args[1] is source_link
        session.delete.assert_called_with(source)
        audit = next(c.args[0] for c in session.add.call_args_list if isinstance(c.args[0], EntityReviewDecision))
        assert (audit.decision, audit.entity_text, audit.details["target_entity_text"]) == (
            "person_merged", "Stone", "Andy Stone")
        session.commit.assert_called_once()
    elif case == "rollback":
        session.rollback.assert_called_once()
    else:
        session.commit.assert_not_called()


@pytest.mark.parametrize("case,expected", [("success", 200), ("missing", 404), ("not_place", 400),
                                           ("one_part", 400), ("duplicate", 400), ("rollback", 500)])
def test_split_place(client, case, expected):
    from library.db.models import Document, DocumentEntity, EntityReviewDecision
    entity = DocumentEntity(id=1, document_id=10753, entity_type="placeName", entity_text="Pakistan Afganistan",
                            mention_count=2, variants=["Pakistanem Afganistanem"], source="ner")
    if case == "not_place":
        entity.entity_type = "orgName"
    document = Document(id=10753, tags="topic")
    session = MagicMock()
    session.get.side_effect = lambda model, key: (
        (None if case == "missing" else entity) if model is DocumentEntity else document)
    session.scalars.return_value.all.return_value = []
    if case == "rollback":
        session.commit.side_effect = RuntimeError("test failure")
    parts = {"one_part": ["Pakistan"], "duplicate": ["Iran", "iran"]}.get(case, ["Pakistan", "Afganistan"])
    with patch("server.get_scoped_session", return_value=session):
        response = client.post("/website_entities/1/split_place", headers=API_HEADERS, json={"parts": parts})
    assert response.status_code == expected
    if expected == 200:
        added = [call.args[0] for call in session.add.call_args_list]
        created = [row for row in added if isinstance(row, DocumentEntity)]
        assert [(r.entity_text, r.mention_count, r.source) for r in created] == [
            ("Pakistan", 2, "manual"), ("Afganistan", 2, "manual")]
        assert document.tags == "topic,kraj-pakistan,kraj-afganistan"
        assert next(r for r in added if isinstance(r, EntityReviewDecision)).decision == "place_split"
        assert response.get_json()["countries"] == ["Pakistan", "Afganistan"]
        session.delete.assert_called_once_with(entity)
        session.commit.assert_called_once()
    elif case == "rollback":
        session.rollback.assert_called_once()
    else:
        session.commit.assert_not_called()


@pytest.mark.parametrize("case,expected", [("success", 200), ("missing", 404), ("not_organization", 400),
                                           ("one_part", 400), ("duplicate", 400), ("rollback", 500)])
def test_split_organization(client, case, expected):
    # doc #10872: "W liście do NATO Moskwa wyraźnie wspomina tylko..." was one orgName span.
    from types import SimpleNamespace
    from library.db.models import DocumentEntity, DocumentOrganization, EntityReviewDecision
    entity = DocumentEntity(id=1, document_id=10872, entity_type="orgName", entity_text="NATO Moskwa",
                            mention_count=2, variants=[], source="ner")
    if case == "not_organization":
        entity.entity_type = "placeName"
    session = MagicMock()
    session.get.side_effect = lambda model, key: None if case == "missing" else entity
    session.scalars.return_value.all.return_value = []
    session.scalar.return_value = None
    if case == "rollback":
        session.commit.side_effect = RuntimeError("test failure")
    registry = {"NATO": 9, "Moskwa": 170}
    parts = {"one_part": ["NATO"], "duplicate": ["NATO", "nato"]}.get(case, ["NATO", "Moskwa"])
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.organization_registry.resolve_or_create",
        side_effect=lambda s, name, forms=None: (SimpleNamespace(id=registry[name], canonical_name=name),
                                                 "canonical_matched"),
    ):
        response = client.post("/website_entities/1/split_organization", headers=API_HEADERS, json={"parts": parts})
    assert response.status_code == expected
    if expected == 200:
        added = [call.args[0] for call in session.add.call_args_list]
        created = [row for row in added if isinstance(row, DocumentEntity)]
        assert [(r.entity_text, r.mention_count, r.source) for r in created] == [
            ("NATO", 2, "manual"), ("Moskwa", 2, "manual")]
        assert [r.organization_id for r in added if isinstance(r, DocumentOrganization)] == [9, 170]
        decision = next(r for r in added if isinstance(r, EntityReviewDecision))
        assert decision.decision == "organization_split"
        assert decision.details["part_names"] == ["NATO", "Moskwa"]
        assert response.get_json()["organization_ids"] == [9, 170]
        session.delete.assert_called_once_with(entity)
        session.commit.assert_called_once()
    elif case == "rollback":
        session.rollback.assert_called_once()
    else:
        session.commit.assert_not_called()


@pytest.mark.parametrize("query,offset,limit", [("", 0, 25), ("?offset=-5&limit=1000", 0, 100),
                                                ("?offset=2&limit=0", 2, 1)])
def test_organization_cleanup_preview_route(client, query, offset, limit):
    session = MagicMock()
    result = {"items": [{"id": 1243, "decision": "recommended"}], "offset": offset, "limit": limit, "total": 3}
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.organization_cleanup.cleanup_preview", return_value=result,
    ) as preview:
        response = client.get("/organizations/cleanup_preview" + query, headers=API_HEADERS)

    assert response.status_code == 200
    assert response.get_json() == {"status": "success", **result}
    preview.assert_called_once_with(session, offset=offset, limit=limit)
    session.commit.assert_not_called()
    session.flush.assert_not_called()
    session.delete.assert_not_called()


@pytest.mark.parametrize("case,expected", [("success", 200), ("missing", 404), ("in_use", 409),
                                           ("rollback", 500)])
def test_delete_organization(client, case, expected):
    from library.db.models import Organization
    organization = Organization(id=1152, canonical_name="Departamentu Obrony na Departament Wojny")
    session = MagicMock()
    session.get.return_value = None if case == "missing" else organization
    if case == "rollback":
        session.commit.side_effect = RuntimeError("test failure")
    removed = {"aliases": 1, "countries": 0, "ambiguous_aliases": 0}
    from library import organization_registry
    in_use = organization_registry.OrganizationInUseError("Organizacja jest powiązana z dokumentami (2).", documents=2)
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.organization_registry.delete_unused_organization",
        side_effect=in_use if case == "in_use" else None, return_value=removed,
    ):
        response = client.delete("/organizations/1152", headers=API_HEADERS)
    assert response.status_code == expected
    body = response.get_json()
    if expected == 200:
        assert body["deleted_organization_id"] == 1152
        assert body["removed"] == removed
        session.commit.assert_called_once()
    elif case == "in_use":
        assert body["documents"] == 2
        assert "powiązana z dokumentami" in body["message"]
        session.commit.assert_not_called()
        session.rollback.assert_called_once()
    elif case == "rollback":
        session.rollback.assert_called_once()
    else:
        session.commit.assert_not_called()


@pytest.mark.parametrize("case,expected", [("success", 200), ("missing", 404), ("not_person", 400),
                                           ("blank_text", 400), ("rollback", 500)])
def test_person_to_place(client, case, expected):
    from library.db.models import Document, DocumentEntity, DocumentPerson, EntityReviewDecision
    entity = DocumentEntity(id=1, document_id=10753, entity_type="persName", entity_text="Kandaharem",
                            mention_count=2, variants=["Kandaharem"], source="ner")
    if case == "not_person":
        entity.entity_type = "placeName"
    link = DocumentPerson(id=4, document_id=10753, person_id=9, raw_mention="Kandaharem")
    session = MagicMock()
    session.get.side_effect = lambda model, key: (
        (None if case == "missing" else entity) if model is DocumentEntity else Document(id=10753, tags=""))
    _mock_person_rows(session, [link])
    if case == "rollback":
        session.commit.side_effect = RuntimeError("test failure")
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.person_registry.reject_review_link", return_value={"person_deleted": True}
    ) as reject, patch("library.place_verification.geocode_single_place"):
        response = client.post("/website_entities/1/to_place", headers=API_HEADERS,
                               json={"text": " "} if case == "blank_text" else {"text": "Kandahar"})
    assert response.status_code == expected
    if expected == 200:
        added = [call.args[0] for call in session.add.call_args_list]
        place = next(row for row in added if isinstance(row, DocumentEntity))
        assert (place.entity_type, place.entity_text, place.mention_count, place.source) == (
            "placeName", "Kandahar", 2, "manual")
        assert place.variants == ["Kandaharem"]
        audit = next(row for row in added if isinstance(row, EntityReviewDecision))
        assert (audit.decision, audit.entity_type, audit.details["new_text"]) == ("person_to_place", "persName", "Kandahar")
        reject.assert_called_once()
        session.delete.assert_called_once_with(entity)
        assert response.get_json()["person_deleted"] is True
        session.commit.assert_called_once()
    elif case == "rollback":
        session.rollback.assert_called_once()
    else:
        session.commit.assert_not_called()


def test_organization_to_place(client):
    """Doc #10872: spaCy tagged "Tela Avivwu" as an organization."""
    from library.db.models import Document, DocumentEntity, DocumentOrganization, EntityReviewDecision
    entity = DocumentEntity(id=1, document_id=10872, entity_type="orgName", entity_text="Tela Avivwu",
                            mention_count=1, variants=[], source="ner")
    org_link = DocumentOrganization(id=3, document_id=10872, organization_id=1140, document_entity_id=1)
    session = MagicMock()
    session.get.side_effect = lambda model, key: entity if model is DocumentEntity else Document(id=10872, tags="")
    session.scalars.return_value.all.side_effect = [[org_link], []]  # org links, then place rows
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.person_registry.reject_review_link"
    ) as reject, patch("library.place_verification.geocode_single_place"):
        response = client.post("/website_entities/1/to_place", headers=API_HEADERS, json={"text": "Tel Awiw"})
    assert response.status_code == 200
    added = [call.args[0] for call in session.add.call_args_list]
    place = next(row for row in added if isinstance(row, DocumentEntity))
    assert (place.entity_type, place.entity_text, place.variants, place.source) == (
        "placeName", "Tel Awiw", ["Tela Avivwu"], "manual")
    audit = next(row for row in added if isinstance(row, EntityReviewDecision))
    assert (audit.decision, audit.entity_type) == ("organization_to_place", "orgName")
    session.delete.assert_any_call(org_link)
    session.delete.assert_any_call(entity)
    reject.assert_not_called()
    session.commit.assert_called_once()


@pytest.mark.parametrize("route,body", [
    ("to_product", {}),
    ("to_product", {"entity_type": "conceptName"}),
    ("to_person", {}),
    ("to_place", {"text": "Tel Awiw"}),
    ("transcription_error", {"correct_name": "Correct"}),
    ("delete", {}),
])
def test_org_entity_correction_removes_only_its_unreviewed_ner_sources(client, route, body):
    from sqlalchemy import and_
    from sqlalchemy.orm.evaluator import _EvaluatorCompiler

    from library.db.models import (
        Document, DocumentEntity, DocumentInformationSource, DocumentOrganization, DocumentRelationshipRemoval,
    )

    doc = Document(id=11274, tags="")
    org = DocumentEntity(id=1, document_id=doc.id, entity_type="orgName", entity_text="Vans", mention_count=1)
    target = DocumentEntity(id=2, document_id=doc.id, entity_type="persName", entity_text="Correct", mention_count=1)
    org_link = DocumentOrganization(id=10, document_id=doc.id, organization_id=403, document_entity_id=org.id)
    sources = [
        DocumentInformationSource(id=i, document_id=document_id, source_id=source_id,
                                  extraction_method=method, review_status=status, role="cited", raw_mention="Vans")
        for i, (document_id, source_id, method, status) in enumerate([
            (doc.id, 311, "ner_context_rule", "auto_accepted"),
            (doc.id, 311, "ner_context_rule", "approved"),
            (doc.id, 311, "ner_context_rule", "rejected"),
            (doc.id, 311, "llm", "auto_accepted"),
            (doc.id + 1, 311, "ner_context_rule", "auto_accepted"),
            (doc.id, 436, "ner_context_rule", "auto_accepted"),
        ], start=1)
    ]
    session = MagicMock()
    session.get.side_effect = lambda model, key: org if model is DocumentEntity else doc
    session.scalar.return_value = org_link
    session.scalars.return_value.all.side_effect = [[org_link], []]

    def execute(statement):
        result = MagicMock()
        if statement.column_descriptions[0]["entity"] is DocumentInformationSource:
            query = statement.compile()
            assert "JOIN information_sources ON information_sources.id = document_information_sources.source_id" in str(query)
            assert "information_sources.organization_id =" in str(query)
            assert query.params["organization_id_1"] == 403
            # Evaluate the document and review filters on rows belonging to the joined organization.
            document_filter, _, *review_filters = statement.whereclause.clauses
            predicate = _EvaluatorCompiler().process(and_(document_filter, *review_filters))
            result.scalars.return_value.all.return_value = [
                row for row in sources if row.source_id == 311 and predicate(row)
            ]
        else:
            result.scalars.return_value.first.return_value = target if route == "transcription_error" else None
        return result

    session.execute.side_effect = execute
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.place_verification.geocode_single_place",
    ), patch("library.person_registry.resolve_document_persons", return_value={"linked": []}):
        response = (client.delete("/website_entities/1", headers=API_HEADERS, json=body) if route == "delete"
                    else client.post(f"/website_entities/1/{route}", headers=API_HEADERS, json=body))

    assert response.status_code == 200
    removed = [call.args[0] for call in session.delete.call_args_list
               if isinstance(call.args[0], DocumentInformationSource)]
    assert removed == sources[:1]
    audit = [call.args[0] for call in session.add.call_args_list
             if isinstance(call.args[0], DocumentRelationshipRemoval) and call.args[0].relation_type == "information_source"]
    assert len(audit) == 1
    assert (audit[0].document_id, audit[0].original_row_id, audit[0].removal_reason) == (
        doc.id, sources[0].id, "organization_entity_correction")
    assert audit[0].snapshot == {
        "source_id": 311, "role": "cited", "raw_mention": "Vans", "review_status": "auto_accepted",
        "extraction_method": "ner_context_rule",
    }
    registry_audit, = [call.args[0] for call in session.add.call_args_list
                       if isinstance(call.args[0], DocumentRelationshipRemoval)
                       and call.args[0].relation_type == "organization"]
    assert registry_audit.snapshot["organization_id"] == 403
    assert registry_audit.snapshot["document_entity_id"] == 1
    if route == "delete":
        assert registry_audit.removal_reason == "entity_editor_delete"
    else:
        decisions = {"to_product": "entity_to_product", "to_place": "organization_to_place",
                     "to_person": "organization_to_person", "transcription_error": "transcription_error"}
        assert registry_audit.removal_reason == "organization_entity_correction"
        assert registry_audit.snapshot["decision"] == decisions[route]
    session.commit.assert_called()


@pytest.mark.parametrize("case,expected", [("success", 200), ("missing", 404), ("not_org", 400),
                                           ("resolve_fails", 200), ("rollback", 500)])
def test_organization_to_person(client, case, expected):
    from library.db.models import Document, DocumentEntity, EntityReviewDecision
    entity = DocumentEntity(id=1, document_id=10872, entity_type="orgName", entity_text="Rawit Ruja",
                            mention_count=2, variants=["Rawit Ruja"], source="ner")
    if case == "not_org":
        entity.entity_type = "eventName"
    session = MagicMock()
    session.get.side_effect = lambda model, key: (
        (None if case == "missing" else entity) if model is DocumentEntity else Document(id=10872, text_md="tekst"))
    session.scalars.return_value.all.return_value = []
    if case == "rollback":
        session.commit.side_effect = RuntimeError("test failure")
    resolver = MagicMock(return_value={"linked": [("Rawit Ruja", "Rawit Ruja", "manual_review")], "skipped": []})
    if case == "resolve_fails":
        resolver.side_effect = RuntimeError("wikidata down")
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.person_registry.resolve_document_persons", resolver,
    ):
        response = client.post("/website_entities/1/to_person", headers=API_HEADERS, json={})
    assert response.status_code == expected
    if expected == 200:
        added = [call.args[0] for call in session.add.call_args_list]
        person = next(row for row in added if isinstance(row, DocumentEntity))
        assert (person.entity_type, person.entity_text, person.mention_count, person.source) == (
            "persName", "Rawit Ruja", 2, "manual")
        audit = next(row for row in added if isinstance(row, EntityReviewDecision))
        assert (audit.decision, audit.entity_type) == ("organization_to_person", "orgName")
        assert resolver.call_args.kwargs["only_names"] == ["Rawit Ruja"]
        assert response.get_json()["linked"] == ([] if case == "resolve_fails" else ["Rawit Ruja"])
    elif case == "rollback":
        session.rollback.assert_called()
        resolver.assert_not_called()
    else:
        session.commit.assert_not_called()


@pytest.mark.parametrize("case,expected", [("person", 200), ("organization", 200), ("place", 200), ("missing", 404),
                                           ("not_convertible", 400), ("bad_text", 400), ("rollback", 500)])
def test_entity_to_product(client, case, expected):
    """Doc #11137: spaCy tagged the product "Starshield" as a person."""
    from library.db.models import Document, DocumentEntity, EntityReviewDecision
    entity = DocumentEntity(id=1, document_id=11137, entity_type="persName", entity_text="Starshield",
                            mention_count=3, variants=["Starshielda"], source="ner")
    entity.entity_type = {"organization": "orgName", "place": "placeName", "not_convertible": "eventName"}.get(
        case, "persName")
    session = MagicMock()
    session.get.side_effect = lambda model, key: (
        (None if case == "missing" else entity) if model is DocumentEntity else Document(id=11137, tags=""))
    session.scalars.return_value.all.return_value = []
    session.execute.return_value.scalars.return_value.first.return_value = None
    if case == "rollback":
        session.commit.side_effect = RuntimeError("test failure")
    body = {"text": " "} if case == "bad_text" else {}
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.place_verification.remove_orphaned_tag", return_value=None,
    ):
        response = client.post("/website_entities/1/to_product", headers=API_HEADERS, json=body)
    assert response.status_code == expected
    if expected == 200:
        added = [call.args[0] for call in session.add.call_args_list]
        product = next(row for row in added if isinstance(row, DocumentEntity))
        assert (product.entity_type, product.entity_text, product.mention_count, product.source) == (
            "productName", "Starshield", 3, "manual")
        assert product.variants == ["Starshielda"]
        audit = next(row for row in added if isinstance(row, EntityReviewDecision))
        assert (audit.decision, audit.entity_type) == ("entity_to_product", entity.entity_type)
        session.delete.assert_any_call(entity)
        assert response.get_json()["product_name"] == "Starshield"
    elif case == "rollback":
        session.rollback.assert_called()
    else:
        session.commit.assert_not_called()


def test_event_to_product_and_place_to_person(client):
    from library.db.models import Document, DocumentEntity, EntityReviewDecision

    def post(path, source_type, body):
        entity = DocumentEntity(id=9, document_id=11143, entity_type=source_type, entity_text="Szczyt",
                                mention_count=2, variants=["Szczytu"], source="manual")
        session = MagicMock()
        session.get.side_effect = lambda model, key: entity if model is DocumentEntity else Document(
            id=11143, tags="", text_md="x")
        session.scalars.return_value.all.return_value = []
        with patch("server.get_scoped_session", return_value=session), patch(
            "library.place_verification.remove_orphaned_tag", return_value="miejsce-x",
        ), patch("library.person_registry.resolve_document_persons", return_value={"linked": []}):
            response = client.post(f"/website_entities/9/{path}", headers=API_HEADERS, json=body)
        return response, session, entity

    response, session, _ = post("from_product", "eventName", {"entity_type": "productName"})
    assert response.status_code == 200
    added = [call.args[0] for call in session.add.call_args_list]
    assert next(r for r in added if isinstance(r, DocumentEntity)).entity_type == "productName"
    decision = next(r for r in added if isinstance(r, EntityReviewDecision) and r.decision == "product_to_entity")
    assert decision.entity_type == "eventName"
    assert post("from_product", "eventName", {"entity_type": "eventName"})[0].status_code == 400

    response, session, _ = post("to_person", "placeName", {})
    assert response.status_code == 200
    added = [call.args[0] for call in session.add.call_args_list]
    assert next(r for r in added if isinstance(r, DocumentEntity)).entity_type == "persName"
    assert next(r for r in added if isinstance(r, EntityReviewDecision)).decision == "place_to_person"

    response, session, _ = post("to_product", "persName", {"entity_type": "eventName"})
    assert response.status_code == 200
    added = [call.args[0] for call in session.add.call_args_list]
    assert next(r for r in added if isinstance(r, DocumentEntity)).entity_type == "eventName"
    assert post("to_product", "persName", {"entity_type": "persName"})[0].status_code == 400


@pytest.mark.parametrize("case,expected", [("person", 200), ("place", 200), ("organization", 200), ("missing", 404),
                                           ("bad_type", 400), ("not_product", 400), ("rollback", 500)])
def test_product_to_entity(client, case, expected):
    from library.db.models import Document, DocumentEntity, EntityReviewDecision
    product = DocumentEntity(id=5, document_id=11143, entity_type="productName", entity_text="Kandahar",
                             mention_count=3, variants=["Kandaharem"], source="manual")
    if case == "not_product":
        product.entity_type = "persName"
    session = MagicMock()
    session.get.side_effect = lambda model, key: (
        (None if case == "missing" else product) if model is DocumentEntity else Document(id=11143, tags="", text_md="x"))
    session.scalars.return_value.all.return_value = []
    if case == "rollback":
        session.commit.side_effect = RuntimeError("test failure")
    target = {"person": "persName", "place": "placeName", "organization": "orgName", "bad_type": "geogName"}.get(
        case, "persName")
    organization = MagicMock(id=7, canonical_name="Kandahar")
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.place_verification.geocode_single_place",
    ), patch("library.organization_registry.resolve_or_create", return_value=(organization, "exact")), patch(
        "library.person_registry.resolve_document_persons", return_value={"linked": []},
    ):
        response = client.post("/website_entities/5/from_product", headers=API_HEADERS, json={"entity_type": target})
    assert response.status_code == expected
    if expected == 200:
        added = [call.args[0] for call in session.add.call_args_list]
        row = next(r for r in added if isinstance(r, DocumentEntity))
        assert row.entity_type == target and row.mention_count == 3 and row.source == "manual"
        assert "Kandaharem" in row.variants
        decisions = {r.decision: r for r in added if isinstance(r, EntityReviewDecision)}
        assert decisions["product_to_entity"].entity_type == "productName"
        assert decisions["entity_added"].entity_type == target
        session.delete.assert_any_call(product)
    elif case == "rollback":
        session.rollback.assert_called()
    else:
        session.commit.assert_not_called()


@pytest.mark.parametrize("case,expected", [("success", 200), ("one_id", 400), ("bad_name", 400), ("wrong_type", 400),
                                           ("other_document", 400), ("rollback", 500)])
def test_products_merge(client, case, expected):
    from library.db.models import Document, DocumentEntity, EntityReviewDecision
    rows = {i: DocumentEntity(id=i, document_id=11143, entity_type="productName", entity_text=text,
                              mention_count=count, variants=[], source="manual")
            for i, text, count in ((1, "Starlinek", 8), (2, "Starlinka", 4))}
    if case == "wrong_type":
        rows[2].entity_type = "persName"
    if case == "other_document":
        rows[2].document_id = 1
    session = MagicMock()
    session.get.side_effect = lambda model, key: rows.get(key) if model is DocumentEntity else None
    if case == "rollback":
        session.commit.side_effect = RuntimeError("test failure")
    body = {"entity_ids": [1] if case == "one_id" else [1, 2], "name": " " if case == "bad_name" else "Starlink"}
    with patch("server.get_scoped_session", return_value=session), patch.object(
        Document, "get_by_id", return_value=Document(id=11143),
    ):
        response = client.post("/document/11143/products/merge", headers=API_HEADERS, json=body)
    assert response.status_code == expected
    if expected == 200:
        assert (rows[1].entity_text, rows[1].mention_count) == ("Starlink", 12)
        session.delete.assert_any_call(rows[2])
        audit = next(call.args[0] for call in session.add.call_args_list
                     if isinstance(call.args[0], EntityReviewDecision))
        assert (audit.decision, audit.entity_text) == ("product_merged", "Starlink")
        assert response.get_json()["entity_text"] == "Starlink"
    elif case == "rollback":
        session.rollback.assert_called()
    else:
        session.commit.assert_not_called()


GROUPED = {
    "persName": [{"text": "Tusk", "count": 2}],
    "geogName": [{"text": "cieśnina Ormuz", "count": 1}],
    "placeName": [],
}


@pytest.fixture()
def client():
    """Flask test client with auth bypassed (same pattern as test_flask_endpoints_orm)."""
    import server
    server.app.config["TESTING"] = True
    with patch.object(server, "check_auth_header"):
        with server.app.test_client() as c:
            yield c


class TestWebsiteEntitiesGet:
    def test_missing_id_returns_400(self, client):
        resp = client.get("/website_entities", headers=API_HEADERS)
        assert resp.status_code == 400

    @pytest.mark.parametrize("bad_id", ["abc", "0", "-5"])
    def test_invalid_id_returns_400(self, client, bad_id):
        resp = client.get(f"/website_entities?id={bad_id}", headers=API_HEADERS)
        assert resp.status_code == 400

    def test_document_not_found_returns_404(self, client):
        with patch("server.get_scoped_session", return_value=MagicMock()):
            with patch("server.Document") as MockDoc:
                MockDoc.get_by_id.return_value = None
                resp = client.get("/website_entities?id=42", headers=API_HEADERS)
        assert resp.status_code == 404

    def test_returns_grouped_entities(self, client):
        with patch("server.get_scoped_session", return_value=MagicMock()):
            with patch("server.Document") as MockDoc:
                MockDoc.get_by_id.return_value = MagicMock(
                    ner_unavailable_at=None, entities_checked_at=None, tags=None,
                )
                with patch("library.entity_service.get_document_entities", return_value=GROUPED):
                    resp = client.get("/website_entities?id=42", headers=API_HEADERS)

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "success"
        assert data["id"] == 42
        assert data["entities"] == GROUPED
        assert data["ner_unavailable_at"] is None
        assert data["place_tags"] == []

    def test_returns_only_place_tags_sorted(self, client):
        with patch("server.get_scoped_session", return_value=MagicMock()):
            with patch("server.Document") as MockDoc:
                MockDoc.get_by_id.return_value = MagicMock(
                    ner_unavailable_at=None, entities_checked_at=None,
                    tags="geopolityka,miejsce-rijad, miejsce-aden ,kraj-jemen,miejsce-dammaj",
                )
                with patch("library.entity_service.get_document_entities", return_value=GROUPED):
                    resp = client.get("/website_entities?id=42", headers=API_HEADERS)

        assert resp.get_json()["place_tags"] == ["miejsce-aden", "miejsce-dammaj", "miejsce-rijad"]

    def test_returns_ner_unavailable_timestamp_when_set(self, client):
        import datetime as dt

        with patch("server.get_scoped_session", return_value=MagicMock()):
            with patch("server.Document") as MockDoc:
                MockDoc.get_by_id.return_value = MagicMock(
                    ner_unavailable_at=dt.datetime(2026, 7, 15, 6, 44, 0), entities_checked_at=None,
                )
                with patch("library.entity_service.get_document_entities", return_value=GROUPED):
                    resp = client.get("/website_entities?id=42", headers=API_HEADERS)

        assert resp.get_json()["ner_unavailable_at"] == "2026-07-15T06:44:00"


class TestWebsiteEntitiesRefresh:
    def test_rejects_refresh_when_embeddings_exist(self, client):
        doc = MagicMock(text_md="# Artykuł", text=None)
        with patch("server.get_scoped_session", return_value=MagicMock()), \
                patch("server.Document") as mock_document, \
                patch("library.document_editing.document_has_embeddings", return_value=True):
            mock_document.get_by_id.return_value = doc
            resp = client.post("/website_entities", data={"id": "42"}, headers=API_HEADERS)

        assert resp.status_code == 409

    def test_missing_id_returns_400(self, client):
        resp = client.post("/website_entities", data={}, headers=API_HEADERS)
        assert resp.status_code == 400

    def test_document_without_text_returns_400(self, client):
        doc = MagicMock(text_md=None, text=None)
        with patch("server.get_scoped_session", return_value=MagicMock()):
            with patch("server.Document") as MockDoc:
                MockDoc.get_by_id.return_value = doc
                resp = client.post("/website_entities", data={"id": "42"}, headers=API_HEADERS)
        assert resp.status_code == 400

    def test_refresh_queues_enrichment_and_returns_entities(self, client):
        doc = MagicMock(text_md="Article", text=None)
        session = MagicMock()
        with patch("server.get_scoped_session", return_value=session), patch("server.Document") as model, patch(
            "library.entity_service.refresh_document_entities", return_value=[MagicMock()] * 2
        ) as refresh, patch("library.entity_service.get_document_entities", return_value=GROUPED), patch(
            "library.entity_enrichment_service.ensure_entity_enrichment_job", return_value=None
        ) as enqueue, patch("library.place_verification.verify_document_places") as verify:
            model.get_by_id.return_value = doc
            response = client.post("/website_entities", data={"id": "42"}, headers=API_HEADERS)
        assert response.status_code == 202
        assert response.get_json()["refreshed"] == 2
        assert response.get_json()["entities"] == GROUPED
        refresh.assert_called_once_with(session, 42, "Article")
        enqueue.assert_called_once()
        verify.assert_not_called()

    def test_ner_service_unavailable_returns_503(self, client):
        from library.ner_client import NERServiceUnavailable

        doc = MagicMock(text_md="# Artykuł", text=None)
        session = MagicMock()
        with patch("server.get_scoped_session", return_value=session):
            with patch("server.Document") as MockDoc:
                MockDoc.get_by_id.return_value = doc
                with patch("library.entity_service.refresh_document_entities",
                           side_effect=NERServiceUnavailable("boom")):
                    resp = client.post("/website_entities", data={"id": "42"}, headers=API_HEADERS)

        assert resp.status_code == 503
        data = resp.get_json()
        assert data["status"] == "error"
        assert data["ner_unavailable"] is True

    def test_refresh_does_not_run_place_verification_inline(self, client):
        doc = MagicMock(text_md="Article", text=None)
        with patch("server.get_scoped_session", return_value=MagicMock()), patch("server.Document") as model, patch(
            "library.entity_service.refresh_document_entities", return_value=[]
        ), patch("library.entity_service.get_document_entities", return_value=GROUPED), patch(
            "library.place_verification.verify_document_places", side_effect=RuntimeError("offline")
        ) as verify:
            model.get_by_id.return_value = doc
            response = client.post("/website_entities", data={"id": "42"}, headers=API_HEADERS)
        assert response.status_code == 202
        assert response.get_json()["enrichment_job"] is None
        verify.assert_not_called()


class TestEntityOccurrences:
    """GET /document/<id>/entity_occurrences — rozkład wystąpień encji po rozdziałach."""

    BOOK = ("# Rozdział pierwszy\n\nPutin przemawiał. Krytyka Putina narastała.\n\n"
            "# Rozdział drugi\n\nZupełnie inny temat.\n\n"
            "# Rozdział trzeci\n\nPowrót do Putina.")

    def _client_with(self, doc, entity_rows):
        session = MagicMock()
        session.get.return_value = doc
        session.query.return_value.filter.return_value.all.return_value = entity_rows
        return patch("library.chunk_review_routes.get_scoped_session", return_value=session)

    def test_counts_per_chapter_using_variants(self, client):
        doc = MagicMock(text_md=self.BOOK, text=None)
        row = MagicMock(variants=["Putin", "Putina"])
        with self._client_with(doc, [row]):
            resp = client.get("/document/9/entity_occurrences?text=Putin", headers=API_HEADERS)

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["total"] == 3
        assert data["occurrences"] == [
            {"position": 1, "title": "Rozdział pierwszy", "count": 2},
            {"position": 3, "title": "Rozdział trzeci", "count": 1},
        ]

    def test_missing_entity_falls_back_to_raw_text(self, client):
        doc = MagicMock(text_md=self.BOOK, text=None)
        with self._client_with(doc, []):
            resp = client.get("/document/9/entity_occurrences?text=Putin", headers=API_HEADERS)
        assert resp.get_json()["total"] == 3  # prefiks "Putin" łapie też odmiany

    def test_missing_text_param_returns_400(self, client):
        with self._client_with(MagicMock(), []):
            resp = client.get("/document/9/entity_occurrences", headers=API_HEADERS)
        assert resp.status_code == 400

    def test_no_markdown_chapters_falls_back_to_chunk_chapters(self, client):
        """YouTube transcript: no H1/H2 headers, chapters come from TEMAT chunks."""
        doc = MagicMock(
            text_md=None,
            text="Transkrypcja bez nagłówków markdown. Putin wspomniany. " + "Wypełniacz. " * 10,
        )

        def chunk(id_, position, type_, topic, text):
            c = MagicMock(spec=["id", "position", "type", "topic", "corrected_text", "original_text"])
            c.id, c.position, c.type, c.topic = id_, position, type_, topic
            c.corrected_text, c.original_text = text, None
            return c

        run = MagicMock()
        run.chunks = [
            chunk(201, 1, "TEMAT", "Temat pierwszy", "Rozmowa o Putinie. Sam Putin milczał."),
            chunk(202, 2, "REKLAMA", "Reklama", "Putin w reklamie się nie liczy."),
            chunk(203, 3, "TEMAT", "Temat drugi", "Zupełnie inny temat."),
            chunk(204, 4, "TEMAT", "Temat trzeci", "Krytyka Putina."),
        ]
        with self._client_with(doc, []):
            with patch("library.chunk_review_routes._latest_run_for_document", return_value=run):
                resp = client.get("/document/9/entity_occurrences?text=Putin", headers=API_HEADERS)

        assert resp.status_code == 200
        data = resp.get_json()
        # positions are reader chapter numbers (TEMAT chunks renumbered 1..N)
        assert data["occurrences"] == [
            {"position": 1, "title": "Temat pierwszy", "count": 2},
            {"position": 3, "title": "Temat trzeci", "count": 1},
        ]

    def test_no_chapters_and_no_run_returns_empty_occurrences(self, client):
        doc = MagicMock(text_md=None, text="Tekst bez nagłówków. Putin raz. " + "Wypełniacz. " * 10)
        with self._client_with(doc, []):
            with patch("library.chunk_review_routes._latest_run_for_document", return_value=None):
                resp = client.get("/document/9/entity_occurrences?text=Putin", headers=API_HEADERS)

        data = resp.get_json()
        assert data["occurrences"] == []
        assert data["total"] == 1


class TestWebsiteEntitiesRename:
    @pytest.mark.parametrize("body", [{}, {"text": "  "}, {"text": None}, {"text": 1},
                                      {"text": "x" * 501}, ["name"]])
    def test_invalid_text(self, client, body):
        assert client.patch("/website_entities/7", json=body, headers=API_HEADERS).status_code == 400

    def test_missing_entity(self, client):
        session = MagicMock()
        session.get.return_value = None
        with patch("server.get_scoped_session", return_value=session):
            assert client.patch("/website_entities/7", json={"text": "Jemen"},
                                headers=API_HEADERS).status_code == 404

    @pytest.mark.parametrize("entity_type", ["persName", "orgName"])
    def test_wrong_type(self, client, entity_type):
        session = MagicMock()
        session.get.return_value = MagicMock(entity_type=entity_type)
        with patch("server.get_scoped_session", return_value=session):
            assert client.patch("/website_entities/7", json={"text": "Jemen"},
                                headers=API_HEADERS).status_code == 400
        session.commit.assert_not_called()

    @pytest.mark.parametrize("entity_type", ["geogName", "placeName"])
    def test_rename_preserves_variants_and_clears_old_verification(self, client, entity_type):
        entity = MagicMock(id=7, document_id=42, entity_type=entity_type,
                           entity_text="Jemenu Północnego", mention_count=3,
                           variants=["Jemenie Północnym", "Jemenu Północnego"], geocode_id=12)
        document = MagicMock()
        session = MagicMock()
        session.get.side_effect = [entity, document]
        session.query.return_value.filter.return_value.first.return_value = None
        item = {"id": 7, "text": "Jemen Północny", "count": 3}
        with patch("server.get_scoped_session", return_value=session), patch(
            "library.entity_service.get_document_entities", return_value={entity_type: [item]}
        ), patch("library.place_verification.remove_orphaned_tag", return_value="miejsce-stare") as remove, patch(
            "library.entity_review_audit.record_entity_decision"
        ) as audit, patch("library.place_verification._get_or_create_geocode", side_effect=TimeoutError):
            resp = client.patch("/website_entities/7", json={"text": "  Jemen Północny  "}, headers=API_HEADERS)
        assert resp.status_code == 200
        assert resp.content_type == "application/json"
        assert resp.get_json()["entity"]["entity_type"] == entity_type
        assert entity.entity_text == "Jemen Północny"
        assert entity.variants == ["Jemenie Północnym", "Jemenu Północnego", "Jemen Północny"]
        assert entity.source == "manual"
        assert entity.mention_count == 3
        assert entity.geocode_id is None and entity.geocode is None
        remove.assert_called_once_with(session, document, entity)
        assert audit.call_args.kwargs["decision"] == "renamed"
        assert audit.call_args.kwargs["entity_text"] == "Jemenu Północnego"
        session.commit.assert_called_once()

    def _fix_text_call(self, client, has_embeddings=False):
        entity = MagicMock(id=7, document_id=42, entity_type="geogName", entity_text="New Deli",
                           mention_count=2, variants=["New Deli"], geocode_id=None)
        document = MagicMock(text="W New Deli i w new deli. Deli nie ruszać.")
        session = MagicMock()
        session.get.side_effect = [entity, document]
        session.query.return_value.filter.return_value.first.return_value = None
        item = {"id": 7, "text": "New Delhi", "count": 2}
        with patch("server.get_scoped_session", return_value=session), patch(
            "library.entity_service.get_document_entities", return_value={"geogName": [item]}
        ), patch("library.place_verification.remove_orphaned_tag", return_value=None), patch(
            "library.entity_review_audit.record_entity_decision"
        ), patch("library.place_verification._get_or_create_geocode", side_effect=TimeoutError), patch(
            "library.document_editing.document_has_embeddings", return_value=has_embeddings
        ):
            resp = client.patch("/website_entities/7", json={"text": "New Delhi", "fix_text": True},
                                headers=API_HEADERS)
        return resp, document, session

    def test_fix_text_corrects_document_text(self, client):
        resp, document, session = self._fix_text_call(client)
        assert resp.status_code == 200
        assert resp.get_json()["text_replacements"] == 2
        assert document.text == "W New Delhi i w New Delhi. Deli nie ruszać."
        session.commit.assert_called_once()

    def test_fix_text_refused_with_embeddings(self, client):
        resp, document, session = self._fix_text_call(client, has_embeddings=True)
        assert resp.status_code == 409
        assert document.text.startswith("W New Deli")
        session.commit.assert_not_called()

    @pytest.mark.parametrize("concurrent", [False, True])
    def test_collision(self, client, concurrent):
        from sqlalchemy.exc import IntegrityError
        session = MagicMock()
        session.get.return_value = MagicMock(id=7, document_id=42, entity_type="geogName",
                                             entity_text="Jemenu", variants=[])
        duplicate = MagicMock(id=8, entity_text="Jemen", entity_type="geogName")
        session.query.return_value.filter.return_value.first.side_effect = [None, duplicate] if concurrent else [duplicate]
        if concurrent:
            session.flush.side_effect = IntegrityError("update", {}, MagicMock(pgcode="23505"))
        with patch("server.get_scoped_session", return_value=session), patch(
            "library.place_verification.remove_orphaned_tag"
        ), patch("library.entity_review_audit.record_entity_decision"):
            resp = client.patch("/website_entities/7", json={"text": "Jemen"}, headers=API_HEADERS)
        assert resp.status_code == 409
        assert "Połącz z innym miejscem" in resp.get_json()["message"]
        assert resp.get_json()["conflict_entity"] == {"id": 8, "text": "Jemen", "entity_type": "geogName"}
        session.commit.assert_not_called()
        if concurrent:
            session.rollback.assert_called_once()

    def test_options(self, client):
        assert client.options("/website_entities/7").status_code == 200

    @pytest.mark.parametrize("failure", [False, True])
    def test_geocodes_renamed_place(self, client, failure):
        entity = MagicMock(id=7, document_id=42, entity_type="geogName",
                           entity_text="Adenu", variants=[], mention_count=1)
        document = MagicMock(tags="topic")
        row = MagicMock(id=12, resolved=True, display_name="Aden, Jemen")
        other = MagicMock(id=8, entity_text="Aden", entity_type="placeName", geocode_id=12, geocode=row)
        session = MagicMock()
        session.get.side_effect = [entity, document]
        session.query.return_value.filter.return_value.first.return_value = None
        session.query.return_value.filter.return_value.all.return_value = [other]
        with patch("server.get_scoped_session", return_value=session), patch(
            "library.place_verification._get_or_create_geocode", return_value=row,
            side_effect=TimeoutError if failure else None,
        ) as lookup, patch("library.place_verification.remove_orphaned_tag"), patch(
            "library.entity_review_audit.record_entity_decision"
        ), patch("library.entity_service.get_document_entities", return_value={
            "geogName": [{"id": 7, "text": "Aden"}],
        }):
            resp = client.patch("/website_entities/7", json={"text": "Aden"}, headers=API_HEADERS)
        assert resp.status_code == 200
        lookup.assert_called_once_with(session, "Aden")
        assert resp.get_json()["geocoded"] is (not failure)
        assert resp.get_json()["same_place_entity"] == (None if failure else {
            "id": 8, "text": "Aden", "entity_type": "placeName",
        })
        assert entity.entity_text == "Aden"
        assert entity.geocode is (None if failure else row)
        assert document.tags == ("topic" if failure else "topic,miejsce-aden")
        session.commit.assert_called_once()


class TestWebsiteEntitiesDelete:
    def test_entity_not_found_returns_404(self, client):
        session = MagicMock()
        session.get.return_value = None
        with patch("server.get_scoped_session", return_value=session):
            resp = client.delete("/website_entities/999", headers=API_HEADERS)
        assert resp.status_code == 404

    def test_deletes_place_entity_without_person_link(self, client):
        entity = MagicMock(
            id=7, entity_type="geogName", entity_text="Starling", document_id=42,
            mention_count=2, variants=["Starlinga"],
        )
        session = MagicMock()
        session.get.return_value = entity
        with patch("server.get_scoped_session", return_value=session), patch(
            "library.entity_review_audit.record_entity_decision"
        ) as audit:
            resp = client.delete(
                "/website_entities/7", json={"decision": "excluded_global"}, headers=API_HEADERS
            )

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["deleted_entity_id"] == 7
        assert data["person_link_removed"] is False
        assert audit.call_args.kwargs["decision"] == "excluded_global"
        assert audit.call_args.kwargs["details"] == {
            "mention_count": 2, "variants": ["Starlinga"],
        }
        session.delete.assert_called_once_with(entity)
        session.commit.assert_called_once()

    def test_person_entity_removes_matching_link(self, client):
        entity = MagicMock(
            id=7, entity_type="persName", entity_text="Starling", document_id=42,
            mention_count=1, variants=[],
        )
        link = MagicMock(
            id=11, person_id=5, confidence="wikidata_matched",
            source_excerpt="Starling powiedział...", raw_mention="Starling",
        )
        session = MagicMock()
        session.get.return_value = entity
        _mock_person_rows(session, [link])
        with patch("server.get_scoped_session", return_value=session), patch(
            "library.entity_review_audit.record_entity_decision"
        ) as audit:
            with patch("library.person_registry.reject_review_link",
                       return_value={"action": "reject", "person_deleted": True}) as mock_reject:
                resp = client.delete("/website_entities/7", headers=API_HEADERS)

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["person_link_removed"] is True
        assert data["person_deleted"] is True
        mock_reject.assert_called_once_with(session, link)
        assert audit.call_args.kwargs["document_person_id"] == 11
        assert audit.call_args.kwargs["original_confidence"] == "wikidata_matched"
        session.delete.assert_called_once_with(entity)

    def test_invalid_audit_decision_returns_400(self, client):
        resp = client.delete(
            "/website_entities/7", json={"decision": "unknown"}, headers=API_HEADERS
        )
        assert resp.status_code == 400

    def test_other_reason_requires_comment(self, client):
        resp = client.delete(
            "/website_entities/7",
            json={"decision": "rejected", "reason_code": "other"},
            headers=API_HEADERS,
        )
        assert resp.status_code == 400

    def test_reject_stores_reason_and_comment(self, client):
        entity = MagicMock(
            id=7, entity_type="geogName", entity_text="Starling", document_id=42,
            mention_count=1, variants=[],
        )
        session = MagicMock()
        session.get.return_value = entity
        with patch("server.get_scoped_session", return_value=session), patch(
            "library.entity_review_audit.record_entity_decision"
        ) as audit:
            resp = client.delete(
                "/website_entities/7",
                json={
                    "decision": "rejected",
                    "reason_code": "misread_name",
                    "comment": "Artefakt transkrypcji",
                },
                headers=API_HEADERS,
            )

        assert resp.status_code == 200
        assert audit.call_args.kwargs["reason_code"] == "misread_name"
        assert audit.call_args.kwargs["comment"] == "Artefakt transkrypcji"


class TestDocumentPersonsDecide:
    def test_link_not_found_returns_404(self, client):
        session = MagicMock()
        session.get.return_value = None
        with patch("server.get_scoped_session", return_value=session):
            resp = client.patch("/document_persons/999", json={"action": "reject"}, headers=API_HEADERS)
        assert resp.status_code == 404

    def test_invalid_action_returns_400(self, client):
        resp = client.patch("/document_persons/1", json={"action": "frobnicate"}, headers=API_HEADERS)
        assert resp.status_code == 400

    def test_reject_works_for_confident_link(self, client):
        """Editor path: no 409 gate — a wrong wikidata_matched link can be undone."""
        link = MagicMock(
            id=1, document_id=42, person_id=5, raw_mention="Starling",
            confidence="wikidata_matched", source_excerpt="Starling powiedział...",
            role="mentioned",
        )
        session = MagicMock()
        session.get.return_value = link
        with patch("server.get_scoped_session", return_value=session), patch(
            "library.entity_review_audit.record_entity_decision"
        ) as audit:
            with patch("library.person_registry.reject_review_link",
                       return_value={"action": "reject", "link_id": 1, "person_id": 5,
                                     "person_deleted": False}) as mock_reject:
                resp = client.patch("/document_persons/1", json={"action": "reject"}, headers=API_HEADERS)

        assert resp.status_code == 200
        assert resp.get_json()["action"] == "reject"
        mock_reject.assert_called_once_with(session, link)
        assert audit.call_args.kwargs["decision"] == "rejected"
        assert audit.call_args.kwargs["entity_text"] == "Starling"
        session.commit.assert_called_once()

    def test_review_queue_endpoint_still_gates_on_manual_review(self, client):
        link = MagicMock(confidence="wikidata_matched")
        session = MagicMock()
        session.get.return_value = link
        with patch("server.get_scoped_session", return_value=session):
            resp = client.patch("/persons_review/1", json={"action": "reject"}, headers=API_HEADERS)
        assert resp.status_code == 409


class TestPersonAliasAdd:
    def test_missing_alias_returns_400(self, client):
        resp = client.post("/persons/1/aliases", json={}, headers=API_HEADERS)
        assert resp.status_code == 400

    def test_person_not_found_returns_404(self, client):
        session = MagicMock()
        session.get.return_value = None
        with patch("server.get_scoped_session", return_value=session):
            resp = client.post("/persons/999/aliases", json={"alias": "Starlinek"}, headers=API_HEADERS)
        assert resp.status_code == 404

    def test_adds_alias(self, client):
        person = MagicMock()
        person.aliases = [MagicMock(alias="Starlinek")]
        session = MagicMock()
        session.get.return_value = person
        with patch("server.get_scoped_session", return_value=session):
            with patch("library.person_registry.add_person_alias", return_value=True) as mock_add:
                resp = client.post("/persons/5/aliases", json={"alias": "Starlinek"}, headers=API_HEADERS)

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["added"] is True
        assert data["aliases"] == ["Starlinek"]
        mock_add.assert_called_once_with(session, person, "Starlinek")
        session.commit.assert_called_once()


class TestPersonUpdate:
    def test_empty_body_returns_400(self, client):
        resp = client.patch("/persons/1", json={}, headers=API_HEADERS)
        assert resp.status_code == 400

    def test_person_not_found_returns_404(self, client):
        session = MagicMock()
        session.get.return_value = None
        with patch("server.get_scoped_session", return_value=session):
            resp = client.patch("/persons/999", json={"description": "x"}, headers=API_HEADERS)
        assert resp.status_code == 404

    def test_rejects_non_http_link(self, client):
        session = MagicMock()
        session.get.return_value = MagicMock()
        with patch("server.get_scoped_session", return_value=session):
            resp = client.patch("/persons/5", json={"links": [{"url": "javascript:alert(1)"}]}, headers=API_HEADERS)
        assert resp.status_code == 400
        session.commit.assert_not_called()

    def test_updates_descriptions_and_links(self, client):
        person = MagicMock(id=5, canonical_name="Lula", wikidata_qid="Q37181", wikipedia_url=None, kind=None, role=None, obsidian_note_path=None,
                           birth_date=None, death_date=None)
        session = MagicMock()
        session.get.return_value = person
        body = {
            "description": "  prezydent Brazylii ",
            "long_description": "Długi opis",
            "links": [
                {"url": "https://pl.wikipedia.org/wiki/Luiz_In%C3%A1cio_Lula_da_Silva", "label": "Wikipedia"},
                "https://pl.wikipedia.org/wiki/Luiz_In%C3%A1cio_Lula_da_Silva",
            ],
        }
        with patch("server.get_scoped_session", return_value=session), \
                patch("library.knowledge_sources.sources_for_persons", return_value={}):
            resp = client.patch("/persons/5", json=body, headers=API_HEADERS)

        assert resp.status_code == 200
        assert person.description == "prezydent Brazylii"
        assert person.long_description == "Długi opis"
        assert person.links == [
            {"url": "https://pl.wikipedia.org/wiki/Luiz_In%C3%A1cio_Lula_da_Silva", "label": "Wikipedia"},
        ]
        session.commit.assert_called_once()

    def test_empty_string_clears_description(self, client):
        person = MagicMock(id=5, canonical_name="Lula", wikidata_qid=None, wikipedia_url=None, description=None, links=[],
                           kind=None, role=None, obsidian_note_path=None, birth_date=None, death_date=None)
        session = MagicMock()
        session.get.return_value = person
        with patch("server.get_scoped_session", return_value=session), \
                patch("library.knowledge_sources.sources_for_persons", return_value={}):
            resp = client.patch("/persons/5", json={"long_description": "  "}, headers=API_HEADERS)
        assert resp.status_code == 200
        assert person.long_description is None

    def test_public_person_fields_are_saved_and_validated(self, client):
        person = MagicMock(id=5, canonical_name="Szewko", wikidata_qid=None, wikipedia_url=None, links=[], kind=None, role=None,
                           obsidian_note_path=None, description=None, long_description=None, aliases=[],
                           birth_date=None, death_date=None)
        session = MagicMock()
        session.get.return_value = person
        with patch("server.get_scoped_session", return_value=session), \
                patch("library.knowledge_sources.sources_for_persons", return_value={5: [{"id": 26, "name": "Kanał", "role": "host"}]}):
            ok = client.patch("/persons/5", json={"kind": "public", "role": " prowadzący kanał "}, headers=API_HEADERS)
            bad = client.patch("/persons/5", json={"kind": "vip"}, headers=API_HEADERS)

        assert ok.status_code == 200 and person.kind == "public" and person.role == "prowadzący kanał"
        assert ok.get_json()["person"]["sources"][0]["role"] == "host"
        assert bad.status_code == 400


class TestPlacesMergeGeocodesTarget:
    """POST /document/<id>/places/merge: a merged target is source='manual' (enrichment skips it)."""

    @staticmethod
    def _entity(entity_id, text, geocode_id=None):
        from library.db.models import DocumentEntity

        return DocumentEntity(
            id=entity_id, document_id=42, entity_type="placeName", entity_text=text,
            mention_count=1, variants=[], source="ner", geocode_id=geocode_id,
        )

    @staticmethod
    def _post(client, source, target, geocode_result=None):
        session = MagicMock()
        session.get.side_effect = lambda model, entity_id: {7: source, 8: target}.get(entity_id)
        geocode = MagicMock(return_value=geocode_result or {"geocoded": True, "same_place_entity": None})
        with patch("server.get_scoped_session", return_value=session), \
                patch("server.Document") as MockDoc, \
                patch("library.entity_review_audit.record_entity_decision") as audit, \
                patch("library.place_verification.geocode_single_place", geocode):
            MockDoc.get_by_id.return_value = MagicMock(id=42)
            resp = client.post(
                "/document/42/places/merge",
                json={"source_entity_id": 7, "target_entity_id": 8},
                headers=API_HEADERS,
            )
        return resp, geocode, audit, session

    def test_geocodes_a_target_neither_side_had_geocoded(self, client):
        source, target = self._entity(7, "Aden"), self._entity(8, "Aden miasto")

        resp, geocode, audit, session = self._post(client, source, target)

        assert resp.status_code == 200
        assert resp.get_json()["geocoded"] is True
        geocode.assert_called_once()
        assert geocode.call_args.args[2] is target
        session.delete.assert_called_once_with(source)
        audit.assert_called_once()

    def test_skips_geocoding_when_target_already_has_it(self, client):
        source, target = self._entity(7, "Aden"), self._entity(8, "Aden miasto", geocode_id=5)

        resp, geocode, _, _ = self._post(client, source, target)

        assert resp.status_code == 200
        assert resp.get_json()["geocoded"] is True
        geocode.assert_not_called()

    def test_unresolved_geocode_still_completes_the_merge(self, client):
        source, target = self._entity(7, "Aden"), self._entity(8, "Aden miasto")

        resp, _, audit, session = self._post(
            client, source, target, geocode_result={"geocoded": False, "same_place_entity": None},
        )

        assert resp.status_code == 200
        assert resp.get_json()["geocoded"] is False
        session.commit.assert_called_once()
        audit.assert_called_once()


class TestInformationSourceUpdate:
    @staticmethod
    def _patch(client, body, source):
        session = MagicMock()
        session.get.return_value = source
        with patch("server.get_scoped_session", return_value=session):
            resp = client.patch("/information_sources/75", json=body, headers=API_HEADERS)
        return resp, session

    def test_unknown_source_returns_404(self, client):
        resp, _ = self._patch(client, {"domain": "telegraph.co.uk"}, None)
        assert resp.status_code == 404

    def test_body_must_be_an_object(self, client):
        from library.db.models import InformationSource

        resp, session = self._patch(client, ["domain"], InformationSource(id=75, canonical_name="The Telegraph"))
        assert resp.status_code == 400
        session.commit.assert_not_called()

    def test_updates_type_domain_and_description(self, client):
        from library.db.models import InformationSource

        source = InformationSource(id=75, canonical_name="The Telegraph")
        resp, session = self._patch(client, {
            "source_type": "newspaper", "domain": "https://www.telegraph.co.uk/", "description": "Dziennik, 1855",
        }, source)

        assert resp.status_code == 200
        data = resp.get_json()
        assert (data["source_type"], data["domain"], data["description"]) == (
            "newspaper", "telegraph.co.uk", "Dziennik, 1855")
        session.commit.assert_called_once()

    def test_bad_domain_returns_400_and_rolls_back(self, client):
        from library.db.models import InformationSource

        resp, session = self._patch(client, {"domain": "nie domena"}, InformationSource(id=75, canonical_name="X"))

        assert resp.status_code == 400
        session.rollback.assert_called_once()
        session.commit.assert_not_called()


class TestOrganizationRenameSyncsSource:
    @staticmethod
    def _patch(client, body, rename_side_effect=None, rename_result=None):
        from library.db.models import Organization

        session = MagicMock()
        session.get.return_value = Organization(id=842, canonical_name="telegrapha")
        session.scalar.return_value = None
        with patch("server.get_scoped_session", return_value=session), \
                patch("library.organization_source_sync.rename_organization",
                      side_effect=rename_side_effect, return_value=rename_result) as rename:
            resp = client.patch("/organizations/842", json=body, headers=API_HEADERS)
        return resp, rename, session

    def test_rename_goes_through_the_syncing_helper_and_reports_the_result(self, client):
        result = {"old_name": "telegrapha", "source": {"action": "merged", "source_id": 75}}

        resp, rename, session = self._patch(client, {"canonical_name": "The Telegraph"}, rename_result=result)

        assert resp.status_code == 200
        assert resp.get_json()["rename"] == result
        assert rename.call_args.args[2] == "The Telegraph"
        session.commit.assert_called_once()

    def test_source_belonging_to_another_organization_returns_409(self, client):
        from library.organization_source_sync import SourceConflictError

        resp, _, session = self._patch(
            client, {"canonical_name": "The Telegraph"}, rename_side_effect=SourceConflictError("zajęte"),
        )

        assert resp.status_code == 409
        assert resp.get_json()["message"] == "zajęte"
        session.rollback.assert_called_once()
        session.commit.assert_not_called()

    def test_unexpected_error_returns_500_with_a_generic_message_and_rolls_back(self, client):
        resp, _, session = self._patch(
            client, {"canonical_name": "The Telegraph"}, rename_side_effect=RuntimeError("duplicate key"),
        )

        assert resp.status_code == 500
        assert resp.get_json()["message"] == "Błąd serwera przy zmianie nazwy."
        assert "duplicate key" not in resp.get_data(as_text=True)  # the exception text stays in the log
        session.rollback.assert_called_once()
        session.commit.assert_not_called()

    def test_description_is_shared_with_the_bound_source(self, client):
        from library.db.models import InformationSource, Organization

        organization = Organization(id=842, canonical_name="The Telegraph")
        source = InformationSource(id=75, canonical_name="The Telegraph", organization_id=842)
        session = MagicMock()
        session.get.return_value = organization
        session.scalar.return_value = source
        with patch("server.get_scoped_session", return_value=session):
            resp = client.patch("/organizations/842", json={"description": "Dziennik"}, headers=API_HEADERS)

        assert resp.status_code == 200
        assert organization.description == source.description == "Dziennik"

    def test_source_conflict_exposes_the_owning_organization_for_a_merge(self, client):
        from library.organization_source_sync import SourceConflictError

        resp, _, _ = self._patch(
            client, {"canonical_name": "The Telegraph"},
            rename_side_effect=SourceConflictError("zajęte", existing_organization_id=281),
        )

        assert resp.status_code == 409
        assert resp.get_json()["existing_organization_id"] == 281


class TestOrganizationType:
    """PATCH /organizations/<id> `organization_type` must be a code of the `organization_types` dictionary."""

    @staticmethod
    def _patch(client, body, current=None):
        from library.db.models import Organization

        organization = Organization(id=2109, canonical_name="SSO", organization_type=current)
        session = MagicMock()  # an unreadable dictionary falls back to the code seed
        session.get.return_value = organization
        session.scalar.return_value = None
        with patch("server.get_scoped_session", return_value=session):
            resp = client.patch("/organizations/2109", json=body, headers=API_HEADERS)
        return resp, organization, session

    def test_a_dictionary_code_is_saved(self, client):
        resp, organization, session = self._patch(client, {"organization_type": "special_unit"})

        assert resp.status_code == 200
        assert organization.organization_type == "special_unit"
        assert resp.get_json()["organization_type"] == "special_unit"
        session.commit.assert_called_once()

    def test_a_free_text_spelling_is_refused_before_anything_changes(self, client):
        resp, organization, session = self._patch(
            client, {"organization_type": "siły zbrojne", "description": "Nowy opis"}, current="military_unit",
        )

        assert resp.status_code == 400
        assert "Nieznany typ" in resp.get_json()["message"]
        assert organization.organization_type == "military_unit" and organization.description is None
        session.commit.assert_not_called()

    def test_blank_clears_the_type(self, client):
        resp, organization, _ = self._patch(client, {"organization_type": "  "}, current="special_unit")

        assert resp.status_code == 200
        assert organization.organization_type is None


class TestOrganizationLinks:
    """PATCH /organizations/<id> `links` — the same [{url, label}] list persons have (Wikipedia etc.)."""

    @staticmethod
    def _patch(client, body, links=None):
        from library.db.models import Organization

        organization = Organization(id=1639, canonical_name="NATO", links=links or [])
        session = MagicMock()
        session.get.return_value = organization
        session.scalar.return_value = None
        with patch("server.get_scoped_session", return_value=session):
            resp = client.patch("/organizations/1639", json=body, headers=API_HEADERS)
        return resp, organization, session

    def test_links_are_saved_trimmed_and_deduplicated(self, client):
        wiki = "https://pl.wikipedia.org/wiki/NATO"
        resp, organization, session = self._patch(client, {"links": [
            {"url": f"  {wiki} ", "label": " Wikipedia "}, {"url": wiki, "label": "dubel"}, "https://www.nato.int",
        ]})

        assert resp.status_code == 200
        expected = [{"url": wiki, "label": "Wikipedia"}, {"url": "https://www.nato.int", "label": ""}]
        assert organization.links == expected
        assert resp.get_json()["links"] == expected
        session.commit.assert_called_once()

    def test_empty_list_or_null_clears_the_links(self, client):
        for body in ({"links": []}, {"links": None}):
            resp, organization, _ = self._patch(
                client, body, links=[{"url": "https://pl.wikipedia.org/wiki/NATO", "label": "Wikipedia"}])
            assert resp.status_code == 200
            assert organization.links == []

    def test_links_untouched_when_the_key_is_absent(self, client):
        kept = [{"url": "https://pl.wikipedia.org/wiki/NATO", "label": "Wikipedia"}]
        resp, organization, _ = self._patch(client, {"description": "Sojusz"}, links=kept)

        assert resp.status_code == 200
        assert organization.links == kept

    @pytest.mark.parametrize("links", [
        [{"url": "javascript:alert(1)"}],
        [{"url": ""}],
        [{"url": "https://ok.example", "label": 5}],
        "https://pl.wikipedia.org/wiki/NATO",
        [{"url": f"https://example.com/{n}"} for n in range(200)],
    ])
    def test_invalid_links_answer_400_and_change_nothing(self, client, links):
        resp, organization, session = self._patch(client, {"links": links, "description": "nie zapisuj"})

        assert resp.status_code == 400
        assert organization.links == []
        assert organization.description is None
        session.commit.assert_not_called()


class TestOrganizationMergePreview:
    @staticmethod
    def _get(client, query, *, preview=None, error=None):
        with patch("server.get_scoped_session", return_value=MagicMock()), \
                patch("library.organization_source_sync.merge_preview",
                      side_effect=error, return_value=preview) as mock_preview:
            resp = client.get(f"/organizations/842/merge_preview{query}", headers=API_HEADERS)
        return resp, mock_preview

    def test_target_id_is_required(self, client):
        resp, mock_preview = self._get(client, "")
        assert resp.status_code == 400
        mock_preview.assert_not_called()

    def test_returns_the_comparison(self, client):
        preview = {"source": {"id": 842}, "target": {"id": 281}, "effects": {"source_action": "merge_sources"}}

        resp, mock_preview = self._get(client, "?target_id=281", preview=preview)

        assert resp.status_code == 200
        assert resp.get_json()["effects"] == preview["effects"]
        assert mock_preview.call_args.args[1:] == (842, 281)

    def test_unknown_organization_is_404_and_same_organization_is_400(self, client):
        assert self._get(client, "?target_id=999", error=LookupError("x"))[0].status_code == 404
        assert self._get(client, "?target_id=842", error=ValueError("same"))[0].status_code == 400


class TestOrganizationMergeKeepsSourcesInStep:
    def test_registry_merge_endpoint_goes_through_the_syncing_helper(self, client):
        from library.db.models import Organization

        session = MagicMock()
        session.get.return_value = Organization(id=842, canonical_name="Emiraty")
        result = {"organization_id": 281, "canonical_name": "ZEA", "source": {"action": "merged"}}
        with patch("server.get_scoped_session", return_value=session), \
                patch("library.organization_source_sync.merge_organizations", return_value=result) as merge:
            resp = client.post("/organizations/842/merge", json={"target_organization_id": 281},
                               headers=API_HEADERS)

        assert resp.status_code == 200 and resp.get_json()["source"] == {"action": "merged"}
        assert merge.call_args.args[1:] == (842, 281)
        session.commit.assert_called_once()


class TestDocumentCountries:
    @pytest.mark.parametrize("text_md,text,expected_text", [
        ("Markdown", "Plain", "Markdown"), (None, "Plain", "Plain"),
    ])
    def test_detect_merges_tags(self, client, text_md, text, expected_text):
        from library.db.models import Document

        doc = Document(id=42, title=None, text_md=text_md, text=text,
                       tags="topic, kraj-polska, miejsce-aden,topic")
        session = MagicMock()
        with patch("server.get_scoped_session", return_value=session), patch.object(
            Document, "get_by_id", return_value=doc
        ), patch("library.article_tagging.extract_countries_hybrid",
                 return_value=["kraj-polska", "kraj-niemcy", "kraj-niemcy"]) as extract:
            response = client.post("/document/42/countries/detect", headers=API_HEADERS)
        assert response.status_code == 200
        assert response.get_json() == {
            "status": "success",
            "countries": [{"slug": "polska", "name_pl": "Polska"},
                          {"slug": "niemcy", "name_pl": "Niemcy"}],
            "added": ["niemcy"],
            "detection_id": None,
        }
        assert doc.tags == "topic,kraj-polska,miejsce-aden,kraj-niemcy"
        extract.assert_called_once_with(expected_text, "", audit={})
        session.commit.assert_called_once()

    def test_detect_skips_advertisement_and_noise_chapters(self, client):
        from library.db.models import Document

        text = "## Temat\nIran i Izrael.\n\n## Sponsor\nKup VPN w Chinach.\n\n## Szum\nNawigacja Kuby."
        doc = Document(id=42, title=None, text=text, tags="topic",
                       chapter_types=["TEMAT", "REKLAMA", "SZUM"])
        session = MagicMock()
        with patch("server.get_scoped_session", return_value=session), patch.object(
            Document, "get_by_id", return_value=doc
        ), patch("library.article_tagging.extract_countries_hybrid", return_value=[]) as extract:
            response = client.post("/document/42/countries/detect", headers=API_HEADERS)
        assert response.status_code == 200
        sent = extract.call_args.args[0]
        assert "Iran" in sent
        assert "VPN" not in sent and "Nawigacja" not in sent

    def test_detect_with_only_skipped_chapters_is_a_bad_request(self, client):
        from library.db.models import Document

        doc = Document(id=42, title=None, text="## Sponsor\nKup VPN.", tags=None, chapter_types=["REKLAMA"])
        session = MagicMock()
        with patch("server.get_scoped_session", return_value=session), patch.object(
            Document, "get_by_id", return_value=doc
        ), patch("library.article_tagging.extract_countries_hybrid") as extract:
            response = client.post("/document/42/countries/detect", headers=API_HEADERS)
        assert response.status_code == 400
        extract.assert_not_called()

    @pytest.mark.parametrize("body,status,trigger", [
        ({"trigger": "combined_analysis"}, 200, "combined_analysis"),
        (None, 200, "detect_button"),
        ({"trigger": "whatever"}, 400, None),
    ])
    def test_detect_records_the_trigger(self, client, body, status, trigger):
        from library.db.models import Document

        doc = Document(id=42, title=None, text="Text", tags=None)
        session = MagicMock()
        with patch("server.get_scoped_session", return_value=session), patch.object(
            Document, "get_by_id", return_value=doc
        ), patch("library.article_tagging.extract_countries_hybrid", return_value=[]), patch(
            "library.country_detection_audit.record_detection", return_value=7
        ) as record:
            response = client.post("/document/42/countries/detect", json=body, headers=API_HEADERS)
        assert response.status_code == status
        if trigger:
            assert record.call_args.kwargs["trigger"] == trigger
        else:
            record.assert_not_called()

    @pytest.mark.parametrize("case,status", [("missing", 404), ("empty", 400), ("whitespace", 400)])
    def test_invalid_document(self, client, case, status):
        from library.db.models import Document

        doc = None if case == "missing" else Document(
            id=42, text_md="  " if case == "whitespace" else None, text=None)
        session = MagicMock()
        with patch("server.get_scoped_session", return_value=session), patch.object(
            Document, "get_by_id", return_value=doc
        ), patch("library.article_tagging.extract_countries_hybrid") as extract:
            response = client.post("/document/42/countries/detect", headers=API_HEADERS)
        assert response.status_code == status
        extract.assert_not_called()
        session.commit.assert_not_called()

    def test_empty_detection_preserves_tags(self, client):
        from library.db.models import Document

        doc = Document(id=42, title="Title", text="Text", tags="topic,kraj-polska")
        session = MagicMock()
        with patch("server.get_scoped_session", return_value=session), patch.object(
            Document, "get_by_id", return_value=doc
        ), patch("library.article_tagging.extract_countries_hybrid", return_value=[]):
            response = client.post("/document/42/countries/detect", headers=API_HEADERS)
        assert response.status_code == 200
        assert response.get_json()["added"] == []
        assert response.get_json()["countries"] == [{"slug": "polska", "name_pl": "Polska"}]
        assert doc.tags == "topic,kraj-polska"

    def test_database_failure_rolls_back(self, client):
        from sqlalchemy.exc import SQLAlchemyError
        from library.db.models import Document

        session = MagicMock()
        session.commit.side_effect = SQLAlchemyError("database failure")
        with patch("server.get_scoped_session", return_value=session), patch.object(
            Document, "get_by_id", return_value=Document(id=42, text="Text", tags=None)
        ), patch("library.article_tagging.extract_countries_hybrid", return_value=["kraj-polska"]):
            response = client.post("/document/42/countries/detect", headers=API_HEADERS)
        assert response.status_code == 500
        session.rollback.assert_called_once()

    @pytest.mark.parametrize("tags,expected", [
        (None, []), ("topic,miejsce-aden", []),
        ("kraj-polska, topic, kraj-niemcy,kraj-polska",
         [{"slug": "polska", "name_pl": "Polska"}, {"slug": "niemcy", "name_pl": "Niemcy"}]),
    ])
    def test_get_countries(self, client, tags, expected):
        from library.db.models import Document

        doc = Document(id=42, tags=tags)
        with patch("server.get_scoped_session", return_value=MagicMock()), patch.object(
            Document, "get_by_id", return_value=doc
        ), patch("library.entity_service.get_document_entities", return_value=GROUPED):
            response = client.get("/website_entities?id=42", headers=API_HEADERS)
        assert response.status_code == 200
        assert response.get_json()["countries"] == expected
        assert response.get_json()["entities"] == GROUPED


@pytest.mark.parametrize("types,expected", [(["TEMAT", "REKLAMA"], "## Temat\n\nJan."),
                                           (["SZUM", "ZRODLA"], "")])
def test_refresh_filters_chapter_types(client, types, expected):
    doc = MagicMock(text_md=None, text="## Temat\n\nJan.\n\n## Reklama\n\nSponsor.", chapter_types=types)
    session = MagicMock()
    with patch("server.get_scoped_session", return_value=session), patch("server.Document") as model, patch(
        "library.entity_service.refresh_document_entities", return_value=[]
    ) as refresh, patch("library.entity_service.get_document_entities", return_value=GROUPED), patch(
        "library.document_editing.document_has_embeddings", return_value=False
    ), patch("library.entity_enrichment_service.ensure_entity_enrichment_job") as enqueue:
        model.get_by_id.return_value = doc
        response = client.post("/website_entities", data={"id": "42"}, headers=API_HEADERS)
    if expected:
        assert response.status_code == 202
        refresh.assert_called_once_with(session, 42, expected)
    else:
        assert response.status_code == 400
        assert "Wszystkie rozdziały są wykluczone z NER" in response.json["message"]
        refresh.assert_not_called()
        session.commit.assert_not_called()
    enqueue.assert_not_called()


class TestWikipediaUrl:
    """`wikipedia_url` on persons (PATCH /persons/<id>) and organizations (PATCH /organizations/<id>)."""

    @staticmethod
    def _patch_person(client, body, **person_kwargs):
        defaults = dict(id=5, canonical_name="Lula", wikidata_qid=None, wikipedia_url=None, links=[], kind=None,
                        description=None, long_description=None,
                        role=None, obsidian_note_path=None, aliases=[], birth_date=None, death_date=None)
        person = MagicMock(**{**defaults, **person_kwargs})
        session = MagicMock()
        session.get.return_value = person
        session.execute.return_value.scalars.return_value.first.return_value = None
        with patch("server.get_scoped_session", return_value=session), \
                patch("library.knowledge_sources.sources_for_persons", return_value={}):
            resp = client.patch("/persons/5", json=body, headers=API_HEADERS)
        return resp, person

    def test_person_address_is_saved_as_https(self, client):
        resp, person = self._patch_person(client, {"wikipedia_url": "http://pl.wikipedia.org/wiki/Lula"})
        assert resp.status_code == 200
        assert person.wikipedia_url == "https://pl.wikipedia.org/wiki/Lula"
        assert resp.get_json()["person"]["wikipedia_url"] == "https://pl.wikipedia.org/wiki/Lula"

    def test_person_foreign_address_is_rejected_before_any_write(self, client):
        resp, person = self._patch_person(client, {"wikipedia_url": "https://evil.example/wiki/Lula"})
        assert resp.status_code == 400
        assert person.wikipedia_url is None

    def test_person_empty_address_clears_it(self, client):
        resp, person = self._patch_person(
            client, {"wikipedia_url": ""}, wikipedia_url="https://pl.wikipedia.org/wiki/Lula")
        assert resp.status_code == 200
        assert person.wikipedia_url is None

    def test_new_qid_fills_the_address_from_wikidata(self, client):
        with patch("library.wikidata_client.wikipedia_url_for_qid",
                   return_value="https://pl.wikipedia.org/wiki/Lula") as lookup:
            resp, person = self._patch_person(client, {"wikidata_qid": "Q37181"})
        assert resp.status_code == 200
        lookup.assert_called_once_with("Q37181")
        assert person.wikipedia_url == "https://pl.wikipedia.org/wiki/Lula"

    def test_new_qid_without_article_keeps_the_existing_address(self, client):
        with patch("library.wikidata_client.wikipedia_url_for_qid", return_value=None):
            _, person = self._patch_person(
                client, {"wikidata_qid": "Q37181"}, wikipedia_url="https://pl.wikipedia.org/wiki/Hand")
        assert person.wikipedia_url == "https://pl.wikipedia.org/wiki/Hand"

    def test_explicit_address_wins_over_the_wikidata_lookup(self, client):
        with patch("library.wikidata_client.wikipedia_url_for_qid") as lookup:
            _, person = self._patch_person(
                client, {"wikidata_qid": "Q37181", "wikipedia_url": "https://en.wikipedia.org/wiki/Lula"})
        lookup.assert_not_called()
        assert person.wikipedia_url == "https://en.wikipedia.org/wiki/Lula"

    def test_unchanged_qid_does_not_call_wikidata(self, client):
        with patch("library.wikidata_client.wikipedia_url_for_qid") as lookup:
            self._patch_person(client, {"wikidata_qid": "Q37181"}, wikidata_qid="Q37181")
        lookup.assert_not_called()

    @staticmethod
    def _patch_org(client, body, **kwargs):
        from library.db.models import Organization

        organization = Organization(id=1639, canonical_name="NATO", links=[], **kwargs)
        session = MagicMock()
        session.get.return_value = organization
        session.scalar.return_value = None
        with patch("server.get_scoped_session", return_value=session):
            resp = client.patch("/organizations/1639", json=body, headers=API_HEADERS)
        return resp, organization, session

    def test_organization_address_saved_and_returned(self, client):
        resp, organization, session = self._patch_org(
            client, {"wikipedia_url": " https://pl.wikipedia.org/wiki/NATO "})
        assert resp.status_code == 200
        assert organization.wikipedia_url == "https://pl.wikipedia.org/wiki/NATO"
        assert resp.get_json()["wikipedia_url"] == "https://pl.wikipedia.org/wiki/NATO"
        session.commit.assert_called_once()

    def test_organization_foreign_address_is_a_400_with_no_write(self, client):
        resp, organization, session = self._patch_org(client, {"wikipedia_url": "https://nato.int/wiki/NATO"})
        assert resp.status_code == 400
        assert organization.wikipedia_url is None
        session.commit.assert_not_called()

    def test_organization_address_untouched_when_key_absent(self, client):
        resp, organization, _ = self._patch_org(
            client, {"description": "Sojusz"}, wikipedia_url="https://pl.wikipedia.org/wiki/NATO")
        assert resp.status_code == 200
        assert organization.wikipedia_url == "https://pl.wikipedia.org/wiki/NATO"


def _person_row(row_id, text, variants=()):
    from library.db.models import DocumentEntity
    return DocumentEntity(id=row_id, document_id=11334, entity_type="persName", entity_text=text,
                          mention_count=1, variants=list(variants), source="ner")


def _person_link(link_id, person_id, raw_mention):
    from library.db.models import DocumentPerson
    return DocumentPerson(id=link_id, document_id=11334, person_id=person_id, raw_mention=raw_mention)


def test_document_links_of_entity_uses_variants_not_claimed_by_other_rows():
    # doc #11334: the link of the row "Gadi Eisenkot" was stored as "Gadiy Eisenkot".
    from library.person_registry import document_links_of_entity
    entity = _person_row(1, "Gadi Eisenkot", ["Gadiy Eisenkot", "Eisenkot"])
    other = _person_row(2, "Eisenkot")
    own, shared = _person_link(1, 7, "Gadiy Eisenkot"), _person_link(2, 8, "Eisenkot")
    session = MagicMock()
    _mock_person_rows(session, [shared, own], [other])
    assert document_links_of_entity(session, entity) == [own]


@pytest.mark.parametrize("target_variants", [["Gadiy Eisenkot"], []])
def test_merge_entity_links_finds_target_link_stored_under_another_spelling(target_variants):
    from library.db.models import Person
    from library.person_registry import merge_entity_links
    source = _person_row(1, "Żelazny Blachson", ["Sam Żelazny Blachson"])
    target = _person_row(2, "Gadi Eisenkot", target_variants)
    source_link, target_link = _person_link(1, 9, "Sam Żelazny Blachson"), _person_link(2, 7, "Gadiy Eisenkot")
    session = MagicMock()
    _mock_person_rows(session, [source_link, target_link])
    session.get.side_effect = lambda model, key: Person(id=key, canonical_name="Gadi Eisenkot")
    # without the variant the target is found by the same name match the entity view uses
    name_match = [{"link_id": 2, "person_id": 7, "canonical_name": "Gadi Eisenkot", "aliases": []}]
    with patch("library.person_registry.get_document_persons", return_value=name_match), patch(
        "library.person_registry.merge_review_link"
    ) as merge, patch("library.person_registry.reject_review_link") as reject:
        merge_entity_links(session, source, target)
    reject.assert_not_called()
    assert merge.call_args.args[1] is source_link
    assert merge.call_args.args[2].id == 7
