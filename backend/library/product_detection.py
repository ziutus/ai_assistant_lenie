"""Resolve product names in the NER text, including document-local family mentions."""

import re
from collections import defaultdict
from dataclasses import dataclass, field

from sqlalchemy import select

from library.concept_detection import registry_name_spans
from library.db.models import DocumentEntity, EntityReviewDecision, NerExclusion, Product, ProductMentionLink
from library.geopolitics_service import name_key
from library.product_service import load_products, names_index, product_names

_MODEL_SUFFIX = re.compile(r"(?:\s+|\s*[-–]\s*)(?:\d|Block\b)", re.IGNORECASE)
_VETOES = {"deleted", "rejected", "product_to_entity", "renamed"}
# Removing the standalone family entry ("Aster") does not say its mentions cannot mean the model ("Aster 30").
_ENTRY_REMOVALS = {"deleted", "rejected"}


@dataclass(frozen=True)
class ProductSpan:
    start: int
    end: int
    surface: str
    origin: Product
    product: Product


def _lineage(product, by_id):
    lineage = [product]
    while lineage[-1].parent_id is not None:
        lineage.append(by_id[lineage[-1].parent_id])
    return lineage


def find_product_mentions(text, products):
    """Return one resolved product per accepted text span, in text order."""
    by_id = {product.id: product for product in products}
    families = {product.parent_id for product in products}
    raw = registry_name_spans(text, products, case_sensitive_initial=True)
    common = {}
    for _, _, product, _ in raw:
        if product.parent_id is None:
            continue
        lineage = _lineage(product, by_id)
        root_id = lineage[-1].id
        if root_id in common:
            common[root_id] = [ancestor for ancestor in common[root_id] if ancestor in lineage]
        else:
            common[root_id] = lineage
    spans = []
    for start, end, product, surface in raw:
        target = product
        if product.parent_id is None and product.id in families:
            if _MODEL_SUFFIX.match(text, end):
                continue
            target = common.get(product.id, [product])[0]
        spans.append(ProductSpan(start, end, surface, product, target))
    return spans


def _forms(row):
    return [row.entity_text, *(row.variants or [])]


def _covered(row, text, spans):
    """Every surface must lie inside a product span. An absent lemma can be an inflection."""
    found = False
    origins = {span.origin.id: span.origin for span in spans}
    for form in _forms(row):
        if not form.strip():
            continue
        literal = r"\s+".join(re.escape(part) for part in form.split())
        occurrences = list(re.finditer(r"(?<!\w)" + literal + r"(?!\w)", text, re.IGNORECASE))
        if occurrences:
            found = True
            if any(not any(span.start <= match.start() and match.end() <= span.end for span in spans)
                   for match in occurrences):
                return False
        elif not any(start == 0 and end == len(form)
                     for start, end, _, _ in registry_name_spans(form, origins.values())):
            return False
    return found


@dataclass
class ProductUpdate:
    product: Product
    row: DocumentEntity | None
    variants: list[str]
    mention_count: int
    add_link: bool
    aliases_to_merge: list[DocumentEntity]

    @property
    def changes_row(self):
        return (self.row is None or self.row.entity_text != self.product.name
                or self.row.mention_count != self.mention_count or self.row.variants != self.variants)


@dataclass
class ProductPlan:
    updates: list[ProductUpdate] = field(default_factory=list)
    removals: list[DocumentEntity] = field(default_factory=list)
    person_links: list = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)

    def summary(self):
        updates = [
            {"product_id": update.product.id, "name": update.product.name,
             "action": "create" if update.row is None else "update" if update.changes_row else "link",
             "mention_count": update.mention_count, "variants": update.variants,
             "add_link": update.add_link}
            for update in self.updates if update.changes_row or update.add_link
        ]
        removed = [*self.removals, *(row for update in self.updates for row in update.aliases_to_merge)]
        return {"products": updates, "removed_entities": [
            {"id": row.id, "name": row.entity_text, "entity_type": row.entity_type} for row in removed
        ], "skipped": self.skipped}


def _veto(product, names, decisions, links, exclusions, doc, *, ignored=frozenset()):
    from library.entity_service import is_excluded

    keys = {name_key(value) for value in names}
    latest = next((decision for decision in decisions if name_key(decision.entity_text) in keys
                   or (decision.decision == "product_to_entity" and keys.intersection(
                       name_key(value) for value in (decision.details or {}).get("variants", [])
                   ))), None)
    if latest and latest.decision not in ignored and (latest.decision in _VETOES or latest.decision.startswith("excluded_")):
        return "reader decision: " + latest.decision
    if any(link.product_id == product.id and link.name_key in keys and link.status == "rejected" for link in links):
        return "rejected product link"
    if is_excluded(exclusions, "productName", product.name, doc.byline, raw_terms=names, document_id=doc.id):
        return "NER exclusion"
    return None


