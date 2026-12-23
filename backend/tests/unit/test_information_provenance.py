import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from library.db.models import DocumentInformationSource, DocumentRelationshipRemoval, InformationSource
from library.information_provenance import (
    _json_array,
    extract_information_sources,
    extract_known_reporting_sources,
    extract_ner_cited_people,
    extract_ner_cited_sources,
    publisher_domain,
    refresh_document_information_sources,
    refresh_ner_cited_sources,
    refresh_rule_based_sources,
)

MAGOWAN_QUOTE = (
    "Rob Magowan powiedział stacji Sky News: - Rosja, Chiny, Iran i Korea Północna stanowią "
    "zagrożenie dla naszego stylu życia i prowadzą operacje w cyberprzestrzeni."
)


def test_document_11346_ner_persists_speaker_and_not_interviewing_station(source_refresh_session):
    session, rows = source_refresh_session
    magowan = InformationSource(id=2298, canonical_name="Rob Magowan", source_type="person")
    doc = SimpleNamespace(id=11346)
    with patch("library.information_provenance._get_or_create_source", return_value=magowan) as resolve, \
            patch("library.information_provenance.apply_source_attribution"):
        result = refresh_ner_cited_sources(
            session, doc, f"Gen. {MAGOWAN_QUOTE}", [{"text": "Sky News"}], people=["Rob Magowan"],
        )
    assert result == {"sources": ["Rob Magowan"]}
    resolve.assert_called_once()
    assert resolve.call_args.args[1]["source_type"] == "person"
    assert [(row.source_id, row.role, row.evidence_excerpt) for row in rows] == [
        (magowan.id, "cited", MAGOWAN_QUOTE),
    ]


@pytest.mark.parametrize("text", [
    "Stacja Sky News podała, że Rob Magowan obejmie nowe stanowisko.",
    "O Robie Magowanie powiedział dziennikarz: zadzwonię jutro.",
    "Rob Magowan nie powiedział stacji Sky News: to koniec.",
    "Rob Magowan spotkał się z dziennikarzem Sky News.",
])
def test_a_mentioned_person_is_not_a_cited_speaker(text):
    assert extract_ner_cited_people(text, ["Rob Magowan"]) == []


def test_document_11299_reporting_verb_closes_prefix_attribution():
    text = (
        "No i w dwa dni temu dziennik Alayam powołując się na portal LM News poinformował "
        "o dalszej koncentracji sił Huti na pograniczu właśnie Albajdy i Abianu."
    )
    assert [item["canonical_name"] for item in extract_ner_cited_sources(
        text, ["LM News", "Huti"],
    )] == ["LM News"]
    later = " No więc można tylko mówić huti podają, rząd podaje"
    result = extract_ner_cited_sources(text + later, ["Huti"])
    assert result[0]["evidence_excerpt"] == later.strip()


@pytest.mark.parametrize("verb", [
    stem + ending
    for stem in ["poinformowa", "poda", "ujawni", "ustali", "opisa", "napisa"]
    for ending in ["ł", "ła", "ło", "li", "ły"]
] + ["donosi", "donoszą", "informuje", "informują", "twierdzi", "twierdzą"])
def test_ner_prefix_stops_at_reporting_verb(verb):
    result = extract_ner_cited_sources(f"Według portalu X {verb} o Huti.", ["Huti"])
    if verb in {"donoszą", "informują"}:
        # These verbs are themselves new prefix cues; their own text is excluded.
        assert [item["canonical_name"] for item in result] == ["Huti"]
    else:
        assert result == []


@pytest.mark.parametrize("text,name", [
    ("No więc można tylko mówić huti podają, rząd podaje", "Huti"),
    ("według lokalnych info przywoływanych dzisiaj przez Bloomberga", "Bloomberga"),
    ("Według oficjalnego komunikatu Ministerstwo Energii i Królestwa poinformowało, "
     "że obiekt został trafiony", "Ministerstwo Energii i Królestwa"),
    ("Według X poinformowano o awarii — podają AFP", "AFP"),
    ("Według X poinformował o awarii — według AFP", "AFP"),
])
def test_ner_prefix_checks_every_cue_and_preserves_suffix(text, name):
    assert extract_ner_cited_sources(text, [name])


