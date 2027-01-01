"""Unit tests for library/place_verification.py — geocode cache + miejsce-* tagging."""

from unittest.mock import ANY, MagicMock, call, patch

import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("requests")

from library.db.models import DocumentEntity, GeocodeCache  # noqa: E402
from library.place_verification import (  # noqa: E402
    _canonicalize_and_merge_places,
    _get_or_create_geocode,
    _is_country,
    _relabel_alias_hit,
    _retry_after_stripping_country,
    _slugify,
    geocode_single_place,
    remove_orphaned_tag,
    resolve_geocode,
    verify_document_places,
)


def _entity(text, etype="geogName", geocode_id=None, geocode=None, mention_count=1):
    ent = MagicMock(spec=DocumentEntity)
    ent.document_id = 1
    ent.entity_text = text
    ent.entity_type = etype
    ent.geocode_id = geocode_id
    ent.geocode = geocode
    ent.mention_count = mention_count
    return ent


def _resolved_geocode(display_name):
    geo = MagicMock(spec=GeocodeCache)
    geo.resolved = True
    geo.display_name = display_name
    return geo


def _session_with_entities(entities, cached_geocode=None, existing_org_row=None):
    session = MagicMock()
    # first query() call -> entities; GeocodeCache lookups -> cached_geocode;
    # a (document_id, orgName, entity_text) collision check -> existing_org_row
    entity_query = MagicMock()
    entity_query.filter.return_value.all.return_value = entities
    entity_query.filter.return_value.one_or_none.return_value = existing_org_row
    cache_query = MagicMock()
    cache_query.filter.return_value.one_or_none.return_value = cached_geocode
    session.query.side_effect = lambda model: cache_query if model is GeocodeCache else entity_query
    return session


CONTEXT_NOT_PLACE_SENTENCE = (
    "Iran ma wiele obciążeń, więc chce odwrócić uwagę Amerykanów i Izraelczyków, "
    "tak aby linia frontu przebiegała w Sanie, a nie w Teheranie."
)


@pytest.fixture
def context_not_place_result():
    return {
        "key": "Izraelczyków", "entity_text": "Izraelczyków", "context": CONTEXT_NOT_PLACE_SENTENCE,
        "predicted_class": "not_place", "confidence": "high",
        "rationale": "grupa narodowościowa, a nie miejsce", "model": "Bielik",
        "dropped": True, "organization": False,
    }


@pytest.mark.parametrize("resolved", [False, True])
@pytest.mark.parametrize("verdict", ["not_place", "part_of_name", "organization", "low_confidence"])
def test_context_not_place_rejects_entity(resolved, verdict, context_not_place_result):
    geo = _resolved_geocode("Izraelczyków") if resolved else MagicMock(resolved=False)
    ent = _entity("Izraelczyków", etype="placeName", geocode_id=7, geocode=geo, mention_count=3)
    ent.source, ent.place_verification_status, ent.place_review_reason = "ner", None, None
    ent.variants = []
    session = _session_with_entities([ent])
    doc = MagicMock(id=10756, title="", tags="")
    if verdict == "organization":
        context_not_place_result.update(predicted_class="organization", organization=True)
    elif verdict == "low_confidence":
        context_not_place_result.update(confidence="low", dropped=False)
    elif verdict == "part_of_name":
        context_not_place_result.update(predicted_class="part_of_name")
    with patch("library.place_context_classifier.classify_place_context_candidates",
               return_value=[context_not_place_result]) as classify, patch(
        "library.place_verification._reclassify_as_organization"
    ) as reclassify, patch("library.article_tagging.confirm_places_with_llm") as relevance:
        summary = verify_document_places(session, doc, CONTEXT_NOT_PLACE_SENTENCE)
        classify.assert_called_once()
        assert classify.call_args.args[0] == CONTEXT_NOT_PLACE_SENTENCE
        if verdict in {"not_place", "part_of_name"}:
            assert ent.place_verification_status == "rejected"
            assert ent.place_review_reason == "context_" + verdict
            assert summary["tagged"] == []
            assert doc.tags == ""
            # A hybrid rerun must neither classify nor tag the rejected row again.
            classify.reset_mock()
            assert verify_document_places(session, doc, CONTEXT_NOT_PLACE_SENTENCE)["tagged"] == []
            classify.assert_not_called()
        else:
            assert ent.place_verification_status is None
            assert ent.place_review_reason is None
        if verdict == "organization":
            reclassify.assert_called_once_with(session, doc, ent, CONTEXT_NOT_PLACE_SENTENCE)
            assert summary["tagged"] == []
        else:
            reclassify.assert_not_called()
        relevance.assert_not_called()
    audit = session.add_all.call_args.args[0][0]
    assert audit.predicted_class == context_not_place_result["predicted_class"]
    assert audit.context_excerpt == CONTEXT_NOT_PLACE_SENTENCE
    session.delete.assert_not_called()


@pytest.mark.parametrize("verdict", ["not_place", "part_of_name"])
def test_context_rejection_drops_the_stale_place_tag(verdict, context_not_place_result):
    """doc 11239: miejsce-cambridge written by an earlier run must go once "Cambridge" is rejected."""
    geo = _resolved_geocode("Cambridge, England")
    ent = _entity("Cambridge", etype="placeName", geocode_id=7, geocode=geo, mention_count=1)
    ent.source, ent.place_verification_status, ent.place_review_reason = "ner", None, None
    ent.variants = []
    context_not_place_result.update(key="Cambridge", entity_text="Cambridge", predicted_class=verdict)
    session = _session_with_entities([ent])
    doc = MagicMock(id=11239, title="", tags="miejsce-cambridge")
    with patch("library.place_context_classifier.classify_place_context_candidates",
               return_value=[context_not_place_result]), \
            patch("library.place_verification.remove_orphaned_tag") as remove_tag, \
            patch("library.article_tagging.confirm_places_with_llm"):
        verify_document_places(session, doc, "afera Cambridge Analitica")

    assert ent.place_verification_status == "rejected"
    remove_tag.assert_called_once_with(session, doc, ent)


def test_already_rejected_place_loses_its_stale_tag_on_a_later_run():
    geo = _resolved_geocode("Cambridge, England")
    ent = _entity("Cambridge", etype="placeName", geocode_id=7, geocode=geo, mention_count=1)
    ent.source, ent.place_verification_status, ent.place_review_reason = "ner", "rejected", "context_part_of_name"
    ent.variants = []
    ent.relevance = "central"
    session = _session_with_entities([ent])
    doc = MagicMock(id=11239, title="", tags="miejsce-cambridge")
    with patch("library.place_context_classifier.classify_place_context_candidates") as classify, \
            patch("library.place_verification.remove_orphaned_tag") as remove_tag, \
            patch("library.article_tagging.confirm_places_with_llm"):
        verify_document_places(session, doc, "afera Cambridge Analitica")

    remove_tag.assert_called_once_with(session, doc, ent)
    classify.assert_not_called()


@pytest.mark.parametrize("etype", ["placeName", "geogName"])
@pytest.mark.parametrize("document_id,sentence,verdict", [
    (10756, "Ciągle myślę o tym, kiedy obudzę się z wiadomością o ataku Huti gdzieś na Zachodzie.",
     "organization"),
    (9367, "Ze względu na fakt, że stanowiła ona część Polskich Sił Zbrojnych na Zachodzie",
     "not_place"),
])
def test_unresolved_west_routes_bloc_but_rejects_formation_fragment(etype, document_id, sentence, verdict):
    ent = _entity("Zachodzie", etype=etype, geocode_id=7, geocode=MagicMock(resolved=False))
    ent.source, ent.place_verification_status, ent.place_review_reason = "ner", None, None
    ent.variants = []
    session = _session_with_entities([ent])
    doc = MagicMock(id=document_id, title="", tags="")
    result = {
        "key": "Zachodzie", "entity_text": "Zachodzie", "context": sentence,
        "predicted_class": verdict, "confidence": "high", "rationale": "", "model": "Bielik",
        "dropped": True, "organization": verdict == "organization",
    }
    with patch("library.place_context_classifier.classify_place_context_candidates",
               return_value=[result]) as classify, patch(
        "library.place_verification._reclassify_as_organization"
    ) as reclassify, patch("library.article_tagging.confirm_places_with_llm") as relevance:
        summary = verify_document_places(session, doc, sentence)
    classify.assert_called_once()
    assert classify.call_args.args[:4] == (
        sentence, "", {"Zachodzie": {"surface": "Zachodzie", "variants": []}}, document_id,
    )
    if verdict == "organization":
        reclassify.assert_called_once_with(session, doc, ent, sentence)
        assert ent.place_verification_status is None
        assert ent.place_review_reason is None
    else:
        reclassify.assert_not_called()
        assert ent.place_verification_status == "rejected"
        assert ent.place_review_reason == "context_not_place"
    assert summary["resolved"] == []
    assert summary["tagged"] == []
    assert doc.tags == ""
    relevance.assert_not_called()


