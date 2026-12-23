"""Is a cited source anonymous or official? Real sentences of document 11326 (a Trump / Pentagon shutdown story)."""

import sys
import types
from types import SimpleNamespace

import pytest

pytest.importorskip("sqlalchemy")

from library import source_attribution as sa
from library.db.models import DocumentInformationSource, InformationSource
from library.information_provenance import apply_source_attribution

PENTAGON = ["Pentagon", "Pentagonu", "Pentagonowi"]


def counts(text, names=PENTAGON):
    return sa.analyze_mentions(text, names)["counts"]


def test_anonymous_official_of_the_institution():
    text = "Dokument został przekazany przez anonimowego urzędnika Pentagonu."

    assert counts(text) == {sa.ANONYMOUS: 1}


def test_bare_institution_takes_the_anonymity_of_the_next_sentence():
    text = ("Pentagon również twierdzi, że to nie jest blef. "
            "Anonimowy przedstawiciel Pentagonu zapewnił, że administracja traktuje to poważnie.")

    # both sentences name the source and both are anonymous
    assert counts(text) == {sa.ANONYMOUS: 2}


def test_a_marker_far_from_the_name_belongs_to_someone_else():
    text = ("Anonimowy urzędnik Białego Domu powiedział dziennikarzom po długim i zawiłym spotkaniu z wieloma "
            "doradcami, bardzo wieloma, że rozmowy trwają, a tymczasem decyzja zapadła w Pentagonie.")

    assert counts(text) == {}


def test_institution_as_addressee_is_not_attributed():
    text = "Trump wyraził niezadowolenie z powodu wniosku o 1,5 mld dolarów dla Pentagonu."
    analysis = sa.analyze_mentions(text, PENTAGON)

    assert analysis["counts"] == {} and analysis["undecided"] == []


def test_a_spokesman_is_an_official_source():
    assert counts("Rzecznik Pentagonu poinformował o decyzji.") == {sa.OFFICIAL: 1}


def test_unofficially_is_anonymous_not_official():
    assert counts("Nieoficjalnie Pentagon planuje wycofanie żołnierzy.") == {sa.ANONYMOUS: 1}


def test_leaked_document():
    text = "Notatka dotarła do dziennikarzy, a jej treść to przeciek z Pentagonu."

    assert counts(text) == {sa.LEAKED_DOCUMENT: 1}


def test_institution_that_speaks_without_a_marker_is_left_for_the_llm():
    analysis = sa.analyze_mentions("Pentagon twierdzi, że operacja jest finansowana.", PENTAGON)

    assert analysis["counts"] == {}
    assert len(analysis["undecided"]) == 1


def test_dominant_label_and_tie_break():
    assert sa.dominant({}) == sa.UNSPECIFIED
    assert sa.dominant({sa.OFFICIAL: 1, sa.ANONYMOUS: 5}) == sa.ANONYMOUS
    assert sa.dominant({sa.OFFICIAL: 2, sa.ANONYMOUS: 2}) == sa.ANONYMOUS  # the warning wins a tie
    assert sa.dominant({sa.OFFICIAL: 3, sa.LEAKED_DOCUMENT: 1}) == sa.OFFICIAL


def test_short_names_are_ignored_and_case_endings_matched():
    assert sa.name_patterns(["AB", ""]) == []
    pattern = sa.name_patterns(["Pentagon"])[0]
    assert pattern.search("od Pentagonowi") and not pattern.search("Pentagonistyczny")


def _fake_llm(monkeypatch, answer):
    module = types.ModuleType("library.chunk_llm_analysis")
    module.call_model = lambda prompt, model, **kwargs: (answer, None)
    monkeypatch.setitem(sys.modules, "library.chunk_llm_analysis", module)


