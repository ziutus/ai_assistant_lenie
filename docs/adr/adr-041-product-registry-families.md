# ADR-041: Product registry and document-local family aliases

**Status:** Accepted

## Context

Products can appear under several names in NER and a document may use a family name as shorthand for a model. A family name such as Aster can refer to different models in different documents.

## Decision

Store explicitly registered products, aliases and mention links in `products`, `product_aliases` and `product_mention_links`. Families have at most three levels. A normalized name or alias has one registry owner. Deleting a product reattaches its children to its parent and preserves the document entities. The migration does not backfill the registry.

Registry detection reuses bounded Polish inflection, prefers the longest span and requires the first letter to match case. A bare root-family mention resolves to the lowest common ancestor of the descendants named in the document, or to the root when the text names no descendant. The resolution adds no registry alias. A bare family followed by a number or “Block” is ignored unless a longer registered name matches.

Detection runs after manual NER replays in a savepoint. It respects reader decisions, recounts matched spans without reducing an existing count, and removes only covered automatic misclassifications. One exception: deleting or rejecting the standalone family entry ("Aster") does not stop its bare mentions from resolving to a model the document names ("Aster 30"); exclusions, rejected links and retypes still do. An existing document can be previewed or updated through `POST /document/<id>/products/apply_registry` without calling NER.

## Consequences

The product index presents registry trees beside document-only products. Each parent rolls up distinct documents from its subtree. Product details identify the product behind each document entry, including matches from descendants.