@pytest.mark.parametrize("status,source", [("confirmed", "ner"), (None, "manual")])
@pytest.mark.parametrize("resolved", [False, True])
def test_context_not_place_preserves_human_decision(status, source, resolved, context_not_place_result):
    geo = _resolved_geocode("Izraelczyków") if resolved else MagicMock(resolved=False)
    ent = _entity("Izraelczyków", etype="placeName", geocode_id=7, geocode=geo)
    ent.place_verification_status, ent.source, ent.place_review_reason = status, source, "human_decision"
    with patch("library.place_context_classifier.classify_place_context_candidates",
               return_value=[context_not_place_result]) as classify:
        verify_document_places(_session_with_entities([ent]), MagicMock(id=10756, tags=""),
                               CONTEXT_NOT_PLACE_SENTENCE)
    classify.assert_not_called()
    assert ent.place_verification_status == status
    assert ent.place_review_reason == "human_decision"
    assert ent.source == source


@pytest.mark.parametrize("geocode", [None, _resolved_geocode("Inna nazwa")])
def test_manual_place_is_not_renamed_or_reclassified(geocode):
    ent = _entity("Jemen Północny", geocode=geocode)
    ent.source = "manual"
    session = _session_with_entities([ent])
    with patch("library.place_verification._get_or_create_geocode") as geocode_lookup, patch(
        "library.place_context_classifier.classify_place_context_candidates"
    ) as classify:
        result = verify_document_places(session, MagicMock(id=42), "Tekst o Jemenie Północnym")
    assert result == {"checked": 0, "resolved": [], "tagged": []}
    assert ent.entity_text == "Jemen Północny"
    assert ent.source == "manual"
    geocode_lookup.assert_not_called()
    classify.assert_not_called()
    session.delete.assert_not_called()


@pytest.mark.parametrize("same_id", [False, True])
@pytest.mark.parametrize("retry", [False, True])
def test_single_place_preserves_name_tags_and_suggests_merge(same_id, retry):
    row = _resolved_geocode("Aden, Jemen")
    row.id = 12
    ent = _entity("Adenu")
    ent.id, ent.document_id = 7, 42
    other = _entity("Aden", etype="placeName", geocode_id=12 if same_id else 13, geocode=row)
    other.id = 8
    session = _session_with_entities([other])
    doc = MagicMock(tags="topic,miejsce-aden")
    with patch("library.place_verification._get_or_create_geocode",
               return_value=MagicMock(resolved=False) if retry else row), patch(
        "library.place_verification._retry_after_stripping_country", return_value=("Aden", row)
    ) as retry_lookup, patch("library.place_context_classifier.classify_place_context_candidates") as classify:
        result = geocode_single_place(session, doc, ent)
    assert result == {"geocoded": True, "same_place_entity": {
        "id": 8, "text": "Aden", "entity_type": "placeName",
    }}
    assert ent.entity_text == "Adenu"
    assert ent.geocode is row
    assert doc.tags == "topic,miejsce-aden"
    assert retry_lookup.call_count == int(retry)
    classify.assert_not_called()


def test_single_place_unresolved_does_not_tag_or_suggest_merge():
    ent = _entity("Unknown")
    doc = MagicMock(tags="topic")
    with patch("library.place_verification._get_or_create_geocode", return_value=MagicMock(resolved=False)), patch(
        "library.place_verification._retry_after_stripping_country", return_value=None,
    ):
        result = geocode_single_place(MagicMock(), doc, ent)
    assert result == {"geocoded": False, "same_place_entity": None}
    assert ent.geocode is None
    assert doc.tags == "topic"


class TestSlugify:
    def test_polish_diacritics_and_spaces(self):
        assert _slugify("Cieśnina Ormuz") == "ciesnina-ormuz"
        assert _slugify("Morze Czerwone") == "morze-czerwone"


class TestIsCountry:
    """_is_country() must require the WHOLE entity_text to be a country —
    doc #9394 found "Port Sudan" (contains "Sudan" as a substring) and
    "Al-Faszirze Emiraty" (contains "Emiraty") silently dropped out of the
    geocoding candidate list (verify_document_places() filters is_country
    places out entirely) because the previous implementation used
    country_gazetteer.detect_countries() — a deliberately over-matching
    candidate generator meant for LLM-filtered tag prescreening, not an
    exact-identity check."""

    @pytest.mark.parametrize("name", ["Sudan", "Sudanu", "Iran", "Stany Zjednoczone", "USA"])
    def test_exact_country_name_is_true(self, name):
        assert _is_country(name) is True

    @pytest.mark.parametrize("name", ["Port Sudan", "Port Sudanu", "Al-Faszirze Emiraty", "Cieśnina Ormuz"])
    def test_place_name_merely_containing_a_country_substring_is_false(self, name):
        assert _is_country(name) is False


class TestCanonicalGeocodeRetry:
    village = {
        "display_name": "Moskwa, Wyszobór, Polska", "lat": "53.5", "lon": "15.2",
        "class": "place", "type": "village", "importance": 0.3,
    }
    city = {
        "display_name": "Moskwa, Rosja", "lat": "55.75", "lon": "37.62",
        "class": "place", "type": "city", "importance": 0.87,
    }

    def test_moskwy_switches_to_russia_and_caches_the_city(self):
        session = _session_with_entities([])
        with patch("library.place_verification.geocode", side_effect=[self.village, self.city]) as geocoder:
            row = _get_or_create_geocode(session, "Moskwy")
        assert geocoder.call_args_list == [call("Moskwy", raise_on_failure=True), call("Moskwa", raise_on_failure=True)]
        assert row.query == "Moskwy"
        assert row.resolved is True
        assert row.display_name == "Moskwa, Rosja"
        assert (row.lat, row.lon, row.importance, row.raw) == ("55.75", "37.62", 0.87, self.city)

    @pytest.mark.parametrize("importance,use_city", [(0.49, False), (0.5, True), (None, False)])
    def test_requires_at_least_point_two_more_importance(self, importance, use_city):
        city = {**self.city, "importance": importance}
        with patch("library.place_verification.geocode", side_effect=[self.village, city]) as geocoder:
            result = resolve_geocode("Moskwy")
        assert result["raw"] == (city if use_city else self.village)
        assert geocoder.call_count == 2

    @pytest.mark.parametrize("query", ["Moskwa", "MOSKWA"])
    def test_canonical_query_never_retries(self, query):
        with patch("library.place_verification.geocode", return_value=self.city) as geocoder:
            assert resolve_geocode(query)["raw"] == self.city
        geocoder.assert_called_once_with(query, raise_on_failure=True)

    @pytest.mark.parametrize("candidate", [None, {"display_name": "Berlin, Niemcy", "class": "place", "importance": 1}])
    def test_missing_or_implausible_canonical_hit_keeps_original(self, candidate):
        with patch("library.place_verification.geocode", side_effect=[self.village, candidate]) as geocoder:
            assert resolve_geocode("Moskwy")["raw"] == self.village
        assert geocoder.call_count == 2

    def test_preserves_polish_canonical_spelling(self):
        from library.locationiq_client import canonical_place_name

        city = {**self.city, "display_name": "Moskva, Rosja"}
        with patch("library.place_verification.geocode", side_effect=[self.village, city]) as geocoder:
            result = resolve_geocode("Moskwy")
        assert canonical_place_name("Moskwy", result["display_name"]) == "Moskwa"
        assert result["lat"] == city["lat"]
        assert city["display_name"] == "Moskva, Rosja"
        assert geocoder.call_count == 2

    def test_extra_request_failure_propagates_and_is_not_cached(self):
        from library.locationiq_client import GeocodeUnavailable

        with patch("library.place_verification.geocode", side_effect=[self.village, GeocodeUnavailable("offline")]):
            with pytest.raises(GeocodeUnavailable):
                resolve_geocode("Moskwy")
        session = _session_with_entities([])
        with patch("library.place_verification.geocode", side_effect=[self.village, GeocodeUnavailable("offline")]):
            assert _get_or_create_geocode(session, "Moskwy") is None
        session.add.assert_not_called()
        session.flush.assert_not_called()


