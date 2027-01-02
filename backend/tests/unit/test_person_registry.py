"""Unit tests for library/person_registry.py — person mention resolution pipeline."""

from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("requests")

from library.db.models import DocumentEntity, DocumentPerson, Person, PersonAlias  # noqa: E402
from library.person_registry import (  # noqa: E402
    CONFIDENCE_ALIAS,
    CONFIDENCE_MANUAL_CONFIRMED,
    CONFIDENCE_MANUAL_REVIEW,
    CONFIDENCE_WIKIDATA,
    approve_review_link,
    find_document_person,
    is_surname_mention,
    label_matches_mention,
    matches_person_name,
    merge_entities_of_same_person,
    merge_review_link,
    person_link_for_mention,
    reject_review_link,
    resolve_document_persons,
)


TUSK_CANDIDATES = [
    {"qid": "Q946", "label": "Donald Tusk", "description": "polski polityk, premier"},
    {"qid": "Q17278182", "label": "Donald Tusk", "description": "ojciec Donalda Tuska"},
]


def _entity(text):
    ent = MagicMock(spec=DocumentEntity)
    ent.entity_text = text
    ent.entity_type = "persName"
    return ent


def _doc(doc_id=42, title="Tytuł"):
    doc = MagicMock()
    doc.id = doc_id
    doc.title = title
    return doc


def _session(entities):
    session = MagicMock()
    session.query.return_value.filter.return_value.all.return_value = entities
    # SELECTy (alias/fuzzy/qid/link) domyślnie nic nie znajdują
    session.execute.return_value.scalars.return_value.first.return_value = None
    return session


class TestPersonContextGuard:
    @pytest.mark.parametrize("date_source", ["published", "ingested", "missing"])
    def test_document_date_passed_to_llm(self, date_source):
        from datetime import date, datetime
        from types import SimpleNamespace

        doc = SimpleNamespace(id=42, title="Tytuł")
        if date_source != "missing":
            doc.published_on = date(2026, 12, 1) if date_source == "published" else None
            doc.ingested_at = datetime(2026, 12, 9, 12, 0)
        expected = {"published": date(2026, 12, 1), "ingested": date(2026, 12, 9), "missing": None}
        with patch("library.wikidata_client.search_persons", return_value=TUSK_CANDIDATES), \
                patch("library.article_tagging.confirm_person_with_llm", return_value=None) as llm:
            resolve_document_persons(_session([_entity("Donald Tusk")]), doc, "tekst")
        llm.assert_called_once()
        assert llm.call_args.args == ("tekst", "Tytuł", "Donald Tusk", TUSK_CANDIDATES)
        assert llm.call_args.kwargs["reference_date"] == expected[date_source]

    @pytest.mark.parametrize("mention,label,expected", [
        ("John Tun", "John Alexander Hammerton", False),
        ("John Tun", "John Thune", False),  # Tun is not a prefix of Thune.
        ("Elon muskiem", "Elon Musk", True),
        ("Macrona", "Emmanuel Macron", True),
        ("Lepen", "Marine Le Pen", True),
        ("Le Pen", "Marine Le Pen", True),
        ("demokratas", "Žemaitė", False),
    ])
    def test_surname_required(self, mention, label, expected):
        # Doc #11287: "Lider większości w senacie John Tun z Dakoty Południowej
        # również zasygnalizował gotowość do negocjacji w tej sprawie."
        assert label_matches_mention(mention, label) is expected

    def test_hammerton_pick_does_not_create_link_or_alias(self):
        session = _session([_entity("John Tun")])
        candidates = [{"qid": "Q6218580", "label": "John Alexander Hammerton", "description": "dziennikarz"}]
        with patch("library.wikidata_client.search_persons", return_value=candidates), \
                patch("library.article_tagging.confirm_person_with_llm", return_value="Q6218580") as llm:
            result = resolve_document_persons(session, _doc(), "Lider większości w senacie John Tun")
        llm.assert_called_once()
        assert result["linked"] == [("John Tun", "John Tun", CONFIDENCE_MANUAL_REVIEW)]
        added = [call.args[0] for call in session.add.call_args_list]
        assert all(p.wikidata_qid != "Q6218580" for p in added if isinstance(p, Person))
        assert not any(isinstance(p, PersonAlias) and p.alias == "John Tun" for p in added)


class TestLabelMatchesMention:
    @pytest.mark.parametrize("mention,label", [
        ("Lepen", "Marine Le Pen"),
        ("Macrona", "Emmanuel Macron"),
        ("Trump", "Donald Trump"),
        ("Erdogan", "Recep Tayyip Erdoğan"),
        ("Donald Tusk", "Donald Tusk"),
    ])
    def test_accepts_name_consistent_picks(self, mention, label):
        assert label_matches_mention(mention, label) is True

    @pytest.mark.parametrize("mention,label", [
        # Realne błędne dopasowania z E2E 2026-07-10 (doc 9216)
        ("demokratas", "Žemaitė"),
        ("Talibanu", "Abdul Ghani Beradar"),
        ("Taliban", "Dadullah"),
    ])
    def test_rejects_unrelated_names(self, mention, label):
        assert label_matches_mention(mention, label) is False