@pytest.fixture
def source_refresh_session():
    # Evaluate the actual WHERE predicates against mapped rows, without a database.
    from sqlalchemy.orm.evaluator import _EvaluatorCompiler

    rows = []
    session = MagicMock()

    def execute(statement):
        selected = []
        if statement.column_descriptions[0]["entity"] is DocumentInformationSource:
            predicate = _EvaluatorCompiler().process(statement.whereclause)
            selected = [row for row in rows if predicate(row)]
        result = MagicMock()
        result.scalars.return_value.all.return_value = selected
        return result

    session.execute.side_effect = execute
    session.scalar.side_effect = lambda stmt: next(iter(execute(stmt).scalars().all()), None)
    session.delete.side_effect = rows.remove
    session.add.side_effect = lambda row: rows.append(row) if isinstance(row, DocumentInformationSource) else None
    return session, rows


@pytest.mark.parametrize("refresh", ["document", "ner", "rule"])
@pytest.mark.parametrize("status", ["approved", "rejected"])
def test_refresh_preserves_review_decisions_without_duplicate_links(source_refresh_session, refresh, status):
    session, rows = source_refresh_session
    method = {"document": "llm", "ner": "ner_context_rule", "rule": "rule"}[refresh]
    source = InformationSource(id=2, canonical_name="AFP")
    row = DocumentInformationSource(
        id=41, document_id=11299, source_id=source.id, role="cited",
        review_status=status, extraction_method=method, source=source,
    )
    rows.append(row)
    doc = SimpleNamespace(id=11299, url="", title="")
    item = dict(canonical_name="AFP", raw_mention="AFP", role="cited", confidence=90,
                evidence_excerpt="Według AFP", extraction_method=method)
    with patch("library.information_provenance._get_or_create_source", return_value=source), \
            patch("library.information_provenance.extract_information_sources", return_value=[item]):
        if refresh == "document":
            result = refresh_document_information_sources(session, doc, "Według AFP", "model")
        elif refresh == "ner":
            result = refresh_ner_cited_sources(session, doc, "Według AFP", ["AFP"])
        else:
            result = refresh_rule_based_sources(session, doc, [item, item])
    assert rows == [row]
    assert row.review_status == status
    assert result == {"sources": []}
    session.delete.assert_not_called()


@pytest.mark.parametrize("status", ["approved", "rejected"])
def test_refresh_preserves_reviewed_publisher(source_refresh_session, status):
    session, rows = source_refresh_session
    publisher = InformationSource(id=1, canonical_name="example.org")
    row = DocumentInformationSource(
        id=42, document_id=11299, source_id=1, role="publisher",
        review_status=status, extraction_method="url", source=publisher,
    )
    rows.append(row)
    doc = SimpleNamespace(id=11299, url="https://example.org/article", title="")
    with patch("library.information_provenance._get_or_create_source", return_value=publisher), \
            patch("library.information_provenance.extract_information_sources", return_value=[]):
        result = refresh_document_information_sources(session, doc, "", "model")
    assert rows == [row]
    assert result == {"sources": []}


def test_ner_organizations_become_sources_only_with_attribution_context():
    text = (
        "Jak podaje agencja Bloomberg, powołując się na północnokoreańską "
        "państwową agencję KCNA, Korea Północna przeprowadziła testy. NATO również wspomniano."
    )

    result = extract_ner_cited_sources(text, [
        {"text": "Bloomberg", "variants": ["Bloomberg"]},
        {"text": "KCNA", "variants": ["KCNA"]},
        {"text": "Korea", "variants": ["Korea"]},
        {"text": "NATO", "variants": ["NATO"]},
    ])

    assert [(item["canonical_name"], item["role"]) for item in result] == [
        ("Bloomberg", "cited"),
        ("KCNA", "cited"),
    ]
    assert all(item["extraction_method"] == "ner_context_rule" for item in result)


def test_document_11299_the_new_arab_is_source_but_huti_is_not():
    text = (
        "22 listopada The New Arab, kto jest saudyjski, prawda, powołując się na lokalne "
        "źródła wojskowe, potwierdził koncentrację się Huti, a także intensywne "
        "bombardowania tej koncentracji przez lotnictwo koalicji saudyjskiej."
    )
    result = extract_ner_cited_sources(text, ["The New Arab", "Huti"])
    assert [(item["canonical_name"], item["role"]) for item in result] == [("The New Arab", "cited")]
    assert result[0]["evidence_excerpt"] == text


@pytest.mark.parametrize("suffix", [
    ", powołując się na źródła", ", jak zaznaczono, powołując się na źródła",
    ", " + "a" * 40 + ", prawda, powołując się na źródła",
])
def test_ner_citing_source_suffix_accepts_up_to_two_short_clauses(suffix):
    assert extract_ner_cited_sources("The New Arab" + suffix, ["The New Arab"])