class TestRelabelAliasHit:
    def test_replaces_leading_segment_with_original_query(self):
        hit = {"display_name": "El Fasher, Sudan Zachodni, Sudan", "lat": "13.6", "lon": "25.3"}
        relabeled = _relabel_alias_hit("Al-Faszir", hit)
        assert relabeled["display_name"] == "Al-Faszir, Sudan Zachodni, Sudan"
        assert relabeled["lat"] == "13.6"  # coordinates untouched

    def test_single_segment_display_name(self):
        hit = {"display_name": "El Fasher"}
        assert _relabel_alias_hit("Al-Faszir", hit)["display_name"] == "Al-Faszir"

    def test_missing_display_name(self):
        assert _relabel_alias_hit("Al-Faszir", {})["display_name"] == "Al-Faszir"


class TestGetOrCreateGeocodeAliasFallback:
    """doc 9394: "Al-Faszir" (Polish "sz") returned an unrelated Cairo alley
    from LocationIQ under its Polish spelling — the city is indexed as
    "El Fasher"/"Al Fashir" in OSM. geocode_aliases.py retries once via the
    English transliteration when the Polish query fails is_plausible_match()."""

    def _session(self):
        session = MagicMock()
        session.query.return_value.filter.return_value.one_or_none.return_value = None
        return session

    def test_polish_query_fails_then_alias_succeeds(self):
        session = self._session()
        cairo_alley = {"display_name": "Al Huruqi Alley Alley, Kair, Egipt"}
        sudan_city = {
            "display_name": "El Fasher, Sudan Zachodni, Sudan",
            "lat": "13.6", "lon": "25.3", "class": "place", "type": "city", "importance": 0.4,
        }

        def fake_geocode(query, *, raise_on_failure=False):
            return sudan_city if query == "El Fasher" else cairo_alley

        with patch("library.place_verification.geocode", side_effect=fake_geocode):
            with patch(
                "library.place_verification.is_plausible_match",
                side_effect=lambda q, hit: hit is sudan_city,
            ):
                row = _get_or_create_geocode(session, "Al-Faszir")

        assert row.resolved is True
        # display_name relabeled back to the Polish query, not "El Fasher"
        assert row.display_name == "Al-Faszir, Sudan Zachodni, Sudan"
        assert row.lat == "13.6"

    def test_no_alias_registered_stays_unresolved(self):
        """"Cieśnina Ormuz" has no geocode_aliases entry — behavior unchanged."""
        session = self._session()

        with patch("library.place_verification.geocode",
                   return_value={"display_name": "Płytka Cieśnina, Iława"}) as mock_geocode:
            with patch("library.place_verification.is_plausible_match", return_value=False):
                row = _get_or_create_geocode(session, "Cieśnina Ormuz")

        mock_geocode.assert_called_once_with("Cieśnina Ormuz", raise_on_failure=True)  # alias never attempted
        assert row.resolved is False

    def test_successful_polish_query_never_tries_alias(self):
        session = self._session()
        hit = {"display_name": "Al-Faszir, Sudan Zachodni, Sudan"}

        with patch("library.place_verification.geocode", return_value=hit) as mock_geocode:
            with patch("library.place_verification.is_plausible_match", return_value=True):
                row = _get_or_create_geocode(session, "Al-Faszir")

        mock_geocode.assert_called_once_with("Al-Faszir", raise_on_failure=True)
        assert row.resolved is True
        assert row.display_name == "Al-Faszir, Sudan Zachodni, Sudan"


class TestGetOrCreateGeocodeGeopoliticalRegion:
    """doc #9394: "Sahel" ("na Sahelu") — LocationIQ's only hit is a specific
    Burkina Faso province, correctly rejected by is_plausible_match() (name
    similarity 0.59 < 0.75), leaving the real, constantly-discussed
    transnational region permanently unresolved. geopolitical_region_gazetteer.py
    lists it (and other macro-regions confirmed broken/false-positive live)
    with a synthetic centroid — never queried against LocationIQ at all."""

    def _session(self):
        session = MagicMock()
        session.query.return_value.filter.return_value.one_or_none.return_value = None
        return session

    @pytest.mark.parametrize("name,lat,lon", [
        ("Sahel", 15.0, 10.0), ("Darfur", 13.5, 24.5), ("Donbas", 48.2, 38.1),
    ])
    def test_known_region_resolves_without_calling_geocoder(self, name, lat, lon):
        session = self._session()

        with patch("library.place_verification.geocode") as mock_geocode:
            with patch("library.place_verification.is_plausible_match") as mock_plausible:
                row = _get_or_create_geocode(session, name)

        mock_geocode.assert_not_called()
        mock_plausible.assert_not_called()
        assert row.resolved is True
        assert row.display_name == name
        assert row.lat == lat
        assert row.lon == lon
        assert row.osm_class == "place"
        assert row.osm_type == "region"

    def test_known_region_upgrades_a_stale_negative_cache_entry(self):
        """A pre-centroid LocationIQ miss for Sahel must not block E010's
        deterministic fallback forever (doc #9394)."""
        session = self._session()
        stale = MagicMock(spec=GeocodeCache)
        stale.resolved = False
        stale.display_name = "Region Sahel, Burkina Faso"
        session.query.return_value.filter.return_value.one_or_none.return_value = stale

        with patch("library.place_verification.geocode") as mock_geocode:
            row = _get_or_create_geocode(session, "Sahel")

        assert row is stale
        assert row.resolved is True
        assert row.display_name == "Sahel"
        assert row.lat == 15.0
        assert row.lon == 10.0
        mock_geocode.assert_not_called()

    def test_unknown_query_still_goes_through_live_geocoder(self):
        session = self._session()

        with patch("library.place_verification.geocode", return_value=None) as mock_geocode:
            _get_or_create_geocode(session, "Warszawa")

        mock_geocode.assert_called_once_with("Warszawa", raise_on_failure=True)