def _review_link(link_id=100, doc_id=42, person_id=7, raw_mention="Jimmy Ruston"):
    link = MagicMock(spec=DocumentPerson)
    link.id = link_id
    link.document_id = doc_id
    link.person_id = person_id
    link.raw_mention = raw_mention
    link.confidence = CONFIDENCE_MANUAL_REVIEW
    return link


def _person(person_id=7, name="Jimmy Rushton", aliases=()):
    person = MagicMock(spec=Person)
    person.id = person_id
    person.canonical_name = name
    alias_rows = []
    for a in aliases:
        row = MagicMock(spec=PersonAlias)
        row.alias = a
        alias_rows.append(row)
    person.aliases = alias_rows
    return person


class TestIsSurnameMention:
    def test_surname_of_multiword_label(self):
        assert is_surname_mention("Tusk", "Donald Tusk")
        assert is_surname_mention("Tuska", "Donald Tusk")
        assert is_surname_mention("Lepen", "Marine Le Pen")

    def test_given_name_or_single_word_label_rejected(self):
        assert not is_surname_mention("Ewa", "Ewa Kopacz")
        assert not is_surname_mention("Ewa", "Ewa")
        assert not is_surname_mention("Ew", "Donald Ew")


class TestMatchesPersonName:
    @pytest.mark.parametrize("mention,label", [
        ("Musk", "Elon Musk"),
        ("Muska", "Elon Musk"),
        ("Elon muskiem", "Elon Musk"),          # doc 11239: lemat z małą literą
        ("Elona Muska", "Elon Musk"),
        ("Zabdyr-Jamróz", "Michał Zabdyr-Jamróz"),
        ("Zabdyra-Jamroza", "Michał Zabdyr-Jamróz"),   # odmiana + bez polskich znaków
        ("Jamroza", "Michał Zabdyr-Jamróz"),
        ("Kowalskiego", "Jan Kowalski"),
    ])
    def test_accepts_forms_of_the_name(self, mention, label):
        assert matches_person_name(mention, label) is True

    @pytest.mark.parametrize("mention,label", [
        ("Ewa", "Ewa Kopacz"),                   # samo imię nikogo nie identyfikuje
        ("Elon", "Elon Musk"),
        ("Nowak", "Jan Nowakowski"),             # inne nazwisko, nie odmiana
        ("Ivanka Trump", "Donald Trump"),
        ("Donald Trump Jr.", "Donald Trump"),    # wzmianka dłuższa niż etykieta
        ("Ab", "Jan Ab"),
    ])
    def test_rejects_other_people(self, mention, label):
        assert matches_person_name(mention, label) is False


class TestFindDocumentPerson:
    @pytest.mark.parametrize("mention", ["Sigmund", "Sigmunda", "Ulrich Sigmunda"])
    def test_multiword_alias_matches_surname_and_inflection(self, mention):
        person = Person(id=1, canonical_name="Ulrich Siegmund", aliases=[PersonAlias(alias="Ulrich Sigmund")])
        assert find_document_person(mention, [person]) is person
        assert find_document_person("Ulrich", [person]) is None
        other = Person(id=2, canonical_name="Stanislav Siegmund",
                       aliases=[PersonAlias(alias="Stanislav Sigmund")])
        assert find_document_person("Sigmunda", [person, other]) is None

    def test_exact_alias_and_ambiguity(self):
        person = Person(id=1, canonical_name="Andrij Osipow", aliases=[PersonAlias(alias="Kryminał")])
        other = Person(id=2, canonical_name="Jan Nowak", aliases=[PersonAlias(alias="Kryminał")])
        assert find_document_person("KRYMINAŁ", [person]) is person
        assert find_document_person("Kryminal", [person]) is None
        assert find_document_person("Kryminałowi", [person]) is None
        assert find_document_person("Kryminał", [person, other]) is None

    def test_unique_match(self):
        musk = _person(person_id=1, name="Elon Musk")
        trump = _person(person_id=2, name="Donald Trump")
        assert find_document_person("Muska", [musk, trump]) is musk

    def test_ambiguous_surname_returns_none(self):
        donald = _person(person_id=2, name="Donald Trump")
        ivanka = _person(person_id=3, name="Ivanka Trump")
        assert find_document_person("Trump", [donald, ivanka]) is None

    def test_same_person_listed_twice_is_not_ambiguous(self):
        musk = _person(person_id=1, name="Elon Musk")
        assert find_document_person("Musk", [musk, musk]) is musk

    def test_no_match(self):
        assert find_document_person("Tusk", [_person(person_id=1, name="Elon Musk")]) is None


