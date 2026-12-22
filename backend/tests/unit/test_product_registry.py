"""Registry service, HTTP contracts and document-local product resolution."""

import datetime

import pytest
from flask import Flask
from sqlalchemy import JSON, Integer, String, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from library import document_editing, product_detection as detection, product_routes as routes, product_service as svc
from library.db.engine import Base
from library.db.models import (
    DocumentEntity,
    DocumentPerson,
    EntityReviewDecision,
    GeocodeCache,
    NerExclusion,
    Product,
    ProductAlias,
    ProductMentionLink,
)
from library.document_busy import claim_document
from tests.unit.geo_sqlite_support import make_engine


class StubBase(DeclarativeBase):
    pass


class TestDocument(StubBase):
    __tablename__ = "documents"
    __test__ = False

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String, default="Report")
    byline: Mapped[str] = mapped_column(String, default="Author")
    document_type: Mapped[str] = mapped_column(String, default="youtube")
    ingested_at: Mapped[datetime.datetime | None]
    text: Mapped[str] = mapped_column(String, default="Astery i Aster 30")
    text_md: Mapped[str | None]
    tags: Mapped[str | None]


@pytest.fixture
def session(monkeypatch):
    engine = make_engine()
    for column in (DocumentEntity.variants, DocumentEntity.scoped_mentions, EntityReviewDecision.details,
                   DocumentPerson.bio_review_result, GeocodeCache.raw):
        monkeypatch.setattr(column.property.columns[0], "type", JSON())
    StubBase.metadata.create_all(engine)
    Base.metadata.create_all(engine, tables=[model.__table__ for model in (
        Product, ProductAlias, ProductMentionLink, DocumentEntity, EntityReviewDecision, NerExclusion,
        GeocodeCache, DocumentPerson,
    )])
    monkeypatch.setattr(svc, "Document", TestDocument)
    monkeypatch.setattr(routes, "Document", TestDocument)
    with sessionmaker(bind=engine)() as session:
        session.add_all([TestDocument(id=1), TestDocument(id=2)])
        session.commit()
        yield session
    engine.dispose()


def register(session, name, **kwargs):
    return svc.create_product(session, name=name, **kwargs)[0]


@pytest.fixture
def family(session):
    root = register(session, "Aster", aliases=["Rodzina Aster"])
    model = register(session, "Aster 30", parent_id=root.id)
    register(session, "Aster 15", parent_id=root.id)
    register(session, "Aster 30 Block 1", parent_id=model.id)
    register(session, "Aster 30 Block 1NT", parent_id=model.id)
    return root, model


def add_entity(session, name, *, kind="productName", document_id=1, **kwargs):
    row = DocumentEntity(entity_text=name, entity_type=kind, document_id=document_id, variants=[], **kwargs)
    session.add(row)
    session.flush()
    return row


def test_registry_name_ownership_moves_and_deletion(session, family):
    root, model = family
    assert svc.create_product(session, name=" rodzina  aster ") == (root, False)
    other = register(session, "Starlink", aliases=["Broadband"])
    with pytest.raises(svc.ProductError) as error:
        svc.update_product(session, model.id, {"aliases": [" broadband "]})
    assert error.value.status == 409
    with pytest.raises(svc.ProductError, match="innego produktu"):
        register(session, "Nowy", aliases=["Aster 30"])
    with pytest.raises(svc.ProductError, match="innego produktu"):
        svc.update_product(session, model.id, {"name": "Broadband"})
    assert model.name == "Aster 30"
    with pytest.raises(svc.ProductError, match="cyklu"):
        svc.update_product(session, root.id, {"parent_id": model.id})
    with pytest.raises(svc.ProductError, match="trzy poziomy"):
        svc.update_product(session, root.id, {"parent_id": other.id})
    versions = [item for item in svc.load_products(session) if item.parent_id == model.id]
    with pytest.raises(svc.ProductError, match="trzy poziomy"):
        register(session, "Fourth level", parent_id=versions[0].id)
    assert svc.update_product(session, model.id, {"parent_id": None}).parent_id is None
    svc.update_product(session, model.id, {"parent_id": root.id, "name": "Aster Thirty"})
    assert svc.names_index(svc.load_products(session))["aster 30"] is model
    row = add_entity(session, "Aster Thirty")
    svc.delete_product(session, model.id)
    assert {version.parent_id for version in versions} == {root.id}
    assert session.get(DocumentEntity, row.id) is row