class TestGetOrCreateGeocodeCountryHintFallback:
    """doc #9394: "Kosti" is a real Sudanese city (White Nile state capital,
    "Wizyta w Kosti, stolicy tego stanu...") but LocationIQ's bare-query top
    hit is the "Kost" castle in Czechia (higher `importance`), correctly
    rejected by is_plausible_match()'s OSM-class allowlist ("historic" isn't
    a plausible place class). Live-verified 2026-08-23: retrying with
    countrycodes="sd" (not a query-text qualifier — that breaks the
    similarity ratio the same way a country-qualified alias does) returns
    the correct "Kosti, Nil Biały, Sudan" administrative boundary."""

    def _session(self):
        session = MagicMock()
        session.query.return_value.filter.return_value.one_or_none.return_value = None
        return session

    def test_polish_query_fails_then_country_hint_succeeds(self):
        session = self._session()
        czech_castle = {
            "display_name": "Kost, Podkost, Libošovice, Czechy",
            "class": "historic", "type": "castle",
        }
        sudan_city = {
            "display_name": "Kosti, Nil Biały, Sudan",
            "lat": "12.65", "lon": "32.23", "class": "boundary", "type": "administrative",
        }

        def fake_geocode(query, countrycodes=None, *, raise_on_failure=False):
            if countrycodes == "sd":
                return sudan_city
            return czech_castle

        with patch("library.place_verification.geocode", side_effect=fake_geocode):
            with patch(
                "library.place_verification.is_plausible_match",
                side_effect=lambda q, hit: hit is sudan_city,
            ):
                row = _get_or_create_geocode(session, "Kosti")

        assert row.resolved is True
        assert row.display_name == "Kosti, Nil Biały, Sudan"
        assert row.lat == "12.65"

    def test_no_country_hint_registered_stays_unresolved(self):
        """"Cieśnina Ormuz" has no geocode_country_hint entry — behavior unchanged."""
        session = self._session()

        with patch("library.place_verification.geocode",
                   return_value={"display_name": "Płytka Cieśnina, Iława"}) as mock_geocode:
            with patch("library.place_verification.is_plausible_match", return_value=False):
                row = _get_or_create_geocode(session, "Cieśnina Ormuz")

        mock_geocode.assert_called_once_with("Cieśnina Ormuz", raise_on_failure=True)  # country hint never attempted
        assert row.resolved is False


class TestRetryAfterStrippingCountry:
    """doc #9394: geogName "Al-Faszirze Emiraty" — NER merged a place with an
    adjacent country mention across a missing comma. The retry strips the
    country, canonicalizes the inflected remainder via city_gazetteer (the
    merged span never went through the normal per-mention canonicalization
    in ner_client.py), and geocodes that instead."""

    def _session(self):
        session = MagicMock()
        session.query.return_value.filter.return_value.one_or_none.return_value = None
        return session

    def test_strips_country_canonicalizes_and_resolves_remainder(self):
        session = self._session()
        hit = {
            "display_name": "Al-Faszir, Al Fasher, Darfur Północny, Sudan",
            "lat": "13.6", "lon": "25.3", "class": "place", "type": "city", "importance": 0.4,
        }

        with patch("library.place_verification.geocode", return_value=hit) as mock_geocode:
            with patch("library.place_verification.is_plausible_match", return_value=True):
                result = _retry_after_stripping_country(session, "Al-Faszirze Emiraty")

        assert result is not None
        remainder, row = result
        assert remainder == "Al-Faszir"  # canonicalized via city_gazetteer, not the raw "Al-Faszirze"
        mock_geocode.assert_called_once_with("Al-Faszir", raise_on_failure=True)
        assert row.resolved is True

    def test_strips_country_canonicalizes_remainder_via_region_gazetteer(self):
        session = self._session()
        hit = {
            "display_name": "Kordofan Północny, Sudan",
            "lat": "15.0", "lon": "29.99", "class": "boundary", "type": "administrative", "importance": 0.47,
        }

        with patch("library.place_verification.geocode", return_value=hit) as mock_geocode:
            with patch("library.place_verification.is_plausible_match", return_value=True):
                result = _retry_after_stripping_country(session, "Kordofanu Północnego Emiraty")

        assert result is not None
        remainder, row = result
        assert remainder == "Kordofan Północny"  # canonicalized via region_gazetteer
        mock_geocode.assert_called_once_with("Kordofan Północny", raise_on_failure=True)
        assert row.resolved is True

    def test_no_country_edge_returns_none(self):
        session = self._session()
        with patch("library.place_verification.geocode") as mock_geocode:
            result = _retry_after_stripping_country(session, "Cieśnina Ormuz")
        mock_geocode.assert_not_called()
        assert result is None

    def test_remainder_still_fails_to_geocode_returns_none(self):
        session = self._session()
        with patch("library.place_verification.geocode", return_value=None):
            result = _retry_after_stripping_country(session, "Nibylandia Emiraty")
        assert result is None


