"""SearchService - search and similarity logic extracted from Flask routes.

Orchestrates vector similarity search by composing:
- DocumentRepository repository (similarity queries)
- library.embedding module (embedding generation)
- library.config_loader (EMBEDDING_MODEL configuration)

No Flask dependencies - works in any context (Flask, MCP server, scripts).
Session is passed in by the caller, not created here.
"""

import logging
import re
from time import perf_counter
import unicodedata

from sqlalchemy.orm import Session

from library.config_loader import load_config
from library.search.trace import filters_to_dict, snippet
from library.search.types import SearchFilters, SearchSort
from library.document_repository import DocumentRepository
from library.embedding_chunking import active_index_version
import library.embedding as embedding

logger = logging.getLogger(__name__)


class SearchService:
    """Stateless service for search and similarity operations.

    Accepts a SQLAlchemy Session in its constructor.
    Raises RuntimeError for embedding generation failures.
    """

    def __init__(self, session: Session, index_version: int | None = None):
        """``index_version`` overrides the active embedding index (evaluation only)."""
        self.index_version = index_version
        self.session = session
        self.repo = DocumentRepository(session)

    def _get_model(self) -> str:
        """Return the configured embedding model name."""
        return load_config().require("EMBEDDING_MODEL")

    def get_embedding(self, text: str):
        """Generate embedding for text using configured model."""
        return embedding.get_embedding(model=self._get_model(), text=text)

    # search_similar() (the legacy /website_similar path) was removed in stage
    # 12 — search() below is the only hybrid entry point; its explicit variant
    # covers the same "query text + optional filters" behaviour with proper
    # validation living in search_routes.py.

    def search_by_filters(
        self,
        filters: SearchFilters,
        limit: int = 20,
        offset: int = 0,
        sort: SearchSort = SearchSort.RELEVANCE,
    ) -> list[dict]:
        """Filter-only listing: no text query, no embedding generated (stage 6 session B).

        For "find documents matching these criteria" with no free-text
        phrase — e.g. "webpage articles from 2020" — where calling
        embedding.get_embedding() would be wasted latency/cost for a query
        that carries no text to embed. An empty ``filters`` legally lists
        everything, newest first (matches ParsedSearchQuery's "no criteria
        means list everything" semantics); RELEVANCE has no meaning without
        a query and falls back to the same ordering as INGESTED_DESC.
        """
        return self.repo.list_by_filters(filters, limit=limit, offset=offset, sort=sort)

    def search(
        self,
        query: str | None,
        filters: SearchFilters,
        *,
        limit: int = 20,
        offset: int = 0,
        sort: SearchSort = SearchSort.RELEVANCE,
        trace: dict | None = None,
    ) -> list[dict]:
        """Execute the stage-8 explicit contract with arbitrary filters.

        A missing query is filter-only and never generates an embedding.
        Offset is currently supported on the filter-only path; hybrid
        relevance pagination fetches enough candidates and slices the merged
        ranking deterministically.
        """
        sort = SearchSort(sort)
        if trace is not None:
            trace["execution"] = {
                "kind": "filter_only" if query is None else "hybrid", "query": query,
                "filters": filters_to_dict(filters), "sort": sort.value,
            }
        if query is None:
            return self.search_by_filters(filters, limit=limit, offset=offset, sort=sort)
        timings = trace.setdefault("timings_ms", {}) if trace is not None else {}
        started = perf_counter()

        def lap(stage):
            nonlocal started
            now = perf_counter()
            timings[stage] = round((now - started) * 1000)
            started = now

        candidate_limit = max((limit + offset) * 5, 20)
        lexical = self.repo.search_text(query, limit=candidate_limit, filters=filters)
        lap("lexical")
        model = self._get_model()
        if trace is not None:
            trace["execution"].update(candidate_limit=candidate_limit, embedding_model=model,
                                      lexical_truncated=len(lexical) >= candidate_limit,
                                      index_version=self.index_version or active_index_version())
            tokens = [t for t in query.casefold().split() if len(t) >= 3]
            trace["lexical"] = [{
                "rank": rank, "document_id": item["document_id"], "title": item.get("title"),
                "snippet": snippet(item.get("text_for_scoring") or item.get("text"), tokens),
            } for rank, item in enumerate(lexical, start=1)]
        embedding_result = embedding.get_embedding(model=model, text=query)
        lap("embedding")
        if trace is not None:
            trace["execution"]["embedding_status"] = embedding_result.status
        include_recipes = self._asks_for_recipes(query, filters)
        if trace is not None:
            trace["execution"]["include_recipes"] = include_recipes
        semantic = []
        if embedding_result.status == "success" and embedding_result.embedding:
            semantic = self.repo.get_similar(
                embedding_result.embedding, model, limit=candidate_limit, filters=filters,
                include_recipes=include_recipes,
                **({"index_version": self.index_version} if self.index_version else {}),
            ) or []
        elif not lexical:
            raise RuntimeError(f"Embedding generation failed: {embedding_result.status}")
        else:
            logger.warning("Embedding generation failed; returning lexical results: %s",
                           embedding_result.status)
        lap("semantic")
        explain = [] if trace is not None else None
        merged = self._merge_results(query, lexical, semantic, limit + offset, explain=explain)
        lap("merge")
        if trace is not None:
            trace["semantic"] = [{
                "rank": rank, "embedding_id": item.get("id"), "chunk_id": item.get("chunk_id"),
                "document_id": item["document_id"], "similarity": round(float(item.get("similarity") or 0), 6),
                "title": item.get("title"), "snippet": snippet(item.get("text")),
            } for rank, item in enumerate(semantic, start=1)]
            trace["ranking"] = explain
        if sort is SearchSort.PUBLISHED_DESC:
            merged.sort(key=lambda item: (item.get("published_on") is not None,
                                          item.get("published_on") or ""), reverse=True)
        elif sort is SearchSort.PUBLISHED_ASC:
            merged.sort(key=lambda item: (item.get("published_on") is None,
                                          item.get("published_on") or ""))
        elif sort is SearchSort.INGESTED_DESC:
            merged.sort(key=lambda item: (item.get("ingested_at") is not None,
                                          item.get("ingested_at") or ""), reverse=True)
        return merged[offset:offset + limit]

    # Letters with no Unicode canonical decomposition (NFKD leaves them alone,
    # unlike e.g. "ó" -> "o" + combining acute) but that PostgreSQL's unaccent()
    # folds anyway. Kept in sync with search_text()'s SQL-side folding so a
    # document found as a lexical candidate scores consistently here.
    _EXTRA_FOLD = str.maketrans({"ł": "l", "Ł": "L"})

    # Occurrences of a query token in a document needed for "full" per-token
    # coverage credit (see _token_coverage()).
    _TOKEN_SATURATION = 2

    # Words that show the reader is looking for something to cook.
    _RECIPE_QUERY = re.compile(
        r"\b(przepis|recipe|kulinar|jadłospis|ugotow|upiec|obiad|kolacj|śniadani|deser)", re.IGNORECASE,
    )

    @classmethod
    def _asks_for_recipes(cls, query: str, filters) -> bool:
        """Recipes are semantic noise for other questions, so they are searched only on request.

        Lexical search is unaffected: a literal match such as "sernik" is intentional.
        """
        if filters is not None and "recipe" in (filters.document_types or ()):
            return True
        return bool(cls._RECIPE_QUERY.search(query))

    @staticmethod
    def _normalise(value: str | None) -> str:
        value = (value or "").translate(SearchService._EXTRA_FOLD)
        value = unicodedata.normalize("NFKD", value)
        # Strip combining diacritical marks left over from NFKD decomposition
        # (e.g. "ź" -> "z" + U+0301). Without this, \w+ below still matches
        # each combining mark as "word", so it splits a single accented word
        # into two separate tokens (e.g. "ludźmi" -> "ludz" "mi") instead of
        # folding it to the plain-ASCII "ludzmi" a query would use.
        value = "".join(ch for ch in value if not unicodedata.combining(ch))
        return " ".join(re.findall(r"[\w]+", value.casefold()))

    @classmethod
    def _token_coverage(cls, body: str, tokens: set[str]) -> float:
        """Average per-token credit, saturating at _TOKEN_SATURATION occurrences.

        A lexical candidate already satisfies "every token occurs at least
        once" by construction -- search_text()'s SQL layer ANDs an ILIKE per
        token, so every candidate it returns trivially has 3/3 plain-presence
        coverage. Plain presence therefore gives every lexical candidate the
        same, maximum coverage and cannot distinguish a document that is
        genuinely *about* the query (its key words recur throughout -- a
        trafficking article naturally repeats "handel"/"ludźmi"/"Afryka") from
        one where a token occurs exactly once, incidentally, in an unrelated
        passage (e.g. "Afryka" mentioned once in an article about an unrelated
        Polish crime case, next to an unrelated "handel narkotykami" -- a
        generic crime-reporting phrase -- elsewhere in the same long article).
        Weighting by occurrence count (capped, so one very repetitive word
        can't dominate the average) restores that distinction. A window/
        proximity-based approach was tried first and discarded: a genuinely
        on-topic, well-written article naturally varies phrasing/inflection
        across paragraphs, so its query-token mentions are often *not* any
        closer together than an incidental one-off mention is to an unrelated
        phrase -- proximity penalized true positives about as much as false
        ones. See docs/search-hybrid.md.
        """
        if not tokens:
            return 0.0
        return sum(min(1.0, body.count(t) / cls._TOKEN_SATURATION) for t in tokens) / len(tokens)

    # Merge rules, measured 2026-12-28 (docs/search-hybrid.md). A short query is usually a name, so an exact
    # lexical match may win outright; in a longer one the lexical score only breaks near-ties.
    _SHORT_QUERY_TOKENS = 3
    _LEXICAL_BONUS = 0.1
    # A link has only its title and summary, which scores higher than a fragment of a full text.
    _LINK_SEMANTIC_PENALTY = 0.05

    def _merge_results(self, query: str, lexical: list[dict], semantic: list[dict], limit: int,
                       *, explain: list | None = None) -> list[dict]:
        """Combine signals and keep only the best fragment for each document.

        ``explain`` receives the whole ranking, also below ``limit``, with what each position comes from.
        """
        query_norm = self._normalise(query)
        tokens = {t for t in query_norm.split() if len(t) >= 3}
        merged: dict[int, dict] = {}
        signals: dict[int, dict] = {}

        for item in semantic:
            document_id = item["document_id"]
            score = float(item.get("similarity") or 0.0)
            best = merged.get(document_id)
            if best is not None and best["semantic_similarity"] >= score:
                continue
            candidate = dict(item)
            candidate["semantic_similarity"] = score
            candidate["text_score"] = 0.0
            merged[document_id] = candidate

        for item in lexical:
            document_id = item["document_id"]
            title = self._normalise(item.get("title"))
            # Score against the full document text (text_for_scoring), not the
            # 1000-char display snippet (text) -- a match past the first 1000
            # chars must not be scored as absent. See docs/search-hybrid.md.
            full_text = item.get("text_for_scoring") or item.get("text")
            scoring_text = " ".join(filter(None, [
                item.get("title"), item.get("tags"), item.get("search_terms"), item.get("note"), full_text,
            ]))
            body = self._normalise(scoring_text)
            # Occurrence-weighted, not plain-presence, coverage -- see
            # _token_coverage() docstring.
            coverage = self._token_coverage(body, tokens)
            phrase_in_title = bool(query_norm and query_norm in title)
            phrase_in_body = bool(query_norm and query_norm in body)
            title_coverage = sum(token in title for token in tokens) / max(len(tokens), 1)
            # coverage weighted at 0.70 (was 0.45, then 0.60) so a document
            # whose query tokens recur throughout its text -- even with no
            # title or exact-phrase match -- scores competitively (~0.55-0.65
            # for realistic token_coverage values, since that's no longer
            # capped at a trivial 1.0 -- see _token_coverage()) against
            # typical semantic-similarity hits (~0.5-0.55), while a document
            # where each token occurs only once, incidentally, in an unrelated
            # passage stays below that threshold (~0.45-0.48). See
            # docs/search-hybrid.md.
            text_score = min(1.0, 0.70 * coverage + 0.35 * title_coverage
                             + 0.20 * phrase_in_body + 0.35 * phrase_in_title)

            signals[document_id] = {
                "coverage": round(coverage, 3), "title_coverage": round(title_coverage, 3),
                "phrase_in_title": phrase_in_title, "phrase_in_body": phrase_in_body,
            }
            candidate = merged.get(document_id, dict(item))
            candidate["text_score"] = text_score
            candidate.setdefault("semantic_similarity", 0.0)
            # Prefer semantic chunk text/snippet when one exists.
            for key, value in item.items():
                candidate.setdefault(key, value)
            merged[document_id] = candidate

        short_query = len(tokens) <= self._SHORT_QUERY_TOKENS
        reasons: dict[int, str] = {}
        for document_id, candidate in merged.items():
            semantic_score = candidate.get("semantic_similarity", 0.0)
            text_score = candidate.get("text_score", 0.0)
            is_link = candidate.get("document_type") == "link"
            adjusted = semantic_score - self._LINK_SEMANTIC_PENALTY if semantic_score and is_link else semantic_score
            if short_query:
                score = max(text_score, adjusted)
                reason = "text_score" if text_score >= adjusted else "semantic_similarity"
            else:
                score = adjusted + self._LEXICAL_BONUS * text_score
                reason = "semantic_similarity + 0.1 * text_score" if text_score else "semantic_similarity"
            if adjusted != semantic_score and reason != "text_score":
                reason += " - 0.05 (link)"
            candidate["similarity"] = round(min(1.0, score), 6)
            reasons[document_id] = reason
            candidate["search_match"] = "hybrid" if semantic_score and text_score else ("semantic" if semantic_score else "text")
            candidate.pop("tags", None)
            candidate.pop("search_terms", None)
            candidate.pop("note", None)
            candidate.pop("text_for_scoring", None)

        ranked = sorted(merged.values(), key=lambda row: row["similarity"], reverse=True)
        if explain is not None:
            for rank, row in enumerate(ranked, start=1):
                text_score, semantic_score = row.get("text_score", 0.0), row.get("semantic_similarity", 0.0)
                explain.append({
                    "rank": rank, "document_id": row["document_id"], "title": row.get("title"),
                    "similarity": row["similarity"], "semantic_similarity": round(semantic_score, 6),
                    "text_score": round(text_score, 6), "search_match": row["search_match"],
                    "embedding_id": row.get("id"), "reason": reasons[row["document_id"]], **signals.get(row["document_id"], {}),
                })
        return ranked[:limit]