def test_llm_answers_are_validated(monkeypatch):
    _fake_llm(monkeypatch, """Oto wynik:
[{"id": 0, "attribution": "anonymous", "confidence": 90},
 {"id": 1, "attribution": "official", "confidence": 40},
 {"id": 2, "attribution": "not_a_source", "confidence": 99},
 {"id": 3, "attribution": "invented", "confidence": 99},
 {"id": 99, "attribution": "official", "confidence": 99},
 {"id": 0, "attribution": "official", "confidence": 99}]""")
    undecided = [(i, f"zdanie {i}") for i in range(4)]

    assert sa.classify_undecided_with_llm("Pentagon", undecided, "model") == {sa.ANONYMOUS: 1}


@pytest.mark.parametrize("answer", ["", "brak JSON", "[{niepoprawny", '{"id": 0}'])
def test_unusable_llm_answer_adds_nothing(monkeypatch, answer):
    _fake_llm(monkeypatch, answer)

    assert sa.classify_undecided_with_llm("Pentagon", [(0, "zdanie")], "model") == {}


def test_llm_failure_adds_nothing(monkeypatch):
    module = types.ModuleType("library.chunk_llm_analysis")

    def boom(*args, **kwargs):
        raise RuntimeError("provider down")

    module.call_model = boom
    monkeypatch.setitem(sys.modules, "library.chunk_llm_analysis", module)

    assert sa.classify_undecided_with_llm("Pentagon", [(0, "zdanie")], "model") == {}


def test_compute_uses_the_llm_only_when_a_model_is_given(monkeypatch):
    _fake_llm(monkeypatch, '[{"id": 0, "attribution": "anonymous", "confidence": 80}]')
    text = "Pentagon twierdzi, że operacja jest finansowana."

    without = sa.compute_attribution(text, PENTAGON)
    with_model = sa.compute_attribution(text, PENTAGON, "model")

    assert without == {"attribution": sa.UNSPECIFIED, "counts": {}, "method": "rule"}
    assert with_model == {"attribution": sa.ANONYMOUS, "counts": {sa.ANONYMOUS: 1}, "method": "llm",
                          "prompt_version": "source_attribution-builtin"}


class _Session:
    """Just enough session for apply_source_attribution: returns the links, never touches a database."""

    def __init__(self, links):
        self.links = links

    def flush(self):
        pass

    def execute(self, statement):
        entity = statement.column_descriptions[0]["entity"]
        rows = self.links if entity is DocumentInformationSource else []
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))


def _link(method=None, role="cited"):
    source = InformationSource(id=1, canonical_name="Pentagon")
    source.aliases = []
    return DocumentInformationSource(
        id=5, document_id=11326, source_id=1, role=role, raw_mention="Pentagonu", source=source,
        review_status="auto_accepted", extraction_method="llm", attribution_method=method,
    )


def test_apply_stores_attribution_on_the_link():
    link = _link()
    text = "Dokument został przekazany przez anonimowego urzędnika Pentagonu."

    result = apply_source_attribution(_Session([link]), SimpleNamespace(id=11326), text)

    assert (link.attribution, link.attribution_counts, link.attribution_method) == (
        sa.ANONYMOUS, {sa.ANONYMOUS: 1}, "rule")
    assert result["updated"][0]["source"] == "Pentagon"


def test_a_reviewers_value_is_never_recomputed():
    link = _link(method="manual")
    link.attribution = sa.OFFICIAL

    apply_source_attribution(_Session([link]), SimpleNamespace(id=11326),
                             "Anonimowy urzędnik Pentagonu powiedział.")

    assert link.attribution == sa.OFFICIAL and link.attribution_method == "manual"


def test_attribution_persists_its_producer_and_a_rule_replacement_clears_the_label(monkeypatch):
    _fake_llm(monkeypatch, '[{"id": 0, "attribution": "anonymous", "confidence": 80}]')
    link = _link()
    link.prompt_version = "information_provenance-v2"
    doc = SimpleNamespace(id=11326)
    session = _Session([link])
    text = "Pentagon twierdzi, że operacja jest finansowana."

    apply_source_attribution(session, doc, text, "model")
    assert link.attribution_prompt_version == "source_attribution-builtin"
    assert link.prompt_version == "information_provenance-v2"
    apply_source_attribution(session, doc, text)
    assert link.attribution_prompt_version is None
    assert link.prompt_version == "information_provenance-v2"