class TestVerifyDocumentPlaces:
    def _doc(self, tags=""):
        doc = MagicMock()
        doc.id = 42
        doc.title = "Tytuł"
        doc.tags = tags
        return doc

    def test_resolved_and_confirmed_place_gets_tag(self):
        ent = _entity("Cieśnina Ormuz")
        session = _session_with_entities([ent])
        # display_name po polsku — geocode() prosi o accept-language=pl
        hit = {"display_name": "Cieśnina Ormuz, Oman", "lat": "26.4", "lon": "56.2",
               "class": "natural", "type": "strait", "importance": 0.6}
        doc = self._doc(tags="geopolityka")

        with patch("library.place_verification._is_country", return_value=False):
            with patch("library.place_verification.geocode", return_value=hit):
                with patch("library.place_verification.is_plausible_match", return_value=True):
                    with patch("library.article_tagging.confirm_places_with_llm",
                               return_value=["Cieśnina Ormuz"]):
                        summary = verify_document_places(session, doc, "tekst artykułu")

        assert summary["resolved"] == ["Cieśnina Ormuz"]
        assert summary["tagged"] == ["miejsce-ciesnina-ormuz"]
        assert doc.tags == "geopolityka,miejsce-ciesnina-ormuz"
        session.add.assert_called_once()  # GeocodeCache row created

    @pytest.mark.parametrize(("initial", "surface", "name", "source_excerpt"), [
        ("Lwowo", "Lwowie", "Lwów", "szwedzki król spotkał się we Lwowie"),
        ("Sztokholmie", "Sztokholmie", "Sztokholm", "przed ambasadą Turcji w Sztokholmie"),
    ])
    @pytest.mark.parametrize("valid", [True, False])
    def test_recovers_doc_11423_inflection(self, initial, surface, name, source_excerpt, valid):
        old_row = GeocodeCache(query=initial, resolved=False)
        ent = _entity(initial, geocode_id=1, geocode=old_row)
        ent.source, ent.place_verification_status, ent.variants = "ner", None, [surface]
        session = _session_with_entities([ent])
        doc = self._doc()
        verdict = {
            "key": initial, "entity_text": surface, "context": source_excerpt, "predicted_class": "place",
            "confidence": "high", "full_name": name if valid else "Kraków", "rationale": "",
            "model": "Bielik", "dropped": False, "organization": False, "prompt_version": "ner_place_context_verification-v1",
        }
        hit = {"display_name": f"{name}, Europa", "class": "place"}
        with patch("library.place_context_classifier.classify_place_context_candidates",
                   return_value=[verdict]), patch(
            "library.place_verification.geocode", return_value=hit,
        ) as geocode, patch("library.article_tagging.confirm_places_with_llm", return_value=[surface]):
            summary = verify_document_places(session, doc, source_excerpt)
        if valid:
            geocode.assert_called_once_with(name, raise_on_failure=True)
            assert ent.entity_text == name and surface in ent.variants
            assert ent.geocode is not old_row and summary["resolved"] == [name]
            assert summary["tagged"] == ["miejsce-" + _slugify(name)]
            assert ent.prompt_evidence[0]["prompt_version"] == "ner_place_context_verification-v1"
        else:
            geocode.assert_not_called()
            assert ent.entity_text == initial and ent.geocode is old_row
            assert summary["tagged"] == []

    def test_implausible_hit_cached_as_unresolved_no_tag(self):
        ent = _entity("Cieśnina Ormuz")
        session = _session_with_entities([ent])
        doc = self._doc()

        with patch("library.place_verification._is_country", return_value=False):
            with patch("library.place_verification.geocode", return_value={"display_name": "Płytka Cieśnina, Iława"}):
                with patch("library.place_verification.is_plausible_match", return_value=False):
                    with patch("library.place_context_classifier.classify_place_context_candidates",
                               return_value=[]):
                        summary = verify_document_places(session, doc, "tekst")

        assert summary["resolved"] == []
        assert summary["tagged"] == []
        cached = session.add.call_args.args[0]
        assert cached.resolved is False

    def test_merged_span_with_country_is_split_and_resolved(self):
        """doc #9394 regression: geogName "Al-Faszirze Emiraty" (NER merged a
        place with an adjacent country mention across a missing comma) gets
        split, canonicalized to "Al-Faszir" and geocoded, instead of showing
        the garbled span to the reader unresolved."""
        ent = _entity("Al-Faszirze Emiraty")
        session = _session_with_entities([ent])
        doc = self._doc()
        hit = {
            "display_name": "Al-Faszir, Al Fasher, Darfur Północny, Sudan",
            "lat": "13.6", "lon": "25.3", "class": "place", "type": "city", "importance": 0.4,
        }

        def fake_geocode(query, *, raise_on_failure=False):
            return None if query == "Al-Faszirze Emiraty" else hit

        with patch("library.place_verification._is_country", return_value=False):
            with patch("library.place_verification.geocode", side_effect=fake_geocode):
                with patch("library.place_verification.is_plausible_match", return_value=True):
                    with patch("library.article_tagging.confirm_places_with_llm", return_value=["Al-Faszir"]):
                        summary = verify_document_places(session, doc, "tekst")

        assert ent.entity_text == "Al-Faszir"
        assert summary["resolved"] == ["Al-Faszir"]
        assert summary["tagged"] == ["miejsce-al-faszir"]

    def test_merged_span_merges_into_existing_clean_place_before_rename(self):
        """doc #9394: a recovered ``Al-Faszirze Emiraty`` coexists with an
        ordinary ``Al-Faszir`` mention.  The recovery must defer its rename
        until canonicalization can merge the two rows; otherwise the next ORM
        query autoflushes a duplicate unique key and rolls back every place.
        """
        merged = _entity("Al-Faszirze Emiraty")
        clean = _entity("Al-Faszir")
        session = _session_with_entities([merged, clean])
        doc = self._doc()
        hit = {
            "display_name": "Al-Faszir, Al Fasher, Darfur Północny, Sudan",
            "lat": "13.6", "lon": "25.3", "class": "place", "type": "city", "importance": 0.4,
        }

        def fake_geocode(query, *, raise_on_failure=False):
            return None if query == "Al-Faszirze Emiraty" else hit

        with patch("library.place_verification._is_country", return_value=False):
            with patch("library.place_verification.geocode", side_effect=fake_geocode):
                with patch("library.place_verification.is_plausible_match", return_value=True):
                    with patch("library.article_tagging.confirm_places_with_llm", return_value=["Al-Faszir"]):
                        summary = verify_document_places(session, doc, "tekst")

        assert clean.entity_text == "Al-Faszir"
        assert clean.mention_count == 2
        assert summary["resolved"] == ["Al-Faszir", "Al-Faszir"]
        session.delete.assert_called_once_with(merged)

    def test_countries_are_skipped_entirely(self):
        ent = _entity("Ukraina", etype="placeName")
        session = _session_with_entities([ent])
        doc = self._doc()

        with patch("library.place_verification._is_country", return_value=True):
            with patch("library.place_verification.geocode") as mock_geocode:
                summary = verify_document_places(session, doc, "tekst")

        mock_geocode.assert_not_called()
        assert summary == {"checked": 0, "resolved": [], "tagged": []}

    def test_cached_query_not_geocoded_again(self):
        cached = _resolved_geocode("Kijów, Ukraina")
        cached.id = 7
        ent = _entity("Kijów", etype="placeName")
        session = _session_with_entities([ent], cached_geocode=cached)
        doc = self._doc()

        with patch("library.place_verification._is_country", return_value=False):
            with patch("library.place_verification.geocode") as mock_geocode:
                with patch("library.article_tagging.confirm_places_with_llm", return_value=[]):
                    summary = verify_document_places(session, doc, "tekst")

        mock_geocode.assert_not_called()
        assert summary["resolved"] == ["Kijów"]
        assert summary["tagged"] == []  # LLM nie potwierdził istotności

    def test_llm_rejection_leaves_tags_untouched(self):
        ent = _entity("Kijów", geocode_id=7, geocode=_resolved_geocode("Kijów, Ukraina"))
        session = _session_with_entities([ent])
        doc = self._doc(tags="geopolityka")

        with patch("library.place_verification._is_country", return_value=False):
            with patch("library.article_tagging.confirm_places_with_llm", return_value=[]):
                verify_document_places(session, doc, "tekst")

        assert doc.tags == "geopolityka"

    def test_frequent_mention_auto_confirmed_without_llm(self):
        """Miejsce wspomniane >=3 razy jest jawnie omawiane — tag bez wywołania LLM."""
        ent = _entity("Teheran", geocode_id=7, geocode=_resolved_geocode("Teheran, Iran"), mention_count=5)
        session = _session_with_entities([ent])
        doc = self._doc()

        with patch("library.place_verification._is_country", return_value=False):
            with patch("library.article_tagging.confirm_places_with_llm") as mock_llm:
                summary = verify_document_places(session, doc, "tekst")

        mock_llm.assert_not_called()
        assert summary["tagged"] == ["miejsce-teheran"]

    def test_duplicate_tag_not_added_twice(self):
        ent = _entity("Kijów", geocode_id=7, geocode=_resolved_geocode("Kijów, Ukraina"))
        session = _session_with_entities([ent])
        doc = self._doc(tags="miejsce-kijow")

        with patch("library.place_verification._is_country", return_value=False):
            with patch("library.article_tagging.confirm_places_with_llm", return_value=["Kijów"]):
                summary = verify_document_places(session, doc, "tekst")

        assert summary["tagged"] == []
        assert doc.tags == "miejsce-kijow"

    def test_inflected_variants_produce_one_tag(self):
        """Regresja na realny przypadek (doc 9216): "Kijów" i "Kijowa" dawały miejsce-kijow + miejsce-kijowa.

        Odmieniona forma geokoduje się nawet do innego obiektu OSM (wieś Kijów
        pod Otmuchowem), ale kanoniczna pisownia obu trafień slugu je scala.
        """
        ents = [
            _entity("Kijów", geocode_id=7, geocode=_resolved_geocode("Kijow, Ukraina")),
            _entity("Kijowa", geocode_id=8, geocode=_resolved_geocode("Kijów, gmina Otmuchów, Polska")),
        ]
        session = _session_with_entities(ents)
        doc = self._doc()

        with patch("library.place_verification._is_country", return_value=False):
            with patch("library.article_tagging.confirm_places_with_llm",
                       return_value=["Kijów"]):
                summary = verify_document_places(session, doc, "tekst")

        assert summary["tagged"] == ["miejsce-kijow"]
        assert doc.tags == "miejsce-kijow"

    def test_mention_counts_merged_before_auto_confirm(self):
        """Warianty tej samej nazwy sumują wzmianki — razem przekraczają próg auto-confirm bez LLM."""
        ents = [
            _entity("Grenlandia", geocode_id=7, geocode=_resolved_geocode("Grenlandia"), mention_count=2),
            _entity("Grenlandią", geocode_id=8, geocode=_resolved_geocode("Grenlandia"), mention_count=2),
        ]
        session = _session_with_entities(ents)
        doc = self._doc()

        with patch("library.place_verification._is_country", return_value=False):
            with patch("library.article_tagging.confirm_places_with_llm") as mock_llm:
                summary = verify_document_places(session, doc, "tekst")

        mock_llm.assert_not_called()
        assert summary["tagged"] == ["miejsce-grenlandia"]

    def test_context_classifier_blocks_auto_confirm_for_non_place_mention(self):
        """Regresja doc 9267: "Pilica" (mention_count=3) przekracza AUTO_CONFIRM_MENTIONS,
        ale mowa o systemie "Wisła-Narew-Pilica" — kontekstowy klasyfikator musi
        to złapać ZANIM próg auto-confirm w ogóle zdecyduje o tagu."""
        ent = _entity("Pilica", geocode_id=393, geocode=_resolved_geocode("Pilica, Polska"), mention_count=3)
        session = _session_with_entities([ent])
        doc = self._doc()

        not_place_result = [{
            "key": "Pilica", "entity_text": "Pilica", "context": "system Wisła-Narew-Pilica",
            "predicted_class": "not_place", "confidence": "high",
            "rationale": "Część nazwy systemu.", "model": "Bielik", "dropped": True,
            "organization": False,
        }]
        with patch("library.place_verification._is_country", return_value=False):
            with patch("library.place_context_classifier.classify_place_context_candidates",
                       return_value=not_place_result):
                with patch("library.article_tagging.confirm_places_with_llm") as mock_llm:
                    summary = verify_document_places(session, doc, "system Wisła-Narew-Pilica")

        mock_llm.assert_not_called()  # mention_count=3 would've hit AUTO_CONFIRM_MENTIONS either way
        assert summary["tagged"] == []  # but the context classifier drops it before that check runs
        assert doc.tags == ""

    def test_context_classifier_result_persisted_as_audit_row(self):
        ent = _entity("Lwów", geocode_id=7, geocode=_resolved_geocode("Lwów, Ukraina"))
        session = _session_with_entities([ent])
        doc = self._doc()

        confirmed_result = [{
            "key": "Lwów", "entity_text": "Lwów", "context": "w mieście na zachodzie Ukrainy",
            "predicted_class": "place", "confidence": "high",
            "rationale": "Mowa o mieście.", "model": "Bielik", "dropped": False,
            "organization": False,
        }]
        with patch("library.place_verification._is_country", return_value=False):
            with patch("library.place_context_classifier.classify_place_context_candidates",
                       return_value=confirmed_result):
                with patch("library.article_tagging.confirm_places_with_llm", return_value=["Lwów"]):
                    verify_document_places(session, doc, "w mieście na zachodzie Ukrainy")

        added = [
            call.args[0] for call in session.add_all.call_args_list
            if call.args[0] and type(call.args[0][0]).__name__ == "NerContextClassification"
        ]
        assert len(added) == 1
        assert added[0][0].entity_type == "placeName"
        assert added[0][0].dropped is False

    def test_tag_built_from_canonical_spelling(self):
        """Ucięta wzmianka ("Ankar") dostaje tag z pełnej nazwy geokodera, nie z formy z tekstu."""
        geo = _resolved_geocode("Ankara, Çankaya, Ankara, Central Anatolia Region, Turcja")
        ent = _entity("Ankar", geocode_id=7, geocode=geo, mention_count=3)
        session = _session_with_entities([ent])
        doc = self._doc()

        with patch("library.place_verification._is_country", return_value=False):
            summary = verify_document_places(session, doc, "tekst")

        assert summary["tagged"] == ["miejsce-ankara"]

    def test_literal_visit_to_never_resolving_institution_stays_unresolved_place(self):
        """doc #9394 regression: "Biały Dom" in "wizyta w Białym Domu" never
        geocodes cleanly (LocationIQ's best match is an unrelated Moscow
        building) and is used literally here — must stay an unresolved
        geogName, not get retyped to orgName."""
        ent = _entity("Biały Dom")
        session = _session_with_entities([ent])
        doc = self._doc()

        place_result = [{
            "key": "Biały Dom", "entity_text": "Biały Dom", "context": "wizyta w Białym Domu",
            "predicted_class": "place", "confidence": "high",
            "rationale": "Fizyczna wizyta w budynku.", "model": "Bielik",
            "dropped": False, "organization": False,
        }]
        with patch("library.place_verification._is_country", return_value=False):
            with patch("library.place_verification.geocode", return_value=None):
                with patch("library.place_context_classifier.classify_place_context_candidates",
                           return_value=place_result):
                    summary = verify_document_places(session, doc, "wizyta w Białym Domu")

        assert ent.entity_type == "geogName"
        assert summary["resolved"] == []
        assert summary["tagged"] == []

    def test_metonymic_institution_mention_reclassified_as_organization(self):
        """doc #9345 regression: "Na Kremlu rozumieją, że dopóki tak jest, to
        oni kontrolują narrację" refers to Russia's leadership, not the
        literal building. Must be retyped orgName and resolved through the
        organization registry instead of staying stuck as an unresolved
        place forever."""
        ent = _entity("Kremlu")
        ent.id = 10461
        ent.variants = []
        session = _session_with_entities([ent])
        doc = self._doc()

        org_result = [{
            "key": "Kremlu", "entity_text": "Kremlu", "context": "Na Kremlu rozumieją, że...",
            "predicted_class": "organization", "confidence": "high",
            "rationale": "Podmiotem jest rosyjskie kierownictwo, nie budynek.", "model": "Bielik",
            "dropped": True, "organization": True,
        }]
        fake_org = MagicMock()
        fake_org.id = 51
        fake_org.canonical_name = "Kreml"

        with patch("library.place_verification._is_country", return_value=False):
            with patch("library.place_verification.geocode", return_value=None):
                with patch("library.place_context_classifier.classify_place_context_candidates",
                           return_value=org_result):
                    with patch("library.organization_registry.resolve_or_create",
                               return_value=(fake_org, "canonical_matched")) as mock_resolve:
                        summary = verify_document_places(session, doc, "Na Kremlu rozumieją, że...")

        mock_resolve.assert_called_once_with(session, "Kremlu", [], nominative=ANY)
        assert ent.entity_type == "orgName"
        assert ent.geocode is None
        assert ent.geocode_id is None
        org_links = [
            call.args[0] for call in session.add.call_args_list
            if type(call.args[0]).__name__ == "DocumentOrganization"
        ]
        assert len(org_links) == 1
        assert org_links[0].document_id == doc.id
        assert org_links[0].organization_id == 51
        assert org_links[0].document_entity_id == ent.id
        assert summary["tagged"] == []  # never became a place tag

    def test_organization_reclassification_merges_into_existing_orgname_row(self):
        """Same document already has "Kreml" as a separate orgName row
        (spaCy tagged one mention orgName, another geogName elsewhere in the
        article) — merging into it instead of retyping in place must not
        violate document_entities' (document_id, entity_type, entity_text)
        unique constraint."""
        ent = _entity("Kreml")
        ent.id = 1
        ent.variants = ["Kremla"]
        ent.mention_count = 1
        existing_org = _entity("Kreml", etype="orgName")
        existing_org.id = 2
        existing_org.mention_count = 3
        existing_org.variants = []
        existing_org.source = "ner"
        session = _session_with_entities([ent], existing_org_row=existing_org)
        doc = self._doc()

        org_result = [{
            "key": "Kreml", "entity_text": "Kreml", "context": "Kreml ogłosił sankcje.",
            "predicted_class": "organization", "confidence": "high",
            "rationale": "Metonimia.", "model": "Bielik",
            "dropped": True, "organization": True,
        }]
        with patch("library.place_verification._is_country", return_value=False):
            with patch("library.place_verification.geocode", return_value=None):
                with patch("library.place_context_classifier.classify_place_context_candidates",
                           return_value=org_result):
                    verify_document_places(session, doc, "Kreml ogłosił sankcje.")

        assert existing_org.mention_count == 4
        assert "Kremla" in existing_org.variants
        session.delete.assert_any_call(ent)


