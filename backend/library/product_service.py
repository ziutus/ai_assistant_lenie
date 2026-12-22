"""Product registry, family validation and document-backed product views."""

from collections import defaultdict

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from library.db.models import Document, DocumentEntity, Product, ProductAlias
from library.geopolitics_service import name_key, normalize_text, search_key

MAX_DEPTH = 3


class ProductError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def load_products(session):
    return session.scalars(select(Product).options(selectinload(Product.aliases)).order_by(Product.id)).all()


def product_names(product):
    return [product.name, *(alias.alias for alias in product.aliases)]


def names_index(products):
    return {name_key(name): product for product in products for name in product_names(product)}


def product_ref(product):
    return {"id": product.id, "name": product.name} if product else None


def aliases_data(product):
    return [{"id": alias.id, "alias": alias.alias} for alias in product.aliases] if product else []


def product_data(product, products):
    parent = next((item for item in products if item.id == product.parent_id), None)
    return {
        **product_ref(product), "description": product.description, "parent_id": product.parent_id,
        "parent": product_ref(parent), "aliases": aliases_data(product),
        "created_by_user_id": product.created_by_user_id,
        "created_at": product.created_at.isoformat() if product.created_at else None,
        "updated_at": product.updated_at.isoformat() if product.updated_at else None,
    }


def require_product(products, product_id):
    product = next((item for item in products if item.id == product_id), None)
    if product is None:
        raise ProductError("Nie znaleziono produktu.", 404)
    return product


def lock_registry(session):
    # Serialize name and family changes across transactions, including cross-table name ownership.
    if session.get_bind().dialect.name == "postgresql":
        session.execute(select(func.pg_advisory_xact_lock(22_005, 0)))


def _clean_name(value):
    name = normalize_text(value) if isinstance(value, str) else ""
    if not name or len(name) > 200:
        raise ProductError("Nieprawidłowa nazwa produktu lub aliasu.")
    return name


def _clean_description(value):
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 4000:
        raise ProductError("Nieprawidłowy opis produktu.")
    return value.strip() or None


def _validate_parent(products, product_id, parent_id):
    if parent_id is not None and (type(parent_id) is not int or parent_id < 1):
        raise ProductError("Nieprawidłowy identyfikator produktu nadrzędnego.")
    parents = {item.id: item.parent_id for item in products}
    if parent_id is not None and parent_id not in parents:
        raise ProductError("Nie znaleziono produktu nadrzędnego.", 404)
    parents[product_id] = parent_id
    for node in parents:
        seen = set()
        while True:
            if node in seen:
                raise ProductError("Rodzina produktów nie może zawierać cyklu.", 409)
            seen.add(node)
            node = parents[node]
            if node is None:
                break
        if len(seen) > MAX_DEPTH:
            raise ProductError("Rodzina produktów może mieć najwyżej trzy poziomy.", 409)


def _set_names(product, name, aliases, owners):
    if not isinstance(aliases, list):
        raise ProductError("Aliasy muszą być listą nazw.")
    old_name = product.name
    names = [_clean_name(alias) for alias in aliases]
    if old_name and name_key(old_name) != name_key(name):
        names.insert(0, old_name)
    for value in [name, *names]:
        owner = owners.get(name_key(value))
        if owner is not None and owner is not product:
            raise ProductError(f'Nazwa „{value}” należy już do innego produktu.', 409)
    product.name = name
    canonical_key = name_key(name)
    product.aliases[:] = [alias for alias in product.aliases if alias.name_key != canonical_key]
    have = {alias.name_key for alias in product.aliases}
    for alias in names:
        key = name_key(alias)
        if key not in have and key != canonical_key:
            product.aliases.append(ProductAlias(alias=alias, name_key=key, search_key=search_key(alias)))
            have.add(key)


def create_product(session, *, name, description=None, aliases=None, parent_id=None, user_id=None):
    name = _clean_name(name)
    lock_registry(session)
    products = load_products(session)
    owners = names_index(products)
    existing = owners.get(name_key(name))
    if existing is not None:
        return existing, False
    _validate_parent(products, None, parent_id)
    product = Product(description=_clean_description(description), parent_id=parent_id, created_by_user_id=user_id)
    _set_names(product, name, [] if aliases is None else aliases, owners)
    session.add(product)
    session.flush()
    return product, True


def update_product(session, product_id, changes):
    lock_registry(session)
    products = load_products(session)
    product = require_product(products, product_id)
    parent_id = changes.get("parent_id", product.parent_id)
    _validate_parent(products, product.id, parent_id)
    description = _clean_description(changes.get("description", product.description))
    _set_names(product, _clean_name(changes.get("name", product.name)), changes.get("aliases", []),
               names_index(products))
    product.parent_id = parent_id
    product.description = description
    session.flush()
    return product


def delete_product(session, product_id):
    lock_registry(session)
    products = load_products(session)
    product = require_product(products, product_id)
    for child in products:
        if child.parent_id == product_id:
            child.parent_id = product.parent_id
    session.delete(product)
    session.flush()