@pytest.mark.parametrize("text,name", [
    ("Koncentracja sił Huti na pograniczu, powołując się na źródła", "Huti"),
    ("X wspierający Y, powołując się na źródła", "X"),
    ("X powołując się na źródła", "X"),
    ("X, raz, dwa, trzy, powołując się na źródła", "X"),
    ("X, " + "a" * 41 + ", powołując się na źródła", "X"),
    ("X, uwaga; prawda, powołując się na źródła", "X"),
    ("X, uwaga. Powołując się na źródła", "X"),
])
def test_ner_citing_source_suffix_requires_comma_and_bounded_clauses(text, name):
    assert extract_ner_cited_sources(text, [name]) == []


def test_document_11299_temporal_za_does_not_make_eu_a_source():
    text = (
        "Jeśli chodzi o Chiny, to jest ciekawostka, za czasów Sancheza Hiszpania była "
        "jednym z największych orędowników Unii Europejskiej za zacieśnieniem więzi z Pekinem."
    )
    assert extract_ner_cited_sources(text, ["Unii Europejskiej"]) == []


@pytest.mark.parametrize("phrase", ["za czasów", "za czasu", "za czasy"])
def test_ner_temporal_za_forms_are_not_attribution(phrase):
    assert extract_ner_cited_sources(f"{phrase} X było inaczej.", ["X"]) == []


@pytest.mark.parametrize("phrase", ["za agencją X", "za X"])
def test_ner_non_temporal_za_still_attributes_source(phrase):
    assert extract_ner_cited_sources(f"Podano {phrase} najnowsze dane.", ["X"])


CENTRUM_16_EXCERPT = (
    "Za operację obwiniono jednostkę o nazwie Centrum 16, która miała stać także "
    "za podobnym atakiem w Polsce w grudniu 2025 r."
)


def test_document_11346_accused_organization_is_not_a_cited_source():
    assert extract_ner_cited_sources(CENTRUM_16_EXCERPT, ["Centrum 16"]) == []


@pytest.mark.parametrize("text", [
    f"Według AFP {CENTRUM_16_EXCERPT[0].lower()}{CENTRUM_16_EXCERPT[1:]}",
    f"{CENTRUM_16_EXCERPT} Raport przytoczono za agencją AFP.",
])
def test_citation_cue_still_identifies_the_actual_source(text):
    sources = extract_ner_cited_sources(text, ["Centrum 16", "AFP"])
    assert [(source["canonical_name"], source["role"]) for source in sources] == [("AFP", "cited")]


@pytest.mark.parametrize("text", [
    "O niedawnej wizycie Patela donosił wcześniej portal Axios.",
    "Otóż w tej chwili Axios, zresztą powołując się na cztery źródła, informuje o wizycie.",
])
def test_document_11329_axios_is_a_cited_source(text):
    result = extract_ner_cited_sources(text, ["Axios"])
    assert [(item["canonical_name"], item["role"]) for item in result] == [("Axios", "cited")]
    assert result[0]["evidence_excerpt"] == text


@pytest.mark.parametrize("phrase", ["donosi portal", "informowała wcześniej agencja", "pisał już wcześniej tygodnik"])
def test_reporting_verb_with_media_noun(phrase):
    assert extract_ner_cited_sources(f"O wizycie {phrase} Axios.", ["Axios"])


@pytest.mark.parametrize("text", [
    "Rzecznik donosił wcześniej na Axios.",
    "O wizycie donosił już bardzo dawno portal Axios.",
    "O wizycie donosił portal znany Axios.",
    "Axios, zapewne powołując się na źródła, opisuje wizytę.",
    "Axios, zresztą również też powołując się na źródła, opisuje wizytę.",
])
def test_document_11329_attribution_bounds(text):
    assert extract_ner_cited_sources(text, ["Axios"]) == []


@pytest.mark.parametrize("interjection", ["zresztą", "również", "także", "też", "zresztą również"])
def test_citing_suffix_accepts_closed_interjections(interjection):
    assert extract_ner_cited_sources(f"Axios, {interjection} powołując się na źródła.", ["Axios"])


def test_ner_bare_organization_mention_is_not_a_source():
    assert extract_ner_cited_sources("Bloomberg otworzył nowe biuro.", ["Bloomberg"]) == []