class TestPersonLinkForMention:
    @pytest.mark.parametrize("mention", ["Sigmund", "Sigmunda", "Ulrich Sigmunda"])
    def test_multiword_alias_matches_text_and_variants(self, mention):
        link = {**self._link(1, "Ulrich Siegmund"), "aliases": ["Ulrich Sigmund"]}
        assert person_link_for_mention(mention, [], [link]) is link
        assert person_link_for_mention("unknown", [mention], [link]) is link
        assert person_link_for_mention("Ulrich", [], [link]) is None
        other = {**self._link(2, "Stanislav Siegmund"), "aliases": ["Stanislav Sigmund"]}
        assert person_link_for_mention("Sigmunda", [], [link, other]) is None

    def test_document_links_include_alias_texts(self):
        from library.person_registry import get_document_persons

        person = Person(id=1, canonical_name="Andrij Osipow", aliases=[PersonAlias(alias="Kryminał")])
        link = DocumentPerson(id=1, document_id=42, person_id=1, person=person,
                              raw_mention="Andrij Osipow", confidence=CONFIDENCE_ALIAS)
        session = MagicMock()
        session.query.return_value.filter.return_value.all.return_value = [link]
        assert get_document_persons(session, 42)[0]["aliases"] == ["Kryminał"]

    @pytest.mark.parametrize("short_description", [None, " ", "Krótki opis."])
    def test_document_links_use_an_excerpt_when_the_short_description_is_empty(self, short_description):
        from library.person_registry import get_document_persons

        person = Person(id=1, canonical_name="Anna Nowak", description=short_description,
                        long_description="Zapisany opis.\n\n" + "Dalsza część opisu. " * 60)
        link = DocumentPerson(id=1, document_id=42, person_id=1, person=person,
                              raw_mention="Anna Nowak", confidence=CONFIDENCE_ALIAS)
        session = MagicMock()
        session.query.return_value.filter.return_value.all.return_value = [link]

        result = get_document_persons(session, 42)[0]
        assert result["description"] == short_description
        excerpt = result["long_description_excerpt"]
        if short_description and short_description.strip():
            assert excerpt is None
        else:
            assert excerpt.startswith("Zapisany opis. Dalsza część opisu.")
            assert excerpt.endswith("…")
            assert len(excerpt) <= 500

    def test_aliases(self):
        link = {**self._link(1, "Andrij Osipow"), "aliases": ["Kryminał"]}
        assert person_link_for_mention("KRYMINAŁ", [], [link]) is link
        assert person_link_for_mention("Kryminałowi", [], [link]) is None
        assert person_link_for_mention("unknown", ["Kryminał"], [link]) is link
        other = {**self._link(2, "Jan Nowak"), "aliases": ["Kryminał"]}
        assert person_link_for_mention("Kryminał", [], [link, other]) is None

    @staticmethod
    def _link(person_id, name):
        return {"link_id": person_id * 10, "person_id": person_id, "canonical_name": name,
                "raw_mention": name, "description": None, "wikidata_qid": None, "confidence": "alias_matched"}

    def test_other_form_of_linked_person_gets_its_link(self):
        links = [self._link(106, "Elon Musk"), self._link(1354, "Michał Zabdyr-Jamróz")]
        assert person_link_for_mention("Musk", ["Musk"], links)["person_id"] == 106
        assert person_link_for_mention("Zabdyra-Jamroza", [], links)["person_id"] == 1354

    def test_variant_is_tried_when_the_text_does_not_match(self):
        links = [self._link(106, "Elon Musk")]
        assert person_link_for_mention("Elon", ["Elonem Muskiem"], links)["person_id"] == 106

    def test_ambiguous_or_unknown_mention_has_no_link(self):
        links = [self._link(2, "Donald Trump"), self._link(3, "Ivanka Trump")]
        assert person_link_for_mention("Trump", [], links) is None
        assert person_link_for_mention("Hornet", [], links) is None