def plan_product_mentions(session, doc, text):
    """Plan a registry pass without changing rows or links."""
    products = load_products(session)
    spans = find_product_mentions(text, products)
    plan = ProductPlan()
    if not spans:
        return plan
    owners = names_index(products)
    rows = session.scalars(select(DocumentEntity).where(DocumentEntity.document_id == doc.id)
                           .order_by(DocumentEntity.id)).all()
    links = session.scalars(select(ProductMentionLink).where(ProductMentionLink.document_id == doc.id)).all()
    decisions = session.scalars(select(EntityReviewDecision).where(
        EntityReviewDecision.document_id == doc.id, EntityReviewDecision.entity_type == "productName",
    ).order_by(EntityReviewDecision.created_at.desc(), EntityReviewDecision.id.desc())).all()
    exclusions = session.scalars(select(NerExclusion)).all()
    grouped = defaultdict(list)
    manual = [row for row in rows if row.source == "manual"]
    for span in spans:
        grouped[span.product.id].append(span)

    accepted = []
    for matches in grouped.values():
        product = matches[0].product
        names = product_names(product)
        names.extend(span.surface for span in matches if span.origin is product)
        reason = _veto(product, names, decisions, links, exclusions, doc)
        key = name_key(product.name)
        confirmed = {link.name_key for link in links if link.product_id == product.id and link.status == "confirmed"}
        existing = [
            row for row in rows if row.entity_type == "productName" and (
                owners.get(name_key(row.entity_text)) is product
                or (name_key(row.entity_text) not in owners and name_key(row.entity_text) in confirmed)
            )
        ]
        if not reason and any(row.source == "manual" and name_key(row.entity_text) != key for row in existing):
            reason = "existing manual product row"
        if reason:
            plan.skipped.append({"name": product.name, "reason": reason})
            continue
        usable = []
        for span in matches:
            if span.origin is not product and _veto(
                span.origin, [*product_names(span.origin), span.surface], decisions, links, exclusions, doc,
                ignored=_ENTRY_REMOVALS,
            ):
                continue
            if any(
                not (row.entity_type == "productName" and name_key(row.entity_text) == key)
                and name_key(span.surface) in {name_key(form) for form in _forms(row)}
                for row in manual
            ):
                continue
            usable.append(span)
        if not usable:
            continue
        row = min(existing, key=lambda item: (item.source != "manual", item.entity_text != product.name,
                                              name_key(item.entity_text) != key), default=None)
        merged = [other for other in existing if other is not row and other.source != "manual"]
        variants = dict.fromkeys([
            *(form for other in ([row] if row is not None else []) + merged for form in _forms(other)),
            *(span.surface for span in usable),
        ])
        plan.updates.append(ProductUpdate(
            product, row, [form for form in variants if name_key(form) != key],
            max([len(usable), *(other.mention_count or 0 for other in existing)]), key not in confirmed, merged,
        ))
        accepted.extend(usable)

    if accepted:
        from library.person_registry import CONFIDENCE_MANUAL_CONFIRMED, document_links_of_entity

        for row in rows:
            if row.entity_type == "productName" or row.source == "manual" or not _covered(row, text, accepted):
                continue
            if row.entity_type == "persName":
                person_links = document_links_of_entity(session, row)
                if any(link.confidence == CONFIDENCE_MANUAL_CONFIRMED for link in person_links):
                    continue
                plan.person_links.extend(person_links)
            plan.removals.append(row)
    return plan


def apply_product_plan(session, doc, plan):
    """Apply a plan in the caller's transaction and return the product rows it touched."""
    from library.entity_overrides import drop_organization_links
    from library.place_verification import remove_orphaned_tag

    for link in dict.fromkeys(plan.person_links):
        session.delete(link)
    for row in plan.removals:
        if row.entity_type == "orgName":
            drop_organization_links(session, row)
        else:
            remove_orphaned_tag(session, doc, row)
        session.delete(row)
    rows = []
    for update in plan.updates:
        product = update.product
        row = update.row
        for alias_row in update.aliases_to_merge:
            if row.description is None:
                row.description = alias_row.description
            session.delete(alias_row)
        if update.aliases_to_merge:
            session.flush()
        if row is None:
            row = DocumentEntity(document_id=doc.id, entity_type="productName", source="ner")
            session.add(row)
        row.entity_text = product.name
        row.variants = update.variants
        row.mention_count = update.mention_count
        if update.add_link:
            session.add(ProductMentionLink(document_id=doc.id, product_id=product.id, status="confirmed",
                                           name_key=name_key(product.name), surface=product.name))
        rows.append(row)
    session.flush()
    return rows