def test_ner_plural_verb_before_enumerated_sources_is_attribution():
    text = (
        "W komunikacie EDF poinformował, że doszło do wyłączeń - podają "
        "France24 oraz agencja AFP."
    )

    result = extract_ner_cited_sources(text, [
        {"text": "EDF", "variants": ["EDF"]},
        {"text": "France24", "variants": ["France24"]},
        {"text": "AFP", "variants": ["AFP"]},
    ])

    assert [(item["canonical_name"], item["role"]) for item in result] == [
        ("France24", "cited"),
        ("AFP", "cited"),
    ]


def test_json_array_recovers_complete_objects_from_truncated_response():
    raw = ('[{"canonical_name": "The Guardian", "role": "cited", "confidence": 90},\n'
           '{"canonical_name": "MSZ", "role": "data_source", "confidence": 85},\n'
           '{"canonical_name": "World Population')

    result = _json_array(raw)

    assert [item["canonical_name"] for item in result] == ["The Guardian", "MSZ"]


def test_json_array_raises_when_nothing_recoverable():
    with pytest.raises(ValueError):
        _json_array('Model odpowiedział prozą, bez JSON-a.')


def test_publisher_domain_normalizes_www():
    assert publisher_domain("https://www.money.pl/a/b.html") == "money.pl"


def test_known_nyt_reporting_is_detected_from_grounded_attribution():
    text = ('Dziennik "New York Times" ujawnił, że w Tokio działa jednostka GRU. '
            'W innym miejscu wspomniano NYT bez przypisania ustaleń.')

    result = extract_known_reporting_sources(text)

    assert result == [{
        "canonical_name": "The New York Times",
        "raw_mention": "New York Times",
        "role": "original_reporting",
        "source_type": "newspaper",
        "domain": "nytimes.com",
        "evidence_excerpt": 'Dziennik "New York Times" ujawnił, że w Tokio działa jednostka GRU.',
        "confidence": 100,
        "extraction_method": "rule",
    }]


def test_known_nyt_bare_mention_is_not_enough():
    assert extract_known_reporting_sources("Czytam dziś New York Times.") == []


def test_llm_sources_are_grounded_and_roles_validated():
    text = 'Ustalenia ujawnił dziennik "The Wall Street Journal". Inne zdanie.'
    payload = [
        {
            "canonical_name": "The Wall Street Journal",
            "raw_mention": "The Wall Street Journal",
            "role": "original_reporting",
            "source_type": "newspaper",
            "domain": None,
            "evidence_excerpt": 'Ustalenia ujawnił dziennik "The Wall Street Journal".',
            "confidence": 95,
        },
        {
            "canonical_name": "Invented News",
            "raw_mention": "Invented News",
            "role": "cited",
            "source_type": "portal",
            "domain": None,
            "evidence_excerpt": "Nieistniejący cytat",
            "confidence": 99,
        },
    ]
    response = SimpleNamespace(response_text=json.dumps(payload), prompt_tokens=10)

    with patch("library.chunk_llm_analysis.call_model", return_value=(response.response_text, 10)):
        result = extract_information_sources(text, "Tytuł", "model")

    assert len(result) == 1
    assert result[0]["canonical_name"] == "The Wall Street Journal"
    assert result[0]["role"] == "original_reporting"
    assert result[0]["prompt_version"] == "information_provenance-builtin"


def test_refresh_always_adds_publisher_and_llm_sources():
    session = MagicMock()
    doc = SimpleNamespace(id=9245, url="https://www.money.pl/test.html", title="Tytuł")
    publisher = SimpleNamespace(id=1, canonical_name="money.pl")
    wsj = SimpleNamespace(id=2, canonical_name="The Wall Street Journal")
    candidate = {
        "canonical_name": "The Wall Street Journal",
        "raw_mention": "WSJ",
        "role": "original_reporting",
        "source_type": "newspaper",
        "domain": None,
        "evidence_excerpt": "WSJ ustalił",
        "confidence": 95,
    }

    candidate["prompt_version"] = "information_provenance-v3"
    with patch("library.information_provenance._get_or_create_source", side_effect=[publisher, wsj]), \
            patch("library.information_provenance.extract_information_sources", return_value=[candidate]):
        result = refresh_document_information_sources(session, doc, "WSJ ustalił", "model")

    links = [call.args[0] for call in session.add.call_args_list
             if isinstance(call.args[0], DocumentInformationSource)]
    assert [(link.source_id, link.role) for link in links] == [
        (1, "publisher"), (2, "original_reporting"),
    ]
    assert [link.prompt_version for link in links] == [None, "information_provenance-v3"]
    assert result["sources"] == [
        ("money.pl", "publisher"),
        ("The Wall Street Journal", "original_reporting"),
    ]


