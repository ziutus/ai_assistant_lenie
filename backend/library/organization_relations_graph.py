"""Relation graph around one organization: breadth-first walk over ``entity_relations`` and the country ties.

Same node/edge shape as the reader's relationship graph (``RelationshipGraph`` component). Countries are leaves
(never expanded), rejected relations are skipped, and the walk stops at ``MAX_NODES`` so a hub such as NATO cannot
flood the page.
"""

from library.db.models import Organization, Person
from library.entity_relation_vocabulary import VOCABULARY
from library.entity_relations_service import key, relations_for

MAX_DEPTH = 3
MAX_NODES = 80


def _node(session, end):
    kind, identifier = key(end)
    node = {"id": f"{kind}:{identifier}", "type": kind, "label": end["name"], "href": None, "description": None}
    if kind in ("person", "organization"):
        row = session.get(Person if kind == "person" else Organization, identifier)
        if row is not None:
            node["href"] = f"/{'persons' if kind == 'person' else 'organizations'}/{identifier}"
            node["description"] = getattr(row, "description", None)
    return node


def build_organization_graph(session, organization_id, depth=2, max_nodes=MAX_NODES):
    """Return ``{"nodes", "edges", "truncated"}`` for the organization and its neighbours up to ``depth`` steps."""
    depth = max(1, min(int(depth), MAX_DEPTH))
    nodes, edges, seen_edges = {}, [], set()
    truncated = False
    frontier = [("organization", organization_id)]
    visited = set(frontier)
    root = session.get(Organization, organization_id)
    nodes[f"organization:{organization_id}"] = {
        "id": f"organization:{organization_id}", "type": "organization", "label": root.canonical_name,
        "href": f"/organizations/{organization_id}", "description": root.description,
    }
    for _level in range(depth):
        next_frontier = []
        for kind, identifier in frontier:
            for row in relations_for(session, kind, identifier):
                identity = (row["source"], row["id"])
                if identity in seen_edges:
                    continue
                subject, obj = row["subject"], row["object"]
                for end in (subject, obj):
                    node = _node(session, end)
                    if node["id"] not in nodes:
                        if len(nodes) >= max_nodes:
                            truncated = True
                            break
                        nodes[node["id"]] = node
                        if key(end)[0] != "country" and key(end) not in visited:
                            visited.add(key(end))
                            next_frontier.append(key(end))
                else:
                    seen_edges.add(identity)
                    label = row["title"] or (VOCABULARY[row["relation"]][0] if row["source"] == "entity_relations"
                                             else row["label"])
                    edges.append({"id": f"{row['source']}:{row['id']}", "source": f"{key(subject)[0]}:{key(subject)[1]}",
                                  "target": f"{key(obj)[0]}:{key(obj)[1]}", "type": label, "status": row["status"],
                                  "outside_period": False})
        frontier = next_frontier
    return {"nodes": list(nodes.values()), "edges": edges, "truncated": truncated}