def test_index_and_detail_mix_registry_families_and_legacy_rows(session, family):
    root, model = family
    svc.update_product(session, model.id, {"aliases": ["Model Thirty"], "description": "Registry description"})
    add_entity(session, "Aster", mention_count=1)
    add_entity(session, "Model Thirty", mention_count=2, description="Legacy description")
    add_entity(session, "Aster 30 Block 1NT", mention_count=4, document_id=2)
    add_entity(session, "Aster 17", mention_count=5)
    register(session, "Registry only")
    views = svc.ProductViews(session)

    page, total = views.index("", 10, 0)
    assert total == 3
    assert [(item["name"], item["product_id"]) for item in page[:2]] == [("Aster", root.id), ("Aster 17", None)]
    assert page[2]["document_count"] == 0
    [item], total = views.index("block 1nt", 1, 0)
    assert total == 1
    assert (item["name"], item["document_count"], item["mentions"]) == ("Aster", 2, 7)
    assert [child["name"] for child in item["children"]] == ["Aster 15", "Aster 30"]
    assert views.index("block 1nt", 1, 1) == ([], 1)

    detail = views.detail("model thirty")
    assert detail["description"] == "Registry description"
    assert detail["parent"] == detail["ancestors"][0] == {"id": root.id, "name": "Aster"}
    assert [ref["name"] for ref in detail["siblings"]] == ["Aster 15"]
    assert [doc["product_name"] for doc in detail["documents"]] == ["Aster 30 Block 1NT", "Aster 30"]
    assert views.detail("Registry only")["documents"] == []


@pytest.mark.parametrize(("text", "target", "counts"), [
    ("Astery i Asterów", "Aster", {"Aster": 2}),
    ("Astery oraz Aster 30", "Aster 30", {"Aster 30": 2}),
    ("Aster 30 i Aster 30 Block 1NT oraz Astery", "Aster 30", {"Aster 30": 2, "Aster 30 Block 1NT": 1}),
    ("Aster 30 Block 1 i Aster 30 Block 1NT, poza tym Astery", "Aster 30",
     {"Aster 30": 1, "Aster 30 Block 1": 1, "Aster 30 Block 1NT": 1}),
    ("Aster 15, Aster 30 i Astery", "Aster", {"Aster": 1, "Aster 15": 1, "Aster 30": 1}),
    ("Aster 30 Block 1NT oraz Astery", "Aster 30 Block 1NT", {"Aster 30 Block 1NT": 2}),
])
def test_family_resolution(session, family, text, target, counts):
    products = svc.load_products(session)
    spans = detection.find_product_mentions(text, products)
    assert next(span.product.name for span in spans if span.surface == "Astery") == target
    assert {name: sum(span.product.name == name for span in spans) for name in counts} == counts
    assert {span.product.name for span in spans} == counts.keys()


def test_initial_case_and_unregistered_suffixes(session, family):
    products = svc.load_products(session)
    spans = detection.find_product_mentions(
        "aster; astery; aster 30; Aster 17; Aster-17; Aster Block 5; xAster; Asterów; Rodzina Aster", products,
    )
    assert [(span.surface, span.product.name) for span in spans] == [
        ("Asterów", "Aster"), ("Rodzina Aster", "Aster"),
    ]


@pytest.mark.parametrize("source", ["manual", "ner"])
def test_recount_is_idempotent_and_preserves_existing_minimum(session, family, source):
    row = add_entity(session, "Aster 30", mention_count=5, source=source)
    doc = session.get(TestDocument, 1)
    text = "Aster 30, Astery i Asterów"
    plan = detection.plan_product_mentions(session, doc, text)
    assert detection.apply_product_plan(session, doc, plan) == [row]
    assert (row.entity_text, row.source, row.mention_count, row.variants) == (
        "Aster 30", source, 5, ["Astery", "Asterów"],
    )
    second = detection.plan_product_mentions(session, doc, text)
    assert second.summary()["products"] == []
    detection.apply_product_plan(session, doc, second)
    assert session.scalar(select(ProductMentionLink)).status == "confirmed"
    assert len(session.scalars(select(ProductMentionLink)).all()) == 1
    assert not svc.load_products(session)[1].aliases
    more = detection.plan_product_mentions(session, doc, "Astery. " * 7 + "Aster 30")
    detection.apply_product_plan(session, doc, more)
    assert row.mention_count == 8


@pytest.mark.parametrize(("text", "source", "removed"), [
    ("Astery znajdują się w raporcie.", "ner", True),
    ("Astery w raporcie, astery w innym znaczeniu.", "ner", False),
    ("Astery znajdują się w raporcie.", "manual", False),
])
def test_removes_only_covered_automatic_place_rows(session, family, text, source, removed):
    doc = session.get(TestDocument, 1)
    geocode = GeocodeCache(query="Astera", display_name="Astera", resolved=True)
    session.add(geocode)
    session.flush()
    place = add_entity(session, "Astera", kind="placeName", source=source, geocode_id=geocode.id)
    place.variants = ["Astery"]
    doc.tags = "temat,miejsce-astera"
    plan = detection.plan_product_mentions(session, doc, text)
    assert plan.removals == ([place] if removed else [])
    detection.apply_product_plan(session, doc, plan)
    assert (session.get(DocumentEntity, place.id) is None) is removed
    assert doc.tags == ("temat" if removed else "temat,miejsce-astera")