def test_refresh_keeps_rule_source_when_llm_extraction_fails():
    session = MagicMock()
    doc = SimpleNamespace(id=9242, url="https://wiadomosci.gazeta.pl/test.html", title="Tytuł")
    publisher = SimpleNamespace(id=1, canonical_name="wiadomosci.gazeta.pl")
    nyt = SimpleNamespace(id=2, canonical_name="The New York Times")
    text = 'Dziennik "New York Times" ujawnił nowe informacje.'

    with patch("library.information_provenance._get_or_create_source", side_effect=[publisher, nyt]), \
            patch("library.information_provenance.extract_information_sources", side_effect=RuntimeError):
        result = refresh_document_information_sources(session, doc, text, "model")

    links = [call.args[0] for call in session.add.call_args_list
             if isinstance(call.args[0], DocumentInformationSource)]
    assert [(link.source_id, link.role, link.extraction_method) for link in links] == [
        (1, "publisher", "url"),
        (2, "original_reporting", "rule"),
    ]
    assert result["sources"][-1] == ("The New York Times", "original_reporting")


def test_refresh_deduplicates_nyt_rule_and_llm_name_variant():
    session = MagicMock()
    doc = SimpleNamespace(id=9242, url="https://wiadomosci.gazeta.pl/test.html", title="Tytuł")
    publisher = SimpleNamespace(id=1, canonical_name="wiadomosci.gazeta.pl")
    nyt = SimpleNamespace(id=2, canonical_name="The New York Times")
    llm_candidate = {
        "canonical_name": "New York Times",
        "raw_mention": "NYT",
        "role": "original_reporting",
        "source_type": "newspaper",
        "domain": None,
        "evidence_excerpt": "NYT podał nowe informacje.",
        "confidence": 95,
    }
    text = 'Dziennik "New York Times" ujawnił nowe informacje. NYT podał nowe informacje.'

    with patch("library.information_provenance._get_or_create_source",
               side_effect=[publisher, nyt, nyt]), \
            patch("library.information_provenance.extract_information_sources",
                  return_value=[llm_candidate]):
        refresh_document_information_sources(session, doc, text, "model")

    links = [call.args[0] for call in session.add.call_args_list
             if isinstance(call.args[0], DocumentInformationSource)]
    assert [(link.source_id, link.role) for link in links] == [
        (1, "publisher"),
        (2, "original_reporting"),
    ]


def test_refresh_rule_based_sources_persists_republication_link():
    session = MagicMock()
    doc = SimpleNamespace(id=9394, url="https://wydarzenia.interia.pl/test.html", title="Tytuł")
    economist = SimpleNamespace(id=3, canonical_name="The Economist")
    item = {
        "canonical_name": "The Economist",
        "raw_mention": "The Economist",
        "role": "republication",
        "source_type": "newspaper",
        "domain": None,
        "evidence_excerpt": "Brytyjski \"The Economist\", z którego pochodzi poniższy artykuł...",
        "confidence": 100,
    }

    with patch("library.information_provenance._get_or_create_source", return_value=economist):
        result = refresh_rule_based_sources(session, doc, [item])

    links = [call.args[0] for call in session.add.call_args_list
             if isinstance(call.args[0], DocumentInformationSource)]
    assert [(link.source_id, link.role, link.extraction_method) for link in links] == [
        (3, "republication", "rule"),
    ]
    assert result["sources"] == [("The Economist", "republication")]


def test_audit_removals_creates_immutable_snapshot():
    from library.relationship_audit import audit_removals

    session = MagicMock()
    row = SimpleNamespace(id=41, role="cited")
    audit_removals(session, 9391, "information_source", "llm_refresh", [row],
                   lambda item: {"role": item.role})

    audit = session.add.call_args.args[0]
    assert isinstance(audit, DocumentRelationshipRemoval)
    assert audit.document_id == 9391
    assert audit.original_row_id == 41
    assert audit.snapshot == {"role": "cited"}
    assert audit.removal_reason == "llm_refresh"


def test_known_reporting_rules_detect_afp_and_france24_from_podaja_attribution():
    text = "EDF poinformował o awarii - podają France24 oraz agencja AFP."
    found = extract_known_reporting_sources(text)

    assert {(item["canonical_name"], item["role"]) for item in found} == {
        ("AFP", "original_reporting"), ("France24", "original_reporting"),
    }