class TestCanonicalizeAndMergePlaces:
    """Faza 3 (tmp/plan-ner-multiword-place-display-names.md): rename
    entity_text to the geocoder's canonical spelling and physically merge
    document_entities rows that converge on the same canonical place —
    closing the gap left by ner_client.py's text-only nominative preference
    (no nominative anywhere in the text; two entities lemmatized apart)."""

    def _session(self):
        session = MagicMock()
        return session

    @pytest.mark.parametrize("reverse", [False, True])
    @pytest.mark.parametrize("include_candidates_in_existing", [False, True])
    def test_canonical_name_occupied_by_another_candidate(self, reverse, include_candidates_in_existing):
        # Doc #11278: "... na Ukrainie ... w Kijowie ... Kijowa ..."
        # Kijowa -> Kijów, gmina Otmuchów, ... Polska; Kijów -> Kijow, Ukraina.
        polish = _entity("Kijowa", etype="placeName", geocode_id=55, geocode=_resolved_geocode(
            "Kijów, gmina Otmuchów, powiat nyski, województwo opolskie, Polska"))
        ukrainian = _entity("Kijów", etype="placeName", geocode_id=8,
                            geocode=_resolved_geocode("Kijow, Ukraina"))
        home = _entity("dom", etype="placeName", geocode_id=19, geocode=_resolved_geocode("Dom"))
        entities = [home, polish, ukrainian]
        for ent, entity_id, variants in zip(entities, [39170, 39316, 39317], [["Domu"], ["Kijowa"], ["Kijowie"]]):
            ent.id, ent.document_id, ent.variants = entity_id, 11278, variants
            ent.source, ent.place_verification_status = "ner", None
        candidates = list(reversed(entities)) if reverse else entities
        session = self._session()

        survivors = _canonicalize_and_merge_places(
            session, candidates, existing=entities if include_candidates_in_existing else [],
        )

        session.flush.assert_called()
        session.delete.assert_called_once_with(polish)
        live = [ent for ent in entities if ent not in [call.args[0] for call in session.delete.call_args_list]]
        keys = [(ent.document_id, ent.entity_type, ent.entity_text) for ent in live]
        assert len(keys) == len(set(keys))
        assert set(survivors) == set(live) == {home, ukrainian}
        assert ukrainian.entity_text == "Kijów"
        assert ukrainian.geocode_id == 8
        assert ukrainian.mention_count == 2
        assert set(ukrainian.variants) == {"Kijowa", "Kijowie"}
        assert home.entity_text == "Dom"
        assert home.geocode_id == 19 and home.mention_count == 1 and home.variants == ["Domu"]

    def test_accentless_answer_joins_the_accented_name(self):
        """Doc 11443: "Kijów" and "Kijowa" got the same "Kijow, Ukraina" answer."""
        nominative = _entity("Kijów", etype="placeName", geocode=_resolved_geocode("Kijow, Ukraina"))
        genitive = _entity("Kijowa", etype="placeName", geocode=_resolved_geocode("Kijow, Ukraina"))
        for ent, entity_id in ((nominative, 1), (genitive, 2)):
            ent.id, ent.document_id, ent.variants = entity_id, 11443, []
            ent.source, ent.place_verification_status = "ner", None
        session = self._session()

        [survivor] = _canonicalize_and_merge_places(session, [nominative, genitive])

        assert survivor.entity_text == "Kijów" and survivor.mention_count == 2

    def test_two_entities_with_same_canonical_name_are_merged(self):
        """'Port Sudan' (placeName) and 'Port Sudanem' (geogName) never
        shared a lemma-based group (ner_client.py Faza 1 doesn't touch the
        grouping key) but resolve to the same real place via the geocoder."""
        higher = _entity("Port Sudan", etype="placeName",
                          geocode=_resolved_geocode("Port Sudan, Sudan"), mention_count=1)
        higher.variants = ["Port Sudanu"]
        lower = _entity("Port Sudanem", etype="geogName",
                         geocode=_resolved_geocode("Port Sudan, Sudan"), mention_count=1)
        lower.variants = ["Port Sudanem"]
        session = self._session()

        survivors = _canonicalize_and_merge_places(session, [higher, lower])

        assert survivors == [higher]
        assert higher.entity_text == "Port Sudan"
        assert higher.mention_count == 2
        assert higher.source == "geocoded"
        assert set(higher.variants) == {"Port Sudanu", "Port Sudanem"}
        session.delete.assert_called_once_with(lower)

    def test_entity_already_spelled_canonically_anchors_the_merge(self):
        """A row already spelled exactly like the canonical form is kept as
        the merge target — e.g. ner_client.py's Faza 1 already got the
        nominative right from the text, so the geocoder pass must not
        silently prefer the OTHER (mis-lemmatized) duplicate instead."""
        correct = _entity("Morze Czerwone", etype="placeName",
                           geocode=_resolved_geocode("Morze Czerwone, Egipt"), mention_count=1)
        correct.variants = ["Morze Czerwone"]
        garbled = _entity("Morze czerwony", etype="geogName",
                           geocode=_resolved_geocode("Morze Czerwone, Egipt"), mention_count=5)
        garbled.variants = ["Morza Czerwonego"]
        session = self._session()

        survivors = _canonicalize_and_merge_places(session, [garbled, correct])

        assert survivors == [correct]
        assert correct.entity_text == "Morze Czerwone"
        assert correct.mention_count == 6
        session.delete.assert_called_once_with(garbled)

    def test_no_nominative_anywhere_in_text_gets_renamed_to_canonical(self):
        """'Zatoki Perskiej' — every mention genitive, no nominative form in
        the text at all — ner_client.py's Faza 1 cannot fix this (it
        deliberately never generates a nominative from grammar rules); the
        geocoder's canonical spelling is the only way to recover 'Zatoka
        Perska'."""
        ent = _entity("Zatoki Perskiej", etype="geogName",
                       geocode=_resolved_geocode("Zatoka Perska"), mention_count=4)
        ent.variants = ["Zatoki Perskiej"]
        session = self._session()

        survivors = _canonicalize_and_merge_places(session, [ent])

        assert survivors == [ent]
        assert ent.entity_text == "Zatoka Perska"
        assert ent.source == "geocoded"
        session.delete.assert_not_called()

    def test_a_canonical_name_held_by_a_row_outside_the_candidates_is_merged_not_renamed(self):
        """Doc #11263: the country row 'Bahrajn' (no geocode, not a candidate) already holds the canonical spelling
        that 'Bahrajin' geocodes to; renaming violated the (document, type, text) key and failed verify_places."""
        country = _entity("Bahrajn", etype="placeName", geocode=None, mention_count=2)
        country.variants = ["Bahrajn", "Bachrain"]
        country.source = "ner"
        typo = _entity("Bahrajin", etype="placeName",
                       geocode=_resolved_geocode("Bahrajn, Bahrajn"), mention_count=1)
        typo.variants = ["Bahrajinu"]
        typo.geocode_id = 1858
        session = self._session()

        survivors = _canonicalize_and_merge_places(session, [typo], existing=[country, typo])

        assert survivors == []
        assert country.mention_count == 3
        assert set(country.variants) == {"Bahrajn", "Bachrain", "Bahrajin", "Bahrajinu"}
        assert country.geocode_id is None and country.source == "ner"
        session.delete.assert_called_once_with(typo)

    def test_a_clash_with_another_type_is_not_a_clash(self):
        other_type = _entity("Zatoka Perska", etype="orgName", geocode=None)
        ent = _entity("Zatoki Perskiej", etype="geogName", geocode=_resolved_geocode("Zatoka Perska"), mention_count=4)
        ent.variants = ["Zatoki Perskiej"]
        session = self._session()

        survivors = _canonicalize_and_merge_places(session, [ent], existing=[other_type, ent])

        assert survivors == [ent] and ent.entity_text == "Zatoka Perska"
        session.delete.assert_not_called()

    def test_unresolved_entities_are_left_untouched(self):
        ent = _entity("Nibylandia", geocode=MagicMock(resolved=False))
        session = self._session()

        survivors = _canonicalize_and_merge_places(session, [ent])

        assert survivors == [ent]
        assert ent.entity_text == "Nibylandia"
        session.delete.assert_not_called()
        session.flush.assert_not_called()

    def test_single_resolved_entity_matching_canonical_is_a_noop(self):
        ent = _entity("Teheran", geocode=_resolved_geocode("Teheran, Iran"))
        session = self._session()

        survivors = _canonicalize_and_merge_places(session, [ent])

        assert survivors == [ent]
        assert ent.entity_text == "Teheran"
        session.delete.assert_not_called()