class TestMergeEntitiesOfSamePerson:
    def test_pseudonym_folds_into_full_name(self):
        full = self._row("Andrij Osipow", 2)
        nickname = self._row("Kryminał", 3)
        link = {**self._link(1, "Andrij Osipow", "Andrij Osipow"), "aliases": ["Kryminał"]}
        merged, deleted = self._run([full, nickname], [link])
        assert merged == [("Kryminał", "Andrij Osipow")]
        assert deleted == [nickname]
        assert full.mention_count == 5
        assert "Kryminał" in full.variants

    @staticmethod
    def _row(text, count=1, variants=(), source="ner"):
        from types import SimpleNamespace
        return SimpleNamespace(entity_type="persName", entity_text=text, mention_count=count, variants=list(variants),
                               source=source, geocode_id=None, scoped_mentions=None)

    @staticmethod
    def _link(person_id, canonical, raw_mention):
        return {"link_id": person_id * 10, "person_id": person_id, "canonical_name": canonical,
                "raw_mention": raw_mention, "description": None, "wikidata_qid": None,
                "confidence": "alias_matched"}

    def _run(self, rows, links):
        session = MagicMock()
        session.query.return_value.filter.return_value.all.return_value = rows
        with patch("library.person_registry.get_document_persons", return_value=links):
            merged = merge_entities_of_same_person(session, 11239)
        deleted = [c.args[0] for c in session.delete.call_args_list]
        return merged, deleted

    def test_forms_of_one_person_fold_into_the_canonical_row(self):
        full = self._row("Michał Zabdyr-Jamróz", 4, ["Michał Zabdyr-Jamróz"])
        short = self._row("Zabdyr-Jamróz", 2, ["Zabdyr-Jamróz"])
        genitive = self._row("Zabdyra-Jamroza", 1, ["Zabdyra-Jamroza"])
        merged, deleted = self._run(
            [short, full, genitive], [self._link(1354, "Michał Zabdyr-Jamróz", "Michał Zabdyr-Jamróz")])

        assert deleted == [short, genitive]
        assert full.mention_count == 7
        assert set(full.variants) >= {"Zabdyr-Jamróz", "Zabdyra-Jamroza"}
        assert sorted(merged) == [("Zabdyr-Jamróz", "Michał Zabdyr-Jamróz"),
                                  ("Zabdyra-Jamroza", "Michał Zabdyr-Jamróz")]

    def test_survivor_is_renamed_to_canonical_when_no_row_has_that_name(self):
        """„Elon muskiem” / „Elona Muska” / „Musk” → jeden chip „Elon Musk”."""
        a = self._row("Elon muskiem", 1, ["Elonem Muskiem"])
        b = self._row("Elona Muska", 1, ["Elona Muska"])
        c = self._row("Musk", 1, ["Musk"])
        merged, deleted = self._run([a, b, c], [self._link(106, "Elon Musk", "Elon muskiem")])

        assert a.entity_text == "Elon Musk"
        assert a.mention_count == 3
        assert {"Elon muskiem", "Elona Muska", "Musk", "Elonem Muskiem"} <= set(a.variants)
        assert deleted == [b, c]

    def test_ambiguous_surname_is_left_alone(self):
        donald = self._row("Donald Trump")
        ivanka = self._row("Ivanka Trump")
        bare = self._row("Trump", 4)
        merged, deleted = self._run(
            [donald, ivanka, bare],
            [self._link(49, "Donald Trump", "Donald Trump"), self._link(648, "Ivanka Trump", "Ivanka Trump")])

        assert merged == [] and deleted == []
        assert bare.mention_count == 4

    def test_manual_rows_are_not_folded_away_and_one_row_per_person_is_a_noop(self):
        full = self._row("Peter Thiel", 2)
        manual = self._row("Thiel", 1, source="manual")
        merged, deleted = self._run([full, manual], [self._link(1356, "Peter Thiel", "Peter Thiel")])
        assert deleted == [] and merged == []

        merged, deleted = self._run([self._row("Nick Land")], [self._link(1355, "Nick Land", "Nick Land")])
        assert merged == [] and deleted == []

    def test_row_spelled_like_the_canonical_name_wins_even_with_fewer_mentions(self):
        inflected = self._row("Elon muskiem", 5)
        exact = self._row("Elon Musk", 1)
        merged, deleted = self._run([inflected, exact], [self._link(106, "Elon Musk", "Elon Musk")])

        assert deleted == [inflected]
        assert exact.entity_text == "Elon Musk" and exact.mention_count == 6


class TestApproveReviewLink:
    def test_sets_manual_confirmed(self):
        link = _review_link()
        result = approve_review_link(MagicMock(), link)

        assert link.confidence == CONFIDENCE_MANUAL_CONFIRMED
        assert result == {"action": "approve", "link_id": 100, "person_id": 7}


class TestRejectReviewLink:
    def test_deletes_link_and_orphaned_person(self):
        link = _review_link()
        person = _person()
        session = MagicMock()
        session.scalar.return_value = None  # no global relations / no remaining links
        session.execute.return_value.scalar.return_value = 0  # no remaining links
        session.get.return_value = person

        result = reject_review_link(session, link)

        assert result["person_deleted"] is True
        deleted = [c.args[0] for c in session.delete.call_args_list]
        assert deleted == [link, person]

    def test_keeps_person_with_other_links(self):
        link = _review_link()
        session = MagicMock()
        session.scalar.return_value = None  # no global relations / no remaining links
        session.execute.return_value.scalar.return_value = 2  # person still linked elsewhere

        result = reject_review_link(session, link)

        assert result["person_deleted"] is False
        deleted = [c.args[0] for c in session.delete.call_args_list]
        assert deleted == [link]