def delete_alias(session, product_id, alias_id):
    lock_registry(session)
    product = require_product(load_products(session), product_id)
    alias = next((item for item in product.aliases if item.id == alias_id), None)
    if alias is None:
        raise ProductError("Nie znaleziono aliasu.", 404)
    product.aliases.remove(alias)
    session.flush()


def _document_rows(session):
    return session.execute(
        select(DocumentEntity, Document.title, Document.document_type, Document.ingested_at)
        .join(Document, Document.id == DocumentEntity.document_id)
        .where(DocumentEntity.entity_type == "productName")
        .order_by(DocumentEntity.mention_count.desc(), DocumentEntity.document_id, DocumentEntity.id)
    )


def _matches(q, names, description):
    return not q or any(q in value.casefold() for value in [*names, description or ""])


def list_registry(session, q, limit, offset):
    products = load_products(session)
    matches = sorted((p for p in products if _matches(q, product_names(p), p.description)),
                     key=lambda p: p.name.casefold())
    return [product_data(p, products) for p in matches[offset:offset + limit]], len(matches)


class ProductViews:
    """Combine canonical products and old product rows, retaining the roots of matching branches."""

    def __init__(self, session):
        self.products = load_products(session)
        self.by_id = {p.id: p for p in self.products}
        self.owners = names_index(self.products)
        self.rows = defaultdict(list)
        self.children = defaultdict(list)
        for product in self.products:
            self.children[product.parent_id].append(product)
        for children in self.children.values():
            children.sort(key=lambda product: product.name.casefold())
        for row in _document_rows(session):
            entity = row[0]
            key = name_key(entity.entity_text)
            product = self.owners.get(key)
            self.rows[product.id if product else key].append(row)

    def _item(self, key, *, detail=False):
        product = self.by_id.get(key)
        rows = self.rows[key]
        name = product.name if product else rows[0][0].entity_text
        description = product.description if product else None
        if description is None:
            description = next((entity.description for entity, *_ in rows if entity.description), None)
        children = [self._item(child.id, detail=detail) for child in self.children[key]]
        documents = []
        for entity, title, document_type, ingested_at in rows:
            item = {"id": entity.document_id, "title": title, "mentions": entity.mention_count,
                    "entity_id": entity.id}
            if detail:
                item.update(product_name=name, document_type=str(document_type) if document_type else None,
                            ingested_at=ingested_at.isoformat() if ingested_at else None)
            documents.append(item)
        for child in children:
            documents.extend(child["documents"])
        if detail:
            documents.sort(key=lambda doc: (-(doc["mentions"] or 0), doc["id"], doc["entity_id"]))
        return {
            "name": name, "description": description, "product_id": product.id if product else None,
            "parent": product_ref(self.by_id.get(product.parent_id)) if product else None, "children": children,
            "documents": documents, "mentions": sum(doc["mentions"] or 0 for doc in documents),
            "document_count": len({doc["id"] for doc in documents}),
        }

    def _tree_matches(self, item, q):
        product = self.by_id.get(item["product_id"])
        names = product_names(product) if product else [item["name"]]
        return _matches(q, names, item["description"]) or any(
            self._tree_matches(child, q) for child in item["children"]
        )

    def index(self, q, limit, offset):
        roots = [self._item(product.id) for product in self.children[None]]
        roots.extend(self._item(key) for key in list(self.rows) if isinstance(key, str))
        matches = sorted((item for item in roots if self._tree_matches(item, q)),
                         key=lambda item: item["name"].casefold())
        return matches[offset:offset + limit], len(matches)

    def detail(self, name):
        key = name_key(name)
        product = self.owners.get(key)
        if product is None and key not in self.rows:
            raise ProductError("Nie znaleziono produktu.", 404)
        key = product.id if product else key
        item = self._item(key, detail=True)
        variants = dict.fromkeys(form for entity, *_ in self.rows[key] for form in (entity.variants or [])
                                 if name_key(form) != name_key(item["name"]))
        ancestors = []
        parent = self.by_id.get(product.parent_id) if product else None
        while parent:
            ancestors.append(product_ref(parent))
            parent = self.by_id.get(parent.parent_id)
        siblings = []
        if product and product.parent_id is not None:
            siblings = [product_ref(sibling) for sibling in self.children[product.parent_id] if sibling is not product]
        return {**item, "aliases": aliases_data(product), "variants": list(variants),
                "ancestors": ancestors[::-1], "siblings": siblings}


def set_description(session, name, description, user_id):
    from library.entity_review_audit import record_entity_decision

    lock_registry(session)
    views = ProductViews(session)
    detail = views.detail(name)
    product = views.by_id.get(detail["product_id"])
    if product is None:
        product, _ = create_product(session, name=detail["name"], user_id=user_id)
    product.description = _clean_description(description)
    rows = views.rows[detail["product_id"] or name_key(name)]
    for entity, *_ in rows:
        entity.description = product.description
        record_entity_decision(
            session, document_id=entity.document_id, document_entity_id=entity.id, entity_type="productName",
            entity_text=entity.entity_text, decision="entity_described", details={"description": entity.description},
        )
    return {"name": product.name, "product_id": product.id, "description": product.description, "documents": len(rows)}