class TestRemoveOrphanedTag:
    """DELETE /website_entities/<id> (server.py) — doc 9267 "Pilica" regression:
    deleting the entity used to leave a stale miejsce-pilica tag behind."""

    def _doc(self, tags=""):
        doc = MagicMock()
        doc.id = 9267
        doc.tags = tags
        return doc

    def _session(self, remaining):
        session = MagicMock()
        session.query.return_value.filter.return_value.all.return_value = remaining
        return session

    def test_removes_tag_when_last_supporting_entity_deleted(self):
        deleted = _entity("Pilica", geocode_id=393, geocode=_resolved_geocode("Pilica, Polska"))
        deleted.id = 8518
        session = self._session([])
        doc = self._doc(tags="miejsce-pilica,miejsce-wisla")

        removed = remove_orphaned_tag(session, doc, deleted)

        assert removed == "miejsce-pilica"
        assert doc.tags == "miejsce-wisla"

    def test_keeps_tag_when_another_entity_shares_canonical_place(self):
        deleted = _entity("Kijów", geocode_id=7, geocode=_resolved_geocode("Kijów, Ukraina"))
        deleted.id = 1
        survivor = _entity("Kijowa", geocode_id=8, geocode=_resolved_geocode("Kijów, Ukraina"))
        session = self._session([survivor])
        doc = self._doc(tags="miejsce-kijow")

        removed = remove_orphaned_tag(session, doc, deleted)

        assert removed is None
        assert doc.tags == "miejsce-kijow"

    def test_noop_when_entity_never_had_a_tag(self):
        deleted = _entity("Warszawa", geocode_id=1, geocode=_resolved_geocode("Warszawa, Polska"))
        deleted.id = 1
        session = self._session([])
        doc = self._doc(tags="miejsce-pilica")

        removed = remove_orphaned_tag(session, doc, deleted)

        assert removed is None
        assert doc.tags == "miejsce-pilica"

    def test_noop_for_unresolved_geocode(self):
        deleted = _entity("Nibylandia", geocode_id=1, geocode=MagicMock(resolved=False))
        deleted.id = 1
        session = self._session([])
        doc = self._doc(tags="miejsce-nibylandia")

        removed = remove_orphaned_tag(session, doc, deleted)

        assert removed is None
        assert doc.tags == "miejsce-nibylandia"

    def test_noop_for_non_place_entity_type(self):
        deleted = _entity("MON", etype="orgName")
        deleted.id = 1
        session = self._session([])
        doc = self._doc(tags="miejsce-mon")

        removed = remove_orphaned_tag(session, doc, deleted)

        assert removed is None
        assert doc.tags == "miejsce-mon"