class TestMergeReviewLink:
    def test_repoints_link_and_adds_aliases(self):
        link = _review_link(raw_mention="Jimmy Ruston", person_id=7)
        source = _person(person_id=7, name="Jimmy Ruston (source)")
        target = _person(person_id=9, name="Jimmy Rushton")
        session = MagicMock()
        session.scalar.return_value = None  # no global relations / no remaining links
        session.get.side_effect = lambda model, pid: {7: source}.get(pid)
        # duplicate-link check -> None, orphan check -> 0 remaining
        session.execute.return_value.scalars.return_value.first.return_value = None
        session.execute.return_value.scalar.return_value = 0

        with patch("library.person_registry._add_alias") as mock_alias:
            result = merge_review_link(session, link, target)

        assert link.person_id == 9
        assert link.confidence == CONFIDENCE_MANUAL_CONFIRMED
        assert result["person_deleted"] is True
        assert result["link_dropped_as_duplicate"] is False
        added_aliases = {c.args[2] for c in mock_alias.call_args_list}
        assert added_aliases == {"Jimmy Ruston", "Jimmy Ruston (source)"}

    def test_duplicate_target_link_drops_reviewed_link(self):
        link = _review_link(person_id=7)
        target = _person(person_id=9)
        existing = MagicMock(spec=DocumentPerson)
        session = MagicMock()
        session.scalar.return_value = None  # no global relations / no remaining links
        session.get.side_effect = lambda model, pid: {7: _person(person_id=7)}.get(pid)
        session.execute.return_value.scalars.return_value.first.return_value = existing
        session.execute.return_value.scalar.return_value = 1  # source still linked elsewhere

        with patch("library.person_registry._add_alias"):
            result = merge_review_link(session, link, target)

        assert result["link_dropped_as_duplicate"] is True
        assert result["person_deleted"] is False
        assert link.person_id == 7  # untouched — the link itself was deleted
        deleted = [c.args[0] for c in session.delete.call_args_list]
        assert deleted == [link]

    def test_merge_into_same_person_rejected(self):
        link = _review_link(person_id=9)
        target = _person(person_id=9)

        with pytest.raises(ValueError):
            merge_review_link(MagicMock(), link, target)