def test_approved_person_link_protects_automatic_row(session, family):
    person = add_entity(session, "Aster", kind="persName")
    session.add(DocumentPerson(document_id=1, person_id=1, raw_mention="Aster", confidence="manual_confirmed"))
    plan = detection.plan_product_mentions(session, session.get(TestDocument, 1), "Astery i Aster")
    assert person not in plan.removals


@pytest.mark.parametrize("veto", ["deleted", "rejected", "product_to_entity", "link", "exclusion"])
def test_reader_vetoes(session, family, veto):
    root, _ = family
    if veto == "link":
        session.add(ProductMentionLink(document_id=1, product_id=root.id, surface="Aster",
                                       name_key="aster", status="rejected"))
    elif veto == "exclusion":
        session.add(NerExclusion(entity_type="productName", entity_text="Aster", scope="document", document_id=1))
    else:
        session.add(EntityReviewDecision(document_id=1, entity_type="productName", entity_text="Aster", decision=veto))
    plan = detection.plan_product_mentions(session, session.get(TestDocument, 1), "Astery")
    assert plan.updates == []
    assert len(plan.skipped) == 1


@pytest.mark.parametrize(("decision", "folds"), [
    ("deleted", True), ("rejected", True), ("product_to_entity", False),
])
def test_removed_family_entry_still_resolves_to_the_model(session, family, decision, folds):
    session.add(EntityReviewDecision(document_id=1, entity_type="productName", entity_text="Aster", decision=decision))
    plan = detection.plan_product_mentions(session, session.get(TestDocument, 1), "Aster 30 oraz Astery")
    assert [(update.product.name, update.mention_count) for update in plan.updates] == [
        ("Aster 30", 2 if folds else 1),
    ]


def test_manual_retype_or_merge_keeps_its_own_name(session, family):
    row = add_entity(session, "Nazwa czytelnika", source="manual")
    row.variants = ["Astery"]
    plan = detection.plan_product_mentions(session, session.get(TestDocument, 1), "Astery")
    assert plan.updates == plan.removals == []


@pytest.fixture
def client(session, monkeypatch):
    monkeypatch.setattr(routes, "get_scoped_session", lambda: session)
    monkeypatch.setattr(document_editing, "document_has_embeddings", lambda *_: False)
    app = Flask(__name__)
    app.register_blueprint(routes.bp)
    return app.test_client()


def test_crud_and_description_routes(client, session):
    response = client.post("/products", json={"name": "Aster", "aliases": ["Astér"]})
    assert response.status_code == 201
    parent, = client.get("/products?q=astér").json["products"]
    parent_id = parent["id"]
    assert client.post("/products", json={"name": "Aster"}).status_code == 200
    child = client.post("/products", json={"name": "Aster 30", "parent_id": parent_id}).json["product"]
    child_url = f"/products/{child['id']}"
    assert client.patch(child_url, json={"aliases": ["Astér"]}).status_code == 409
    assert client.get(child_url).json["product"]["parent"]["name"] == "Aster"
    assert client.put("/entity_product/description", json={"name": "Astér", "description": "Family"}).status_code == 200
    detail = client.get("/entity_product", query_string={"name": "Astér"}).json
    assert (detail["product_id"], detail["description"], detail["documents"]) == (parent_id, "Family", [])
    assert client.get("/entity_products?q=Aster+30").json["products"][0]["product_id"] == parent_id
    alias_id = parent["aliases"][0]["id"]
    assert client.delete(f"/products/{parent_id}/aliases/{alias_id}").status_code == 200
    assert client.get("/entity_product", query_string={"name": "Astér"}).status_code == 404
    add_entity(session, "Aster", description="Legacy")
    assert client.delete(f"/products/{parent_id}").status_code == 200
    assert client.get(child_url).json["product"]["parent"] is None
    assert client.get("/entity_product?name=Aster").json["product_id"] is None


def test_apply_registry_preview_apply_repeat_and_guards(client, session, family, monkeypatch):
    url = "/document/1/products/apply_registry"
    with claim_document(1, "NER"):
        busy = client.post(url)
    assert (busy.status_code, busy.json["busy_with"]) == (409, "NER")
    assert client.post("/document/999/products/apply_registry").status_code == 404
    assert client.post(url, json={"dry_run": "true"}).status_code == 400
    monkeypatch.setattr(document_editing, "document_has_embeddings", lambda *_: True)
    assert client.post(url).status_code == 409
    preview = client.post(url, json={"dry_run": True}).json
    assert preview["dry_run"] is True
    assert preview["products"][0]["mention_count"] == 2
    assert not session.scalars(select(DocumentEntity)).all()
    assert not session.scalars(select(ProductMentionLink)).all()
    monkeypatch.setattr(document_editing, "document_has_embeddings", lambda *_: False)
    applied = client.post(url).json
    assert applied["products"] == preview["products"]
    assert client.post(url).json["products"] == []
    assert client.get("/entity_product?name=Aster").json["documents"][0]["product_name"] == "Aster 30"