class TestReclassifyAsOrganizationExistingLink:
    """doc #11137: place "MSZU" got an `organization` verdict, the registry mapped it onto
    organization 1211 ("mSZU"), already linked to the document through the orgName row "mSZU"."""

    def test_existing_document_link_merges_instead_of_inserting_a_duplicate(self):
        from library.db.models import DocumentOrganization
        from library.place_verification import _reclassify_as_organization

        place = _entity("MSZU", etype="placeName", mention_count=1)
        place.variants = []
        linked_row = _entity("mSZU", etype="orgName", mention_count=2)
        linked_row.source = "ner"
        linked_row.variants = []
        existing_link = MagicMock(spec=DocumentOrganization)
        existing_link.document_entity_id = 22124

        session = MagicMock()
        entity_query = MagicMock()
        entity_query.filter.return_value.one_or_none.return_value = None  # no orgName row spelled "MSZU"
        link_query = MagicMock()
        link_query.filter.return_value.one_or_none.return_value = existing_link
        session.query.side_effect = lambda model: link_query if model is DocumentOrganization else entity_query
        session.get.return_value = linked_row
        doc = MagicMock()
        doc.id = 11137

        with patch(
            "library.organization_registry.resolve_or_create", return_value=(MagicMock(id=1211), "alias_matched")
        ):
            _reclassify_as_organization(session, doc, place)

        session.add.assert_not_called()
        session.delete.assert_called_once_with(place)
        assert linked_row.mention_count == 3
        assert linked_row.variants == []  # casing-only difference is not kept as a variant


@pytest.mark.parametrize("stage", ["query", "alias", "hint"])
def test_unavailable_is_not_cached_and_next_refresh_retries(stage):
    """Regression: doc #11251, Kraków, geocode_cache id 168."""
    from library.locationiq_client import GeocodeUnavailable

    session = _session_with_entities([])
    failures = [GeocodeUnavailable("offline")] if stage == "query" else [None, GeocodeUnavailable("offline")]
    hit = {"display_name": "Kraków, Polska", "class": "place", "lat": "50", "lon": "20"}
    with patch("library.place_verification.geocode", side_effect=failures + [hit]) as lookup, \
            patch("library.place_verification.geocode_alias", return_value="Cracow" if stage == "alias" else None), \
            patch("library.place_verification.geocode_country_hint", return_value="pl" if stage == "hint" else None):
        assert _get_or_create_geocode(session, "Kraków") is None
        session.add.assert_not_called()
        session.flush.assert_not_called()
        row = _get_or_create_geocode(session, "Kraków")
    assert row.resolved is True
    session.add.assert_called_once_with(row)
    assert all(call.kwargs["raise_on_failure"] for call in lookup.call_args_list)


def test_clean_miss_is_cached():
    session = _session_with_entities([])
    with patch("library.place_verification.geocode", return_value=None):
        row = _get_or_create_geocode(session, "Kraków")
    assert row.resolved is False
    assert row.raw is None
    session.add.assert_called_once_with(row)


def test_country_retry_survives_unavailable():
    with patch("library.place_verification._get_or_create_geocode", return_value=None):
        assert _retry_after_stripping_country(MagicMock(), "Al-Faszirze Emiraty") is None


@pytest.mark.parametrize("existing", [False, True])
def test_single_place_unavailable_preserves_link(existing):
    geo = _resolved_geocode("Kraków") if existing else None
    ent = _entity("Kraków", geocode=geo, geocode_id=168 if existing else None)
    doc = MagicMock(tags="topic")
    with patch("library.place_verification._get_or_create_geocode", return_value=None):
        assert geocode_single_place(MagicMock(), doc, ent)["geocoded"] is False
    assert ent.geocode is geo
    assert ent.geocode_id == (168 if existing else None)
    assert doc.tags == "topic"


def test_document_unavailable_stays_retryable_without_classification():
    ent = _entity("Kraków")
    ent.source, ent.place_verification_status, ent.variants = "ner", None, []
    session = _session_with_entities([ent])
    doc = MagicMock(id=11251, title="", tags="")
    with patch("library.place_verification._get_or_create_geocode", return_value=None), \
            patch("library.place_context_classifier.classify_place_context_candidates") as classify:
        assert verify_document_places(session, doc, "Kraków")["tagged"] == []
    assert ent.geocode is None
    assert ent.geocode_id is None
    assert doc.tags == ""
    classify.assert_not_called()


@pytest.mark.parametrize("apply", [False, True])
def test_negative_cache_repair_preserves_id_and_stops_on_failure(apply):
    from imports.regeocode_negative_cache import repair
    from library.locationiq_client import GeocodeUnavailable

    rows = [GeocodeCache(id=i, query=f"city{i}", resolved=False, raw=None) for i in (168, 169, 170)]
    session = MagicMock()
    session.query.return_value.filter.return_value.order_by.return_value.all.return_value = rows
    session.get.side_effect = rows
    with patch("imports.regeocode_negative_cache.resolve_geocode", side_effect=[
        {"resolved": True, "raw": {"display_name": "city168"}}, GeocodeUnavailable("offline"),
    ]) as resolve, patch("imports.regeocode_negative_cache.time.sleep"):
        summary = repair(session, apply=apply)
    assert summary == {"checked": 2, "newly resolved": 1, "still unresolved (clean miss)": 0, "failed": 1}
    assert resolve.call_count == 2
    assert rows[0].id == 168
    assert rows[0].resolved is apply
    assert rows[1].resolved is False
    assert session.commit.call_count == int(apply)
    session.add.assert_not_called()
    assert str(session.query.return_value.filter.call_args.args[0]) == "raw::text = 'null' AND NOT resolved"