class TestResolveDocumentPersons:
    @pytest.mark.parametrize("mention", ["Sigmund", "Sigmunda"])
    def test_alias_surname_resolves_without_network(self, mention):
        person = Person(id=1, canonical_name="Ulrich Siegmund", aliases=[PersonAlias(alias="Ulrich Sigmund")])
        session = _session([_entity(mention)])
        self._with_document_people(session, [person])
        with patch("library.wikidata_client.search_persons", return_value=[]) as wd, \
                patch("library.article_tagging.confirm_person_with_llm") as llm:
            result = resolve_document_persons(session, _doc(doc_id=11326), "Ulrich Sigmund. Sigmunda.")
        wd.assert_not_called()
        llm.assert_not_called()
        assert result["linked"] == [(mention, "Ulrich Siegmund", CONFIDENCE_ALIAS)]
        links = [c.args[0] for c in session.add.call_args_list if isinstance(c.args[0], DocumentPerson)]
        assert [(link.person_id, link.raw_mention) for link in links] == [(1, mention)]

    @pytest.mark.parametrize("explicit", [True, False])
    def test_pseudonym_resolves_without_network(self, explicit):
        person = Person(id=1, canonical_name="Andrij Osipow",
                        aliases=[] if explicit else [PersonAlias(alias="Kryminał")])
        session = _session([_entity("Kryminał")])
        self._with_document_people(session, [person])
        text = 'Andrija Osipowa, ps. „Kryminał”' if explicit else "Andrij Osipow. Kryminał wrócił."
        with patch("library.wikidata_client.search_persons") as wd, \
                patch("library.article_tagging.confirm_person_with_llm") as llm:
            result = resolve_document_persons(session, _doc(), text, only_names=["Kryminał"])
        wd.assert_not_called()
        llm.assert_not_called()
        assert result["linked"] == [("Kryminał", "Andrij Osipow", CONFIDENCE_ALIAS)]
        assert [a.alias for a in person.aliases] == ["Kryminał"]
        if explicit:
            assert any(isinstance(c.args[0], PersonAlias) for c in session.add.call_args_list)

    def test_pseudonym_after_a_capitalized_sentence_initial_word(self):
        """„Zginął Andrija Osipowa, ps. „Kryminał””: the detector's name starts with the verb, the person still resolves."""
        person = Person(id=1, canonical_name="Andrij Osipow", aliases=[])
        session = _session([_entity("Kryminał")])
        self._with_document_people(session, [person])
        with patch("library.wikidata_client.search_persons") as wd:
            result = resolve_document_persons(session, _doc(), 'Zginął Andrija Osipowa, ps. „Kryminał”',
                                              only_names=["Kryminał"])
        wd.assert_not_called()
        assert result["linked"] == [("Kryminał", "Andrij Osipow", CONFIDENCE_ALIAS)]

    def test_pseudonym_without_document_person_falls_back(self):
        session = _session([_entity("Kryminał")])
        self._with_document_people(session, [])
        with patch("library.wikidata_client.search_persons", return_value=[]) as wd:
            result = resolve_document_persons(session, _doc(), 'Andrij Osipow ps. "Kryminał"',
                                              only_names=["Kryminał"])
        wd.assert_called_once_with("Kryminał")
        assert result["skipped"] == ["Kryminał"]

    def test_detector_failure_falls_back(self):
        session = _session([_entity("Kryminał")])
        self._with_document_people(session, [])
        with patch("library.pseudonym_detector.detect_pseudonyms", side_effect=RuntimeError), \
                patch("library.wikidata_client.search_persons", return_value=[]) as wd:
            result = resolve_document_persons(session, _doc(), "text", only_names=["Kryminał"])
        wd.assert_called_once_with("Kryminał")
        assert result["skipped"] == ["Kryminał"]

    @staticmethod
    def _with_document_people(session, people):
        """Osoby już powiązane z dokumentem (zapytanie session.query(Person).join(...).filter(...).all())."""
        session.query.return_value.join.return_value.filter.return_value.all.return_value = people

    def test_surname_resolves_to_person_already_linked_to_document(self):
        """Doc 11239: "Musk" ma trafić do Elona Muska z tego samego dokumentu, bez Wikidaty i LLM."""
        musk = _person(person_id=106, name="Elon Musk")
        session = _session([_entity("Musk")])
        self._with_document_people(session, [musk])

        with patch("library.wikidata_client.search_persons") as mock_wd, \
                patch("library.article_tagging.confirm_person_with_llm") as mock_llm:
            result = resolve_document_persons(session, _doc(), "tekst")

        mock_wd.assert_not_called()
        mock_llm.assert_not_called()
        assert result["linked"] == [("Musk", "Elon Musk", CONFIDENCE_ALIAS)]
        links = [c.args[0] for c in session.add.call_args_list if isinstance(c.args[0], DocumentPerson)]
        assert [(link.person_id, link.raw_mention) for link in links] == [(106, "Musk")]

    def test_hyphenated_inflected_surname_resolves_to_full_name(self):
        zabdyr = _person(person_id=1354, name="Michał Zabdyr-Jamróz")
        session = _session([_entity("Zabdyra-Jamroza"), _entity("Zabdyr-Jamróz")])
        self._with_document_people(session, [zabdyr])

        with patch("library.wikidata_client.search_persons") as mock_wd:
            result = resolve_document_persons(session, _doc(), "tekst")

        mock_wd.assert_not_called()
        assert {r[1] for r in result["linked"]} == {"Michał Zabdyr-Jamróz"}
        assert len(result["linked"]) == 2

    def test_inflected_two_word_mention_resolves_to_known_person(self):
        """Lemat „Elon muskiem” (z małą literą) to ta sama osoba co „Elon Musk”."""
        musk = _person(person_id=106, name="Elon Musk")
        session = _session([_entity("Elon muskiem")])
        self._with_document_people(session, [musk])

        with patch("library.wikidata_client.search_persons") as mock_wd:
            result = resolve_document_persons(session, _doc(), "tekst")

        mock_wd.assert_not_called()
        assert result["linked"] == [("Elon muskiem", "Elon Musk", CONFIDENCE_ALIAS)]

    def test_ambiguous_surname_falls_back_to_wikidata(self):
        donald = _person(person_id=2, name="Donald Trump")
        ivanka = _person(person_id=3, name="Ivanka Trump")
        session = _session([_entity("Trump")])
        self._with_document_people(session, [donald, ivanka])

        with patch("library.wikidata_client.search_persons", return_value=[]) as mock_wd:
            result = resolve_document_persons(session, _doc(), "tekst")

        mock_wd.assert_called_once_with("Trump")
        assert result["skipped"] == ["Trump"]

    def test_full_names_are_resolved_before_bare_surnames(self):
        """Kolejność wzmianek w bazie nie ma znaczenia: „Musk” przed „Elon Musk” też się łączy."""
        session = _session([_entity("Musk"), _entity("Elon Musk")])
        self._with_document_people(session, [])
        candidates = [{"qid": "Q317521", "label": "Elon Musk", "description": "przedsiębiorca"}]

        with patch("library.wikidata_client.search_persons", return_value=candidates) as mock_wd, \
                patch("library.article_tagging.confirm_person_with_llm", return_value="Q317521") as mock_llm:
            result = resolve_document_persons(session, _doc(), "tekst")

        assert mock_wd.call_count == 1  # tylko pełne imię i nazwisko pyta Wikidatę
        mock_llm.assert_called_once()
        assert result["linked"] == [
            ("Elon Musk", "Elon Musk", CONFIDENCE_WIKIDATA),
            ("Musk", "Elon Musk", CONFIDENCE_ALIAS),
        ]
        created = [c.args[0] for c in session.add.call_args_list if isinstance(c.args[0], Person)]
        assert len(created) == 1

    def test_wikidata_match_creates_person_and_link(self):
        session = _session([_entity("Donald Tusk")])
        with patch("library.wikidata_client.search_persons", return_value=TUSK_CANDIDATES):
            with patch("library.article_tagging.confirm_person_with_llm", return_value="Q946") as mock_llm:
                result = resolve_document_persons(session, _doc(), "artykuł o premierze")

        assert result["linked"] == [("Donald Tusk", "Donald Tusk", CONFIDENCE_WIKIDATA)]
        created = [c.args[0] for c in session.add.call_args_list if isinstance(c.args[0], Person)]
        assert len(created) == 1
        assert created[0].wikidata_qid == "Q946"
        assert created[0].description == "polski polityk, premier"
        mock_llm.assert_called_once()

    def test_existing_alias_short_circuits_wikidata(self):
        person = MagicMock(spec=Person)
        person.id = 7
        person.canonical_name = "Donald Tusk"
        person.aliases = []
        session = _session([_entity("Donald Tusk")])
        # 1. wywołanie execute: dopasowanie canonical_name; kolejne (link-check) -> None
        first = MagicMock()
        first.scalars.return_value.first.return_value = person
        rest = MagicMock()
        rest.scalars.return_value.first.return_value = None
        session.execute.side_effect = [first, rest]

        with patch("library.wikidata_client.search_persons") as mock_wd:
            result = resolve_document_persons(session, _doc(), "tekst")

        mock_wd.assert_not_called()
        assert result["linked"] == [("Donald Tusk", "Donald Tusk", CONFIDENCE_ALIAS)]

    def test_bare_surname_uses_context_instead_of_ambiguous_alias(self):
        existing = _person(person_id=7, name="Donald Trump")
        existing.wikidata_qid = "Q22686"
        existing.description = "prezydent Stanów Zjednoczonych"
        candidates = [
            {"qid": "Q22686", "label": "Donald Trump", "description": "prezydent Stanów Zjednoczonych"},
            {"qid": "Q3713655", "label": "Donald Trump Jr.", "description": "amerykański przedsiębiorca"},
        ]
        session = _session([_entity("Trump")])
        qid_result = MagicMock()
        qid_result.scalars.return_value.first.return_value = existing
        link_result = MagicMock()
        link_result.scalars.return_value.first.return_value = None
        session.execute.side_effect = [qid_result, link_result]

        with patch("library.person_registry.find_by_alias") as mock_alias, \
                patch("library.person_registry._add_alias"), \
                patch("library.wikidata_client.search_persons", return_value=candidates), \
                patch("library.article_tagging.confirm_person_with_llm", return_value="Q22686") as mock_llm:
            result = resolve_document_persons(session, _doc(title="Trump przemawia jako prezydent"), "prezydent Trump")

        mock_alias.assert_not_called()
        mock_llm.assert_called_once()
        assert result["linked"] == [("Trump", "Donald Trump", CONFIDENCE_WIKIDATA)]

    def test_wikidata_pick_enriches_existing_local_person_without_qid(self):
        existing = _person(person_id=7, name="Donald Trump")
        existing.wikidata_qid = None
        existing.description = None
        candidates = [
            {"qid": "Q22686", "label": "Donald Trump", "description": "prezydent Stanów Zjednoczonych"},
        ]
        session = _session([_entity("Trump")])

        with patch("library.person_registry.find_by_alias", return_value=existing) as mock_alias, \
                patch("library.person_registry._add_alias"), \
                patch("library.wikidata_client.search_persons", return_value=candidates), \
                patch("library.article_tagging.confirm_person_with_llm", return_value="Q22686"):
            result = resolve_document_persons(session, _doc(), "prezydent Trump")

        mock_alias.assert_called_once_with(session, "Donald Trump")
        assert existing.wikidata_qid == "Q22686"
        assert existing.description == "prezydent Stanów Zjednoczonych"
        assert result["linked"] == [("Trump", "Donald Trump", CONFIDENCE_WIKIDATA)]
        created = [c.args[0] for c in session.add.call_args_list if isinstance(c.args[0], Person)]
        assert created == []

    def test_single_word_without_wikidata_human_is_skipped(self):
        session = _session([_entity("Starlinek")])
        with patch("library.wikidata_client.search_persons", return_value=[]):
            result = resolve_document_persons(session, _doc(), "tekst")

        assert result["skipped"] == ["Starlinek"]
        assert result["linked"] == []
        created = [c.args[0] for c in session.add.call_args_list if isinstance(c.args[0], Person)]
        assert created == []

    def test_bare_given_name_is_skipped_even_with_wikidata_humans(self):
        """"Pani Ewa": Wikidata zwraca ludzi o imieniu Ewa, ale samo imię nikogo nie identyfikuje."""
        candidates = [
            {"qid": "Q1", "label": "Ewa", "description": "pierwsza kobieta"},
            {"qid": "Q2", "label": "Ewa Kopacz", "description": "polska polityk"},
        ]
        session = _session([_entity("Ewa")])
        with patch("library.wikidata_client.search_persons", return_value=candidates),                 patch("library.article_tagging.confirm_person_with_llm") as llm:
            result = resolve_document_persons(session, _doc(), "tekst")

        llm.assert_not_called()
        assert result["skipped"] == ["Ewa"]
        assert result["linked"] == []

    def test_lone_surname_still_goes_through_wikidata(self):
        session = _session([_entity("Tusk")])
        with patch("library.wikidata_client.search_persons", return_value=TUSK_CANDIDATES),                 patch("library.article_tagging.confirm_person_with_llm", return_value="Q946"):
            result = resolve_document_persons(session, _doc(), "tekst")

        assert result["skipped"] == []
        assert result["linked"][0][1] == "Donald Tusk"

    def test_llm_rejects_all_candidates_falls_through(self):
        """LLM mówi NONE → nazwa dwuczłonowa trafia do rejestru jako manual_review."""
        session = _session([_entity("Donald Tusk")])
        with patch("library.wikidata_client.search_persons", return_value=TUSK_CANDIDATES):
            with patch("library.article_tagging.confirm_person_with_llm", return_value=None):
                result = resolve_document_persons(session, _doc(), "tekst")

        assert result["linked"] == [("Donald Tusk", "Donald Tusk", CONFIDENCE_MANUAL_REVIEW)]
        created = [c.args[0] for c in session.add.call_args_list if isinstance(c.args[0], Person)]
        assert len(created) == 1
        assert created[0].wikidata_qid is None

    def test_name_mismatched_llm_pick_rejected(self):
        """LLM wybrał kandydata o niepasującej nazwie → odrzucony (jednowyrazowa wzmianka → skip)."""
        session = _session([_entity("demokratas")])
        candidates = [{"qid": "Q287069", "label": "Žemaitė", "description": "litewska pisarka"}]
        with patch("library.wikidata_client.search_persons", return_value=candidates):
            with patch("library.article_tagging.confirm_person_with_llm", return_value="Q287069"):
                result = resolve_document_persons(session, _doc(), "tekst")

        assert result["skipped"] == ["demokratas"]
        created = [c.args[0] for c in session.add.call_args_list if isinstance(c.args[0], Person)]
        assert created == []

    def test_multiword_unknown_person_gets_manual_review_row(self):
        session = _session([_entity("Jimmy Rushton")])
        with patch("library.wikidata_client.search_persons", return_value=[]):
            result = resolve_document_persons(session, _doc(), "tekst")

        assert result["linked"] == [("Jimmy Rushton", "Jimmy Rushton", CONFIDENCE_MANUAL_REVIEW)]

    def test_fuzzy_registry_match_queued_for_review(self):
        person = MagicMock(spec=Person)
        person.id = 9
        person.canonical_name = "Jimmy Rushton"
        person.aliases = []
        session = _session([_entity("Jimmy Ruston")])
        # execute: alias(canonical)=None, alias(alias)=None, fuzzy(canonical)=person, link-check=None
        results = []
        for value in [None, None, person, None]:
            r = MagicMock()
            r.scalars.return_value.first.return_value = value
            results.append(r)
        session.execute.side_effect = results

        with patch("library.wikidata_client.search_persons", return_value=[]):
            result = resolve_document_persons(session, _doc(), "tekst")

        assert result["linked"] == [("Jimmy Ruston", "Jimmy Rushton", CONFIDENCE_MANUAL_REVIEW)]
        created = [c.args[0] for c in session.add.call_args_list if isinstance(c.args[0], Person)]
        assert created == []  # dopasowany do istniejącego, nie tworzy nowego