@pytest.mark.parametrize("text", [
    "Jak ustaliła NRK, policja zamierzała zachować raporty.",
    "Jak nieoficjalnie ustalili dziennikarze NRK, raporty zniknęły.",
    "Według ustaleń norweskiej telewizji publicznej NRK raporty zniknęły.",
    "Jak podaje NRK, policja usunęła zapisy. Jak ustaliła NRK, raporty zniknęły.",
])
def test_own_findings_are_original_reporting(text):
    [source] = extract_ner_cited_sources(text, ["NRK"])
    assert source["role"] == "original_reporting"
    assert "ustal" in source["evidence_excerpt"]


@pytest.mark.parametrize("text", [
    "Jak podaje NRK, policja usunęła zapisy.",
    "Według ustaleń Reutersa sprawę opisała NRK. Jak podaje NRK, trwa kontrola.",
])
def test_plain_attribution_stays_cited(text):
    [source] = extract_ner_cited_sources(text, ["NRK"])
    assert source["role"] == "cited"


@pytest.mark.parametrize("text", [
    'Jak ujawnia "The Telegraph", Chiny połączyły siły z rosyjskim szpiegiem.',
    'Gazeta "The Telegraph" ujawnia wspólną operację Pekinu i Moskwy.',
    'Z wiadomości tekstowych, ujawnionych przez "The Telegraph", wynika wiele.',
    'Z informacji zebranych przez "The Telegraph" wynika, że omawiał on plany.',
    'Dokumenty zebrane przez "The Telegraph" ujawniają również tajne plany.',
    'Rusew był celem śledztwa przeprowadzonego przez „The Telegraph”.',
    '"The Telegraph" ujawnił plan.',
])
def test_document_11365_media_findings_are_original_reporting(text):
    found = extract_ner_cited_sources(text, [{"text": "The Telegraph", "organization_id": 842, "is_media": True}])

    assert [(item["role"], item["evidence_excerpt"]) for item in found] == [("original_reporting", text)]


@pytest.mark.parametrize("text", [
    "Policja ustala okoliczności zdarzenia.",
    "Dokumenty zebrane przez policję trafiły do sądu.",
    "Śledztwo przeprowadzone przez policję trwało rok.",
])
def test_media_patterns_do_not_apply_to_other_organizations(text):
    assert extract_ner_cited_sources(text, [{"text": "Policja", "variants": ["policję"], "organization_id": 1}]) == []


def test_media_noun_marks_an_untyped_outlet():
    found = extract_ner_cited_sources('Jak ujawnia dziennik "Bild", plan istnieje.', ["Bild"])

    assert [item["role"] for item in found] == ["original_reporting"]


def test_bare_media_mention_is_still_not_a_source():
    organizations = [{"text": "The Telegraph", "organization_id": 842, "is_media": True}]

    assert extract_ner_cited_sources('Gazecie "The Telegraph" nie udało się skontaktować.', organizations) == []


@pytest.mark.parametrize("text", [
    'Śledztwa przeprowadzonego przez "The Telegraph" i Axel Springer Global Reporters Network trwały rok.',
    'Dokumenty zebrane przez "The Telegraph", "Bild" oraz Axel Springer Global Reporters Network.',
    '"The Telegraph" i Axel Springer Global Reporters Network ujawniły plan.',
])
def test_document_11365_co_outlets_share_the_attribution(text):
    organizations = [
        {"text": "The Telegraph", "organization_id": 842, "is_media": True},
        {"text": "Bild", "organization_id": 1, "is_media": True},
        {"text": "Axel Springer Global Reporters Network", "organization_id": 3034},
    ]

    found = {item["canonical_name"]: item["role"] for item in extract_ner_cited_sources(text, organizations)}

    assert found["The Telegraph"] == "original_reporting"
    assert found["Axel Springer Global Reporters Network"] == "original_reporting"


@pytest.mark.parametrize("text", [
    'Jak ujawnia "The Telegraph", Siemens zaprzecza.',
    'Policja i Siemens ustalili szczegóły śledztwa przeprowadzonego przez policję.',
    'Rzecznik "The Telegraph" i Siemens spotkali się w Londynie.',
])
def test_a_neighbour_of_an_outlet_is_not_a_source_without_attribution(text):
    organizations = [
        {"text": "The Telegraph", "organization_id": 842, "is_media": True},
        {"text": "Siemens", "organization_id": 2},
    ]

    assert "Siemens" not in {item["canonical_name"] for item in extract_ner_cited_sources(text, organizations)}