@pytest.mark.parametrize("first,periods,calls", [(None, ["1939–1945"], 2), (None, [], 1), ("Q946", ["1939–1945"], 1)])
def test_historical_periods_are_only_a_second_chance(first, periods, calls):
    # Docs 10480/11321: periods given up front swapped correct people of today for older namesakes.
    with patch("library.wikidata_client.search_persons", return_value=TUSK_CANDIDATES), \
            patch("library.content_period.historical_periods", return_value=periods), \
            patch("library.article_tagging.confirm_person_with_llm", return_value=first) as llm:
        resolve_document_persons(_session([_entity("Donald Tusk")]), _doc(), "tekst")
    assert llm.call_count == calls
    assert "periods" not in llm.call_args_list[0].kwargs


class TestInflectedFullName:
    """Doc 11443: "Alexandrem Stubbem" has no Wikidata hit until it is put in the nominative."""

    STUBB = [{"qid": "Q503143", "label": "Alexander Stubb", "description": "prezydent Finlandii"}]

    def _search(self, query):
        return self.STUBB if query == "Alexander Stubb" else []

    def test_confirmed_nominative_is_linked(self):
        session = _session([_entity("Alexandrem Stubbem")])
        with patch("library.wikidata_client.search_persons", side_effect=self._search), \
                patch("library.org_nominative.propose_nominative", return_value="Alexander Stubb"), \
                patch("library.wikidata_life_dates.life_dates_for_qid", return_value={}), \
                patch("library.article_tagging.confirm_person_with_llm", return_value="Q503143"):
            result = resolve_document_persons(session, _doc(), "z Alexandrem Stubbem")
        assert result["linked"] == [("Alexandrem Stubbem", "Alexander Stubb", CONFIDENCE_WIKIDATA)]

    def test_unconfirmed_nominative_changes_nothing(self):
        session = _session([_entity("Alexandrem Stubbem")])
        with patch("library.wikidata_client.search_persons", return_value=[]), \
                patch("library.org_nominative.propose_nominative", return_value="Alexander Stubb"):
            result = resolve_document_persons(session, _doc(), "z Alexandrem Stubbem")
        assert result["linked"] == [("Alexandrem Stubbem", "Alexandrem Stubbem", CONFIDENCE_MANUAL_REVIEW)]
