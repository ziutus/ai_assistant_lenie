# Dziennik przypadków — diagnoza encji NER (miejsca / osoby / organizacje)

## Cel dokumentu

> **Od ADR-029:** nowe wpisy miast i aliasów geokodera dodaje się przez `POST /ner_gazetteer` (bez deployu), ale wpis w tym dzienniku jest nadal wymagany dla każdego zdiagnozowanego przypadku.

To osobny, **chronologiczny zapis zdiagnozowanych przypadków** —
uzupełnienie, nie duplikat, tabel z Etapu 2 workflow
[`docs/agent/entity-diagnose-workflow.md`](agent/entity-diagnose-workflow.md).
Różnica:

- tabele Etapu 2 opisują **obecny stan mechanizmu** ("ten objaw dziś
  naprawia ten kod") i są nadpisywane, gdy mechanizm się zmienia,
- ten dziennik to **historia decyzji**, wpis po wpisie, nigdy nie
  nadpisywany — materiał źródłowy do prezentacji "jakie błędy popełnia
  automatyczne rozpoznawanie miejsc/osób/organizacji" oraz pełny ślad
  audytowy, gdy tabele Etapu 2 zostaną z czasem skrócone.

Workflow (Etap 7) ma dopisywać tu jeden wpis po każdej zakończonej
diagnozie — patrz szablon niżej. Dokument został założony 2026-08-23
i zasiany 14 rzeczywistymi przypadkami z historii PR #517–#545 (dokument
#9394 — bieżące relacjonowanie wojny w Sudanie — jako główny poligon).

**Wersja prezentacyjna:** ta sama treść (diagramy, taksonomia, wybór
przypadków) jest też dostępna jako Claude Artifact "Pole minowe NER":
<https://claude.ai/code/artifact/27271269-5724-47d2-b39c-dba0fe94dac6>.
**Artefakt jest prywatny** (widoczny tylko dla autora tego repo, nie
publiczny) i służy wyłącznie do własnych prezentacji — nie jest
aktualizowany automatycznie razem z tym dokumentem; przed użyciem sprawdź,
czy nie przybyły nowe wpisy w dzienniku poniżej od czasu ostatniej
aktualizacji artefaktu.

## Architektura: od tekstu do encji w bazie

**Uwaga: brak automatycznego narzędzia do generowania tego diagramu.**
Poniższe grafy są utrzymywane ręcznie na podstawie kodu i muszą być
poprawiane przy każdej zmianie pipeline'u (patrz Etap 6 workflow — ten sam
PR, który zmienia mechanizm, powinien poprawić i diagram, jeśli zmienia
przepływ, a nie tylko treść tabeli).

### Wspólny etap ekstrakcji (wszystkie typy encji)

```mermaid
flowchart TD
    TXT["Tekst dokumentu<br/>(text / text_md)"] --> NER["ner_client.extract_entities()<br/>ner_service: spaCy pl_core_news_lg"]
    NER --> CANON["ner_client: kanonikalizacja span-ow<br/>country_gazetteer / city_gazetteer /<br/>geo_feature_gazetteer / region_gazetteer<br/>+ odtworzenie pełnych nazw osób i organizacji<br/>+ preferencja mianownika, guard truncated-lemma"]
    CANON --> AGG["aggregate_entities_detailed()<br/>podział organizacji A na B (T18)<br/>grupowanie po (entity_type, lemma)"]
    AGG --> REFRESH["entity_service.refresh_document_entities()"]
    REFRESH --> EXCL["ner_exclusions<br/>falszywe pozytywy usuwane"]
    EXCL --> CORR["ner_corrections<br/>reczne poprawki lemat -> tekst/typ"]
    CORR --> INST["country_institutions<br/>reguły kraju, LLM dla nierozstrzygniętych nazw"]
    INST --> DE[("document_entities<br/>replace-per-document")]
    DE --> TYPE{"entity_type"}
    TYPE -->|"geogName / placeName"| PLACE[["Miejsca"]]
    TYPE -->|"persName"| PERSON[["Osoby"]]
    TYPE -->|"orgName"| ORG[["Organizacje"]]
```

### Miejsca (`geogName` / `placeName`)

```mermaid
flowchart TD
    DE1[("document_entities<br/>geogName / placeName")] --> VDP["place_verification.verify_document_places()"]
    VDP --> GC{"geocode_cache<br/>trafienie dla query?"}
    GC -->|"tak"| RESOLVED["geocode_cache: resolved=true"]
    GC -->|"nie"| LIQ["locationiq_client.geocode()"]
    LIQ --> PLAUS{"is_plausible_match()<br/>prog 0.75"}
    PLAUS -->|"nie"| RETRY["Fallbacki (kolejno):<br/>country_gazetteer.strip_country_edge()<br/>city / geo_feature / region_gazetteer<br/>geocode_aliases.geocode_alias()<br/>geocode_aliases.geocode_country_hint()<br/>synteyczny centroid (makroregiony)"]
    RETRY --> LIQ
    PLAUS -->|"tak"| RESOLVED
    RESOLVED --> GENERIC{"generic_place_names<br/>cała nazwa lub wariant?"}
    GENERIC -->|"tak"| REVIEW["needs_review<br/>propozycja lokalizacji bez tagu"]
    REVIEW -->|"człowiek: confirm_place"| CONFIRMED["confirmed + manual<br/>audyt place_confirmed"]
    CONFIRMED --> TAG
    GENERIC -->|"nie"| CTX["place_context_classifier<br/>-> ner_context_classifications"]
    CTX -->|"not_place"| DROP1["odrzucone<br/>(homonim, system uzbrojenia...)"]
    CTX -->|"organization"| ORG[["Organizacje"]]
    CTX -->|"place"| LLM["article_tagging.confirm_places_with_llm()"]
    LLM --> TAG["tag miejsce-&lt;slug&gt; na dokumencie"]
```

### Osoby (`persName`)

```mermaid
flowchart TD
    DE2[("document_entities<br/>persName")] --> RDP["person_registry.resolve_document_persons()"]
    RDP --> ALIAS{"alias / canonical_name<br/>dokladne dopasowanie?"}
    ALIAS -->|"tak"| LINKED["document_persons<br/>confidence=alias_matched"]
    ALIAS -->|"nie"| WD["wikidata_client.search_persons()<br/>tylko ludzie, P31=Q5"]
    WD --> LLMP["article_tagging.confirm_person_with_llm()"]
    LLMP -->|"QID wybrany"| NEWQ["Person z wikidata_qid<br/>confidence=canonical_matched"]
    LLMP -->|"brak trafienia, mention 1-wyrazowy"| JUNK["odrzucone jako szum<br/>(np. spaCy artefakt)"]
    LLMP -->|"brak trafienia, mention wieloczlonowy"| FUZZY["fuzzy pg_trgm<br/>przeciw persons.canonical_name"]
    FUZZY -->|"dopasowanie"| REVIEW["document_persons<br/>confidence=manual_review"]
    FUZZY -->|"brak"| NEWP["nowy Person bez QID<br/>confidence=manual_review"]
    REVIEW --> QUEUE["GET/PATCH /persons_review<br/>approve_review_link / reject / merge"]
```

### Organizacje (`orgName`)

```mermaid
flowchart TD
    DE3[("document_entities<br/>orgName")] --> RESO["organization_registry.resolve_or_create()"]
    RESO --> ALIASO{"organization_aliases /<br/>canonical_name dokladne dopasowanie?"}
    ALIASO -->|"tak"| LINKO["document_organizations<br/>confidence=alias_matched/canonical_matched"]
    ALIASO -->|"nie"| AMBIG["ambiguous_alias_candidates()<br/>organization_ambiguous_aliases"]
    AMBIG -->|"0 kandydatow"| CREATE["get_or_create()<br/>nowa Organization"]
    AMBIG -->|">=1 kandydat"| LLMO["select_ambiguous_alias_candidate_with_llm()"]
    LLMO -->|"wybrano"| LINKO
    LLMO -->|"brak pewnosci"| CREATE
    CREATE --> COUNTRYCHK{"country_gazetteer<br/>(COUNTRY_CHECK_TYPES)?"}
    COUNTRYCHK -->|"to nazwa kraju"| PLACE[["Miejsca"]]
    COUNTRYCHK -->|"nie"| LINKO
```

## Cache i tabele pomocnicze — przegląd

### Tabele w bazie (PostgreSQL)

| Tabela | Rola | Kto zapisuje | Kto odczytuje |
|---|---|---|---|
| `document_entities` | zagregowane encje NER per dokument, replace-per-document | `entity_service.refresh_document_entities()` | `/read`, wejście do resolucji miejsc/osób/organizacji |
| `geocode_cache` | pamięć podręczna odpowiedzi geokodera per query string, **łącznie z wynikami negatywnymi** — nazwa nigdy nie idzie do LocationIQ dwa razy | `locationiq_client.geocode()` wywoływane z `place_verification.py` | `place_verification.py` przed każdym nowym zapytaniem |
| `ner_context_classifications` | werdykt LLM dla niejednoznacznej encji (`persName`/`geogName`/`placeName`): `place` / `not_place` / `organization` + `rationale`/`context_excerpt` | `place_context_classifier.py` / person context classifier | diagnoza (Etap 2b), audyt decyzji LLM |
| `ner_temporal_candidates` | surowe wzmianki dat/czasu przed interpretacją osi czasu | ekstrakcja dat | `timeline_events` |
| `ner_exclusions` | globalny/scoped słownik fałszywych pozytywów spaCy — usuwa encję całkowicie | ręcznie, `POST /ner_exclusions` | `entity_service.py` przy każdym refreshu, przed korektami |
| `ner_corrections` | ręcznie kuratorowany, kluczowany po lemacie słownik korekt tekst/typ, z `reason`/`approved_by` | ręcznie, `POST /ner_corrections` | `ner_corrections.py`, tuż po `ner_exclusions` |
| `ner_correction_applications` | niemutowalny log każdego faktycznego zadziałania reguły z `ner_corrections` | automatycznie przy zastosowaniu reguły | audyt "gdzie i kiedy zadziałała reguła" |
| `persons` / `person_aliases` | globalny rejestr osób + kanoniczne aliasy/pseudonimy | `person_registry.py` | `resolve_document_persons()`, wyszukiwanie `/persons` |
| `document_persons` | link dokument↔osoba, `confidence` + `review_status` | `person_registry.py` | panel encji, kolejka `/persons_review` |
| `organizations` / `organization_aliases` | globalny rejestr organizacji + aliasy (`normalized_alias` **globalnie unikalny** — jeden alias nigdy nie wskazuje dwóch organizacji) | `organization_registry.py` | `resolve_or_create()`, panel Organizations |
| `organization_ambiguous_aliases` | jeden alias → **wiele** możliwych organizacji (celowo NIE globalnie unikalny), z `context_hint`/`status` | ręcznie (migracja/manual), np. seed "Africa Corps" | `select_ambiguous_alias_candidate_with_llm()` |
| `document_organizations` | link dokument↔organizacja, `confidence` + `review_status` | `organization_registry.py` | panel encji |

### Zamknięte listy w kodzie (NIE tabele bazodanowe)

Te moduły to ręcznie kuratorowane, zamknięte listy w repo — poprawka
zawsze idzie przez PR, nie przez REST/SQL na NAS:

| Moduł | Zawartość |
|---|---|
| `library/country_gazetteer.py` | ~190 państw ONZ/obserwatorów + Tajwan/Kosowo, dopasowanie po rdzeniu słowa |
| `library/city_gazetteer.py` | zamknięta lista miast (głównie konflikt sudański oraz Rijad — saudyjskie lotnisko, doc #10770) — kanonikalizacja jednowyrazowych nazw obcojęzycznych |
| `library/geo_feature_gazetteer.py` | morza/cieśniny/zatoki/kanały (~24 wpisy) |
| `library/region_gazetteer.py` | zagraniczne regiony administracyjne/stany (np. Kordofan) |
| `library/geocode_aliases.py` | `geocode_alias()` (transliteracja/inna pisownia w OSM) + `geocode_country_hint()` (bias przez `countrycodes`) + syntetyczne centroidy makroregionów geopolitycznych |

## Gdzie zbierane są dane o poprawkach

Poprawki ręczne nie znikają bez śladu — do analizy potrzeb na przyszłość służą:

- `ner_corrections` — reguły przemianowania wraz z `reason`, `approved_by`,
  `source_document_id`, `created_at` (kto, dlaczego i na podstawie którego
  dokumentu zatwierdził poprawkę),
- `ner_correction_applications` — jeden wiersz za każdym razem, gdy reguła
  faktycznie zadziałała w jakimś dokumencie (jak często dana pomyłka wraca),
- `ner_exclusions` — fałszywe pozytywy usuwane w całości,
- ten dziennik — kategoria przyczyny (taksonomia poniżej) dla każdego
  zdiagnozowanego przypadku.

Zliczenie wystąpień kategorii w dzienniku i zadziałań reguł w
`ner_correction_applications` pokazuje, które klasy błędów warto naprawiać w
kodzie (zamiast kolejnej ręcznej reguły).

## Taksonomia przyczyn błędów

| Kod | Kategoria | Mechanizm | Przykład | Referencja |
|---|---|---|---|---|
| T1 | Sklejony/ucięty span NER | spaCy łączy sąsiednie encje lub ucina nazwę przed kolejnym słowem | "Al-Faszirze Emiraty", „Arabię” przed „Saudyjską” | E006, E007, E026 |
| T2 | Zgubiona odmiana w lemacie (`Span.lemma_`) | spaCy konkatenuje lematy per-token, gubi zgodność przymiotnik-rzeczownik w nazwach wieloczłonowych | "Morze Czerwone" → lemat "Morze czerwony" | E001, E009, E013 |
| T3 | Brak nominatiwu w tekście / rzadka nazwa obcojęzyczna | Nazwa występuje tylko w przypadku zależnym, gazetteer/geokoder nie rozpoznaje odmiany | "Omdurmanie", „Riadzie” | E002, E009, E028 |
| T4 | Homonim geograficzny | Nazwa pokrywa się z inną, niepowiązaną, lepiej zindeksowaną lokalizacją | "Kosti" → zamek "Kost" (Czechy) | E011 |
| T5 | Inna transliteracja w OSM | LocationIQ/OSM indeksuje miejsce pod inną (np. angielską) pisownią | "Al-Faszir" → "El Fasher", "Kaliningrad" → "Królewiec" | E004, E005, E027 |
| T6 | Metonimia instytucjonalna | Nazwa siedziby władzy oznacza w tekście instytucję, nie fizyczne miejsce | "Biały Dom", "Kreml" | E012 |
| T7 | Region geopolityczny bez punktowej lokalizacji | Pojęcie geopolityczne, brak jednego wiarygodnego geokodowalnego punktu | "Sahel", "Bliski Wschód" | E010 |
| T8 | Rzeczownik pospolity jako nazwa własna | spaCy błędnie oznacza rzeczownik pospolity (zwł. na początku zdania albo nagłówka) jako `geogName`/`placeName`, albo dokleja go do sąsiedniej nazwy własnej (`orgName`) | "Lotnisko w Chartumie...", nagłówek "Arsenał Huti" | E008, E018 |
| T9 | Fałszywy pozytyw spaCy / artefakt segmentacji | Fragment tekstu (artefakt STT, oderwany prefiks) błędnie oznaczony jako encja | osierocone "Al-" | E014 |
| T10 | Niejednoznaczna nazwa organizacji (kolizja) | Ta sama nazwa/skrót oznacza różne, niepowiązane organizacje | "Africa Corps" (Rosja 2023+) vs "Afrika Korps" (III Rzesza) | E003 |
| T11 | Stare dane pod już naprawionym mechanizmem | Rekord powstał przed wdrożeniem poprawki; obecny kod poprawnie obsługuje ten kształt danych | Organization 485 (ECFR) | E013 |
| T12 | Kolizja kanonikalizacji w transakcji | Poprawiony wariant encji zbiega się z już istniejącym wierszem, a ORM próbuje zmienić klucz unikalny przed etapem scalenia | "Al-Faszirze Emiraty" + "Al-Faszir" | E015 |
| T14 | Werdykt klasyfikatora kontekstu bez skutku na encji | `not_place/high` blokuje tag, ale nie odrzuca wiersza encji | "Izraelczyków" | E019 |
| T15 | Etnonim jako miejsce | Odmieniona nazwa mieszkańców nie trafia do normalizacji kraju i jest odrzucana jako `not_place` | „Izraelczyków”, „Amerykanów” | E021 |
| T16 | Etnonim kontynentalny lub ponadnarodowy jako miejsce | Nazwa mieszkańców nie oznacza kraju ani miejsca; odrzucana przez zamkniętą listę | „Europejczycy”, „Europejka” | E029 |
| T17 | Znaczenie polityczne vs. kierunek geograficzny | „Zachód” jako blok polityczno-kulturowy mylony z kierunkiem lub fragmentem innej nazwy własnej | „Zachodzie” → „Państwa Zachodu”; wyjątek: „Polskie Siły Zbrojne na Zachodzie” | E022 |
| T18 | Dwie nazwy zlepione w jeden span organizacji (opis zmiany nazwy „A na B”) | spaCy łączy dwie nazwy przez małe „na” | „Departamentu Obrony na Departament Wojny” | E030 |
| T19 | Dwie sąsiednie wzmianki zlepione w jeden span (bez łącznika) | spaCy łączy dwie kolejne nazwy własne bez przecinka w jeden `orgName`; reguła nie rozstrzygnie bezpiecznie, gdzie jest granica | „NATO Moskwa” | E032 |
| T20 | Nazwisko odmieniane przymiotnikowo odrzucone przez filtr POS | spaCy oznacza jednowyrazowe nazwisko typu -owa/-ewa/-ski jako `ADJ`, a agregacja odrzuca jednowyrazowe `persName` o POS innym niż `NOUN`/`PROPN` | „Zacharowa”, „Zacharowej”, „Kowalskiej” | E033 |
| T21 | Miejsce, którego spaCy nie zgłasza w ogóle | nazwa małą literą („królewca”) albo tylko przymiotnik w roli nazwy („obwód kaliningradzki”, „przesmyk suwalski”); żaden gazetteer nie ma czego kanonizować | „królewca”, „obwód kaliningradzki”, „przesmyk suwalski”, „enklawę Kaliningradu” | E034, E038 |
| T22 | Błąd transkrypcji rozpoznany jako osoba | automatyczne tłumaczenie dźwięku zapisuje zwrot jako nazwę własną; nie ma tabeli poprawek transkrypcji | „Egekwo” (zamiast „ex aequo”) | E035 |
| T23 | Rozsypane warianty jednej nazwy przez błędy transkrypcji kanału | auto-napisy zapisują to samo nazwisko na kilka sposobów; każdy wariant to osobna encja | „Hekset”, „Hexeta”, „He H” → Pete Hegseth | E036, E061 |
| T24 | Miasto oznaczone przez spaCy jako organizacja | rzadka pisownia + odmiana („Tela Avivwu”) nie przypomina niczego znanego, więc model typuje ją jako `orgName` | „Tela Avivwu” → Tel Awiw | E037 |
| T25 | Błąd STT w tekście źródłowym (pisownia/odmiana frazy) | transkrypcja zapisuje frazę w złej formie gramatycznej, a tekst trafia bez zmian do czytnika i NER; dotyczy tekstu, nie encji | „pięto Achillesa” zamiast „pięta Achillesa” | E038 |
| T26 | Reguły NER z obrazu przesłonięte starą kopią w wolumenie | plik reguł w `data/` jest ukryty pod wolumenem `lenie-ai-data` (`/app/data`) ze starą kopią, więc nowy kod czyta stare dane i wzorce z repo nie działają na produkcji | „Polacy”, „Algierczycy” jako osobne miejsca | E039 |
| T27 | Produkt/usługa/system bez kategorii encji | spaCy nie ma typu „produkt”, więc nazwa własna usługi (Starshield) trafia do `persName`, a jej odmiany („Starshielda”, „Starshieldu”) do osobnych encji | „Starshielda” jako osoba | E040 |
| T28 | Metonimia stolicy/osoby: ten sam byt w dwóch typach i odmianach | stolica w znaczeniu rządu („między Kijowem i Waszyngtonem”) i nazwisko jako organizacja: narzędnik nie jest sprowadzany do mianownika, więc powstaje osobny `placeName`, a wzmianki o osobie trafiają także do `orgName`; rejestr organizacji utrwala to globalnie | „Kijowem”, „Waszyngtonem” jako miejsca; „Trump” jako organizacja | E041 |
| T29 | Nazwa miejsca w związku frazeologicznym / eufemizmie, plus ucięta paczka klasyfikatora | nazwa miejsca jest tylko elementem zwrotu („odsyła do Jerozolimy” = zabija), a klasyfikator kontekstu nie ma takiej reguły; dodatkowo paczka 20 kandydatów przekraczała limit odpowiedzi, JSON się uciął i cała paczka zachowała encje bez werdyktów (fail-open) | „odsyła do Jerozolimy niewinnych cywilów” | E042 |
| T30 | Nazwa kraju odrzucona przez filtr POS | Root poprawnego spanu kraju ma błędny POS, więc wzmianka znika przed kanonikalizacją z gazetteera | „Sri Lanki”, root „Sri” z `POS=X` | E043 |
| T31 | Miejsce zbieżne z imieniem rozpoznane jako osoba | nazwa miejsca zaczyna się od imienia („Karolina Północna”), spaCy typuje ją jako `persName` ze zepsutym lematem (męski „Północny”); relabel „gazetteer miast → miejsce” obejmował tylko `orgName`, a rejestr osób utrwalał fałszywe osoby | „Karolina Północna / Południowa” (stany USA) | E046, E060 |
| T35 | Wykluczenie etnonimu kasuje cały kraj | reguła `ner_exclusions` na etnonim (`Amerykanin`, `placeName`, global) pasowała do lematu włączonego do grupy kraju przez `demonym_patterns`, więc `refresh_document_entities` usuwał całą grupę „Stany Zjednoczone” razem z wzmiankami nazwy kraju | „…na łaskę Stanów Zjednoczonych…” + „Amerykanie” (dok. #11237) | E051 |
| T32 | Kraj odrzucony przez gazetteer krajów: brak wariantu „Republika X”, limit końcówki i niejednoznaczny pień | oficjalna nazwa z członem „Republika” nie ma wzorca, końcówka dłuższa niż 4 znaki przekracza limit `stem*`, a szeroki pień innego kraju (`dominik*`) pasuje też do pełnej nazwy (`dominikan*`), więc wynik jest niejednoznaczny i `canonical_country_name()` zwraca `None`; nazwa idzie do geokodera jak zwykłe miejsce | „Republiki Dominikańskiej”, „Dominikana” (Dominika vs Dominikana) | E047 |
| T33 | Nazwa kraju zapisana przez STT jak imię lub nazwisko | transkrypcja daje „Salvador” zamiast „Salwador”; spaCy typuje jednowyrazowe słowo jako `persName`, a rejestr osób pomija samo imię, więc nic nie rozstrzyga znaczenia z kontekstu | „Salvador walczy na Haiti”, „prezydent Salvadoru Bukele” | E048 |
| T34 | Eufemizm kanału zamiast nazwy organizacji | autor kanału nazywa organizację omownie („siewcy pokoju” = CIA); żadna reguła nie zna tej frazy, więc nie powstaje encja organizacji | „W Wenezueli siewcy pokoju dostarczali informacje wywiadowcze…” | E050 |
| T36 | Filtr istotności kraju na próbce tekstu | LLM widzi początek i krótkie fragmenty, bez liczby wzmianek; może odrzucić szeroko omawiany kraj, a brak audytu uniemożliwia odtworzenie odpowiedzi | Haiti / Kolumbia (dok. #11237) | E054 |
| T37 | Data w roli nazwy wydarzenia | fraza „D miesiąca” bez roku („11 września”) oznacza w tekście znane wydarzenie, ale trafia tylko do `ner_temporal_candidates` jako zwykła data; kod nie odróżnia terminu kalendarzowego od nazwy zdarzenia, a reguła po przyimku pomyliłaby się na prawdziwych datach | „Po 11 września ze względu na masową inwigilację…” | E055 |
| T38 | Awaria geokodera zapisana jako trwały brak trafienia | `geocode()` zwracał `None` zarówno dla czystego braku trafienia (404), jak i dla awarii (timeout, 429, 5xx, brak klucza); `_get_or_create_geocode()` cache'owało każde `None` jako `resolved=false` i nigdy nie pytało ponownie | „Kraków”, „Katowice”, „Łódź”, „Lublin” bez potwierdzenia (cache z 2026-07-13) | E056 |
| T39 | Przypadek zależny bez mianownika w tekście tworzy nowy wpis rejestru organizacji | gdy dokument ma tylko formy zależne, `aggregate_entities_detailed` bierze formę powierzchniową (ścieżka nr 2), a rejestr dopasowuje tylko dokładnie po aliasie, więc każda nowa odmiana to osobna organizacja; do tego starsze wpisy mają zepsuty lemat jako `canonical_name`, a span ucięty na łączniku („Al-”) i człon rodzajowy („Grupa”) tworzą kolejne wpisy | „Departamentowi Sprawiedliwości” obok „departament sprawiedliwość”; „Polską Partię Socjalistyczną”; „Al-”, „Grupa Al-Kaidy” obok „Al-Kaida” | E057 |
| T40 | Przezwisko lub skrót osoby w transkrypcji, błędnie dopasowane w Wikidata | autor kanału nazywa osobę własnym przezwiskiem („DJ Vans” dla J.D. Vance'a) i dalej skraca je lub STT przekręca („Wansa”, „VAN”, „VANSAP”); jednowyrazowe „Wansa” przechodzi filtr nazwiska, bo to nazwisko człowieka z Wikidata, a LLM wybiera z zamkniętej listy kandydatów nie tę osobę; glosariusz kanału z wieloczłonową nazwą kanoniczną zostawia wariant „Vance” bez oryginalnych zapisów, więc chip znika z rozdziału | „zwany przeze mnie DJ Vansem”, „wycofał WANsa z negocjacji” | E059 |
| T41 | Skrócona nazwa organizacji jako osobna encja | autor pisze pełną nazwę raz, potem jej początek („Międzynarodowy Trybunał Karny” … „działania Międzynarodowego Trybunału”) albo samo rzeczowe określenie („trybunał”); rejestr organizacji dopasowuje tylko dokładnie, więc każda forma to osobny wiersz `orgName` i osobna organizacja; skrót bywa wieloznaczny w obrębie dokumentu (ICC i ICJ), a ręczne scalenie dopisuje globalny alias, który szkodzi innym dokumentom | „Międzynarodowego Trybunału”, „trybunał” obok „Międzynarodowy Trybunał Karny” | E065 |
| T42 | Medium (telewizja, gazeta, portal, agencja) jako miejsce odrzucone, ale bez organizacji | spaCy typuje nazwę medium jako `geogName`; klasyfikator kontekstu słusznie odpowiada `not_place`, lecz prompt traktował media jako „nie miejsce i nie organizacja”, więc werdykt `organization` (jedyny, który kieruje encję do rejestru organizacji) nigdy nie padał; encja zostaje odrzuconym miejscem i nie powstaje `orgName` | „Telewizja satelitarna Almasar poinformowała…”, „RT1”, „Wall Street Journal” | E066 |
| T43 | Odmiana skrótu zapisana przez STT jak osobne słowo (`AIU` zamiast `AI-u`) | polski miejscownik/dopełniacz skrótu AI jest zapisany przez transkrypcję jako jeden wyraz wielkimi literami; spaCy typuje go jako `orgName`, a rejestr organizacji tworzy osobną organizację zamiast liczyć wzmiankę jako „AI” | „zrobione w AIU, Photoshopie”, „w AIU, znaczy w Open AI” | E067 |
| T44 | Nazwa miejsca przekręcona przez STT, nieznana geokoderowi | transkrypcja zapisuje zagraniczną nazwę fonetycznie („Głasaw”, „Gasaw Sinaloa” zamiast Guasave); spaCy i klasyfikator kontekstu słusznie widzą miejsce, ale geokoder go nie zna (`resolved=false`), więc brak punktu na mapie i tagu `miejsce-*` | „operacji w Gasaw Sinaloa” | E068 |
| T45 | Rzeczownik pospolity z wielkiej litery jako organizacja, bez weryfikacji kontekstu | spaCy bierze wielką literę na początku zdania za nazwę własną i typuje `orgName`; w odróżnieniu od osób i miejsc organizacje nie miały oceny kontekstu, a rejestr tworzy organizację z każdej nowej nazwy | „Aresztowania zapoczątkowały walkę…”, „baobabu”, „demokrata” | E069 |
| T46 | Nazwa medium będąca pospolitym słowem | stacja nazywana jednym zwykłym słowem („Republika”), w transkrypcji małą literą — spaCy nie widzi encji, a rozstrzygnąć może tylko kontekst; globalny alias byłby błędem | „macie państwo republikę TVN do wyboru” | E073 |
| T47 | Nazwisko wchłonięte przez „miejsce” o tej samej pisowni | spaCy raz typuje obce nazwisko jako osobę, raz jako miejsce; reguła łączenia (przy remisie lub przewadze miejsca) kasuje osobę, a klasyfikator kontekstu potem odrzuca miejsce i osoby nic nie przywraca | „szczytu europejskiego Meloni wczoraj ostrzegła” | E074 |
| T48 | Krótka forma nazwy kraju jako osobne miejsce | tekst raz pisze pełną nazwę, potem skraca ją do jednego słowa („w Stanach”); gazetteer zna tylko pełną nazwę, więc powstają dwa miejsca. Samo słowo jest dwuznaczne (stany jako jednostki, wieś Stany), więc rozstrzyga wielka litera i pełna nazwa w tym samym dokumencie | „ucieczki do rodzin w Stanach bądź Wielkiej Brytanii” | E075 |
| T49 | Przymiotnik z nazwy morza jako osoba (błąd STT i mała litera) | span spaCy nie obejmuje „morzu” pisanego małą literą, więc zostaje sam przymiotnik: przekręcony („Kaspińskim”) wygląda jak nazwisko, poprawny („Kaspijskim”) odrzuca filtr POS; gazetteer mórz nie dostaje pełnej frazy | „na morzu Kaspińskim” | E076 |
| T50 | Dopełniacz obcego nazwiska jako osobna osoba | spaCy oznacza formę „X+a” jako mianownik i zostawia ją jako lemat, więc powstaje druga osoba; przy dwóch osobach o tym nazwisku i błędnych wpisach rejestru żaden wiersz nie dostaje linku | „Haftara” obok „Haftar” | E077 |
| T51 | Skrót nazwy organizacji do pospolitego rzeczownika | po pełnej nazwie tekst mówi samo „koalicja”; NER gubi pełną nazwę, a rejestr zakłada z rzeczownika organizację, do której globalnie pasuje każde użycie słowa | „Koalicja początkowo ogłosiła…” | E081 |
| T52 | Dwuznaczne słowo: skrót nazwy partii i rzeczownik pospolity | ta sama forma „Platforma” oznacza partię, serwis lub konstrukcję; globalny alias nie rozróżnia wzmianek | „rząd Platformy”, „domen Platformy”, „Platformy Wyrzutni” | E082 |
| T53 | Dwa przekłady jednej obcej nazwy jako osobne organizacje | obca nazwa ma więcej niż jeden poprawny polski przekład („watan” = ojczyzna / naród), a rejestr dopasowuje tylko dokładną nazwę lub alias, więc drugi przekład tworzy nowy rekord bez opisu | „Tarcza Narodu” obok „Tarcza Ojczyzny” | E083 |
| T54 | Przymiotnik kraju małą literą po rzeczowniku „wody” | spaCy nie oznacza frazy, a filtry małej litery i POS=ADJ w `aggregate_entities_detailed` odrzucają przymiotnik odkrajowy, więc wzmianka kraju nie jest liczona | „wodach libijskich” (dok. #11311) | E084 |
| T55 | Człowiek jako organizacja utrwalona pustym wpisem rejestru | spaCy losowo nadaje obcemu, przekręconemu przez STT nazwisku typ `orgName`, a rejestr zakłada organizację bez typu i opisu, która przy kolejnych odświeżeniach potwierdza błąd | „Gidi Eisencot” jako organizacja | E085 |
| T56 | Znana osoba nie trafia na listę kandydatów | Odmienione nazwisko przymiotnikowe idzie do Wikidata bez zmiany, a ranking trafności przy częstym nazwisku pomija najbardziej znaną osobę; LLM nie jest wtedy pytany albo nie ma kogo wybrać | „Czajkowskiego” bez osoby | E087 |
| T57 | Scalenie organizacji blokowane przez tabelę z kluczem RESTRICT | `merge()` przepinał dokumenty, aliasy, kraje i identyfikatory, ale nie `geo_event_organizations` (FK `ON DELETE RESTRICT`), więc organizacja będąca uczestnikiem wydarzenia z rejestru nie dawała się scalić (HTTP 500 „DB error”); podgląd scalenia też o tym nie mówił | organizacja 1074 „Partii Demokratycznej” (organizator wydarzenia 68) do 1816 „Partia Demokratyczna” | E090 |
| T58 | Przekręcone przez STT nazwisko dopasowane do nieżyjącej osoby z Wikidata | strażnik nazwiska przepuszczał wzmiankę, gdy pasowało samo imię, a LLM nie widział daty dokumentu ani lat życia kandydata; zły wybór utrwalał się jako globalny alias | „John Tun” → John Alexander Hammerton (zm. 1949) zamiast Johna Thune'a (doc #11287, #11326) | E093 |
| T59 | Region geopolityczny w odmianie jako osoba | spaCy typuje dopełniacz nazwy regionu jako `persName`, więc lista regionów (tylko typy miejsc) go nie widzi i wzmianki znikają | „gubernator Darfuru” | E109 |

Jeśli nowy przypadek nie pasuje do żadnej kategorii, dopisz nowy kod (T60,
...) zamiast naciągać istniejącą.

## Szablon wpisu

Kopiuj poniższy blok dla każdego nowego przypadku (Etap 7 workflow).
Numeruj kolejno (`E015`, `E016`, ...).

```markdown
### E0NN — <krótki tytuł> (dok. #<id albo "n/d">, PR #<nr albo "n/d">, <data>)

- **Typ encji:** geogName / placeName / persName / orgName
- **Kategoria:** T<n> — <nazwa kategorii z taksonomii, albo nowa>
- **Zdanie źródłowe:** "<dokładny cytat z document_chunks, Etap 1>"
- **Objaw:** <co użytkownik zobaczył w /read albo panelu encji>
- **Przyczyna źródłowa:** <który mechanizm/plik/funkcja zawiódł;
  albo: stare dane pod mechanizmem X naprawionym w PR #Y — Etap 2b>
- **Poprawka:** kod / dane / oba — <plik i funkcja albo tabela
  i operacja REST/SQL>
- **Test regresyjny:** `<ścieżka do testu>` (albo "brak — czysto danowa
  poprawka, sam wpis w ner_exclusions/ner_corrections dokumentuje przypadek")
- **Status:** żywy bug naprawiony w kodzie / stare dane naprawione pod już
  naprawionym mechanizmem / tylko dane bez zmiany kodu
```

## Dziennik przypadków

### E001 — Zgubiona odmiana w lemacie: "Morze Czerwone" / "Zjednoczone Emiraty Arabskie" (dok. n/d, PR #517, 2026-08-14)

- **Typ encji:** geogName/placeName oraz orgName (kraj błędnie otagowany jako organizacja)
- **Kategoria:** T2
- **Zdanie źródłowe:** przypadek ogólny, zweryfikowany na żywym dokumencie zawierającym oba warianty naraz; nazwa "Morze Czerwone" → lemat "Morze czerwony", "Zjednoczone Emiraty Arabskie" → lemat "Zjednoczyć Emirat Arabski" i błędny typ `orgName`.
- **Objaw:** `entity_text` w `/read` pokazywał gramatycznie niepoprawną, częściowo małoliterową frazę zamiast nazwy własnej.
- **Przyczyna źródłowa:** `Span.lemma_` spaCy konkatenuje lematy per-token i gubi zgodność przymiotnik-rzeczownik dla wieloczłonowych `geogName`/`placeName`/`orgName`.
- **Poprawka:** kod — sześć uzupełniających się zmian: `ner_client.py` (preferencja formy w mianowniku nad zepsutym lematem), `country_gazetteer.py` (dodano krótką formę "Emiraty Arabskie"), rozszerzenie sprawdzania kraju na `orgName`, `place_verification.py`/`entity_service.py` (przemianowanie po geokodowaniu + fizyczny merge zbieżnych wierszy), nowy `library/ner_corrections.py` jako ręczna siatka bezpieczeństwa.
- **Test regresyjny:** `test_ner_client.py`, `test_place_verification.py`
- **Status:** żywy bug naprawiony w kodzie.

### E002 — Jednowyrazowe miasta obcojęzyczne: "Omdurman", "Port Sudan" (dok. #9394, PR #525)

- **Typ encji:** geogName/placeName
- **Kategoria:** T3
- **Zdanie źródłowe:** "...w Omdurmanie..." (miasto wspomniane tylko w przypadku zależnym)
- **Objaw:** `geocode_cache.resolved=false` dla "Omdurmanie"; ten sam wzorzec dla "Port Sudanu"/"Port Sudanem".
- **Przyczyna źródłowa:** preferencja mianownika w `ner_client.py` działała tylko dla nazw wieloczłonowych — pojedyncze słowo w rzadkim przypadku zależnym nie miało z czego się skanonikalizować, więc do geokodera trafiała forma odmieniona.
- **Poprawka:** kod — nowy `library/city_gazetteer.py` (zamknięta lista miast konfliktu sudańskiego), wpięty w kanonikalizację `ner_client.py`; backfill `imports/fix_city_names.py`. Naprawiono też pokrewny bug: `is_gazetteer_match` chroni trafienie gazetteeru przed odrzuceniem przez `_is_truncated_lemma`.
- **Test regresyjny:** `test_city_gazetteer.py`
- **Status:** żywy bug naprawiony w kodzie + backfill danych.

### E003 — "Africa Corps" vs "Afrika Korps" — kolizja nazw organizacji (dok. n/d — seed rejestru, PR #517 / migracja `fa12f5be1ae2`)

- **Typ encji:** orgName
- **Kategoria:** T10
- **Zdanie źródłowe:** n/d — seed danych rejestru, nie diagnoza pojedynczego dokumentu.
- **Objaw:** mechanizm rozstrzygania kolizji przez LLM (`organization_ambiguous_aliases` + `select_ambiguous_alias_candidate_with_llm`) działał wcześniej tylko dla krótkich skrótów pisanych wielkimi literami (np. "RSF"). Pełna nazwa wieloczłonowa zawsze szła deterministyczną ścieżką `canonical_name`, więc "Africa Corps" zawsze trafiałoby do tej samej organizacji bez sprawdzenia kontekstu zdania.
- **Przyczyna źródłowa:** `entity_service.py` nie wywoływał sprawdzenia niejednoznaczności dla nazw innych niż krótkie skróty.
- **Poprawka:** kod — `entity_service.py` wywołuje `ambiguous_alias_candidates()` dla każdej wzmianki `orgName` niezależnie od kształtu nazwy (sprawdzenie jest tanie i nic nie zmienia, dopóki kolizja nie została jawnie skuratorowana); migracja `fa12f5be1ae2` zasiewa kolizję "Africa Corps" — rosyjska formacja paramilitarna 2023+ podległa rosyjskiemu MON, faktyczny następca Grupy Wagnera, vs niemiecki *Afrika Korps* z II wojny światowej — jako dwie osobne organizacje + wpis w `organization_ambiguous_aliases` z `context_hint`.
- **Test regresyjny:** `test_organization_registry.py` (przypadki SAF jako wzorzec + Africa Corps)
- **Status:** żywy bug naprawiony w kodzie (rozszerzenie istniejącego mechanizmu na nowy kształt danych).

### E004 — Geokodowanie "Al-Faszir" przez alias angielski/OSM (dok. #9394, PR #533)

- **Typ encji:** geogName/placeName
- **Kategoria:** T5
- **Zdanie źródłowe:** wzmianka miasta "Al-Faszir" w polskiej pisowni.
- **Objaw:** LocationIQ nie rozwiązywał polskiej pisowni "Al-Faszir" — zapytanie trafiało w niepowiązaną uliczkę w Kairze zamiast czystego miss.
- **Przyczyna źródłowa:** OSM indeksuje miasto pod angielską transliteracją "El Fasher"/"Al Fashir" (inne "sh"/"f" niż polskie "sz").
- **Poprawka:** kod — nowy `library/geocode_aliases.py`; `place_verification._get_or_create_geocode()` próbuje alias dopiero po nieudanym `is_plausible_match()` na polskim zapytaniu, a trafienie relabeluje z powrotem na oryginalne polskie query, żeby pisownia encji/tagów nigdy nie wyciekła angielskiego aliasu.
- **Test regresyjny:** `test_geocode_aliases.py`
- **Status:** żywy bug naprawiony w kodzie.

### E005 — Próg dopasowania dla aliasu Al-Faszir (dok. #9394, PR #534)

- **Typ encji:** geogName/placeName
- **Kategoria:** T5 (doprecyzowanie E004)
- **Zdanie źródłowe:** j.w. (E004)
- **Objaw:** zapytanie z aliasem "El Fasher, Sudan" wciąż nie przechodziło `is_plausible_match()` (wynik 0.64 < próg 0.75).
- **Przyczyna źródłowa:** dopisanie sufiksu kraju do zapytania obniżało wynik dopasowania string-vs-part, mimo że sam "El Fasher" bez kraju dawał 0.89 i trafiał we właściwy węzeł OSM — zweryfikowane ręcznie na żywym LocationIQ.
- **Poprawka:** kod — usunięcie sufiksu kraju z aliasu w `geocode_aliases.py`.
- **Test regresyjny:** `test_geocode_aliases.py` (rozszerzony)
- **Status:** żywy bug naprawiony w kodzie.

### E006 — "Al-Faszirze Emiraty" — sklejony span (dok. #9394, PR #535)

- **Typ encji:** geogName/placeName
- **Kategoria:** T1
- **Zdanie źródłowe:** "...w Al-Faszirze. Emiraty miały..." (brak przecinka między zdaniami)
- **Objaw:** geokodowanie poprawnie failowało na zlepionym tekście, ale zepsuty span nigdy nie był dzielony — wisiał jako unresolved w `document_entities` i pokazywał się w czytniku.
- **Przyczyna źródłowa:** spaCy scaliło miejsce z wiodącą nazwą kraju z następnego zdania w jeden span `geogName`/`placeName`.
- **Poprawka:** kod — `place_verification.py` retry'uje nieudane geokodowanie, sprawdzając czy brzeg `entity_text` to pełna wzmianka kraju (`country_gazetteer.strip_country_edge()`, reużycie istniejącego gazetteeru ~190 krajów), odcina go i kanonikalizuje resztę przez city/geo-feature gazetteer.
- **Test regresyjny:** `test_place_verification.py`, `test_country_gazetteer.py`
- **Status:** żywy bug naprawiony w kodzie. Przypadek referencyjny workflow (Etap Cel).

### E007 — Samodzielny demonim "saudyjski" nie odcinał się od sklejonego span-u (dok. #9394, PR #537)

- **Typ encji:** geogName/placeName
- **Kategoria:** T1 (doprecyzowanie E006)
- **Zdanie źródłowe:** "...wizyty w Białym Domu saudyjski książę koronny..." (brak przecinka po "Domu")
- **Objaw:** zlepiony span "Białym Domu saudyjski" nie odzyskiwał się przez `_retry_after_stripping_country()`.
- **Przyczyna źródłowa:** "Arabia Saudyjska" miała w gazetteerze tylko dwuczłonowy wariant frazowy ("arabi\* saudyjsk\*"); samodzielny przymiotnik "saudyjski" nigdy nie dawał pełnego dopasowania.
- **Poprawka:** kod — `country_gazetteer.py` rozpoznaje teraz też samodzielny demonim jako brzeg do odcięcia.
- **Test regresyjny:** `test_country_gazetteer.py`
- **Status:** żywy bug naprawiony w kodzie.

### E008 — "Lotnisko" jako geogName (dok. #9394, PR #538)

- **Typ encji:** geogName/placeName
- **Kategoria:** T8
- **Zdanie źródłowe:** "Lotnisko w Chartumie wciąż nie obsługuje..."
- **Objaw:** LocationIQ trafił w niepowiązane miejsce o tej samej nazwie (dzielnica Warszawy); `confirm_places_with_llm` nie złapał niedopasowania, bo widzi tylko tekst powierzchniowy, nie tożsamość rozwiązanego miejsca.
- **Przyczyna źródłowa:** spaCy oznaczyło rzeczownik pospolity na początku zdania jako samodzielną nazwę własną — ten sam mechanizm co istniejące wpisy `ner_exclusions` dla "kraj"/"unia"/"Teza".
- **Poprawka:** tylko dane — `POST /ner_exclusions` (id=15), bez zmiany kodu.
- **Test regresyjny:** brak — wpis w `ner_exclusions` jest samodokumentujący.
- **Status:** tylko dane, bez zmiany kodu.

### E009 — "Kordofanu Północnego" — region w dopełniaczu (dok. #9394, PR #539)

- **Typ encji:** geogName/placeName
- **Kategoria:** T2 / T3
- **Zdanie źródłowe:** jedyna wzmianka w dokumencie, w dopełniaczu, nigdy w mianowniku.
- **Objaw:** nierozwiązany zepsuty lemat wysłany do LocationIQ trafiał w niepowiązaną warszawską stację wodociągów (poprawnie odrzuconą przez `is_plausible_match()`), zostawiając realny sudański stan nierozwiązanym.
- **Przyczyna źródłowa:** ten sam bug zgubionej odmiany co miasta/cechy geograficzne (T2), ale dla trzeciej kategorii nazw — regionów administracyjnych/stanów — dotąd nieobjętej żadnym gazetteerem.
- **Poprawka:** kod — nowy `library/region_gazetteer.py` (ten sam wzorzec zamkniętej listy co jego dwaj sąsiedzi), wpięty do agregacji w `ner_client.py` i do fallbacku odcinania kraju w `place_verification.py`.
- **Test regresyjny:** `test_region_gazetteer.py`
- **Status:** żywy bug naprawiony w kodzie.

### E010 — Syntetyczne geokodowanie makroregionów: Sahel, Bliski Wschód (dok. #9394, PR #540)

- **Typ encji:** geogName/placeName
- **Kategoria:** T7
- **Zdanie źródłowe:** wzmianka "Sahel" — w rzeczywistości konkretna prowincja Burkina Faso, ale użyta w tekście jako region geopolityczny.
- **Objaw:** żywe zapytanie albo trafiało fałszywie w niepowiązane miejsce o tej samej nazwie ("Kaukaz" → polska wieś, "Bliski Wschód" → warszawska restauracja), albo w ogóle nie trafiało (poprawnie odrzucone przez `is_plausible_match()`).
- **Przyczyna źródłowa:** regiony geopolityczne nawracające w reportażu (Sahel, Bliski Wschód...) nie mają jednego wiarygodnego geokodowalnego punktu w LocationIQ.
- **Poprawka:** kod — nowy zamknięty gazetteer kanonikalizujący te nazwy w NER; `place_verification.py` syntetyzuje przybliżony centroid zamiast w ogóle pytać LocationIQ.
- **Test regresyjny:** `test_place_verification.py` (przypadek syntetycznego centroidu)
- **Status:** żywy bug naprawiony w kodzie (nowa funkcjonalność, nie tylko fix).

### E011 — "Kosti" przegrywa ranking z zamkiem "Kost" w Czechach (dok. #9394, PR #541)

- **Typ encji:** geogName/placeName
- **Kategoria:** T4
- **Zdanie źródłowe:** wzmianka "Kosti" (stolica stanu Biały Nil, Sudan).
- **Objaw:** bare-query ranking LocationIQ faworyzuje niepowiązany zamek; trafienie poprawnie odrzucone przez allowlistę klas OSM w `is_plausible_match()`, ale bez dalszego retry.
- **Przyczyna źródłowa:** zapytanie z dopisanym krajem ("Kosti, Sudan") zwraca właściwe trafienie, ale traci na tym samym problemie ze scoringiem string-vs-part co Al-Faszir/El Fasher (E005).
- **Poprawka:** kod — nowa `geocode_country_hint()` obok `geocode_alias()` w `geocode_aliases.py`; `countrycodes` przekazywany jako osobny parametr API LocationIQ (obciąża ranking, nie dotyka tekstu zapytania porównywanego w `is_plausible_match()`), wpięty jako trzeci fallback w `place_verification.py`.
- **Test regresyjny:** `test_geocode_aliases.py`
- **Status:** żywy bug naprawiony w kodzie.

### E012 — "Biały Dom" / "Kreml" jako organizacja, nie miejsce (dok. #9394 / #9345, PR #542)

- **Typ encji:** geogName/placeName → przetypowane na orgName
- **Kategoria:** T6
- **Zdanie źródłowe:** "wizyta w Białym Domu" (#9394); "Na Kremlu rozumieją, że..." (#9345)
- **Objaw:** metonimiczne wzmianki siedziby władzy utykały na zawsze jako nierozwiązane `geogName` — najlepsze dopasowanie LocationIQ dla gołej nazwy siedziby rządu to zwykle niepowiązany budynek gdzie indziej (Moskwa dla "Biały Dom", czeska restauracja dla "Kremlu"), poprawnie odrzucane przez `is_plausible_match()`.
- **Przyczyna źródłowa:** klasyfikator kontekstu miejsc miał tylko dwa werdykty (`place`/`not_place`) — nie rozpoznawał trzeciej kategorii: metonimii instytucjonalnej.
- **Poprawka:** kod — `place_context_classifier.py` zyskuje trzeci werdykt `organization` i działa też nad kandydatami, które w ogóle się nie zgeokodowały. Wysokopewny werdykt `organization` przepisuje typ encji na `orgName` i rozwiązuje przez istniejący globalny `organization_registry.py` (ten sam rejestr, do którego trafiają Kreml/Pentagon, gdy spaCy sam otaguje wzmiankę jako `orgName`), scalając z istniejącym wierszem `orgName` zamiast łamać unikalny constraint `entity_type`/`entity_text`.
- **Test regresyjny:** regresje wprost dla obu dokumentów — #9394 zostaje miejscem (bez reklasyfikacji, literalna wizyta), #9345 jest przepisany i trafia do rejestru organizacji.
- **Status:** żywy bug naprawiony w kodzie.

### E013 — Organizacja 485 (ECFR) — canonical_name to surowy zepsuty lemat (dok. #9394, PR #543 — przykład Etapu 2b)

- **Typ encji:** orgName
- **Kategoria:** T11 (stare dane) — pierwotna przyczyna T2
- **Zdanie źródłowe:** jedyna wzmianka "Europejskiej Rady Spraw Zagranicznych" w dopełniaczu.
- **Objaw:** Organization 485 utworzona 2026-08-14 z `canonical_name` = "europejski rada sprawa zagraniczny" — surowy, zepsuty lemat spaCy.
- **Przyczyna źródłowa:** rekord powstał tydzień przed wdrożeniem poprawki Faza 1/5 (E001, PR #517), która rozszerzyła preferencję formy w mianowniku na wzmianki `orgName` występujące wyłącznie w dopełniaczu. Mechanizm w obecnym kodzie już poprawnie obsługuje ten kształt danych (identycznie jak istniejące testy dla sił zbrojnych Sudanu) — to **nie** żywy bug.
- **Poprawka:** brak zmiany kodu; utrwalono dokładny rzeczywisty kształt danych jako test regresyjny, żeby przyszła regresja mechanizmu została złapana.
- **Test regresyjny:** `test_ner_client.py` (nowy przypadek w istniejącej rodzinie testów preferencji mianownika)
- **Status:** tylko dane / stare dane pod już naprawionym mechanizmem — podręcznikowy przykład procedury Etapu 2b workflow.

### E014 — Osierocony prefiks "Al-" jako placeName (dok. #9394, PR #545)

- **Typ encji:** geogName/placeName (fałszywy pozytyw)
- **Kategoria:** T9
- **Zdanie źródłowe:** "Omara al-Baszira" — spaCy rozbiło na `persName` "Baszir" (poprawnie rozwiązane) + osobny fragment "Al-" otagowany jako `placeName`, najprawdopodobniej "zagruntowany" przez wzmianki "Al-Faszir"/"Al-Ubajid" gdzie indziej w tym samym dokumencie.
- **Objaw:** bezsensowny, kilkuznakowy fragment "Al-" widoczny w panelu miejsc.
- **Przyczyna źródłowa:** fałszywy pozytyw spaCy — artefakt segmentacji arabskiego przedrostka, sprzyjany przez gęstość podobnych nazw własnych w tym samym dokumencie.
- **Poprawka:** tylko dane — nowa globalna reguła `ner_exclusions` (id=16, `POST /ner_exclusions`); zepsuta encja w dokumencie (`document_entities.id=13026`) usunięta przez `DELETE /website_entities/13026`.
- **Test regresyjny:** regresja dodana jako test dokumentujący dokładnie ten przypadek (bez zmiany kodu produkcyjnego).
- **Status:** tylko dane, bez zmiany kodu.

### E015 — Recovery "Al-Faszirze Emiraty" blokuje całą weryfikację miejsc (dok. #9394, 2026-08-23)

- **Typ encji:** geogName/placeName
- **Kategoria:** T12 — kolizja kanonikalizacji w transakcji (wtórna wobec T1)
- **Zdanie źródłowe:** "Według doniesień w miesiącach poprzedzających masakrę w Al-Faszirze Emiraty miały jednak zwiększyć dostawy broni."
- **Objaw:** job `entity_enrichment` kończył się statusem `done`, ale z ostrzeżeniem `UniqueViolation` dla `(9394, geogName, "Al-Faszir")`; rollback weryfikacji miejsc zostawiał bez geokodowania także niezależne encje (`Omdurman`, `Kordofan Północny`, `Sahel`, `Biały Dom` itd.).
- **Przyczyna źródłowa:** poprawka T1 z PR #535 zmieniała `entity_text` odzyskanego spanu na `Al-Faszir` w pętli geokodowania. Gdy dokument zawierał już czysty `Al-Faszir`, następne zapytanie ORM wywoływało autoflush przed `_canonicalize_and_merge_places()`, naruszając unikalność `(document_id, entity_type, entity_text)`.
- **Poprawka:** kod — `place_verification.verify_document_places()` zachowuje źródłowy tekst do etapu `_canonicalize_and_merge_places()`, przekazuje jedynie odzyskany geokod i scala oba wiersze zanim zmieni nazwę. Równolegle `city_gazetteer.py` kanonikalizuje "Gazę" do "Gaza".
- **Doprecyzowanie cache:** `_get_or_create_geocode()` aktualizuje negatywny wpis cache dla znanego makroregionu do syntetycznego centroidu, więc stary miss `Sahel` nie blokuje już fallbacku z E010.
- **Test regresyjny:** `backend/tests/unit/test_place_verification.py` (odzyskany i czysty `Al-Faszir` w jednym dokumencie), `backend/tests/unit/test_city_gazetteer.py`, `backend/tests/unit/test_ner_client.py` ("Gazę" → "Gaza").
- **Status:** żywy bug naprawiony w kodzie; wymaga ponownego wzbogacenia dokumentu #9394 po wdrożeniu.

### E016 — Krytyczny rollback weryfikacji miejsc oznaczony jako sukces joba (dok. #9394, 2026-08-23)

- **Typ encji:** n/d — niezawodność workflow NER
- **Kategoria:** T12 — kolizja kanonikalizacji w transakcji
- **Zdanie źródłowe:** n/d — wtórny objaw E015.
- **Objaw:** `entity_enrichment` dla #9394 zapisywał status `done` z `result.warnings`, mimo że rollback `verify_places` anulował geokodowanie i klasyfikację kontekstu całego dokumentu.
- **Przyczyna źródłowa:** `execute_entity_enrichment()` łapał każdy wyjątek etapów `verify_places` i `resolve_persons`, zwracał jego tekst jako warning, a `worker.py` poprawnie interpretował zwrócony wynik jako sukces.
- **Poprawka:** kod + migracja — krytyczne błędy etapów propagują `EntityEnrichmentCriticalError`; błędy integralności przechodzą bezpośrednio do `needs_intervention`, błędy przejściowe są retryowane (30 s / 120 s / 600 s), a po ostatniej próbie również kończą się `needs_intervention`. Lookup infrastruktury pozostał etapem opcjonalnym i może zwrócić warning.
- **Test regresyjny:** `backend/tests/unit/test_entity_enrichment_service.py`, `backend/tests/unit/test_worker.py`.
- **Status:** żywy bug naprawiony w kodzie; wymaga deployu migracji i obrazu backendu.

### E017 — Generyczne nazwy „Huty” i „Południe” uznane za konkretne miejsca (dok. #10753, PR n/d, 2026-10-10)

- **Typ encji:** geogName / placeName
- **Kategoria:** T13 — rzeczownik pospolity lub kierunek geograficzny jako nazwa miejsca.
- **Zdanie źródłowe:** nie przytoczono — diagnoza oparta na zgłoszeniu dla dokumentu #10753, bez odczytu bazy NAS.
- **Objaw:** „Huty” otrzymały lokalizację wsi na Ukrainie (query `Huti`), a „Południe” lokalizację dzielnicy Koszyc; powstały nieuzasadnione tagi miejsc.
- **Przyczyna źródłowa:** trafienie geokodera było traktowane jako podstawa kanonikalizacji i scalania, a próg wzmianek oraz LLM istotności nie wymagały rozstrzygnięcia wieloznaczności przez człowieka.
- **Poprawka:** kod + migracja — `generic_place_names` sprawdza całe nazwy, warianty i propozycję przed scalaniem; status `needs_review` blokuje automatyczne tagowanie i zaakceptowane współrzędne. Człowiek zatwierdza konkretną propozycję przez `confirm_place`; audyt `place_confirmed` odtwarza wybraną lokalizację po refreshu, późniejsze DELETE wygrywa. Skrypt `reconcile_generic_place_tags.py` usuwa wyłącznie tagi bez wsparcia innej zaakceptowanej encji i nie zmienia globalnego cache.
- **Test regresyjny:** `backend/tests/unit/test_generic_place_names.py`, `test_entity_overrides.py`, `test_flask_endpoints_entities.py`, `test_entity_service.py`, `test_place_context_classifier.py`.
- **Status:** żywy bug naprawiony w kodzie; dane #10753 niezmienione, migracja i rekonsyliacja nieuruchomione.

### E018 — "Arsenał Huti" jako organizacja zamiast "Huti" (dok. #10756, 2026-10-11)

- **Typ encji:** orgName
- **Kategoria:** T8 — rzeczownik pospolity jako nazwa własna (doklejony do nazwy własnej na początku nagłówka)
- **Zdanie źródłowe:** "## Arsenał Huti" (nagłówek sekcji w `text_md`; w treści pod nim: "Eksperci szacują, że Huti mają od 100 do 200 dalekosiężnych pocisków balistycznych…")
- **Objaw:** w panelu encji dokumentu obok "Huti" (14 wzmianek) pojawiła się osobna organizacja "Arsenał Huti" (1 wzmianka).
- **Przyczyna źródłowa:** spaCy `pl_core_news_lg` oznaczył cały dwuwyrazowy nagłówek jako jeden `orgName`; "Arsenał" jest wielką literą tylko dlatego, że otwiera nagłówek. `organization_registry` dopasowuje wyłącznie dokładnie, więc założył nową organizację #851. Rekordy powstały dziś na aktualnym kodzie — to nie stare dane (Etap 2b).
- **Poprawka:** dane — reguła `ner_corrections` #8 (`Arsenał Huti` → `Huti`, `orgName`, global; działa na kolejne dokumenty i scala liczniki), w dok. #10756 usunięty wiersz `document_entities` #14977 i `mention_count` "Huti" podniesiony do 15, organizacja #851 usunięta (nie scalana, żeby "Arsenał Huti" nie został aliasem).
- **Opcja na przyszłość (nie wdrożona):** spłaszczanie wielkości liter pierwszego słowa nagłówka markdownowego przed NER — dopiero po zebraniu kilku podobnych przypadków.
- **Test regresyjny:** brak — czysto danowa poprawka, wpis w `ner_corrections` #8 dokumentuje przypadek.
- **Status:** tylko dane bez zmiany kodu

### E019 — „Izraelczyków” pozostaje miejscem po werdykcie `not_place/high` (dok. #10756, PR #803, 2026-10-11)

- **Typ encji:** placeName
- **Kategoria:** T14 — werdykt klasyfikatora kontekstu bez skutku na encji.
- **Zdanie źródłowe:** "Iran ma wiele obciążeń, więc chce odwrócić uwagę Amerykanów i Izraelczyków, tak aby linia frontu przebiegała w Sanie, a nie w Teheranie."
- **Objaw:** „Izraelczyków” (`document_entities.id=14994`, geokodowanie nierozwiązane) nadal widoczne jako miejsce mimo werdyktu `not_place/high` z uzasadnieniem „grupa narodowościowa, a nie miejsce”. Ten sam problem dotyczył „Amerykanów”, „Qasef” (dron), „Scud” (pocisk), „al-Muslimi” (nazwisko) i „Zachodzie”.
- **Przyczyna źródłowa:** `verify_document_places()` zapisywało `dropped=True` w `NerContextClassification` i usuwało rozpoznane miejsce z grup do tagowania, ale nie zmieniało statusu `DocumentEntity`; ścieżka nierozwiązanego geokodowania tylko zapisywała audyt.
- **Poprawka:** kod — `backend/library/place_verification.py` ustawia `place_verification_status='rejected'` i `place_review_reason='context_not_place'` w obu ścieżkach dla `not_place/high`. Zachowuje wiersz, audyt, ochronę `confirmed`/`source='manual'` i osobną reklasyfikację `organization`. `place_needs_review()` blokuje dalsze tagowanie; API zwraca `verified=false`, panel przygasza encję, mapa ją pomija. Dane dokumentu #10756: 7 wierszy z werdyktem `not_place/high` (id 14971, 14974, 14990, 14991, 14994, 14998, 15002) ustawiono SQL-em na `rejected`/`context_not_place` (stan identyczny z tym, który nowy kod ustawia sam); endpoint `reject_place` nie nadawał się, bo wymaga statusu `needs_review`.
- **Test regresyjny:** `backend/tests/unit/test_place_verification.py::test_context_not_place_rejects_entity` (obie ścieżki, ponowne uruchomienie, organizacja i niska pewność) oraz `test_context_not_place_preserves_human_decision` (decyzje człowieka).
- **Status:** żywy bug naprawiony w kodzie.

### E020 — „Al-muslimi" jako osoba i miejsce naraz; brak wglądu w decyzje automatyczne (dok. #10756, 2026-10-12)

- **Typ encji:** geogName/placeName obok persName
- **Kategoria:** T14 — werdykt klasyfikatora kontekstu bez skutku widocznego dla użytkownika.
- **Zdanie źródłowe:** wzmianki o badaczu Farei al-Muslimim; ten sam token spaCy oznaczył raz jako `persName`, raz jako `geogName`.
- **Objaw:** w panelu encji „Al-muslimi" widniało jednocześnie jako osoba (poprawnie, Wikidata Q15991776) i jako przygaszone miejsce (`rejected` po poprawce E019).
- **Przyczyna źródłowa:** NER zapisuje etykiety jako osobne wiersze `(entity_type, lemma)`, więc podwójne oznaczenie jest możliwe; klasyfikatory kontekstu rozstrzygają je poprawnie (`person` oraz `not_place/high`), ale tabela `ner_context_classifications` nie była nigdzie wystawiona, więc nie dało się ocenić tych decyzji bez SQL-a, a odrzucone miejsca zostawały widoczne.
- **Poprawka:** kod — read-only `GET /ner_context_decisions` (`library/ner_decisions.py`), strona `/ner-decisions` z filtrami w URL i paginacją, odrzucone miejsca ukryte w panelu encji i w czytniku, a w panelu zwijany wiersz „Odrzucone miejsca (N)" z uzasadnieniem klasyfikatora.
- **Test regresyjny:** `backend/tests/unit/test_ner_decisions.py`, `rejectedPlaces.test.tsx`, `nerDecisions.test.tsx`.
- **Status:** żywy bug naprawiony w kodzie (funkcja przeglądowa); brak zmian w danych.

### E021 — „Izraelczyków” / „Amerykanów” jako metonimiczne wzmianki krajów (dok. #10756, 2026-10-12)

- **Typ encji:** placeName
- **Kategoria:** T15 — etnonim jako miejsce.
- **Zdanie źródłowe:** "Iran ma wiele obciążeń, więc chce odwrócić uwagę Amerykanów i Izraelczyków, tak aby linia frontu przebiegała w Sanie, a nie w Teheranie."
- **Objaw:** NER zwraca etnonimy jako `placeName`/`NOUN` z odmienionymi lematami; klasyfikator odrzuca je jako `not_place`, tracąc oczekiwane wzmianki Stanów Zjednoczonych i Izraela.
- **Przyczyna źródłowa:** dokładna lista `demonyms` nie obejmuje odmiany nazw mieszkańców. E019 poprawia odrzucanie nie-miejsc, ale nie realizuje zaakceptowanej metonimii mieszkańcy → kraj.
- **Poprawka:** kod — `demonym_patterns` w `backend/data/ner_normalization.json` obejmuje 13 rodzin (Izrael, Stany Zjednoczone, Iran, Rosja, Ukraina, Chiny, Jemen, Arabia Saudyjska, Syria, Liban, Polska, Francja, Wielka Brytania). `ner_normalization.py` kompiluje wzorce raz, pomija błędny regex z ostrzeżeniem i dopasowuje całą formę po `unidecode().casefold()`, po dokładnym `demonyms`, przed istniejącym fallbackiem kraju. Wyłącznie zamknięte końcówki; brak otwartych prefiksów i dopasowania „Polkowice”. Agregacja zachowuje warianty i sumuje liczniki pod krajem; filtry etykiet, POS i małej litery pozostają bez zmian. Istniejący fallback dla „Niemcy”/„Niemiec” i „Izraelski” pozostaje; nowe wzorce ich nie obejmują. Dane #10756 naprawione osobno, poza tą zmianą kodu.
- **Test regresyjny:** `backend/tests/unit/test_ner_normalization.py` — odmiana wszystkich rodzin, negatywne dopasowania samych wzorców, niezmieniony fallback, cache i błędny regex; `backend/tests/unit/test_ner_client.py::TestAggregateNormalization::test_doc_10756_demonyms_merge_with_country_mentions` — rzeczywiste zdanie, scalenie z osobnymi wzmiankami krajów, liczniki i warianty; dodatkowo ochrona filtrów i wariantu „Turcy”.
- **Status:** żywy bug naprawiony w kodzie; dane #10756 naprawione osobno

### E022 — „Zachodzie” jako blok polityczno-kulturowy (dok. #10756, PR n/d, 2026-10-12)

- **Typ encji:** geogName / placeName → orgName.
- **Kategoria:** T17 — znaczenie polityczne vs. kierunek geograficzny.
- **Zdanie źródłowe:** „Ciągle myślę o tym, kiedy obudzę się z wiadomością o ataku Huti gdzieś na Zachodzie.”
- **Objaw:** „Zachodzie” otrzymało werdykt `not_place` z uzasadnieniem „kierunek geograficzny lub region”, choć oznaczało kraje bloku polityczno-kulturowego.
- **Przyczyna źródłowa:** `_SYSTEM_PROMPT` w `library/place_context_classifier.py` opisywał `organization` jako metonimię siedziby instytucji, bez wskazania politycznego znaczenia „Zachodu”.
- **Poprawka:** kod + dane — prompt rozróżnia blok (`organization/high` przy jednoznacznym kontekście), kierunek i fragment innej nazwy własnej (`not_place`, np. „Polskie Siły Zbrojne na Zachodzie”, „Front Zachodni”); istniejąca ścieżka `_reclassify_as_organization` korzysta z aliasów organizacji „Państwa Zachodu” (org 106). Aliasy i kraje bloku pozostają danymi rejestru organizacji, nie listą w kodzie. Polityczne znaczenie występuje też w dok. #8990, #9170 i #9353; dok. #9367 dotyczy formacji z II wojny światowej.
- **Test regresyjny:** `backend/tests/unit/test_place_context_classifier.py::test_prompt_distinguishes_western_bloc_from_direction_and_formation_name` oraz `backend/tests/unit/test_place_verification.py::test_unresolved_west_routes_bloc_but_rejects_formation_fragment` — oba typy nierozwiązanej encji, zamockowane werdykty `organization/high` dla dok. #10756 i `not_place/high` dla dok. #9367; bez sieci i wywołań LLM.
- **Status:** żywy bug naprawiony w kodzie + dane rejestru (org 106) i 5 dokumentów przekonwertowanych ręcznie przez to_organization; dok. 9367 świadomie pominięty (Polskie Siły Zbrojne na Zachodzie)

### E023 — „Rijadzie” bez kanonikalizacji do „Rijad”, geokoder trafia w ambasadę (dok. #10770, 2026-10-14)

- **Typ encji:** placeName
- **Kategoria:** T3 — brak nominatiwu w tekście / rzadka nazwa obcojęzyczna.
- **Zdanie źródłowe:** "Władze Arabii Saudyjskiej do soboty przedłużyły zamknięcie międzynarodowego lotniska im. króla Chalida w Rijadzie - poinformował Reuters."
- **Objaw:** w panelu encji dokumentu pojawiło się miejsce „Rijadzie” (miejscownik) zamiast „Rijad”, z przypiętym geokodem „Ambasada RP w Rijadzie” (`geocode_cache.resolved=false`).
- **Przyczyna źródłowa:** spaCy zostawił miejscownik jako lemat, a `library/city_gazetteer.py` (zamknięta lista) nie miał wpisu dla Rijadu, więc do geokodera trafiło zapytanie „Rijadzie”. Samo zapytanie „Rijad” geokoduje się poprawnie (`type=city`).
- **Poprawka:** kod + dane — wpis `("Rijad", ("rijad*",))` w `city_gazetteer.py`; rekord `document_entities` 15194 naprawiony osobno w danych.
- **Test regresyjny:** `backend/tests/unit/test_city_gazetteer.py::TestCanonicalCityName::test_matches_every_inflected_form_of_rijad`
- **Status:** żywy bug naprawiony w kodzie + dane dok. #10770 naprawione osobno

### E024 — „Airmen” i „Chalida” jako miejsca (dok. #10770, 2026-10-14)

- **Typ encji:** placeName
- **Kategoria:** T9 — fałszywy pozytyw spaCy / artefakt segmentacji.
- **Zdanie źródłowe:** "Agencja Reutera, powołując się na wydany przez władze lotnicze dokument **NOTAM** (Notice to Airmen), poinformowała, że do soboty 17 października przedłużono zamknięcie międzynarodowego lotniska im. króla Chalida w Rijadzie".
- **Objaw:** „Airmen” zgeokodowało się do Tuskegee Airmen National Historic Site (USA), a „Chalida” (część nazwy lotniska) do wsi w Tajlandii.
- **Przyczyna źródłowa:** rozwinięcie angielskiego skrótu oraz imię króla w nazwie lotniska oznaczone jako `placeName`; klasyfikator kontekstu zaakceptował je jako lokalizację lotniska, a geokoder dopasował niepowiązane homonimy.
- **Poprawka:** dane — wpisy `ner_exclusions` (global, `placeName`) dla „Airmen” i „Chalida” oraz usunięcie encji 15189 i 15191. Osobna encja `persName` „Chalida” (król) zostaje.
- **Test regresyjny:** brak — czysto danowa poprawka, sam wpis w `ner_exclusions` dokumentuje przypadek
- **Status:** tylko dane bez zmiany kodu

### E025 — „Huti” jako miejsce geokodowane do wsi „Huty” (dok. #10770 i 6 innych, 2026-10-14)

- **Typ encji:** placeName (obok poprawnej orgName „Huti”, org 57)
- **Kategoria:** T4 — homonim geograficzny.
- **Zdanie źródłowe:** "Przypomnijmy, że w wyniku ataków jemeńskich **Huti** na lotnisko w Rijadzie **zginęło w ostatnich dniach co najmniej 18 osób**."
- **Objaw:** w panelu encji obok organizacji „Huti” pojawiało się miejsce „Huti” (w dok. #10753 ręcznie wpisane „Huty”) z geokodem wsi „Huty” w obwodzie charkowskim (`geocode_cache` id 643, `resolved=true`).
- **Przyczyna źródłowa:** spaCy oznacza tę samą wzmiankę jako orgName i placeName; geokoder dopasowuje placeName „Huti” do niepowiązanej ukraińskiej wsi. Grupa jest już poprawnie w rejestrze organizacji (org 57).
- **Poprawka:** dane — globalny wpis `ner_exclusions` (`placeName`, „Huti”, id 19) oraz usunięcie placeName „Huti” z dok. #9348, #9353, #9355, #9356, #9358, #9380, #10770 i „Huty” z #10753. Organizacje „Huti” zostały.
- **Test regresyjny:** brak — czysto danowa poprawka, sam wpis w `ner_exclusions` dokumentuje przypadek
- **Status:** tylko dane bez zmiany kodu

### E026 — „Arabię” ucięte przed „Saudyjską” (8 dokumentów, 2026-10-14)

- **Typ encji:** placeName
- **Kategoria:** T1 — sklejony/ucięty span NER.
- **Zdanie źródłowe:** „Agencja AFP podkreśliła, że było to "najkrwawsze uderzenie" na Arabię Saudyjską od ponad dekady.”
- **Objaw:** osobna „Arabia” z geokodem „Półwysep Arabski” (niezweryfikowany, szary chip) obok poprawnej „Arabii Saudyjskiej”; dotyczy dok. #10770, #9204, #9348, #9353, #9354, #9355, #9356 i #10756.
- **Przyczyna źródłowa:** spaCy ucina span po „Arabię” lub „Arabii”, zwracając lemat „Arabia”, choć kolejnym słowem w źródle jest forma „Saudyjsk*”.
- **Poprawka:** kod — zamknięta reguła w `ner_client.py` rozszerza span o następne słowo „Saudyjsk*” na podstawie offsetów względem okna, ustawia lemat „Arabia Saudyjska” i pozostawia scalenie istniejącej kanonikalizacji; sama „Arabia”, brak offsetów i koniec okna pozostają bez zmian.
- **Test regresyjny:** `backend/tests/unit/test_ner_client.py::TestTruncatedCountrySpan`
- **Status:** żywy bug naprawiony w kodzie

### E027 — „Kaliningrad” odrzucony przez filtr wiarygodności, bo OSM nazywa miasto „Królewiec” (dok. #10872, PR n/d, 2026-10-17)

- **Typ encji:** placeName
- **Kategoria:** T5 — inna transliteracja w OSM (tu: polski egzonim zamiast nazwy rosyjskiej).
- **Zdanie źródłowe:** n/d — dokument #10872 (YouTube) nie ma wierszy w `document_chunks`; encja ma 3 wzmianki, wariant „Kaliningradu”.
- **Objaw:** „Kaliningrad” (`document_entities` 15875) miał `geocode_cache` 1276 z `resolved=false`, choć trafienie wskazywało właściwe miasto (54.71/20.51); obok osobna, poprawnie zweryfikowana encja „Królewiec” (16128).
- **Przyczyna źródłowa:** LocationIQ zwraca `display_name` „Królewiec, Obwód królewiecki, …, Rosja”; `locationiq_client.is_plausible_match()` liczy podobieństwo „kaliningrad” do „krolewiec” = 0,30 przy progu 0,75 i odrzuca trafienie. Brak wpisu w `geocode_aliases.py`.
- **Poprawka:** kod + dane — `"Kaliningrad": "Królewiec"` w `GEOCODE_ALIASES` (`library/geocode_aliases.py`); zepsuty wiersz cache i encja dok. #10872 naprawione osobno w danych.
- **Test regresyjny:** `backend/tests/unit/test_geocode_aliases.py::TestGeocodeAlias::test_kaliningrad_alias_fallback_doc_10872`
- **Status:** żywy bug naprawiony w kodzie + dane dok. #10872 naprawione osobno

### E028 — „Riadzie” (pisownia „Riad”) bez kanonikalizacji do „Rijad” (dok. #10872, PR n/d, 2026-10-17)

- **Typ encji:** placeName
- **Kategoria:** T3 — brak nominatiwu w tekście / rzadka nazwa obcojęzyczna (wariant pisowni nieobjęty gazetteerem).
- **Zdanie źródłowe:** "Ambasada Indii w Riadzie potwierdziła tożsamość pilota i w oświadczeniu poinformowała, że znajduje się on w szpitalu w Tabuk w stanie stabilnym."
- **Objaw:** encja „Riadzie” (`document_entities` 16149) z `geocode_cache` 1213 `resolved=false` i pustym `display_name`, mimo że „Rijad” geokoduje się poprawnie.
- **Przyczyna źródłowa:** transkrypcja pisze stolicę „Riad”, spaCy zostawia miejscownik jako lemat, a wpis `("Rijad", ("rijad*",))` w `library/city_gazetteer.py` (E023) nie łapał pisowni przez samo „a”. Do geokodera trafiło „Riadzie”.
- **Poprawka:** kod + dane — dodany wariant `riad*` do wpisu „Rijad”; encja 16149 przemianowana w danych na „Rijad”.
- **Test regresyjny:** `backend/tests/unit/test_city_gazetteer.py::TestCanonicalCityName::test_riad_transcription_variant_doc_10872`
- **Status:** żywy bug naprawiony w kodzie + dane dok. #10872 naprawione osobno

### E029 — „Europejczycy” jako miejsce geokodowane do rzeźby (dok. #10872, PR n/d, 2026-10-17)

- **Typ encji:** geogName
- **Kategoria:** T16 — etnonim kontynentalny lub ponadnarodowy jako miejsce.
- **Zdanie źródłowe:** „Zwyczajni Europejczycy są zastraszani apokaliptycznymi scenariuszami, to prawda, i hybrydowym zagrożeniem rzekomo pochodzącym z naszego kraju.” (dok. #10872, rozdział 2).
- **Objaw:** „Europejczycy” z lematem „Europejczyk” trafiają do miejsc jako encja 15915, a geokoder wskazuje rzeźbę we Wrocławiu.
- **Przyczyna źródłowa:** spaCy zwraca `geogName`/`NOUN`; `aggregate_entities_detailed` zachowuje lemat jako nazwę miejsca. Normalizacja etnonimów do krajów z PR #807 nie obejmuje tego przypadku: etnonim kontynentalny nie oznacza kraju.
- **Poprawka:** kod + dane — nowa lista `non_place_demonym_patterns` w `backend/data/ner_normalization.json` obejmuje wyłącznie rodzinę „Europejczyk”/„Europejka”, wszystkie przypadki liczby pojedynczej i mnogiej. W odróżnieniu od `demonym_patterns` nie mapuje na kraj: `is_non_place_demonym` dopasowuje pełną formę po `unidecode().casefold()`, a agregacja odrzuca ją wyłącznie dla `PLACE_TYPES`, przed obliczeniem kraju. Loader ma cache i pomija błędne regexy z ostrzeżeniem. Dane naprawiono 2026-10-17: usunięto encje 15915 (dok. #10872), 4989 (dok. #9216) i 4238 (dok. #9204).
- **Test regresyjny:** `backend/tests/unit/test_ner_normalization.py` — pełna odmiana obu płci, negatywne dopasowania, cache i błędny regex; `backend/tests/unit/test_ner_client.py::TestAggregateNormalization::test_doc_10872_continental_demonym_is_not_a_place` — cytat i surowa encja, odrzucenie „Europejczyka” przy zachowaniu „Rosji” i „Europy”; test nie przechodzi bez zmiany agregacji. Dodatkowy test ogranicza odrzucanie do etykiet miejsc.
- **Status:** kod wdrożony na NAS (PR #838), dane naprawione 2026-10-17 - usunięte encje 15915 (dok. 10872), 4989 (dok. 9216), 4238 (dok. 9204).

### E030 — Dwie nazwy organizacji w opisie zmiany nazwy (dok. #10872, PR n/d, 2026-10-17)

- **Typ encji:** orgName
- **Kategoria:** T18 — Dwie nazwy zlepione w jeden span organizacji (opis zmiany nazwy „A na B”).
- **Zdanie źródłowe:** „...koszulki z napisem To jest wojna, które mają właśnie podkreślać zmianę Departamentu Obrony na Departament Wojny. No tak, Kongres nie zatwierdził jeszcze zmiany nazwy...”.
- **Objaw:** „Departamentu Obrony na Departament Wojny” trafia do rejestru jako jedna organizacja (encja 15933).
- **Przyczyna źródłowa:** spaCy łączy nazwy przez „na” w jeden span `orgName`; `aggregate_entities_detailed` nie rozcinało spanów przed grupowaniem.
- **Poprawka:** kod + dane — `_split_rename_org_spans` w `backend/library/ner_client.py` rozcina wyłącznie `orgName` z dokładnie jednym małym „ na ” po normalizacji i zdjęciu cudzysłowów, gdy obie niepuste części zaczynają się wielką literą, a po `unidecode().casefold()` całe krótsze pierwsze słowo (minimum 6 znaków) jest prefiksem dłuższego. Części dostają `text = lemma` z powierzchni i zachowują POS, bez morfologii całego spanu; dokładnie takie same powierzchnie samodzielnych wzmianek w tej agregacji dzielą z nimi klucz, więc „Departament Wojny” ma licznik 2. Usunięto encję 15933 oraz powiązaną encję „Pentagonu Pentagonu” 15969 (osobny artefakt zdublowanej nazwy, bez poprawki kodu). Organizacje 1152 i 1188 pozostają w rejestrze jako osierocone, bez dokumentów — brak endpointu DELETE dla organizacji. Dane naprawiono wcześniej; ta zmiana kodu dotyczy przyszłych ekstrakcji.
- **Test regresyjny:** `backend/tests/unit/test_ner_client.py::TestAggregateNormalization::test_doc_10872_org_rename_span_is_split` — cytat, surowy span i samodzielna wzmianka, brak zlepionej nazwy oraz licznik 2 niezależnie od kolejności; test nie przechodzi bez poprawki kodu. Testy negatywne chronią „Polskie Siły Zbrojne na Zachodzie”, „Delegatury rząd na Kraj”, „Uniwersytet Medyczny na Pradze”, „Departament Obrony” i etykiety inne niż `orgName`.
- **Status:** kod w PR, dane naprawione.

### E031 — „Luisianie” (pisownia „Luisiana”) bez kanonikalizacji do „Luizjana” (dok. #10872, PR n/d, 2026-10-17)

- **Typ encji:** placeName
- **Kategoria:** T3 — brak nominatiwu w tekście / rzadka nazwa obcojęzyczna (wariant pisowni nieobjęty gazetteerem, jak w E028).
- **Zdanie źródłowe:** "Obejmie nowe rozszerzone szkolenia na w Luisianie, Mississippi, Task i Hillsdale."
- **Objaw:** encja „Luisianie” (`document_entities` 16130) trafia do geokodera w miejscowniku; `geocode_cache` 1279 ma `resolved=false`.
- **Przyczyna źródłowa:** transkrypcja zapisuje stan „Luisiana”, spaCy nie lematyzuje nieznanej nazwy i pozostawia „Luisianie”, a gazetteer nie zawiera wpisu dla tej pisowni ani poprawnej polskiej nazwy „Luizjana”.
- **Poprawka:** kod + dane — zamknięty wpis `("Luizjana", ("luizjan*", "luisian*"))` w `backend/library/city_gazetteer.py`; nazwa kanoniczna „Luizjana” zgodnie z decyzją użytkownika. Po wdrożeniu przemianować/odświeżyć encję 16130 w dok. #10872 i ponowić weryfikację miejsca.
- **Test regresyjny:** `backend/tests/unit/test_city_gazetteer.py::TestCanonicalCityName::test_luisiana_transcription_variant_doc_10872` — dziesięć form obu pisowni; osobny test pełnego dopasowania i limitu końcówki. `backend/tests/unit/test_ner_client.py::TestCityGazetteerOverride::test_luisiana_transcription_variant_doc_10872` — surowa encja „Luisianie” agreguje się do „Luizjana” z zachowaniem wariantu; test nie przechodzi bez wpisu w gazetteerze.
- **Status:** kod w PR; dane do wykonania po wdrożeniu.

### E032 — „NATO Moskwa” jako jedna organizacja (dok. #10872, PR n/d, 2026-10-18)

- **Typ encji:** orgName
- **Kategoria:** T19 — dwie sąsiednie wzmianki zlepione w jeden span (bez łącznika).
- **Zdanie źródłowe:** „W liście do NATO Moskwa wyraźnie wspomina tylko znowu proszę państwa nie wiadomo czy to jest list wysłany czy to jest nota tej ambasady czy nota ambasady w Irlandii moim zdaniem prawdopodobnie chyba jest jeszcze jakieś trzecie pismo”.
- **Objaw:** w dok. #10872 powstała organizacja „NATO Moskwa” (encja 15887, organizacja 1136 w rejestrze) obok istniejących „NATO” (9) i „Moskwa” (170).
- **Przyczyna źródłowa:** w transkrypcie brak przecinka między „NATO” a „Moskwa”, więc spaCy zwrócił jeden span `orgName`. Granicy między dwiema nazwami nie da się wyznaczyć regułą bez ryzyka rozcinania prawdziwych nazw wieloczłonowych, dlatego wymagane jest ręczne rozstrzygnięcie.
- **Poprawka:** kod + dane — nowe narzędzie „Podziel na kilka organizacji…” w menu chipa organizacji (`POST /website_entities/<id>/split_organization`, `entity_overrides.split_organization_entity()`): każda część przechodzi przez rejestr organizacji, dostaje własny wiersz `source='manual'` i link `DocumentOrganization`, a zlepiony wiersz i jego link znikają (organizacja w rejestrze zostaje). Decyzja `organization_split` jest audytowana i odtwarzana po każdym odświeżeniu NER (`replay_manual_organization_decisions()`): gdy ręczne części przetrwały, usuwany jest tylko zlepiony wiersz (bez ponownego doliczania liczników), a po `reopen_editing` podział jest wykonywany od nowa. Dane (podział encji 15887) do wykonania po wdrożeniu (to do after deploy).
- **Test regresyjny:** `backend/tests/unit/test_organization_split.py` (podział „NATO Moskwa”, dolanie do istniejącego wiersza, brak duplikatu linku, replay przy ocalałych częściach i po przebudowie, no-op bez wzmianki), `backend/tests/unit/test_flask_endpoints_entities.py::test_split_organization`, `web_interface_react/.../entitiesPanel.test.tsx` (menu i wywołanie API).
- **Status:** kod w PR; dane do wykonania po wdrożeniu.
### E033 — „Zacharowa” nie jest osobą: filtr POS odrzuca nazwisko odmieniane przymiotnikowo (dok. #10872, PR n/d, 2026-10-18)

- **Typ encji:** persName
- **Kategoria:** T20 — nazwisko odmieniane przymiotnikowo odrzucone przez filtr POS.
- **Zdanie źródłowe:** „Nareszcie świat docenił, a w końcu Zacharowa doceniła, tak więc możemy uznać, że jest to wielki sukces nareszcie jakiś.”
- **Objaw:** w dok. #10872 nie ma osoby „Zacharowa”, choć wzmianki są cztery (Zacharowa ×2, Zacharowej ×2).
- **Przyczyna źródłowa:** spaCy poprawnie zwraca `persName`, ale z korzeniem `pos=ADJ` (nazwisko odmienia się jak przymiotnik). `aggregate_entities_detailed` odrzuca każdą encję o POS innym niż `NOUN`/`PROPN`, wyjątek miały tylko nazwy wielowyrazowe. Ten sam los spotyka część mianowników i dopełniaczy typu „Kowalskiej”, „Zełeńskiego”, „Morawieckiego” (spaCy daje `ADJ` w około jednej trzeciej kontekstów), więc wzmianki znikały po cichu.
- **Poprawka:** kod — `_is_adjectival_surname()` w `backend/library/ner_client.py`: jednowyrazowa, wielką literą zapisana `persName` zakończona na `-ow/-ew/-sk/-ck/-dzk` + końcówka przymiotnikowa przechodzi filtr POS. Lemat zostaje, gdy spaCy napisał go wielką literą („Zacharowa”), w przeciwnym razie (np. „kowalski”) używana jest forma z tekstu. Nadal obowiązuje jednowyrazowa weryfikacja kontekstu przez Bielika (`person_context_classifier`). Przymiotniki z etykietą `placeName` („Polskiego”) są dalej odrzucane.
- **Test regresyjny:** `backend/tests/unit/test_ner_client.py::TestAdjectivalSurnames` — Zacharowa/Zacharowej w jednej grupie, lemat z małej litery, zwykłe przymiotniki i przymiotniki-miejsca nadal odrzucane.
- **Status:** kod w PR; po wdrożeniu odświeżyć encje dok. #10872 („Wykryj osoby i miejsca”).

### E034 — Królewiec, obwód kaliningradzki i przesmyk suwalski: miejsca, których spaCy nie zgłasza (dok. #10872, PR n/d, 2026-10-18)

- **Typ encji:** placeName
- **Kategoria:** T21 — miejsce, którego spaCy nie zgłasza w ogóle.
- **Zdania źródłowe:** „…próby izolacji Kaliningradu, czyli królewca jest oficjalnym stanowiskiem rosyjskiego MSZ”; „Wyraźnie przywołany obwód kaliningradzki.”; „…rozmieszczenie wojsk sojusznicczych przez przesmyk suwalski.”
- **Objaw:** jest „Kaliningrad”, ale nie ma „Królewca”, obwodu kaliningradzkiego ani przesmyku suwalskiego.
- **Przyczyna źródłowa:** „królewca” małą literą odpada na filtrze wielkości liter; „kaliningradzki” i „suwalski” spaCy oznacza jako `placeName` z `pos=ADJ`, więc odpadają na filtrze POS. Gazetteery miast, regionów i cech geograficznych tylko kanonizują wzmianki, które spaCy już znalazł, więc nie miały czego poprawić.
- **Poprawka:** kod — nowy `backend/library/place_mention_gazetteer.py`: zamknięta lista wzorców (ten sam zapis co `city_gazetteer`) przeszukiwana wprost w tekście, po zwinięciu diakrytyków i wielkości liter, z zachowaniem oryginalnej formy w wariantach. Wzmianki, które spaCy już zgłosił, nie są liczone drugi raz. Seed: „Kaliningrad” (`krolewiec`, `krolewc*`), „Obwód Kaliningradzki”, „Przesmyk Suwalski”. Wpis „Królewiec”/„Królewca” z wielkiej litery trafia też do `city_gazetteer`, więc łączy się z „Kaliningrad”. Aliasy geokodera: „Kaliningrad Oblast”, „Suwałki Gap” (ten drugi może zostać niezweryfikowany w OSM). Nowe wpisy bez deployu: `POST /ner_gazetteer` z `kind=place_mention`.
- **Test regresyjny:** `backend/tests/unit/test_place_mention_gazetteer.py` (odmiana, brak fałszywych trafień typu „królewskie miody”, brak podwójnego liczenia, wpisy z bazy), `backend/tests/unit/test_entity_service.py::TestPlaceMentionSupplement`, `backend/tests/unit/test_city_gazetteer.py`.
- **Status:** kod w PR; po wdrożeniu odświeżyć encje dok. #10872. Istniejące ręczne łączenie „Królewiec” → „Kaliningrad” zostaje.

### E035 — „Egekwo” (błąd transkrypcji „ex aequo”) jako osoba (dok. #10872, PR n/d, 2026-10-18)

- **Typ encji:** persName
- **Kategoria:** T22 — błąd transkrypcji rozpoznany jako osoba.
- **Zdanie źródłowe:** „Co prawda Egekwo, bo tam zdaje mi się jest też wymieniona niestety Estonia”; w innym miejscu transkrypt ma „egzekwo”.
- **Objaw:** „Egekwo” jest osobą, a menu chipa osoby miało tylko „Zmień na miejsce”.
- **Przyczyna źródłowa:** automatyczna transkrypcja zapisała „ex aequo” jako „Egekwo”/„egzekwo”. Nie istnieje tabela poprawek transkrypcji: `ner_corrections` poprawia nazwę encji po lemacie, `ner_exclusions` ją wycina, ale żadna nie zmienia tekstu.
- **Poprawka:** kod — menu chipa osoby dostało „× Usuń encję” i „🚫 To nie jest osoba” (formularz wykluczenia z wstępnie wybranym powodem `not_a_person`, globalnie albo dla autora; to ten sam mechanizm co „🚫” w trybie edycji). Poprawianie samego tekstu transkrypcji zostaje pytaniem otwartym (tabela poprawek stosowana przed NER).
- **Test regresyjny:** `web_interface_react/.../entitiesPanel.test.tsx` — „excludes a mis-heard person”.
- **Status:** kod w PR; wykluczenie „Egekwo” użytkownik wykonuje ręcznie z menu.

### E036 — „Hekset / Hexet / Hexeta / He H” — jedna osoba rozsypana na kilka encji przez transkrypcję kanału (dok. #10872, PR n/d, 2026-10-18)

- **Typ encji:** persName
- **Kategoria:** T23 — rozsypane warianty jednej nazwy przez błędy transkrypcji kanału.
- **Objaw:** Pete Hegseth występuje jako Hekset, Hekseta, Hexet, Hexeta, „He H” i Hegseth, każdy jako osobna osoba.
- **Przyczyna źródłowa:** automatyczne napisy YouTube zapisują nazwisko fonetycznie i niespójnie. Reguły `ner_corrections` działają po fakcie, per lemat, więc każdy nowy wariant wymaga nowej reguły; ogólna korekta dla wszystkich transkrypcji byłaby zbyt inwazyjna.
- **Poprawka:** kod — słownik nazw per kanał (`ner_channel_glossary`, `backend/library/ner_channel_glossary.py`): aliasy (dokładne frazy) i dopasowanie fonetyczne ostatniego członu nazwy, stosowane do KOPII tekstu przed NER (zapisany transkrypt bez zmian), z powrotem oryginalnych pisowni do `variants` i logiem zamian w `ner_glossary_applications`. UI `/ner-glossary`. Na rzeczywistym tekście dok. #10872: 20 zamian Hegseth (Hekset ×10, Hexet ×6, Hexeta ×3, Hekseta ×1) + „He H”, bez fałszywych trafień. Dane (wpisy dla kanału) dodaje użytkownik w UI.
- **Test regresyjny:** `test_ner_channel_glossary.py` (warianty z dok. #10872, granice słów, wielkość liter, brak fałszywych trafień), `test_entity_service.py::TestChannelGlossaryInRefresh`, `test_ner_channel_glossary_routes.py`, `nerChannelGlossary.test.tsx`.
- **Status:** kod w PR; wpisy i odświeżenie encji dok. #10872 po wdrożeniu.

### E037 — „Tela Avivwu” jako organizacja zamiast miasta Tel Awiw (dok. #10872, PR n/d, 2026-10-18)

- **Typ encji:** orgName
- **Kategoria:** T24 — miasto oznaczone przez spaCy jako organizacja.
- **Zdanie źródłowe:** „…który miał ich zabrać do Tela Avivwu.” (obok „samolotu lecącego do Tel Avivwu” — to samo miasto, zapisane jako ręczna encja „Tel Avivw”).
- **Objaw:** „Tela Avivwu” trafiło do rejestru jako organizacja (encja 16615, organizacja 1140), a menu chipa organizacji nie pozwalało zmienić typu ani podświetlić wzmianek w tekście.
- **Przyczyna źródłowa:** transkrypcja pisze miasto fonetycznie i w dopełniaczu, więc spaCy go nie rozpoznaje i typuje jako `orgName`; gazetteer miast nie znał Tel Awiwu.
- **Poprawka:** kod — wpis `("Tel Awiw", …)` w `city_gazetteer.py` i alias geokodera „Tel Aviv”; `aggregate_entities_detailed` przekwalifikowuje `orgName`, którego powierzchnia jest miastem z gazetteera, na `placeName`. Menu organizacji dostało „Zmień na miejsce” (`/to_place`, rozszerzone o `orgName`, audyt `organization_to_place`) i „Zmień na osobę” (`/to_person`, audyt `organization_to_person`); obie decyzje są odtwarzane po odświeżeniu. Wszystkie menu chipów na `/ner/:id` mają „Podświetl w tekście”.
- **Test regresyjny:** `test_ner_client.py::TestCityTaggedAsOrganization`, `test_flask_endpoints_entities.py::test_organization_to_place` / `test_organization_to_person`, `test_entity_overrides.py` (odtwarzanie), `entitiesPanel.test.tsx`, `nerChapters.test.tsx`.
- **Status:** kod w PR; dane (scalenie ręcznej encji „Tel Avivw”, usunięcie osieroconej organizacji 1140) po wdrożeniu.

### E038 — „pięto Achillesa” (błąd STT) i „Achilles” jako osoba (dok. #10872, PR #856, 2026-10-19)

- **Typ encji:** persName
- **Kategoria:** T25 — błąd STT w tekście źródłowym; do tego T9 (fałszywy pozytyw spaCy) dla samej encji.
- **Zdanie źródłowe:** „…że on jest tą pięto Achillesa do Rosji, no bo nie ma go za bardzo ani jak zaopatrzyć…”
- **Objaw:** w tekście forma „pięto” zamiast „pięta”, a „Achilles” (wariant „Achillesa”, encja 19893) rozpoznany jako osoba, choć to frazeologizm.
- **Przyczyna źródłowa:** napisy zapisały frazę w złym przypadku. spaCy oznaczył „Achillesa” jako `persName`, bo nie rozpoznaje frazeologizmów. Nie było mechanizmu poprawiającego sam tekst transkrypcji (`ner_corrections` zmienia nazwę encji, `ner_exclusions` ją wycina, `ner_channel_glossary` działa tylko na kopii tekstu przed NER i tylko per kanał).
- **Poprawka:** kod — `transcript_corrections` (`backend/library/transcript_corrections.py`): literalne, frazowe zamiany (nigdy pojedyncze słowa), zakres global lub per `byline`, stosowane przy zapisie napisów/transkrypcji YouTube (`youtube_processing._store_transcript_text`), więc czytnik i NER widzą poprawiony tekst. REST `/transcript_corrections`, podgląd i backfill jednego dokumentu: `POST /transcript_corrections/apply` (domyślnie `dry_run`). Seed: „pięto Achillesa” → „pięta Achillesa”. Dane — #10872 poprawiony przez backfill (1 trafienie).
- **Test regresyjny:** `test_transcript_corrections.py` (cytat zdania z #10872, `piętro` / `piętę Achillesa` / `pięty Achillesa` bez zmian, granice słów, wielkość liter, zakres per autor, odrzucenie pojedynczego słowa), `test_transcript_corrections_routes.py`, `test_youtube_processing_orm.py` (hook zapisu).
- **Status:** kod w PR #856 (draft), wdrożony na NAS. Encja „Achilles” (19893) czeka na decyzję o zakresie `ner_exclusions` (`author` lub `global`); backfill nie przebudowuje encji ani chunków.

### E039 — „Polak” i „Algierczyk” jako miejsca (dok. #11137, PR n/d, 2026-10-19)

- **Typ encji:** placeName / geogName
- **Kategoria:** T26 — reguły NER z obrazu przesłonięte starą kopią w wolumenie; do tego T1 (etnonim jako miejsce) dla Algierii, której brakowało we wzorcach.
- **Zdanie źródłowe:** „Także kiedyś dominowali Algierczycy dawno temu, teraz już tam Algierczycy są marginesem.” oraz „Zresztą nawet Polacy przecież, którzy tam mieszkają wiedzą o czymś…”
- **Objaw:** „Polak” (encja 20229, geokoder trafił w górę „Polak” w woj. lubelskim; klasyfikator kontekstu odrzucił ją jako `not_place`) i „Algierczyk” (encja 20063, bez geokodu) wisiały w panelu `/ner` jako osobne miejsca, choć to narodowości.
- **Przyczyna źródłowa:** `demonym_patterns` (Polska itd.) były w repozytorium od PR dla dok. #10756, ale na NAS `/app/data` to wolumen `lenie-ai-data`, który przesłania `data/` z obrazu; leżała tam stara, 427-bajtowa kopia `ner_normalization.json` z 13 lipca bez wzorców demonimów. Kod był aktualny, dane nie — wzorce nigdy nie zadziałały na produkcji. Osobno brakowało wzorca dla Algierii.
- **Poprawka:** kod — plik reguł przeniesiony do `backend/library/ner_normalization_rules.json` (obraz kopiuje `library/`, wolumen go nie przesłania), `RULES_PATH` zmieniony, dopisany wzorzec „Algieria”. Dane — odświeżenie NER dok. #11137 po wdrożeniu.
- **Test regresyjny:** `test_ner_normalization.py` (`test_shipped_rules_file_is_not_under_a_data_directory`, pełny paradygmat „Algieria”, negatywne „Algier”/„Algierii”), `test_ner_client.py::test_doc_11137_nationalities_are_not_separate_places`.
- **Status:** kod w PR; wdrożenie i odświeżenie dok. #11137 w toku. Inne dokumenty przetworzone od 13 lipca mogą mieć te same fałszywe encje-narodowości (audyt hurtowy nie wykonany).

### E040 — „Starshielda” jako osoba, „Space XA / Space Xem” jako osobne organizacje, „Pentagonem” jako osoba (dok. #11137, PR n/d, 2026-10-19)

- **Typ encji:** persName / orgName
- **Kategoria:** T27 — produkt/usługa/system bez kategorii encji; do tego T25 (błąd STT: SpaceX rozbite na dwa słowa i odmienione) i T9 (fałszywy pozytyw spaCy).
- **Zdanie źródłowe:** „…Zełeński naciskał w niedzielę na więcej informacji na temat yyy yyy możliwych ograniczeń dla Starshieldu. To jest amerykańska usługa internetu satelitarnego…” oraz „…świadczona w ramach kontraktu Pentagonu za pośrednictwem Space XA. Kijów wykorzystuje Starshielda do zapewnienia łączności swoim dronom…”
- **Objaw:** „Starshield” i „Starshielda” jako dwie osoby (encje 20058, 20059), „Space XA” i „Space Xem” jako dwie organizacje (20125, 20126), „Pentagonem” jako osoba (20169). Starshield to wojskowa wersja Starlinka (SpaceX), ważna dla tekstu, ale bez sensownej kategorii.
- **Przyczyna źródłowa:** napisy zapisały SpaceX jako „Space XA / Xa / Xem”, a spaCy typuje obce nazwy własne w odmianie jako `persName`. Model nie ma typu dla produktów i systemów, więc nie było dla Starshielda poprawnego miejsca.
- **Poprawka:** dane — `transcript_corrections` „Space Xa” i „Space Xem” → „SpaceX” (backfill dok. #11137, 3 trafienia), `ner_exclusions` persName: „Starshield”, „Starshielda”, „Pentagonem”, odświeżenie NER (powstał jeden `SpaceX`, Pentagon bez osoby). Kod — nowa ręczna kategoria `productName` („🛰️ Produkt / system”): `ADDABLE_ENTITY_TYPES`, `get_document_entities`, menu zaznaczenia i wiersz „Produkty i systemy” na `/ner/:id`; zwykły wiersz `source='manual'` jak `eventName`, bez rejestru i bez opisu.
- **Test regresyjny:** `test_entity_added_from_selection.py::test_a_product_is_a_plain_manual_entity_and_folds_its_inflected_forms` / `test_replay_readds_a_product_after_the_document_was_reopened` (zdanie z #11137), `test_entity_service.py` (klucz `productName`), `nerChapters.test.tsx` (wiersz produktu).
- **Status:** dane naprawione na NAS; kod w PR, po wdrożeniu Starshield dodaje się z menu zaznaczenia („🛰️ Produkt / system”, nazwa „Starshield”). Koszt kodu: Codex niedostępny (`helper_unknown_error`), kod napisał Claude Code.

### E041 — „Kijowem” / „Waszyngtonem” jako miejsca i „Trump” jako organizacja (dok. #11137, PR n/d, 2026-10-19)

- **Typ encji:** placeName / orgName
- **Kategoria:** T28 — metonimia stolicy/osoby: ten sam byt w dwóch typach i odmianach.
- **Zdanie źródłowe:** „…komentarze Zełeńskiego zwieńczyły tydzień narastających napięć między Kijowem i Waszyngtonem, który rozpoczął się 9 października ogłoszeniem Trumpa, że…”
- **Objaw:** „Kijowem” i „Waszyngtonem” jako osobne `placeName` (geokoder bez trafienia, bez tagów `miejsce-*`) obok `orgName` „Kijów” (5) i „Waszyngton” (3); „Trump” jednocześnie jako `persName` (61) i `orgName` (18).
- **Przyczyna źródłowa:** spaCy nie sprowadza narzędnika do mianownika, więc „Kijowem” i „Waszyngtonem” zostały osobnymi miejscami. Klasyfikator kontekstu uznał „Waszyngtonem” za `organization` (pewność wysoka), ale wiersz przetrwał. Mianownikowe „Kijów”/„Waszyngton” są organizacjami w rejestrze (4, 38) od lipca 2026 — spójna decyzja „stolica = rząd”, jak „Kreml” (E012). „Trump” jako organizacja 45 powstał w lipcu 2026 z automatu (16 dokumentów, aliasy Trumpa/Trumpowi/Trumpo/Trumep) i do niego rejestr sprowadzał odmienione formy już po wykluczeniu; do organizacji było przypięte też źródło informacji 27 „Trump”.
- **Poprawka:** dane — aliasy „Kijowem” (org. 4) i „Waszyngtonem” (org. 38) + `POST /website_entities/<id>/to_organization`; `ner_exclusions` `orgName`: Trump, Trumpa, Trumpowi, Trumep; odświeżenie NER dokumentów bez embeddingów (9348, 9358, 9360, 9380, 10774, 11137); w dokumentach z embeddingami (9353, 9354, 9355, 9356, 9369, 10330, 10453, 10872, 10873, 10874) usunięty tylko wiersz `orgName` „Trump” (`DELETE /website_entities/<id>`, bez „reopen”, który kasuje chunki i embeddingi); źródło 27 odpięte od organizacji (`UPDATE information_sources SET organization_id = NULL`, 4 cytowania zostały) i `DELETE /organizations/45`. Kod bez zmian.
- **Test regresyjny:** n/d — przypadek czysto danowy (wniosek z Etapu 2b: stare dane rejestru). Do rozważenia: sprowadzanie narzędnika nazw stolic do mianownika, żeby „Kijowem” nie tworzyło osobnej encji.
- **Status:** dane naprawione i zweryfikowane w bazie NAS; zostały prawdziwe organizacje „Trump Organization” i „Trump Island” (dok. 9358). Wykluczenia `orgName` działają globalnie. Brak poprawki kodu na powtarzalne formy narzędnika.

### E042 — „Jerozolima” jako miejsce we frazeologizmie „odsyła do Jerozolimy” (dok. #11137, PR n/d, 2026-10-19)

- **Typ encji:** placeName
- **Kategoria:** T29 — nazwa miejsca w związku frazeologicznym / eufemizmie, plus ucięta paczka klasyfikatora.
- **Zdanie źródłowe:** „…rosyjskim dyktatorem, który nielegalnie najechał Ukrainę i każdego dnia odsyła do Jerozolimy niewinnych cywilów.” oraz „…kryzysie gangów, które od 2021 roku oficjalnie na drogę do Jerozolimy udało się 22 000 osób…” (kanał „Na Wschód od Bliskiego Wschodu”; eufemizm oznacza zabijanie).
- **Objaw:** `placeName` „Jerozolima” (encja 20887, 2 wzmianki, geokodowana) w panelu `/ner/11137`, choć żadna wzmianka nie dotyczy miasta; brak tagu `miejsce-jerozolima`.
- **Przyczyna źródłowa:** dwie warstwy. (1) `place_context_classifier`: paczki po 20 kandydatów przy limicie odpowiedzi 700 tokenów — dla ok. 27 kandydatów dok. #11137 pierwsza paczka dostała ucięty JSON, `json.loads` rzucił wyjątek, a fail-open zostawił całą paczkę bez werdyktów (w `ner_context_classifications` były tylko 7 ostatnich kandydatów; log `lenie-worker`: „Contextual place verification failed for document 11137; retaining batch”). (2) Prompt nie miał reguły dla nazwy miejsca użytej we frazeologizmie. Ten sam klasyfikator osób wprost napisał o „Jerozolim” „odnosi się do miejsca”.
- **Poprawka:** kod — `library/place_context_classifier.py`: paczka 8 kandydatów, `MAX_RESPONSE_TOKENS=1500`, `_classify_with_split()` dzieli paczkę na połowy przy błędzie parsowania JSON (pojedynczy kandydat z błędem odpada, fail-open), nowa reguła `not_place` dla frazeologizmów i eufemizmów (z kontrprzykładem „pielgrzymka do Jerozolimy”). Dane — `DELETE /website_entities/20887` po wdrożeniu (audytowane, odtwarzane po odświeżeniu NER). Przy pierwszym przebiegu poprawionego klasyfikatora wyszedł ukryty błąd: werdykt `organization` dla miejsca „MSZU” kończył się `UniqueViolation` w `document_organizations`, bo rejestr zmapował je na organizację „mSZU” (1211) już podpiętą do dokumentu przez wiersz `orgName` „mSZU”; `place_verification._reclassify_as_organization()` scala teraz wiersz z istniejącym linkiem zamiast dopisywać drugi.
- **Test regresyjny:** `backend/tests/unit/test_place_context_classifier.py::test_truncated_json_batch_is_split_and_every_candidate_gets_a_verdict`, `test_single_candidate_with_unparseable_json_is_dropped_without_raising`, `test_prompt_marks_place_names_inside_idioms_as_not_place` (zdanie z #11137); `test_place_verification.py::TestReclassifyAsOrganizationExistingLink`.
- **Status:** żywy bug naprawiony w kodzie, wdrożony na NAS (PR #862); reguła „blok polityczny” zawężona do słowa „Zachód” (nazwy państw/kontynentów i nazwiska → `place`/`not_place`; „Cornin”, „Interfaksu” odrzucone); potoczne „w Stanach” (= USA) nadal bywa czytane jako organizacja — naprawione danymi (`to_place` → „Stany Zjednoczone”); po odświeżeniu NER dok. #11137 klasyfikator ocenił 41 kandydatów, „Jerozolimy” → `not_place`/high („użyta metaforycznie jako symbol śmierci”), encja 22275 ma `rejected`/`context_not_place`, bez tagu `miejsce-jerozolima`; `DELETE` nie był potrzebny. Skutek uboczny pełnego przebiegu: „Europa”, „Ameryka”, „Stany” zostały `orgName` (istniejąca reguła „blok polityczny”), a stare tagi `miejsce-europa/ameryka/uran/cornin` zostały w dokumencie. Codex niedostępny (`helper_unknown_error`), kod napisał Claude Code. Ten sam wzorzec ucięcia paczki widać w logach dla dok. 9380 oraz w klasyfikatorze osób (`person_context_classifier`, ten sam `json.loads` w `_classify_batch`) — nieruszony, poza zakresem.

### E043 — „Sri Lanki” znika przez POS=X tokenu „Sri” (dok. #11137, 2026-10-19)

- **Typ encji:** placeName
- **Kategoria:** T30 — nazwa kraju odrzucona przez filtr POS.
- **Zdanie źródłowe:** „siły te składają się obecnie z ponad 2000 żołnierzy z Czadu, Salwadoru, Gwatemalii, Jamajki, Mongolii i Sri Lanki.”
- **Objaw:** brak Sri Lanki w zagregowanych miejscach mimo wzmianki w tekście.
- **Przyczyna źródłowa:** spaCy zwraca span „Sri Lanki” z etykietą `placeName` i lematem „Sri Lanka”, ale jego root „Sri” ma `POS=X`. Filtr w `aggregate_entities_detailed()` odrzuca wzmiankę przed sprawdzeniem gazetteera, który już rozpoznaje tę odmianę.
- **Poprawka:** kod — wyjątek od odrzucenia przez filtr POS w `backend/library/ner_client.py` wyłącznie dla `POS=X`, etykiet z `COUNTRY_CHECK_TYPES` i powierzchni rozpoznanej przez `canonical_country_for_surface(surface)`. Inne POS (ADJ „Polski”, „Izraelski”), filtr małej litery i logika nazwisk pozostają bez zmian. Kod napisał Codex, zawężenie do `POS=X` Claude Code (Codex nie mógł uruchomić testów w swoim sandboxie).
- **Test regresyjny:** `backend/tests/unit/test_ner_client.py::TestAggregateNormalization::test_doc_11137_sri_lanki_survives_unknown_root_pos` — przed poprawką nie przechodzi; dodatkowy test odrzuca niekrajowe i małoliterowe powierzchnie z `POS=X`.
- **Status:** żywy bug naprawiony w kodzie (PR #863), backend wdrożony na NAS z gałęzi PR; NER dok. #11137 odświeżony przez `POST /website_entities` — encja `Sri Lanka` (wariant „Sri Lanki”, 1 wzmianka) pojawiła się obok pozostałych krajów z listy. Tag `kraj-sri-lanka` nie powstał: tagi krajów dodaje osobna ścieżka (`extract_countries_hybrid`), nie odświeżenie encji.

### E044 — „Enklawę Kaliningradu” podświetlona jako miasto zamiast obwodu (dok. #10872, PR n/d, 2026-10-19)

- **Typ encji:** placeName
- **Kategoria:** T21 — miejsce, którego spaCy nie zgłasza w ogóle (opisowa nazwa obwodu).
- **Zdania źródłowe:** „…wymierzone konkretnie w rosyjską enklawę Kaliningradu nad Morzem Bałtyckim, czyli naszego królewca.”; „…w pobliżu kaliningradzkiej enklawy.”
- **Objaw:** „enklawa Kaliningradu” nie była osobną encją; jedynie „Kaliningradu” wpadało do ręcznej encji „Kaliningrad” (miasto), choć w tym zdaniu chodzi o cały obwód — ten sam, który tekst nazywa gdzie indziej „obwodem kaliningradzkim”.
- **Przyczyna źródłowa:** wpis `place_mention` nr 2 („Obwód Kaliningradzki”) znał tylko wzorce z przymiotnikiem (`enklaw* kaliningradzk*`, `kaliningradzk* enklaw*`), więc nie łapał formy z rzeczownikiem „Kaliningradu”. Mechanizm z E034 działał poprawnie — brakowało wariantu w danych, nie błędu w kodzie.
- **Poprawka:** dane — `PATCH /ner_gazetteer/2`: wzorce `enklaw* kaliningrad*` i `kaliningradzk* enklaw*` (pierwszy obejmuje oba przypadki), bez deployu; potem `POST /website_entities` dla dok. #10872 (bez embeddingów, ręczne encje zachowane). „Obwód Kaliningradzki”: 7 → 10 wzmianek, warianty „enklawę Kaliningradu” i „kaliningradzkiej enklawy”. Miasto „Kaliningrad” zachowuje własne wzmianki („Kaliningradu” z tej frazy liczy się też tam).
- **Test regresyjny:** brak — czysto danowa poprawka; wpis w `ner_gazetteer_entries` dokumentuje przypadek, a wzorzec sprawdzono na pełnym tekście dok. #10872 kodem z `place_mention_gazetteer.py`.
- **Status:** tylko dane bez zmiany kodu. Skutek uboczny pełnego odświeżenia NER: kilka drobnych zmian etykiet w tym dokumencie (m.in. „Pentagon” podzielony na orgName i placeName, „Waszyngtonem” i „Saudowa” z orgName na placeName, zniknięcie fałszywego „Nato” jako miejsca).

### E045 — „Porty w Petersburgu” jako organizacja (dok. #10872, PR n/d, 2026-10-19)

- **Typ encji:** orgName (fałszywy pozytyw)
- **Kategoria:** T9
- **Zdanie źródłowe:** „No iż właśnie Kalinigrad, potem Porty w Petersburgu i flota rosyjska w Petersburgu i Murmańsk…” (transkrypcja YouTube).
- **Objaw:** w panelu organizacji pojawiła się fraza pospolita „Porty w Petersburgu”; „Petersburg” był równolegle poprawnie rozpoznany jako `placeName` (geocode 600).
- **Przyczyna źródłowa:** spaCy oznaczył całą frazę rzeczownikową jako ORG (wielka litera po przecinku z napisów STT + człon „w Petersburgu”). Rejestr organizacji dopasowuje tylko dokładnie i niczego nie waliduje, więc utworzył wpis `organizations.id=1137`. Żaden mechanizm kodu nie zawiódł — brakowało reguły wykluczenia.
- **Poprawka:** tylko dane — globalna reguła `ner_exclusions` (id=21), `DELETE /website_entities/19564`, usunięta osierocona organizacja 1137 (SQL; brak linków i aliasów).
- **Test regresyjny:** brak — bez zmiany kodu; reguła `ner_exclusions` jest regresją danych.
- **Status:** tylko dane, bez zmiany kodu.

### E046 — „Karolina Północna / Południowa” (stany USA) jako osoby (dok. #11237, PR n/d, 2026-11-05)

- **Typ encji:** persName (fałszywy pozytyw) oraz placeName z niezanonikalizowaną odmianą
- **Kategoria:** T31
- **Zdanie źródłowe:** „…w Ohio, Karolina Północna, Karolina Południowa, nawet w Teksasie.” (transkrypcja YouTube)
- **Objaw:** trzy wiersze `persName` („Karolina Północny”, „Karolina Południowa”, „Karolina Południowy”) i fałszywe osoby w rejestrze (`manual_review`, m.in. „Tilis Karolina Północny” po błędnym fuzzy-dopasowaniu); miejscownik „Karolinie Północnej/Południowej” był `placeName`, ale geokoder dostawał odmianę i trafiał w ulicę w Hesji (`geocode_cache` 1690, 1731, `resolved=false`).
- **Przyczyna źródłowa:** spaCy bierze „Karolina” za imię i typuje frazę jako osobę z lematem męskim. Relabel „nazwa z gazetteera miast → miejsce” w `ner_client.aggregate_entities_detailed` działał tylko dla `orgName`, a gazetteer nie znał Karoliny. Luka w kodzie i danych, nie stare dane pod naprawionym mechanizmem (ten sam objaw w dok. 11137, 11230, 11234, 9358, 10873).
- **Poprawka:** kod — relabel obejmuje `persName`; seed `city_gazetteer._CITY_DATA` dostał „Karolina Północna” (`karolin* polnocn*`) i „Karolina Południowa” (`karolin* poludniow*`). Kod napisał Codex, review i sprawdzenie, że test pada bez poprawki: Claude Code.
- **Test regresyjny:** `backend/tests/unit/test_ner_client.py::TestStateTaggedAsPerson` (zdanie z #11237; kontrola, że „Karolina Kowalska” i „Karolina” zostają osobami), `test_city_gazetteer.py::test_carolina_states_doc_11237`.
- **Status:** żywy bug naprawiony w kodzie (PR #998), backend wdrożony na NAS z gałęzi PR. Dok. #11237 odświeżony przez `POST /website_entities` (bez embeddingów): dwie encje `placeName` „Karolina Północna” (5 wzmianek, geocode 1705) i „Karolina Południowa” (3, geocode 1751) z wszystkimi odmianami jako wariantami, wiersze `persName` zniknęły; linki `document_persons` 1859/1860 odpięte przez `PATCH /document_persons/<id>` (`reject`). Fałszywe osoby „Tilis Karolina Północny” (id 838) i „Karolina Południowy” (id 916) zostają w rejestrze, bo linkują do nich dok. 9358, 10873, 10874, 11137, 11230, 11234 — te dokumenty mają ten sam błąd i czekają na odświeżenie NER. Tagi `miejsce-karolina-*` nie powstały od razu: etap `verify_places` tego dokumentu padał (przed wdrożeniem i po nim) na osobnej kolizji unikalności „Salvadór”/„Salwador” (T12), nie na Karolinie. Naprawa danych: `POST /document/11237/places/merge` (26304 → 26305, „Salwador” 4 wzmianki), ponowne odświeżenie NER — zadanie `done`, tagi `miejsce-karolina-polnocna` i `-poludniowa` są. Te same naprawy (odświeżenie NER + `reject` starych linków `document_persons`, bo odświeżenie ich nie usuwa) w dok. 9358, 11137, 11230, 11234; osoba „Karolina Południowy” (id 916) usunięta jako osierocona. Dok. 10873 i 10874 mają embeddingi (odświeżenie wymaga `reopen_editing`, które je kasuje), więc nadal mają `persName` „Karolina Północny” i osobę id 838 „Tilis Karolina Północny”. Uwaga poboczna: w dok. 11234 powstało miejsce „Main Karolinie Północnej” (spaCy skleja „Main” z miejscem, osobny przypadek).

### E051 — „Stany Zjednoczone” znikają, zostaje samo „Stany” (dok. #11237, PR n/d, 2026-11-05)

- **Typ encji:** placeName
- **Kategoria:** T35
- **Zdanie źródłowe:** „…No więc aby ograniczyć to zagrożenie, Stany Zjednoczone i inne mocarstwa zawarły w 2015 roku porozumienie.” oraz „…zdani na łaskę Stanów Zjednoczonych…” (transkrypcja YouTube, 18 wzmianek pełnej nazwy + „USA” i „Amerykanie”)
- **Objaw:** na `/ner/11237/6` jest miejsce „Stany” (4 wzmianki, wariant „Stanach”, geocode 274), a „Stany Zjednoczone” nie ma w ogóle. Audyt `document_relationship_removals` pokazuje, że przy każdym odświeżeniu zapisywane było tylko „Stany”.
- **Przyczyna źródłowa:** `aggregate_entities_detailed` włącza do grupy „Stany Zjednoczone” także „USA” i etnonimy („Amerykanie”, „Amerykanów”), więc `raw_lemmas` grupy zawierają `Amerykanin`. Reguła `ner_exclusions` #13 (`Amerykanin`, `placeName`, global, 2026-08-20, sprzed `demonym_patterns`) pasowała do tego lematu w `is_excluded()` i `refresh_document_entities` usuwał całą grupę. Samo „w Stanach” tworzy osobną grupę bez etnonimu, więc przeżyło. Żywy bug kodu, nie stare dane.
- **Poprawka:** kod — `ner_client.aggregate_entities_detailed` zapisuje wewnętrznie pochodzenie wzmianek kraju (`country_mentions`, flaga etnonimu); `entity_service.refresh_document_entities` przy wykluczeniu pasującym wyłącznie przez wzmianki etnonimowe usuwa tylko te wzmianki (licznik, warianty, `raw_lemmas`), a grupę kasuje tylko, gdy pasuje nazwa kraju, wariant niebędący etnonimem albo nic nie zostaje. Kod napisał Codex, review i sprawdzenie, że test pada bez poprawki: Claude Code. Reguła #13 bez zmian. Dane: odświeżenie NER dok. #11237 po wdrożeniu.
- **Test regresyjny:** `backend/tests/unit/test_entity_service.py::TestRefreshDocumentEntities::test_doc_11237_demonym_exclusion_preserves_country` (zdania z #11237; kontrole: wykluczenie „USA” i „Stany Zjednoczone” nadal kasuje grupę, same etnonimy bez nazwy kraju nadal znikają).
- **Status:** żywy bug naprawiony w kodzie (PR #999), backend wdrożony na NAS z gałęzi PR (2026-11-05). Dok. #11237 odświeżony przez `POST /website_entities`: `placeName` „Stany Zjednoczone” (21 wzmianek, wariant „Amerykanów” zostaje, bo spaCy daje mu inny lemat niż `Amerykanin`) obok „Stany” (4). Otwarte: 8 dokumentów ma „Stany” bez „Stany Zjednoczone” (możliwy ten sam skutek), nie sprawdzano ich.

### E052 — „odesłać do Jerozolimy” (= zabić) znów jako miejsce, tym razem eufemizm kanału (dok. #11237, PR n/d, 2026-11-05)

- **Typ encji:** placeName
- **Kategoria:** T29 — nazwa miejsca w związku frazeologicznym / eufemizmie (klasyfikator kontekstu pomylił się mimo reguły w prompcie)
- **Zdanie źródłowe:** „…ataki Stanów Zjednoczonych na Karaibach i Pacyfiku odesłały do Jerozolimy prawie 250 osób…”, „Do Jerozolimy odesłano co najmniej 20 bojowników…”, „…po odesłaniu do Jerozolimy lub schwytaniu…”, „…11000 osób odeszło na drogę do Jerozolimy…” (transkrypcja YouTube; jedyna dosłowna wzmianka: „w Instytucie Hartmana w Jerozolimie”)
- **Objaw:** encja `Jerozolima` miała 6 wzmianek, geocode 14, werdykt `place` / `high`; pięć z sześciu wzmianek znaczy „zabić”.
- **Przyczyna źródłowa:** werdykt `place_context_classifier` zapada raz na encję (nie na wzmiankę), a Bielik uznał „odesłano bojowników” za konkretne miejsce mimo przykładu w prompcie. Encja mieszana (1 wzmianka dosłowna, 5 eufemizmów) nie ma poprawnej jednej etykiety. Eufemizm jest cechą kanału „Na Wschód od Bliskiego Wschodu” (jak „państwo z gwiazdką” = Izrael).
- **Poprawka:** dane — dwa wpisy `ner_channel_glossary` (id 11 → „zabić”: formy czasownikowe „odesłać/odesłano/odsyłają… do Jerozolimy”; id 12 → „zabicie”: „odesłaniu/odesłanie… do Jerozolimy”, „na drogę do Jerozolimy”), `fuzzy=false`, limit 20 fraz na wpis, dosłowne dopasowanie z uwzględnieniem wielkości liter, więc nowa odmiana wymaga dopisania frazy. Zamiana działa tylko na kopii tekstu przed NER. Potem odświeżenie NER dok. #11237.
- **Test regresyjny:** brak — czysto danowa poprawka, wpisy w `ner_channel_glossary` dokumentują przypadek.
- **Status:** tylko dane bez zmiany kodu. Po odświeżeniu: `Jerozolimie` (1 wzmianka, geocode 826 w Jerozolimie); glosariusz zastosował 5 zamian. Uwaga: nazwa encji została w miejscowniku („Jerozolimie”), bo spaCy nie lematyzuje pojedynczej wzmianki — kosmetyka, do ewentualnego wpisu `kind=city` w `/ner_gazetteer`.

### E047 — „Republiki Dominikańskiej” nie rozpoznana jako państwo Dominikana (dok. #11237, PR n/d, 2026-11-06)

- **Typ encji:** placeName
- **Kategoria:** T32
- **Zdanie źródłowe:** „No i mamy również z Haiti masowy eksodus do Republiki Dominikańskiej. Yyy, natomiast no oczywiście powstaje pytanie…” (transkrypcja YouTube)
- **Objaw:** encja `placeName` #28068 „Republiki Dominikańskiej” z `geocode_id=1784` (`resolved=false`, trafienie w Ambasadę Republiki Dominikańskiej w Brukseli), bez tagu `kraj-dominikana`; zwykłe „Dominikana” (#10774) i „Dominikan” (#10773) też bez geokodu.
- **Przyczyna źródłowa:** `country_gazetteer._COUNTRY_DATA`: (1) Dominikana miała tylko `dominikan*`, brak wariantu z „republik*”; (2) „dominikanskiej” = pień + 5 znaków, a `fullmatch_with_suffix_limit` dopuszcza 4; (3) Dominika miała `dominik*`, które pasuje też do „dominikana”, więc `canonical_country_name("Dominikana")` dawało dwa kraje i `None`. Żywy bug kodu (rekord z 2026-11-05, gazetteer bez zmian dla tego kraju), nie stare dane.
- **Poprawka:** kod — Dominikana: `republik* dominikansk*`, `dominikansk*`, `dominikan*`; Dominika: zamknięta lista `dominika/dominiki/dominice/dominike`. Kod napisał Codex, review i uruchomienie testów: Claude Code (230 passed, ruff czysty). Zawężenie Dominiki może pominąć rzadką odmianę (np. przymiotnik „dominicki”); wyspa występuje w tekstach rzadko.
- **Test regresyjny:** `backend/tests/unit/test_country_gazetteer.py::TestDominikanaRegression` (zdanie z #11237; 7 testów padało bez poprawki).
- **Status:** żywy bug naprawiony w kodzie, bez wdrożenia na NAS. Dane dok. #11237 (encja #28068) do naprawy po wdrożeniu: `POST /website_entities` albo `PATCH /website_entities/28068` z nazwą „Dominikana”, jeśli dokument ma embeddingi.

### E048 — „Salvador” (STT) jako osoba oraz „Salvadorze”, „Bukele” w złych typach (dok. #11237, PR n/d, 2026-11-06)

- **Typ encji:** persName, placeName
- **Kategoria:** T33
- **Zdanie źródłowe:** „Salvador wysłał do Haiti ponad 2500 żołnierzy i komandosów…”; „…zamiast tego prezydent Salvadoru Bukele wysłał misję ratunkową”; „…ośrodek dla terrorystów w Bukele znany jako Sesot” (transkrypcja YouTube)
- **Objaw:** `persName` „Salvador” (4 wzmianki) obok państwa „Salwador”; „Salvadorze” jako osobne miejsce bez geokodu; „Bukele” jednocześnie osobą (z duplikatem „Bukel”) i miejscem (geokoder trafił w ulicę Nayib Bukele w Ekwadorze).
- **Przyczyna źródłowa:** STT zapisuje kraj przez „v”, więc gazetteer krajów go nie zna, a spaCy daje `persName`. `person_context_classifier` odpowiada tylko „czy to osoba?”, nie „to państwo”. Klasyfikator kontekstu miejsc dał dla „Bukele” `place` mimo uzasadnienia „to prezydent” (sprzeczność werdykt/uzasadnienie).
- **Poprawka:** dane (REST, 2026-11-06): „Salvador” → `to_place` „Salwador”, „Salvadorze” scalone, „Bukel” scalone z „Bukele”, miejsce „Bukele” → `to_person`. Kod (na przyszłość): `library/entity_sense_classifier.py` — kandydaci to jednowyrazowe `persName` fonetycznie bliskie nazwie JEDNEGO kraju z gazetteera, znaczenie (kraj/osoba/miasto/inne) rozstrzyga model z failoverem Basal (darmowe 10 zapytań dziennie) → OpenRouter decisions (Jev, Microsoft-Decision-1) → LLM; zamiana na kraj tylko przy pewności high/medium, błąd dostawcy nie zmienia encji.
- **Test regresyjny:** `backend/tests/unit/test_entity_sense_classifier.py`; ocena jakości na 24 oznaczonych przypadkach: `backend/imports/evaluate_entity_sense.py`.
- **Status:** dane naprawione na NAS; kod w PR (szkic), nie wdrożony. Pomiar na żywo 2026-11-06: Jev i Microsoft-Decision-1 po 91,7%, Mistral Small 75% (3 błędy miasto→kraj), Basal niedostępny (HTTP 503).

### E049 — „Maralago Trump” jako osoba zamiast Mar-a-Lago (dok. #11237, PR n/d, 2026-11-06)

- **Typ encji:** persName
- **Kategoria:** T1
- **Zdanie źródłowe:** „Podczas imprezy na Halloween w Maralago Trump powiedział, że Bukele poinformował go o zaginięciu personelu.”
- **Objaw:** `persName` „Maralago Trump” z fałszywą osobą w rejestrze (`manual_review`).
- **Przyczyna źródłowa:** spaCy skleja STT-owe „Maralago” (Mar-a-Lago) ze słowem „Trump” w jeden span osoby.
- **Poprawka:** dane — `to_place` „Mar-a-Lago” (osoba usunięta z rejestru). Geokoder trafił poprawnie („Mar-A-Lago National Historical Landmark”, Palm Beach), ale `is_plausible_match` odrzucił go (próg 0,75 na długim opisie OSM), więc wpis w `geocode_cache` (#1794) ustawiono ręcznie na `resolved=true` i podpięto do encji.
- **Test regresyjny:** brak — poprawka danych. Luka w kodzie (próg podobieństwa wobec długich opisów OSM) zgłoszona do osobnej decyzji.
- **Status:** tylko dane bez zmiany kodu; wzmianka „Trump” po „Maralago” nie liczy się już do osoby Trump.

### E050 — „siewcy pokoju” = CIA (eufemizm kanału) (dok. #11237, PR n/d, 2026-11-06)

- **Typ encji:** orgName (brakująca)
- **Kategoria:** T34
- **Zdanie źródłowe:** „W Wenezueli siewcy pokoju dostarczali informacje wywiadowcze, które doprowadziły do czerwcowego ataku USA…”
- **Objaw:** w panelu nie było encji organizacji; fraza zwykły tekst.
- **Przyczyna źródłowa:** omówienie kanału „Na Wschód od Bliskiego Wschodu” (jak „państwo z gwiazdką” = Izrael); żadna reguła go nie znała.
- **Poprawka:** dane — wpis #13 w `ner_channel_glossary` (kanał „Na Wschód od Bliskiego Wschodu”, kanoniczna nazwa „CIA”, 8 form fleksyjnych, `fuzzy` wyłączone) i odświeżenie NER; wynik: `orgName` „CIA” (wariant „siewcy pokoju”) powiązana z organizacją #594.
- **Test regresyjny:** brak — poprawka danych; zapisana w glosariuszu kanału.
- **Status:** tylko dane bez zmiany kodu. Ryzyko: fraza użyta dosłownie w innym filmie kanału też zostanie zamieniona na CIA.


### E053 — Kraj w dopełniaczu doklejony do nazwiska (dok. #11237, PR #TBD, 2026-11-06)

- **Typ encji:** persName
- **Kategoria:** T1 — Sklejony/uciety span NER.
- **Zdanie źródłowe:** „No więc pierwszej reakcji prezydent Salvadoru Bukele wysłał, chciał wysłać misję ratunkową.”
- **Objaw:** obok pięciu samodzielnych wzmianek „Bukele”/„Bukelego” powstaje osobna osoba „Salvadór Bukele” bez Wikidata (`manual_review`).
- **Przyczyna źródłowa:** spaCy skleja kraj i nazwisko w surface „Salvadoru Bukele” z lematem „Salvadór Bukele”; gazetteer nie znał dopełniacza przez *v*, a agregacja grupowała po lemacie całej frazy. Transkrypt STT pisze „Salvadoru” przez *v*.
- **Poprawka:** kod — pisownia przez „v” (`salvadoru*`) jest tylko w prywatnej liście używanej przez `strip_leading_oblique_country()`; publiczny gazetteer pozostaje bez zmian, ponieważ `entity_sense_classifier.candidate_country()` oddaje dokładne trafienia gazetteera innej ścieżce; nowa `strip_leading_oblique_country()` sprawdza 1–3 słowa kraju w formie nie-mianownikowej i wielkie litery reszty. `ner_client.aggregate_entities_detailed()` wymaga samodzielnej jednowyrazowej wzmianki osoby potwierdzającej resztę przez surface lub lemat, następnie skraca lemat i scala wzmianki; pełny surface zostaje w `variants`. Nie dodaje osobnej wzmianki kraju ani nie zmienia tagów `kraj-*`. Dwa bezpieczniki wynikają z kolizji z imionami: „Kuba”, „Jordan”, „Kuby” (dopełniacz imienia) pasują do gazetteera krajów. Kod napisał Codex, review i ponowne uruchomienie testów: Claude Code.
- **Test regresyjny:** `backend/tests/unit/test_ner_client.py::TestPersonWithLeadingCountry` (cytat z #11237, scalenie i zachowanie wariantu, brak potwierdzenia, „Jordan Peterson”, „Kuby Wojewódzkiego”); `backend/tests/unit/test_country_gazetteer.py::TestStripLeadingObliqueCountry` i `TestCanonicalCountryName::test_salvador_genitive_does_not_match_given_name`.
- **Status:** żywy bug naprawiony w kodzie (PR #TBD). Dane dok. #11237 naprawione przed wdrożeniem kodu: `POST /document/11237/persons/merge` (encja 28018 „Salvadór Bukele” → 27866 „Bukele”, 6 wzmianek, warianty zachowane); link `document_persons` 1877 przepięty na Nayiba Bukele (id 1320, Q17712353), fałszywa osoba id 1340 usunięta jako osierocona, fraza „Salvadór Bukele” jest aliasem 486. Encja miejsca „Salwador” (26305) bez zmian. Ten sam błąd mogą mieć inne dokumenty z „kraj w dopełniaczu + nazwisko” — nie sprawdzano hurtowo. To samo zdanie ma w E048 inne wady (osoba „Salvador”, miejsce „Salvadorze”, „Bukele” jako miejsce); tam sklejony span „Salvadoru Bukele” nie był przedmiotem naprawy.


### E054 — Haiti i Kolumbia bez tagów mimo licznych wzmianek (dok. #11237, PR n/d, 2026-11-06)

- **Typ encji:** kraj (`kraj-*`).
- **Kategoria:** T36 — filtr istotności kraju na próbce tekstu.
- **Zdanie źródłowe:** „Salvador walczy na Haiti”; „Salvador wysłał do Haiti ponad 2500 żołnierzy i komandosów, którzy patrolują teraz ulicę Stolicy”.
- **Objaw:** dokument YouTube kanału „Na Wschód od Bliskiego Wschodu” (83 833 znaki, 26 kandydatów) dostał 15 krajów; zabrakło Haiti (18 wzmianek) i Kolumbii (14).
- **Przyczyna źródłowa:** filtr Bielik widział pierwsze 3000 znaków i po dwa krótkie fragmenty na kraj. Wywołanie zakończyło się sukcesem (52 tokeny), ale surowej odpowiedzi nie zapisano, więc szczegółowej przyczyny odrzucenia nie można odtworzyć.
- **Poprawka:** kod — `COUNTRY_AUTO_CONFIRM_MENTIONS = 5` potwierdza kraj przed filtrem LLM; pozostali kandydaci przechodzą dotychczasowy prompt. Audyt `country_detection_runs` / `country_tag_decisions` zapisuje liczniki, fragmenty, decyzje, pełny prompt i odpowiedź, błędy i identyfikator użycia; dostęp przez `GET /document/<id>/country_detections`.
- **Test regresyjny:** `test_article_tagging.py::TestCountryDetectionAudit` — Haiti z transkrypcji przy pustej odpowiedzi LLM, granica 4/5, pominięcie LLM i audyt błędów; `test_country_detection_audit.py` — zapis, izolacja awarii, ścieżki wywołań i endpoint.
- **Status:** kod wdrożony na NAS 2026-11-06 (backend z gałęzi PR #1003, migracja `1f312d5ec5a8`); dane #11237 naprawione ponownym „Wykryj państwa” (`detection_id` 1): dodane Haiti, Kolumbia, Palestyna oraz kraje z pojedynczymi wzmiankami potwierdzone przez LLM (Hiszpania, Dania, Burkina Faso, Kuba, Dominikana, Brazylia, Argentyna). Audyt zapisał pełny prompt (10 327 znaków), surową odpowiedź Bielika i 25 decyzji. Obserwacja: po zawężeniu promptu do kandydatów poniżej progu (17 krajów) model potwierdził 15 z 16 z nich, także przy 1 wzmiance, więc filtr „wyraźnie omawiane” nie odsiewa przelotnych wzmianek; do osobnej decyzji (np. dolna granica wzmianek).


### E055 — „11 września” jako zwykła data zamiast nazwy wydarzenia (dok. #11251, PR n/d, 2026-11-11)

- **Typ encji:** brak encji (data); docelowo `eventName`.
- **Kategoria:** T37 — data w roli nazwy wydarzenia.
- **Zdanie źródłowe:** „Po 11 września ze względu na masową inwigilację przez służby kanałów łączności elektronicznej jest wskazany po prostu na porażki.”
- **Objaw:** fraza nie jest encją; istnieje tylko jako kandydat daty `ner_temporal_candidates` (id 3219, `date`, lemat „11 wrzesień”, bez roku). Rejestr wydarzeń nie miał zamachów z 11 września 2001. W bazie jest 18 kandydatów z „11 września” / „11.09”.
- **Przyczyna źródłowa:** `entity_service._temporal_candidate_rows()` zapisuje każdą datę ze spaCy i z `COMPACT_DATE_RE` jako kandydata; nie ma kategorii „data jako nazwa wydarzenia”. Samej frazy nie da się odróżnić od zwykłej daty (w tym samym dokumencie „12 sierpnia 2024 roku”, „20 kwietnia”), więc reguła po przyimku („Po/Przed D miesiąca”) byłaby heurystyką „na zapas”. Nie sprawdzono, co dalej czyta `ner_temporal_candidates` (oś czasu, okresy czasowe czy tylko przegląd).
- **Poprawka:** dane — `POST /document/11251/entities/add_mention` (`eventName`, nazwa „Zamachy z 11 września 2001”, encja 30677, wariant „11 września”); `POST /geo_events` (wydarzenie 73, `kind=other`, data 2001-09-11, aliasy „11 września”, „9/11”, „zamachy z 11 września”, źródło: powyższe zdanie, status `proposed`); `POST /world_events/mentions/link` (link `geo_event_mention_links` 3, `confirmed`). Kod bez zmian. Kolejny dokument z „11 września” wymaga już tylko zaznaczenia wzmianki, bo alias jest w rejestrze.
- **Test regresyjny:** brak — czysto danowa poprawka; wydarzenie 73 i jego aliasy dokumentują przypadek.
- **Status:** tylko dane bez zmiany kodu. Ewentualny kod (przycisk „to jest wydarzenie” przy kandydacie daty w panelu przeglądu) odłożony do chwili, gdy takich przypadków będzie więcej.

### E056 — „Kraków” bez potwierdzenia geokodera: awaria zapisana jako brak trafienia (dok. #11251, PR #1019, 2026-11-11)

- **Typ encji:** placeName
- **Kategoria:** T38 — awaria geokodera zapisana jako trwały brak trafienia.
- **Zdanie źródłowe:** „Będziemy rozmawiali o zamachu w Krakowie oczywiście i o tym, co po tym zamachu.”
- **Objaw:** chip „Kraków” (8 wzmianek) w `/ner/11251` bez potwierdzenia geokodera.
- **Przyczyna źródłowa:** `geocode_cache` id 168, `resolved=false`, `raw=null`, utworzony 2026-07-13 w przebiegu, w którym Berlin, Gdańsk i Poznań rozwiązały się poprawnie, a Katowice, Łódź i Lublin padły tak samo. `locationiq_client.geocode()` nie odróżniał awarii od braku trafienia, a `place_verification._get_or_create_geocode()` zapisywał każde `None` jako negatywny wpis i nigdy nie ponawiał. Wniosek o awarii przejściowej jest z wzorca (log `external_service_events` z tej daty nie istnieje).
- **Poprawka:** oba — kod: `geocode(raise_on_failure=True)` rzuca `GeocodeUnavailable`, tylko 404 i pusta lista są brakiem trafienia; `_get_or_create_geocode()` nie zapisuje cache przy awarii, a trzej wywołujący zostawiają encję nierozwiązaną do następnego odświeżenia (`resolve_geocode()` jest wspólne z naprawą). Dane: `imports/regeocode_negative_cache.py --apply` w kontenerze backendu na 518 wpisach `raw=null`, ID bez zmian: 28 nowo rozwiązanych (m.in. Kraków, Katowice, Łódź, Lublin, Kielce, Wilno, Wiedeń, Gaza), 490 nadal bez trafienia (głównie szum typu „Amerykanin”), 0 awarii. Wśród rozwiązanych są też wątpliwe (`kraj`, `Finów`, `Turków`, `Bobra`, `Modlina` — etnonimy i rzeczowniki, które geokoder dopasował do miejscowości); ten sam skutek miałby pierwszy udany przebieg. Encja 30499 zatwierdzona przez `PATCH /website_entities/30499` (ta sama nazwa), tag `miejsce-krakow` dodany.
- **Test regresyjny:** `backend/tests/unit/test_place_verification.py` (awaria nie zapisuje cache, kolejne wywołanie zapisuje wpis; czysty brak trafienia jest nadal cache'owany; trzej wywołujący przeżywają `None`), `backend/tests/unit/test_locationiq_client.py` (`raise_on_failure`).
- **Status:** żywy bug naprawiony w kodzie (PR #1019, wdrożony na NAS 2026-11-11) oraz dane naprawione. Migawka wierszy sprzed naprawy: lokalnie w katalogu zadania (518 wierszy `id, query, resolved, created_at`).


### E057 — „Departamentowi Sprawiedliwości”, „Al-”, „Grupa Al-Kaidy”, „Polską Partię Socjalistyczną” jako osobne organizacje (dok. #11251, PR n/d, 2026-11-11)

- **Typ encji:** orgName
- **Kategoria:** T39 — przypadek zależny bez mianownika w tekście tworzy nowy wpis rejestru organizacji (z T2/T11 dla starego wpisu i T1/T9 dla „Al-”).
- **Zdanie źródłowe:** „…nakazał Departamentowi Sprawiedliwości, uwaga, zbadanie osób…”; „Pamiętamy Polską Partię Socjalistyczną Józefa Piłsudskiego…”; „Grupa Al-Kaidy, która kiedyś planowała zamach w Londynie…”; „…znam się całkiem nieźle i na Al-Kaidzie…”
- **Objaw:** obok „departament sprawiedliwość” (org 146, zepsuty lemat z 2026-07-30) powstała org 1691 „Departamentowi Sprawiedliwości”; obok „Al-Kaida” (org 853) powstały org 1689 „Grupa Al-Kaidy” i org 1682 „Al-”; nazwa partii została w bierniku (org 1679).
- **Przyczyna źródłowa:** w dokumencie nie ma mianownika tych nazw, więc ścieżka nr 2 w `ner_client.aggregate_entities_detailed` (forma powierzchniowa zamiast zepsutego lematu) zostawia formę zależną jako nazwę, a rejestr (`organization_registry`) dopasowuje tylko dokładnie po aliasie, więc każda nowa odmiana tworzy nową organizację. Org 146 ma `canonical_name` ze starego, zepsutego lematu. „Al-” to najprawdopodobniej ucięty span z „Al-Kaidzie” (nie sprawdzono surowego wyniku `ner_service`).
- **Poprawka:** tylko dane: `PATCH /organizations/146` (`Departament Sprawiedliwości`), `POST /organizations/1691/merge` → 146; aliasy `Al-Kaidy`, `Al-Kaidzie`, `Al-Kaidę` (org 853), `POST /organizations/1689/merge` → 853; „Al-” scalone w dokumencie (`make_global_alias=false`, żeby „Al-” nie stało się aliasem globalnym); osierocone wiersze encji po scaleniach w rejestrze usunięte i wzmianki dodane przez `add_mention` pod właściwą nazwą (Departament 6 wzmianek, Al-Kaida 3); `PATCH /organizations/1679` → `Polska Partia Socjalistyczna`. Org 372 „partia Socjalistycznej” to hiszpańska PSOE (dok. #9375), więc NIE została scalona z PPS i nadal ma zepsutą nazwę.
- **Test regresyjny:** brak — czysto danowa poprawka. Nie zmieniano kodu rejestru ani agregacji (rejestr celowo dopasowuje tylko dokładnie, `docs/adr/adr-038-organization-registry-global-aliases.md`).
- **Status:** tylko dane bez zmiany kodu. Znane ryzyko pozostaje: każda nowa odmiana nazwy występująca w dokumencie tylko w przypadku zależnym utworzy nowy wpis rejestru; opcja automatycznego łączenia odmian wymaga osobnej decyzji. Liczba wzmianek „Al-Kaida” (3) jest zaniżona względem tekstu (4).


### E058 — „do Jerozolimy odeszło 75 osób” (= zginęło) jako miejsce, kolejna forma eufemizmu kanału (dok. #11238, PR n/d, 2026-11-10)

- **Typ encji:** placeName
- **Kategoria:** T29 — nazwa miejsca w związku frazeologicznym / eufemizmie (klasyfikator kontekstu pomylił się mimo reguły w prompcie)
- **Zdanie źródłowe:** „…Między innymi na ataki wiem poincji szabła, w którym do Jerozolimy odeszło 75 osób to w Akademii Bezpieczeństwa, a ponad 200 osób zostało rannych.” (transkrypcja YouTube; fragment zniekształcony przez STT, ale sens to „zginęło 75 osób”)
- **Objaw:** w rozdziale 8 (`/ner/11238/8`) encja `Jerozolima` (id 30038, 1 wzmianka, geocode 14) jako miejsce; Bielik w 6 przebiegach dał `place` / `high`.
- **Przyczyna źródłowa:** słownik kanału „Na Wschód od Bliskiego Wschodu” (E052) znał tylko formy „odesłać/odsyła/na drogę do Jerozolimy”, a nie „do Jerozolimy odeszło”. Aliasy glosariusza są dosłowne (`fuzzy=false`), więc nowa fraza wymaga nowego aliasu; reguła w prompcie `place_context_classifier` nie wystarcza (E042, E052).
- **Poprawka:** dane — nowy wpis `ner_channel_glossary` id 16 (kanoniczne „zginąć”, 6 aliasów: „do Jerozolimy odeszło/odeszli/odeszły” i „odeszło/odeszli/odeszły do Jerozolimy”), bo wpis 11 ma już komplet 20 aliasów (limit). Potem `POST /website_entities` (dok. #11238 bez embeddingów, bez 409).
- **Test regresyjny:** brak — czysto danowa poprawka, wpis w `ner_channel_glossary` dokumentuje przypadek.
- **Status:** tylko dane bez zmiany kodu. Po odświeżeniu encji `Jerozolima` nie ma, nie ma tagu `miejsce-jerozolima`, `ner_glossary_applications` pokazuje 1 zamianę wpisu 16. Ryzyko: kanał może mieć dalsze formy eufemizmu (np. „odeszli do Jerozolimy” w innym szyku); dopisywać przy kolejnych zgłoszeniach.


### E059 — „Wansa”, „DJ Vansem”, „JD V”, „VAN”, „VANSAP” = J.D. Vance, a „Wansa” trafiła do indonezyjskiego kandydata (dok. #11263, PR n/d, 2026-11-19)

- **Typ encji:** persName
- **Kategoria:** T40 — przezwisko lub skrót osoby w transkrypcji, błędnie dopasowane w Wikidata.
- **Zdanie źródłowe:** „W każdym razie najciekawszą oczywiście inicjatywę podjął JD V, zwany przeze mnie DJ Vansem.”; „Trump w ogóle wycofał WANsa z negocjacji.”; „Znaczy cios w VANSAP to jest bardzo, bardzo poważny.”; „…którzy twierdzą, że w ogóle podobno VAN może nie wystartować.”
- **Objaw:** w `/ner/11263/4` trzy osobne encje `JD V`, `Vansem`, `Wansa` (po 1 wzmiance); „Wansa” połączona z osobą 1466 „H. Lalu Mara Satria Wansa” (Q109702763, indonezyjski kandydat polityczny), „JD V” z osobą 1452 bez QID (`manual_review`). „WANsa”, „VAN” i „VANSAP” nie były encjami w ogóle. Poprawna osoba J.D. Vance (id 213, Q28935729) istniała w rejestrze.
- **Przyczyna źródłowa:** przezwisko „DJ Vans” wprowadza sam lektor, a potem je skraca i STT je przekręca. W `person_registry.resolve_document_persons` jednowyrazowe „Wansa” idzie do Wikidata + `confirm_person_with_llm`; filtr `is_surname_mention` przepuszcza je, bo to nazwisko człowieka z Wikidata, a LLM wybiera z zamkniętej listy kandydatów (osoba 1466 powstała 2026-11-17, alias „Wansa” id 523). Nie było reguł w `ner_exclusions`, `ner_corrections`, `transcript_corrections` ani glosariuszu kanału. Kod zadziałał zgodnie z projektem; wersji kodu na NAS nie sprawdzano.
- **Poprawka:** tylko dane. `POST /ner_channel_glossary` dla kanału „Na Wschód od Bliskiego Wschodu” (wpis 22, `fuzzy=false`, aliasy: `DJ Vansem`, `Vansem`, `WANsa`, `Wansa`, `Wansem`, `JD V`, `VANSAP`, `VAN`), potem `POST /website_entities` (dok. #11263 bez embeddingów). Trzy pułapki tej ścieżki: (1) refresh nie przepina starych linków osób, więc `PATCH /document_persons/2083` i `/2060` z `{"action":"reject"}` (usuwa link i osieroconą osobę 1466 / 1452 razem z aliasem 523); nie użyto `merge`, bo `merge_review_link` dopisałby nazwę indonezyjskiego kandydata jako alias Vance'a; (2) jednowyrazowe „Vance” nie dostało linku do osoby 213 (ścieżka Wikidata + LLM), więc `POST /website_entities/<id>/real_name` z `{"name":"J.D. Vance"}` (link 2161 `manual_confirmed`); (3) przy `canonical_name` „J.D. Vance” spaCy oznaczał tylko „Vance”, a `restore_original_variants()` dopisuje oryginalne zapisy tylko do wariantów zawierających całą nazwę zamienną, więc rozdział (filtr po wariantach w transkrypcie) nie widział encji; wpis ustawiono na `canonical_name` = „Vance” (PATCH), po czym encja ma warianty `Vance | DJ Vansem | JD V | VAN | VANSAP | WANsa | Wansa`.
- **Test regresyjny:** brak — czysto danowa poprawka, wpis 22 w `ner_channel_glossary` dokumentuje przypadek.
- **Status:** tylko dane bez zmiany kodu. Weryfikacja: `GET /document/11263/chapter_entities` pokazuje w rozdziale 4 „Vance” ×7 → J.D. Vance. Znane ograniczenia, bez kodu: wieloczłonowa nazwa kanoniczna w glosariuszu nie przywraca wariantów, gdy spaCy oznacza tylko ostatni człon; przezwisko autora bez własnej definicji w tekście wymaga ręcznych aliasów kanału.

### E060 — „Gagauzję” (region w Mołdawii) jako osoba (dok. #11263, PR n/d, 2026-11-18)

- **Typ encji:** persName (docelowo placeName)
- **Kategoria:** T31 — miejsce zbieżne z imieniem rozpoznane jako osoba (tu: region autonomiczny, nie miasto).
- **Zdanie źródłowe:** „…przekształcenie państwa w federację obejmującą Mołdawię właściwą, Nadniestrze i Gagauzję. Jeśli chodzi o Nadniestrze i Gagałuzje to prawo do… referendów niepodległościowych…”
- **Objaw:** w `/ner/11263` encja 33177 „Gagauzja” (wariant „Gagauzję”, 1 wzmianka) jako osoba; użytkownik pytał, czy to nie miejsce w Gruzji. To autonomia w Mołdawii (geokoder: „Gagauzja, Mołdawia”). Druga wzmianka „Gagałuzje” (błąd STT) nie dała żadnej encji.
- **Przyczyna źródłowa:** spaCy bierze odmienioną formę za imię żeńskie. Relabel „gazetteer miast → miejsce” w `ner_client.aggregate_entities_detailed` (E046) nie ma wpisu dla Gagauzji; w `ner_gazetteer_entries` nie było nic o tej nazwie, a w `document_persons` nie było linku, więc rejestr osób jej nie przyjął, ale wiersz encji został.
- **Poprawka:** dane — `POST /ner_gazetteer` (id 23, `kind=city`, `Gagauzja`, wzorce `gagauz*`, `gagaluz*`; działa po ≤60 s bez deployu, ADR-029), `POST /website_entities/33177/to_place` (nowa encja 33260 `placeName`, geocode 1892 „Gagauzja, Mołdawia”, tag `miejsce-gagauzja`; `kraj-moldawia` był już w dokumencie).
- **Test regresyjny:** brak — czysto danowa poprawka; wpis w gazetteerze dokumentuje przypadek. Nie sprawdzono na świeżym odświeżeniu NER, czy relabel `kind=city` faktycznie przemianuje „Gagauzję” (dokument ma tylko ręczną poprawkę).
- **Status:** tylko dane bez zmiany kodu.

### E061 — „Build” zamiast „Bild” (błąd STT nazwy gazety) jako osobna organizacja i „Bild” jako osoba (dok. #11263, PR n/d, 2026-11-18)

- **Typ encji:** orgName, persName
- **Kategoria:** T23 — rozsypane warianty jednej nazwy przez błędy transkrypcji kanału.
- **Zdanie źródłowe:** „…z doniesień niemieckiego dziennika Build.”; „…ani build później…”; „…o czym pisał Bild. Tak, po pierwsze Bild…”
- **Objaw:** encje 33088 `orgName` „Bild” (2), 33129 `orgName` „Build” (1) i 33167 `persName` „Bild” (1); w rejestrze org 1566 „Build” (2 dokumenty, utworzona 2026-11-02) obok org 1787 „Bild”.
- **Przyczyna źródłowa:** auto-napisy zapisują nazwę niemieckiej gazety raz jako angielskie „Build”; każda pisownia dostaje własny wpis rejestru. Jednowyrazowe „Bild” spaCy typuje raz jako organizację, raz jako osobę. W `transcript_corrections` ani w `ner_channel_glossary` nie było reguły.
- **Poprawka:** dane — `POST /website_entities/33167/transcription_error` i `…/33129/transcription_error` z `correct_name=Bild` (liczniki zsumowane w 33088 do 4, warianty „Build”/„Bild”, dopisany alias glosariusza kanału „Na Wschód od Bliskiego Wschodu”); `POST /organizations/1566/merge` → 1787 z `make_global_alias=false` (zwykły alias globalny „Build” zamieniałby każde „Build”, np. konferencję Microsoftu, w gazetę); jednorazowa zamiana w tekście `POST /transcript_corrections/apply` (`Build`→`Bild`, tylko ten dokument, 4 trafienia). Zamiast globalnego `ner_exclusions` dla osoby „Bild” użyto `transcription_error`, żeby nie tracić wzmianek.
- **Test regresyjny:** brak — czysto danowa poprawka. Trwałej reguły `transcript_corrections` nie dodano: walidator odrzuca jednowyrazowe wzorce, a alias glosariusza pokrywa ten kanał w NER.
- **Status:** tylko dane bez zmiany kodu. Zapis w dokumencie zmienił `text`; rozdziały, chunki i embeddingi nie były przebudowywane (dokument nie miał embeddingów).

### E062 — „zaporoże” i „Hersońszczyzna” bez żadnej encji (dok. #11278, PR #1069, 2026-11-21)

- **Typ encji:** placeName
- **Kategoria:** T21 — miejsce, którego spaCy nie zgłasza w ogóle
- **Zdanie źródłowe:** „Bo jeszcze przecież zostało mu zaporoże. Hersońszczyzna to jeszcze sporo do zajmowania jakby chciał.”
- **Objaw:** w `/ner/11278/4` żadnego z dwóch regionów Ukrainy nie ma wśród encji; w `document_entities` brak wierszy.
- **Przyczyna źródłowa:** transkrypcja pisze „zaporoże” małą literą (spaCy: `ents=[]`, tag VERB; filtr `surface[0].islower()` w `ner_client.py` odrzuciłby je i tak), a „Hersońszczyzna” dostaje od spaCy tag NOUN bez encji. W starym dokumencie (#9360) „Hersońszczyzna” miała ujemny wpis `geocode_cache` (`resolved=false`, `raw=null`), bo LocationIQ nie zna tej nazwy.
- **Poprawka:** dane — `POST /ner_gazetteer`: `place_mention` „Obwód Zaporoski” (formy `zaporoze`, `zaporoza`, `zaporozu`, `zaporozem`; nie `zaporoz*`, bo łapie „zaporożec”) i „Hersońszczyzna” (`hersonszczyzn*`), `geocode_alias` „Obwód Zaporoski” → „Zaporizhzhia Oblast” (geokoduje się, `geocode_cache` 1979). Dla „Hersońszczyzny” aliasy „Kherson Oblast”, „Khersonska Oblast”, „Kherson Region” nie dały trafienia przechodzącego ocenę podobieństwa, więc encja zostaje bez współrzędnych (decyzja użytkownika), `source='manual'`. Ujemny wpis `geocode_cache` skasowano (klucze obce `ON DELETE SET NULL`), żeby alias w ogóle był próbowany.
- **Test regresyjny:** brak — czysto danowa poprawka; wpisy gazetteera dokumentują przypadek.
- **Status:** tylko dane bez zmiany kodu.

### E063 — „Witkowo”, „Witkow”, „Witko” zamiast Steve'a Witkoffa (dok. #11278, PR #1069, 2026-11-21)

- **Typ encji:** persName
- **Kategoria:** T23 — rozsypane warianty jednej nazwy przez błędy transkrypcji kanału
- **Zdanie źródłowe:** „Na spotkanie natomiast, które zwołał Trump przybyli jego wysłannicy, czyli yyy Kuszner i Witkowo”; „…Witko powiedział, że Trump dał nam instrukcję…”
- **Objaw:** brak osoby Witkoffa; „Witkowo” spaCy typuje jako miasto (`placeName`, POS=ADV), a „Witko”/„Witkow” rejestr osób przypisał do przypadkowego Marcina Witko (Wikidata Q11767860).
- **Przyczyna źródłowa:** błąd STT nazwiska (Witkoff) + istniejący polski homonim. Glosariusz kanału miał „Kushner” z aliasem „Kuszner”, ale nie miał Witkoffa. W rejestrze osób leżały śmieciowe wpisy z tego samego błędu („Stevem Witkowo”, „Zełenski Steve Witkof”, „Stev Witków”).
- **Poprawka:** dane — `POST /ner_channel_glossary` (id 68: kanał „Na Wschód od Bliskiego Wschodu”, `Steve Witkoff` ← „Witkowo”, „Witkow”, „Witko”, `fuzzy=false`); osobę 1543 „Stevem Witkowo” przemianowano na „Steve Witkoff” (używały jej tylko dok. 11274 i 11278), powiązanie zatwierdzone, błędne „Witko” → Marcin Witko odrzucone. Otwarte: „Kuszner” rozwiązuje się w tym dokumencie do przypadkowej osoby „Matt J. Kusner” (6 wzmianek) zamiast Jareda Kushnera (osoba 649).
- **Test regresyjny:** brak — czysto danowa poprawka.
- **Status:** tylko dane bez zmiany kodu; „Kushner” → „Matt J. Kusner” czeka na decyzję.

### E064 — Kolizja kanonizacji „Kijowa”/„Kijów” przerywa `verify_places` (dok. #11278, PR #1069, 2026-11-22)

- **Typ encji:** placeName
- **Kategoria:** T12 — kolizja kanonikalizacji w transakcji
- **Zdanie źródłowe:** wzmianki „w Kijowie” i „Kijowa” (dok. #11278)
- **Objaw:** zadanie `entity_enrichment` kończy się `needs_intervention`: `UniqueViolation` na `(document_id, entity_type, entity_text)=(11278, placeName, Kijów)`; miejsca dokumentu nie przechodzą pełnej weryfikacji.
- **Przyczyna źródłowa:** „Kijowa” (geocode 55, „Kijów, gmina Otmuchów… Polska”) ma nazwę kanoniczną „Kijów”, a „Kijów” (geocode 8, „Kijow, Ukraina”) nazwę „Kijow”; obie zmiany nazw trafiają do jednego `flush`, w którym pierwsza wykonuje się, gdy druga encja nadal nosi tekst „Kijów”. Istniejąca ochrona sprawdzała tylko wiersze spoza kandydatów.
- **Poprawka:** kod — `place_verification._canonicalize_and_merge_places()`: zmiany nazw po scaleniach i `flush`, kolizja z dowolnym żywym wierszem dokumentu (także kandydatem innej grupy) scala wiersz zamiast go przemianowywać. Po odświeżeniu: jeden wiersz „Kijow” (2 wzmianki, geocode 8). Zapis „Kijow” bez diakrytyku to nazwa kanoniczna z geokodera, bez zmiany tego mechanizmu.
- **Test regresyjny:** `backend/tests/unit/test_place_verification.py::TestCanonicalizeAndMergePlaces::test_canonical_name_occupied_by_another_candidate` (dane z dok. #11278, obie kolejności kandydatów; oblewa na starym kodzie).
- **Status:** żywy bug naprawiony w kodzie.

### E065 — „Międzynarodowego Trybunału” i „trybunał” jako osobne organizacje obok „Międzynarodowy Trybunał Karny” (dok. #11278, PR #1069, 2026-11-22)

- **Typ encji:** orgName
- **Kategoria:** T41 — skrócona nazwa organizacji jako osobna encja
- **Zdanie źródłowe:** „…jest Haga i Międzynarodowy Trybunał Karny. I tutaj wyraźnie powiedziano, żeby ograniczyć działania Międzynarodowego Trybunału, żeby pamiętał o immunitecie głów państw”; „No o tym, żeby ich trybunał nie ścigał.”
- **Objaw:** jedno ciało rozpada się na kilka wierszy `orgName` i osobne organizacje w rejestrze (1863, 1864); do tego bezsensowny `persName` „Międzowym Trybunłem Sprawiedliwości” (błąd STT).
- **Przyczyna źródłowa:** osoby mają łączenie wariantów w obrębie dokumentu (`person_registry.find_document_person()`, `merge_entities_of_same_person()`), organizacje celowo tylko dokładne dopasowanie aliasu (`organization_registry.py`). Ten dokument omawia też Międzynarodowy Trybunał Sprawiedliwości (sprawa Rohingjów), więc „Międzynarodowego Trybunału” i gołe „trybunał” są wieloznaczne.
- **Poprawka:** dane — scalenie wierszy w ICC (`POST /document/11278/organizations/merge`) dopisało globalne aliasy „trybunał”, „Międzynarodowego Trybunału” i „Trybunałów”, które zaszkodziłyby innym dokumentom, więc je usunięto (`DELETE /organizations/1367/aliases/…`); wiersze rozdzielą się przy kolejnym odświeżeniu NER. Bezsensowny `persName` ma wykluczenie `ner_exclusions` w zakresie dokumentu. Kod: `library/org_short_names.py` — skrócona wielowyrazowa nazwa organizacji scalana z pełną nazwą tego samego dokumentu po potwierdzeniu kontekstu przez model (także przy kilku kandydatach: ICC i ICJ), podpięta w `entity_service._apply_org_short_names()` zaraz po `merge_compound_org_names()`, bez globalnych aliasów. Jednowyrazowe skróty („trybunał”) zostają poza zakresem.
- **Test regresyjny:** `backend/tests/unit/test_org_short_names.py` (zdania z dok. #11278, ICC/ICJ, fail-open) oraz `TestOrgShortNames` w `backend/tests/unit/test_entity_service.py` (podpięcie; oblewa bez wywołania).
- **Status:** luka mechanizmu naprawiona w kodzie (PR z `org_short_names.py`) dla skrótów wielowyrazowych; gołe „trybunał” otwarte.

### E066 — „Almasar” (telewizja satelitarna) odrzucony jako miejsce, bez organizacji (dok. #11284, PR #1075, 2026-11-24)

- **Typ encji:** geogName (powinien być orgName)
- **Kategoria:** T42 — medium jako miejsce odrzucone, ale bez organizacji
- **Zdanie źródłowe:** „Telewizja satelitarna Almasar poinformowała, że siły morskie i powietrzne zniszczyły co najmniej 12 innych dronów morskich u wybrzeży Bengazi.”
- **Objaw:** w panelu `/ner/11284/4` brak telewizji Almasar; w bazie wiersz `document_entities` 40638 `geogName` „almasar” ze statusem `rejected` / `context_not_place`, geokoder trafił w turecką wieś Almaşar (`resolved=false`).
- **Przyczyna źródłowa:** `library/place_context_classifier.py`, `_SYSTEM_PROMPT`. Klasyfikator odpowiedział poprawnie `not_place`/`high` („nazwa telewizji satelitarnej”), ale klasa `organization` w prompcie obejmowała tylko metonimię siedziby władzy i blok „Zachód”, a agencja prasowa była wprost wymieniona jako `not_place`. Do rejestru organizacji (`place_verification._reclassify_as_organization`) trafia wyłącznie werdykt `organization`/`high`, więc media (też „RT1”, „Wall Street Journal”) kończyły jako odrzucone miejsca bez `orgName`. Żywy bug (wiersz i werdykt z 2026-11-24, obecny kod).
- **Poprawka:** kod — prompt: media użyte jako podmiot/źródło informacji to `organization`, nazwisko („Cornin”) zostaje `not_place`, bez nowej klasy i bez zmian w routingu; dane — dok. #11284 (Almasar) oraz wiersze „Wall Street Journal” i „RT1” po wdrożeniu przez odświeżenie NER albo `POST /website_entities/<id>/to_organization`.
- **Test regresyjny:** `backend/tests/unit/test_place_context_classifier.py` (`test_prompt_classifies_media_information_sources_as_organizations` — oblewa na starym prompcie; `test_media_source_is_marked_for_dropping_and_organization_routing` — zdanie z dok. #11284).
- **Status:** żywy bug naprawiony w kodzie i wdrożony na NAS 2026-11-24. Dane: dok. #11284 po `POST /website_entities` (zadanie `entity_enrichment` dało `organization/high`, organizacja 1960 „Almasar”, nazwa kanoniczna poprawiona przez `PATCH /organizations/1960`); „Wall Street Journal” (dok. #10866, #11265, #11274 → organizacja 40) i „RT1” (dok. #11283 → organizacja 1961) przez `POST /website_entities/<id>/to_organization`.

### E067 — „AIU” (miejscownik skrótu AI zapisany przez STT) jako organizacja (dok. #11284, PR n/d, 2026-11-24)

- **Typ encji:** orgName
- **Kategoria:** T43 — odmiana skrótu zapisana przez STT jak osobne słowo
- **Zdanie źródłowe:** „No ale czy to jest prawdziwe zdjęcie, czy zrobione w AIU, Photoshopie?”
- **Objaw:** w panelu encji organizacja „AIU” (wiersz 40923, organizacja 1263 w rejestrze); „AIU” w tym znaczeniu występuje w 13 dokumentach korpusu, m.in. „co się wydarzyło w AIU, znaczy w Open AI” (dok. #10805).
- **Przyczyna źródłowa:** żadna reguła nie znała tej odmiany: `ner_exclusions`, `transcript_corrections` i glosariusz kanału były puste dla tej frazy, a `transcript_corrections` odrzuca pojedyncze słowo globalnie.
- **Poprawka:** kod — `library/ai_abbreviation_forms.py`: zamknięta, case-sensitive lista odmian (`AIU`, `AI-u`, `AI-em`, `AI-a`, `AI-owi`) normalizowana na KOPII tekstu przed NER, wpięta w `entity_service.refresh_document_entities()` zaraz po glosariuszu kanału; oryginalne zapisy wracają jako warianty chipu „AI”; dane — globalna reguła `ner_exclusions` dla `orgName` „AIU”, odświeżenie NER dok. #11284 i #11139, osierocona organizacja 1263 do usunięcia. Tekst dokumentu bez zmian (decyzja użytkownika), „AI” jako `conceptName` poza zakresem.
- **Test regresyjny:** `backend/tests/unit/test_ai_abbreviation_forms.py` oraz `test_ai_inflections_normalized_before_ner_and_original_variants_preserved` w `backend/tests/unit/test_entity_service.py` (oblewa bez podpięcia).
- **Status:** żywy bug naprawiony w kodzie.

### E068 — „Głasaw” / „Gasaw Sinaloa” zamiast Guasave (dok. #11284, PR n/d, 2026-11-24)

- **Typ encji:** placeName
- **Kategoria:** T44 — nazwa miejsca przekręcona przez STT, nieznana geokoderowi
- **Zdanie źródłowe:** „Dwóch innych przywódców kartelu, zastępca dowódcy i operator finansowy grupy zostali również aresztowani podczas operacji w Gasaw Sinaloa.”
- **Objaw:** dwie encje miejsc („Głasaw”, „Gasaw Sinaloa”) z `geocode_cache.resolved=false`, bez punktu na mapie i bez tagu `miejsce-*`; pytanie, czy to kraj.
- **Przyczyna źródłowa:** STT zapisał Guasave (miasto w stanie Sinaloa, Meksyk) fonetycznie. Klasyfikator kontekstu poprawnie uznał to za miejsce w Meksyku, ale geokoder nie zna zapisu „Głasaw”. Dane pod działającym mechanizmem, nie żywy bug kodu; identyfikację potwierdziło geokodowanie „Guasave” (Guasave, Sinaloa, Meksyk).
- **Poprawka:** dane — `PATCH /website_entities/41331` (`text: "Guasave"`, bez `fix_text`), scalenie „Gasaw Sinaloa” przez `POST /document/11284/places/merge`, `POST /document/11284/countries/detect` (tagi `meksyk`, `guasave`), wpis w `ner_channel_glossary` kanału „Na Wschód od Bliskiego Wschodu” (id 69: `Głasaw`, `Gasaw` → Guasave) dla kolejnych odcinków.
- **Test regresyjny:** brak — czysto danowa poprawka, wpis w glosariuszu kanału dokumentuje przypadek.
- **Status:** tylko dane bez zmiany kodu.

### E069 — „Aresztowania” jako organizacja (dok. #11284, PR n/d, 2026-11-24)

- **Typ encji:** orgName
- **Kategoria:** T45 — rzeczownik pospolity z wielkiej litery jako organizacja, bez weryfikacji kontekstu
- **Zdanie źródłowe:** „Aresztowania zapoczątkowały walkę o kontrolę nad kartelem, w której zresztą przeciwstawne grupy regularnie blokują ulice, podpalają…”
- **Objaw:** `orgName` „Aresztowania” (wiersz 41216) i organizacja 1959 w rejestrze; w tym samym dokumencie także „baobabu” i „demokrata” (lemat małą literą).
- **Przyczyna źródłowa:** organizacje jako jedyne nie miały oceny kontekstu (osoby: `person_context_classifier`, miejsca: `place_context_classifier`); `organization_registry` dopasowuje tylko po aliasie i tworzy organizację z każdej nowej nazwy. Żywy bug kodu.
- **Poprawka:** kod — `library/org_context_classifier.py`: tylko podejrzani kandydaci (jednowyrazowe `orgName`, nie same wielkie litery, nierozwiązywalne w rejestrze przez `resolve_alias`); model (`NER_CONTEXT_MODEL`) odpowiada `organization` / `common_noun` / `other_entity` / `uncertain`; encja jest usuwana tylko przy `common_noun` z pewnością `high` potwierdzonym drugim przebiegiem w innej kolejności paczki, każdy błąd zostawia encję; wpięte w `entity_service.refresh_document_entities()` po weryfikacji osób, przed rejestrem; dane — `ner_exclusions` 37 (`orgName` „Aresztowania”, globalnie), usunięty wiersz 41216 i organizacja 1959. Kandydatem jest też jednowyrazowy `orgName` zapisany WYŁĄCZNIE małą literą (żaden wariant nie zaczyna się wielką), niezależnie od rejestru (wpisy rejestru z lematem, np. „demokrata”, nie omijają już klasyfikatora). Sprzątanie rejestru: usunięto tylko organizację 1773 „demokraty” (dok. #11263, zwykły rzeczownik); organizacji 149 „demokrata” (12 dokumentów) NIE usunięto, bo pod lematem stoją „Demokratów”/„Demokraci” z wielkiej litery, czyli realna grupa polityczna, a „baobabu” (1953) wygląda na nazwę własną („pod Baobabem”). Pierwsza wersja reguły małych liter usunęła w dok. #11284 grupę „demokrata” z wariantem „Demokratów” (model zobaczył też „demokrata z Nowego Jorku” i uznał całość za rzeczownik pospolity); poprawka: grupa z wariantem pisanym wielką literą przechodzi zwykłe sprawdzenie rejestru (test „Historyczna przewaga Demokratów”).
- **Test regresyjny:** `backend/tests/unit/test_org_context_classifier.py` oraz `test_common_noun_org_is_dropped_before_registry_creation` w `backend/tests/unit/test_entity_service.py` (zdanie z dok. #11284; oblewa bez podpięcia).
- **Status:** żywy bug naprawiony w kodzie; dane dok. #11284 naprawione.

### E070 — „Estroni” jako osobne miejsce obok „Estonia” (dok. #11287, PR n/d, 2026-11-25)

- **Typ encji:** placeName
- **Kategoria:** T23 — rozsypane warianty jednej nazwy przez błędy transkrypcji kanału
- **Zdanie źródłowe:** „W Estroni trzeba pamiętać mieszka liczna etniczna ludność rosyjska.”
- **Objaw:** w `/ner/11287/2` osobne miejsce „Estroni” (wiersz 42433, 1 wzmianka) obok „Estonia” (wiersz 42226, 16 wzmianek); `geocode_cache` 2097 `resolved=false`.
- **Przyczyna źródłowa:** literówka w transkrypcji; spaCy uznał słowo za miejsce, ale go nie zlemmatyzował, a gazetteer krajów nie zna tej formy. Klasyfikator kontekstu odpowiedział `place` z dopiskiem „pełna nazwa: Estonia”, co nie scala encji. Dane, nie żywy bug rozpoznawania.
- **Poprawka:** dane — dwie jednorazowe zamiany `POST /transcript_corrections/apply` („Estroni” → „Estonii” oraz „również Estonii o” → „również Estonię o”), potem `POST /document/11287/places/merge` (42433 → 42226; „Estonia” ma 17 wzmianek). Uwaga: scalenie przejmuje `geocode_id` źródła, gdy cel go nie ma, więc „Estonia” wskazuje nierozwiązany wpis 2097 (`merge_document_entities()`); widok kraju w API się nie zmienia.
- **Test regresyjny:** brak — czysto danowa poprawka.
- **Status:** tylko dane bez zmiany kodu.

### E071 — „Berlinie”, „Talinie”, „Talin” rozsypane na miejsce, osobę i organizację (dok. #11287, PR #1080, 2026-11-25)

- **Typ encji:** placeName / persName / orgName
- **Kategoria:** T3 — brak mianownika w tekście / rzadka nazwa obcojęzyczna
- **Zdanie źródłowe:** „…przeciwko niemu, czyli przeciwko Talinowi, nie tylko w Talinie, ale także jego sojuszników z Unii Europejskiej i NATO.” oraz „Sekretarz generalny Narto Mark Rutte przemawiając w Berlinie powiedział…”
- **Objaw:** miejsca „Berlinie” i „Talinie” bez geokodowania, osoba „Talin” (4 wzmianki) i organizacja „Talin” (2).
- **Przyczyna źródłowa:** formy zależne zostały jako nazwy encji, a `city_gazetteer` nie znał Berlina ani Tallina; transkrypcja pisze „Talin” przez jedno „l”. Dopisek klasyfikatora „pełna nazwa: …” nie zmienia nazwy ani nie scala encji.
- **Poprawka:** dane — `POST /ner_gazetteer` `kind=city` (id 28 Berlin, id 29 Tallin, zamknięte listy form), odświeżenie NER dokumentu. Wynik: „Berlin” (2) i „Tallinn” (7), bez osoby i organizacji „Talin”.
- **Test regresyjny:** brak — czysto danowa poprawka, wpisy gazetteera dokumentują przypadek.
- **Status:** tylko dane bez zmiany kodu.

### E072 — „sojusz” jako osobna organizacja zamiast NATO (dok. #11287, PR #1080, 2026-11-25)

- **Typ encji:** orgName
- **Kategoria:** T45 — rzeczownik pospolity jako organizacja, bez skutecznej weryfikacji kontekstu
- **Zdanie źródłowe:** „…powiedział, że sojusz monitoruje sytuację w Estonii…”
- **Objaw:** `orgName` „sojusz” w 4 dokumentach (#10738, #10774, #11142, #11287) obok „NATO”, organizacja 761 w rejestrze i źródło informacji 223; w #11287 także „Zachodniego Sojuszu Wojskowego”.
- **Przyczyna źródłowa:** w dok. #11287 klasyfikator organizacji nie wydał werdyktu dla tej nazwy (prawdopodobnie dlatego, że rejestr już ją znał); brakowało mechanizmu przypisującego opisowe określenie do organizacji z tego samego dokumentu.
- **Poprawka:** oba. Dane — `ner_exclusions` 38 i 39 (`orgName` „sojusz”, „Sojuszu”, globalnie), usunięte wiersze 14298, 21997, 24101, 42373, w SQL powiązanie 739 i źródło 223, organizacja 761 przez `DELETE /organizations/761`. Kod — `library/org_descriptors.py`: zamknięta lista form, model wybiera organizację z dokumentu albo nic, bez globalnych aliasów; potwierdzone określenia nie uruchamiają wykluczeń ani korekt.
- **Test regresyjny:** `backend/tests/unit/test_org_descriptors.py`, `TestOrgDescriptors` w `backend/tests/unit/test_entity_service.py`.
- **Status:** żywy bug naprawiony w kodzie; dane naprawione.

### E073 — „republikę” (Telewizja Republika) w ogóle nie jest encją (dok. #11299, PR #1093, 2026-11-29)

- **Typ encji:** orgName
- **Kategoria:** T46 — nazwa medium będąca pospolitym słowem
- **Zdanie źródłowe:** „Jeżeli ktoś ma potrzebę oglądania propagandy, to macie państwo republikę TVN do wyboru, do koloru.”
- **Objaw:** z dwóch stacji encją był tylko „TVN”. W rejestrze osobne wpisy „Republika”, „Telewizja Republika” i „TV Republika” oraz globalne aliasy „Republikę”, „Republiki”, „Republiką”.
- **Przyczyna źródłowa:** transkrypcja ma małą literę i brak przecinka, spaCy widzi rzeczownik (a `ner_client` odrzuca formy z małej litery). Po zmianie na „Republikę, TVN” model zwraca `orgName`. Aliasy z odmian pospolitego słowa powstały automatycznie (`ner_observed`).
- **Poprawka:** oba. Dane — wpisy 2009 i 2016 scalone do 2014, usunięte globalne aliasy samego słowa, w #11299 ręczna encja, link do Wikipedii. Kod — `library/common_word_media.py`: zamknięta lista form, filtry bez modelu (dłuższe nazwy państw i firm, sygnał medialny), werdykt Bielika dla każdej wzmianki, bez globalnych aliasów.
- **Pomiar (Bielik v3.0, 2026-11-29):** pierwszy prompt nie rozpoznał telewizji w żadnym z dwóch prawdziwych zdań. Po poprawkach (krótki prompt z przykładami, bez tytułu dokumentu, schemat ograniczony do identyfikatorów paczki, bo model dopisywał nieistniejącą wzmiankę) werdykty w zestawie: 5 z 5; pełne dokumenty: #11299 1 z 1, #11293 18 z 21 gołych wzmianek, #11294, #9360, #9375 bez kandydatów. Pojedyncze zdanie bez sygnału medialnego („Republika zamknęła stratą”) trafia do modelu tylko, gdy dokument zawiera „TV/Telewizja Republika”.
- **Test regresyjny:** `backend/tests/unit/test_common_word_media.py`, `backend/tests/fixtures/common_word_media_cases.json`.
- **Status:** żywy bug naprawiony w kodzie; dane naprawione.

### E074 — „Meloni” wchłonięta przez miejsce, „Melonii” jako organizacja (dok. #11299, PR #1096, 2026-11-29)

- **Typ encji:** persName (błędnie także placeName i orgName)
- **Kategoria:** T47 — nazwisko wchłonięte przez „miejsce” o tej samej pisowni (oraz błąd pisowni z transkrypcji)
- **Zdanie źródłowe:** „Premier Włoch Melonii jest z Furią zresztą potępiła Ukrainę za ataki na rosyjskie okręty na Morzu Śródziemnym.” oraz „Występując na marginesie szczytu europejskiego Meloni wczoraj ostrzegła…”
- **Objaw:** jedna osoba rozbita na `orgName` „melonii” (organizacja 2044), `placeName` „Meloni” (przysiółek w Chorwacji, odrzucony) i `persName` „melonii” bez powiązania z rejestrem.
- **Przyczyna źródłowa:** STT zapisał „Melonii”, co dało dwie grupy lematów i `orgName` w pierwszym zdaniu. `_drop_persons_named_like_places()` przy remisie 1:1 przeniósł osobę „meloni” do miejsca; klasyfikator kontekstu odrzucił miejsce. Wikidata dla „melonii” zwraca tylko „MELONii”, więc wzmianka została pominięta, choć rejestr zna „Giorgia Meloni”.
- **Poprawka:** oba. Kod — gdy ta sama pisownia jest osobą i miejscem, a jest ostatnim członem wieloczłonowej nazwy osoby z rejestru z `wikidata_qid`, osoba przejmuje wzmianki miejsca (`entity_service._fold_places_into_registry_surnames()`); wyjątki: nazwy z gazetteerów, formy wielowyrazowe, jednoczłonowe nazwy w rejestrze („Marib”). Dane — korekta pisowni w dokumencie, alias w glosariuszu kanału, odświeżenie NER, usunięcie organizacji 2044.
- **Test regresyjny:** `backend/tests/unit/test_entity_surname_beats_place.py`.
- **Status:** żywy bug naprawiony w kodzie; dane naprawione.

### E075 — „w Stanach” jako osobne miejsce obok „Stany Zjednoczone” (dok. #11299, PR #1095, 2026-11-29)

- **Typ encji:** placeName
- **Kategoria:** T48 — krótka forma nazwy kraju jako osobne miejsce
- **Zdanie źródłowe:** „Więc nie tylko plecak ewakuacyjny, nie tylko możliwość ucieczki do rodzin w Stanach bądź Wielkiej Brytanii, ale też i odrobinę tego instynktu.”
- **Objaw:** obok „Stany Zjednoczone” (11 wzmianek) osobny wiersz „Stany” (1 wzmianka, wariant „Stanach”). Wiersz „Stany” jako miejsce miało 26 dokumentów, z czego 21 także pełną nazwę.
- **Przyczyna źródłowa:** żaden etap nie scalał krótkiej formy z pełną nazwą. Geokoder proponował „Stany Zjednoczone” (`resolved=false`), a klasyfikator kontekstu dopisywał pełną nazwę tylko w uzasadnieniu werdyktu.
- **Poprawka:** oba. Kod — `entity_service._apply_bare_stany()`: deterministycznie, tylko formy wielką literą i tylko przy grupie „Stany Zjednoczone” w tym samym dokumencie; bez globalnych aliasów. Dane — dok. #11299 i pozostałe dokumenty poprawią się po wdrożeniu przy najbliższym odświeżeniu NER.
- **Test regresyjny:** `backend/tests/unit/test_entity_service.py::TestBareStany`.
- **Status:** żywy bug naprawiony w kodzie; dane czekają na wdrożenie i odświeżenie NER.

### E076 — „na morzu Kaspińskim” jako osoba „Kaspiński” (dok. #11299, PR #1097, 2026-11-29)

- **Typ encji:** persName (powinno być geogName/placeName)
- **Kategoria:** T49 — przymiotnik z nazwy morza jako osoba (błąd STT i mała litera)
- **Zdanie źródłowe:** „Pierwszą taką próbą, przypomnijmy, był atak na irańskie statki, czy na irańskie jeden lub dwa statki na morzu Kaspińskim, gdzie no godziny podobno, jak przynajmniej twierdzą źródła te amerykańskie oraz kraju z gwiazdką, dzieliły od ostrzelania przez Iran Odessy rakietami dalekiego zasięgu”
- **Objaw:** osoba „Kaspiński”, brak encji „Morze Kaspijskie”. Formy „Morze Kaspińskie” są w 10 dokumentach kanału.
- **Przyczyna źródłowa:** spaCy zwraca sam „Kaspińskim” jako `persName` (bez „morzu”), a klasyfikator osób potwierdził go z pewnością `high`; `geo_feature_gazetteer` działa tylko na spanach miejsc i znał wyłącznie `morz* kaspijsk*`. Poprawne „na morzu Kaspijskim” też ginie (span `ADJ`).
- **Poprawka:** oba. Dane — `ner_gazetteer_entries` id 30 (`place_mention`, „Morze Kaspijskie”, oba wzorce) i `ner_exclusions` id 40 (`persName` „Kaspiński”, zakres autora). Kod — wariant `morz* kaspinsk*` w `geo_feature_gazetteer.py`.
- **Test regresyjny:** `backend/tests/unit/test_geo_feature_gazetteer.py`.
- **Status:** żywy bug naprawiony w kodzie i danych.

### E077 — „Haftara” jako osobna osoba, nazwisko bez linku (dok. #11299, PR #1098, 2026-11-29)

- **Typ encji:** persName
- **Kategoria:** T50 — dopełniacz obcego nazwiska jako osobna osoba
- **Zdanie źródłowe:** „…przez marszałka czy generalistimusa, już nie wiem jak on się teraz nazywa, Haftara i jego syna tak naprawdę…”
- **Objaw:** osobne wiersze „Haftar”, „Haftara” (oba bez osoby) i „Halify Haftara” (błędny wpis rejestru).
- **Przyczyna źródłowa:** `pl_core_news_lg` daje lemat „Haftara” z `Case=Nom`; w rejestrze nazwisko pasuje do ojca, syna i błędnego wpisu #1619 (utworzonego przy dok. #11287), więc dopasowanie w dokumencie celowo nie wybiera. Dokument nie ma tagu `kraj-*`.
- **Poprawka:** oba. Kod — łączenie „X+a” z „X” w `ner_client.aggregate_entities_detailed()` przy dowodzie męskiej odmiany. Dane — scalenie wierszy dokumentu w „Halifa Haftar”, wpisy #1619 i #1583 przepięte na #1658.
- **Test regresyjny:** `backend/tests/unit/test_ner_client.py::TestDocument11299PersonRepairs`.
- **Status:** żywy bug naprawiony w kodzie; wybór między osobami o tym samym nazwisku pozostaje ręczny (plan: [ADR-040](adr/adr-040-bare-surname-disambiguation-among-document-persons.md)).

### E078 — „Abdullah Hamida DBEba.” z kropką i bez osoby (dok. #11299, PR #1098, 2026-11-29)

- **Typ encji:** persName
- **Kategoria:** T25 — błąd STT w tekście źródłowym (oraz kropka w spanie)
- **Zdanie źródłowe:** „…pomiędzy generała Abdullah Hamida DBEba. Dbjbe to jest przez rząd z siedzibą w Trypolisie…”
- **Objaw:** przekręcona nazwa z kropką, w rejestrze osoba #1656 o tej nazwie (`manual_review`).
- **Przyczyna źródłowa:** transkrypcja przekręciła nazwisko (Abd al-Hamid ad-Dubajba, premier rządu w Trypolisie); spaCy włączył kropkę do spanu, a agregacja jej nie usuwała; rejestr założył nową osobę.
- **Poprawka:** oba. Kod — `ner_client._strip_person_final_period()`. Dane — osoba #1656 nazwana „Abdulhamid Dubajba” (Wikidata Q105319569, polska forma jako alias) i wpis glosariusza kanału #85. Pierwsza nazwa kanoniczna „Abd al-Hamid ad-Dubajba” nie zadziałała: spaCy ucinał span do „Abd al-Hamid”, a chip bez zgodnej nazwy nie pokazywał linku zapisanego pod starym tekstem.
- **Test regresyjny:** `backend/tests/unit/test_ner_client.py::TestDocument11299PersonRepairs`.
- **Status:** żywy bug naprawiony w kodzie i danych.

### E079 — „The New Arab” znika, a „Unia Europejska” jest fałszywym źródłem (dok. #11299, PR n/d, 2026-11-30)

- **Typ encji:** orgName
- **Kategoria:** filtr POS zagranicznej nazwy medium i reguły atrybucji źródeł.
- **Zdanie źródłowe:** „22 listopada The New Arab, kto jest saudyjski, prawda, powołując się na lokalne źródła wojskowe, potwierdził koncentrację się Huti, a także intensywne bombardowania tej koncentracji przez lotnictwo koalicji saudyjskiej.” (rozdział 4). Drugi przypadek: „Jeśli chodzi o Chiny, to jest ciekawostka, za czasów Sancheza Hiszpania była jednym z największych orędowników Unii Europejskiej za zacieśnieniem więzi z Pekinem.”
- **Objaw:** brak organizacji i źródła „The New Arab”; „Unii Europejskiej” błędnie uznane za źródło.
- **Przyczyna źródłowa:** `aggregate_entities_detailed()` odrzuca POS=X korzenia „The”; `extract_ner_cited_sources()` nie rozpoznaje „powołując się na” po wtrąceniach; `SOURCE_PREFIX` dopasowuje czasowe „za czasów”.
- **Poprawka:** kod — wąski wyjątek POS=X dla `orgName` „The” + słowa z wielkich liter, atrybucja wymagająca przecinka po nazwie i maksymalnie dwóch wtrąceń po 40 znaków bez interpunkcji zdaniowej, wykluczenie „za czasów/czasu/czasy”. Wyjątek krajów bez zmian; danych nie zmieniano.
- **Test regresyjny:** `backend/tests/unit/test_ner_client.py::TestDocument11299ForeignMedia` oraz przypadki dok. #11299 i granic reguł w `backend/tests/unit/test_information_provenance.py`; Huti nie jest źródłem, „za agencją X” / „za X” nadal działa.
- **Status:** wdrożone na NAS 2026-11-30 i zweryfikowane po ponownym NER dok. 11299, PR #1099

### E080 — Huti po zamkniętej atrybucji i utrata odrzucenia źródła (dok. #11299, 2026-11-30)

- **Typ encji:** orgName / źródło informacji.
- **Zdanie źródłowe:** „No i w dwa dni temu dziennik Alayam powołując się na portal LM News poinformował o dalszej koncentracji sił Huti na pograniczu właśnie Albajdy i Abianu.”
- **Objaw:** LM News i Huti trafiały do źródeł; odrzucony link wracał po ponownym wykryciu.
- **Przyczyna źródłowa:** prefiks nie kończył atrybucji na czasowniku; trzy funkcje odświeżające usuwały wszystkie niezatwierdzone linki.
- **Poprawka:** każdy sygnał prefiksu sprawdzany osobno, bez czasownika raportowania między jego końcem a wzmianką; zachowane sufiksy i możliwość atrybucji w późniejszym zdaniu. Wszystkie odświeżenia chronią `approved` i `rejected`, nie odtwarzają istniejącej pary źródło–rola (również wydawcy) i nie zwracają pominiętych linków w `sources`.
- **Test regresyjny:** `backend/tests/unit/test_information_provenance.py` — prawdziwe zdania, odmiany czasowników, kolejne sygnały oraz zachowanie decyzji recenzenta w trzech odświeżeniach i dla wydawcy; sesje imitowane, bez bazy.
- **Status:** poprawione lokalnie; bez commita, wdrożenia i zmian danych.

### E081 — Gołe „koalicja” jako organizacja w rejestrze, pełna nazwa nierozpoznana (dok. #11299, PR #1103, 2026-12-01)

- **Typ encji:** orgName
- **Kategoria:** T51 — skrót nazwy organizacji do pospolitego rzeczownika.
- **Zdanie źródłowe:** „odpowiedzi na to koalicja na rzecz przywrócenia praworządności w Jemenie poinformowała o zniszczeniu Platformy Wyrzutni rakiet balistycznych w Alhudajdzie.” oraz „Koalicja początkowo ogłosiła, że atak miał miejsce po południu” (rozdział „Huti szykują ofensywę”).
- **Objaw:** brak organizacji z pełną nazwą; zamiast niej organizacja „koalicja” w globalnym rejestrze.
- **Przyczyna źródłowa:** NER nie zgłosił wielowyrazowej nazwy, zostawił sam rzeczownik, a rejestr założył z niego organizację. `org_short_names` obsługuje tylko skróty wielowyrazowe. To samo słowo oznacza w innych rozdziałach koalicje partyjne.
- **Poprawka:** dane (REST) — usunięta encja i organizacja „koalicja” (#2085), globalne wykluczenie `orgName` „koalicja”, organizacja „Koalicja na rzecz Przywrócenia Prawowitej Władzy w Jemenie” (#2093) z aliasami (forma z nagrania, „koalicja saudyjska”, nazwy angielskie) i opisem. Gołe „koalicja” nadal nie jest wariantem ani globalnym aliasem. Mechanizm `org_bare_heads.py` zapisuje teraz potwierdzone przez model odwołania w `scoped_mentions`, tylko w rozdziale z wielowyrazową nazwą jednej kwalifikującej się koalicji. Liczniki odczytu uwzględniają te wzmianki, a filtr rozdziału wymaga cytatu — koalicje partyjne z Hiszpanii nie zwiększają licznika organizacji jemeńskiej. Błąd weryfikacji zachowuje poprzednią wartość; wiersze manualne zachowują `mention_count` i `variants`.
- **Test regresyjny:** `backend/tests/unit/test_ner_exclusion_generic_org_head.py`, `test_org_bare_heads.py`, `test_org_descriptors.py`, `test_entity_service.py`, `test_entity_filtering.py`.
- **Status:** dane poprawione; mechanizm rozdziałowy wdrożony na NAS 2026-12-01 i zweryfikowany po ponownym NER (rozdział o Huti: 5 wzmianek, rozdział o Hiszpanii: 0). W tym samym dokumencie osobno usunięto fałszywą organizację „platforma” (wyrzutnia rakiet) — dane, wykluczenia per dokument.

### E082 — „Platforma”: partia, serwis czy wyrzutnia (dok. #7774, #8336, #10453, #11299, #7975, PR #1104, 2026-12-01)

- **Typ encji:** orgName
- **Kategoria:** T52 — dwuznaczne słowo: skrót nazwy partii i rzeczownik pospolity.
- **Zdanie źródłowe:** #7774 „Rząd PiSu dużo mówił, a niewiele zrobił i rząd Platformy kontynuuje tego rodzaju linie.”; #8336 „To jest główna narracja użytkowników wspierających Platformę.”; #10453 „Bez tych domen Platformy w wyniku operacji stały się nieczynne.”; #11299 „poinformowała o zniszczeniu Platformy Wyrzutni rakiet balistycznych w Alhudajdzie.”; #7975 „ukraińskiego Parlamentu ze zdelegalizowanej partii politycznej Opozycyjna Platforma - Za Życie”.
- **Objaw:** goła nazwa „platforma” tworzy organizację i fałszywe źródło informacji, choć wzmianki mają różne znaczenia.
- **Przyczyna źródłowa:** rejestr rozwiązuje nazwę globalnie; potrzebna jest ocena pojedynczej wzmianki w kontekście, bez aliasu pospolitego słowa.
- **Poprawka:** kod — `org_ambiguous_words.py` usuwa gołe grupy przed rejestrem, niezależnie od dostępności modelu. Maksymalnie 48 kapitalizowanych wzmianek, kontekst ±200 znaków z oznaczeniem offsetowym, pomijanie kolejnego słowa z wielkiej litery i spanów dłuższych nazw. Równoległe decyzje OpenRouter (`NER_ORG_SENSE_DECISION_MODEL`, domyślnie `typesafe/jev-1.13`), tylko `po` z confidence lub probabilities[po] ≥0,6. Łączenie wyłącznie dla typów `youtube`, `webpage`, `link`, `movie`; przy awarii/wyłączeniu decyzji fallback ze ścisłym JSON przez `ai_ask` (`NER_CONTEXT_MODEL` lub domyślny model tagowania) tylko dla tych publicznych typów. Wszystkie pozostałe typy, w tym prywatne i nieznane, nie wywołują żadnego modelu i nie akceptują wzmianek. To udany pusty wynik: puste zachowane wiersze NER i ich niezatwierdzone linki są usuwane z audytem jak przy braku kandydatów; manualne wiersze, zatwierdzone linki i dowody innych kroków są chronione. Gołe grupy „platforma” nadal usuwane dla wszystkich typów. Potwierdzenia zapisane jako forma/cytat w `scoped_mentions` „Platforma Obywatelska”; nowy wiersz ma bazowy licznik 0, bez gołych wariantów i aliasów. Decyzje recenzenta i wykluczenia blokują krok; awaria obu dostawców zachowuje poprzednie dowody także przy przebudowie NER. Kompozycja z bare-head nie usuwa cudzych dowodów. Dane naprawione wcześniej na NAS: usunięta organizacja #462 „platforma” i fałszywe źródło informacji, wykluczenia per dokument dla #9383, #10330, #10453, #11178, #11299.
- **Pomiar (2026-12-01, 25 rzeczywistych gołych wzmianek):** `typesafe/jev-1.13` 24/25; próg 0,6 bez fałszywego przypisania partii (jedyny błąd 0,34, prawdziwe partie ≥0,92). CloudFerro Bielik z pełnym promptem 22/25 (2 fałszywe partie), z krótkimi etykietami 11/25. Pomiar wejściowy zadania. Dodatkowy pomiar przez kod produkcyjny, przekazany w przeglądzie: JEV 8/8 partii, 0 fałszywych przypisań; Bielik 8/8 partii, 3 fałszywe przypisania spośród 13 wzmianek zwykłego rzeczownika. Na tej podstawie użytkownik zdecydował wyłączyć łączenie w dokumentach prywatnych. W tej poprawce pomiarów na żywych modelach nie ponawiano.
- **Test regresyjny:** `backend/tests/unit/test_org_ambiguous_words.py`; pakiet kontrolny: `test_org_bare_heads.py`, `test_org_descriptors.py`, `test_entity_service.py`, `test_entity_filtering.py`. Modele mockowane; sprawdzane też liczniki i kandydaci opisów przy bazowym `mention_count=0`.
- **Status:** wdrożone na NAS 2026-12-01 (PR #1104). Weryfikacja na dok. #7774: „rząd Platformy” przypisane do „Platforma Obywatelska” (1 wzmianka, jedno wywołanie Jev), bez organizacji „platforma” i bez aliasów.

### E083 — „Tarcza Narodu” jako druga organizacja obok „Tarcza Ojczyzny” (dok. #11299, PR #1106, 2026-12-01)

- **Typ encji:** orgName
- **Kategoria:** T53 — dwa przekłady jednej obcej nazwy jako osobne organizacje.
- **Zdanie źródłowe:** „Oczywiście jeżeli chodzi o wojska rządowe, no to piszą, że skierowano jednostki brygad gigantów oraz formacji Tarcza Narodu.”
- **Objaw:** chip „Tarcza Narodu” prowadził do rekordu bez opisu (#2091), choć rejestr miał już tę formację z opisem jako „Tarcza Ojczyzny” (#849, bez aliasów i powiązanych dokumentów).
- **Przyczyna źródłowa:** to nie błąd kodu — rejestr celowo dopasowuje tylko dokładną nazwę lub alias (ADR-038), a rekord #849 nie miał aliasu z drugim przekładem arabskiej nazwy قوات درع الوطن (Dir'a al-Watan).
- **Poprawka:** dane (REST) — scalenie #2091 do #849 (nazwa główna „Tarcza Ojczyzny”), aliasy z oboma przekładami i ich odmianami, transliteracją i nazwami angielskimi, uzupełniony opis zweryfikowany w źródłach zewnętrznych.
- **Test regresyjny:** n/d — zmiana wyłącznie w danych rejestru.
- **Status:** dane poprawione na NAS 2026-12-01 i zweryfikowane w bazie (encja 45687: „Tarcza Ojczyzny”, wariant „Tarcza Narodu”).

### E084 — „wodach libijskich” bez wzmianki kraju obok „Morzu Bałtyckim” (dok. #11311, PR #1109, 2026-12-02)

- **Typ encji:** placeName (kraj)
- **Kategoria:** T54 — przymiotnik kraju małą literą po rzeczowniku „wody”.
- **Zdanie źródłowe:** „Świadczą o tym ich niedawne działania na wodach libijskich i na Morzu Bałtyckim.”
- **Objaw:** „Morze Bałtyckie” było rozpoznane jako miejsce (`geogName`, `geocode_id` 1255), a „wodach libijskich” nie było żadną encją; Libia miała 3 wzmianki, wyłącznie z formy „Libii”.
- **Przyczyna źródłowa:** to nie błąd danych ani stary rekord. spaCy oznacza samo „libijskich” (`placeName`, ADJ, mała litera), a `ner_client.aggregate_entities_detailed()` odrzuca je filtrem `surface[0].islower()` i filtrem POS, więc nie trafia do grupy Libia; „Morzu Bałtyckim” jest nazwą własną wielką literą i spaCy oznacza je jako `geogName`. Gazetteer krajów zna `libijsk*`, ale ta fraza nie była liczona jako wzmianka w grupie encji. Pierwsza wersja poprawki pomijała dopasowanie nakładające się na dowolny span z surowej listy spaCy, co zgasiło właśnie ten przypadek (odpadające przymiotniki zostają w liście surowej); naprawione po sprawdzeniu na NAS: liczą się tylko spany zaczynające się wielką literą.
- **Poprawka:** kod — nowy `library/country_waters.py` (`detect_country_waters`) i `entity_service._add_country_waters()` zaraz po `_add_place_mentions()`: zamknięta lista form „wody/wód/wodach/wodami/wodom” plus następujące słowo rozpoznane przez `canonical_country_name()`, obie części małą literą (wyjątek: „Wody Polskie”, „wody Libii”), pominięte spany już znalezione przez spaCy; bez LLM.
- **Test regresyjny:** `backend/tests/unit/test_country_waters.py`, `TestCountryWaters` w `backend/tests/unit/test_entity_service.py` (zdanie z dok. #11311).
- **Status:** żywy bug naprawiony w kodzie (stary dokument wymaga odświeżenia NER po wdrożeniu).

### E085 — „Gidi Eisencot” jako organizacja, nie osoba (dok. #11316, 2026-12-03)

- **Typ encji:** orgName (powinno być persName)
- **Kategoria:** T55 — człowiek jako organizacja utrwalona pustym wpisem rejestru.
- **Zdanie źródłowe:** „Przypomnijmy, że przywódca bloku opozycyjnego, czyli Gidi Eisencot, były szef sztabu, powiedział, że w nadchodzących dniach będzie kontynuował wysiłki na rzecz rozszerzenia koalicji.”
- **Objaw:** były szef sztabu (Gadi Eisenkot) widoczny jako organizacja; w pięciu dokumentach ta sama osoba rozpadała się na organizacje, miejsca i kilka osób.
- **Przyczyna źródłowa:** spaCy losowo typuje przekręcone nazwisko; `organization_registry` zakłada pusty wpis, który potem sam potwierdza typ; `org_context_classifier` sprawdza tylko jednowyrazowe nazwy nieznane rejestrowi i reaguje wyłącznie na `common_noun`.
- **Poprawka:** kod i dane. Dane (REST/SQL, 2026-12-02): osoba #1725 „Gadi Eisenkot” z aliasami, wpis słownika kanału, wykluczenia `orgName`, scalenia w dok. 11222, 11223, 11234, 11237, 11316, usunięte puste organizacje. Kod: `library/org_person_classifier.py` w `refresh_document_entities()` — dwa zgodne przebiegi `person`/`high` zamieniają `orgName` na `persName` przed rejestrem; kandydaci to także puste wpisy rejestru; model `NER_ORG_PERSON_MODEL` (domyślnie `openrouter/google/gemma-4-31b-it`), tylko typy publiczne.
- **Pomiar (2026-12-03, 260 prawdziwych kandydatów z 10 dokumentów, po jednym przebiegu):** Bielik z pierwszym promptem 9 błędnych / 23 trafne zamiany; Bielik z promptem o klasach typowanych 3 / 23; `mistral-small-3.2-24b` 0 / 18; `gemma-4-31b-it` 0 / 24; kod produkcyjny (gemma) 23 zamiany, wszystkie to ludzie. Zestaw 28 przypadków: 0 błędów w dwóch przebiegach. Wniosek: ułożone przypadki testowe (20/20 na Bieliku) nie wykryły błędów widocznych na prawdziwych danych.
- **Modele decyzyjne (ci sami kandydaci, jedno sformułowanie pytania, jeden przebieg):** trafne/błędne zamiany `typesafe/jev-1.13` 26/4 bez progu i 22/1 przy progu 0,9; `microsoft/microsoft-decision-1` 25/6 bez progu i 16/2 przy 0,95. Tańsze (0,008 $ i 0,004 $ za 10 dokumentów), ale gang „Trende Arakwa” przechodził u Jeva nawet przy 0,95. Decyzja użytkownika: zostaje gemma.
- **Test regresyjny:** `backend/tests/unit/test_org_person_classifier.py`, `test_org_person_*` w `backend/tests/unit/test_entity_service.py`; pomiar modeli: `backend/imports/evaluate_org_person.py`.
- **Status:** żywy bug naprawiony w kodzie (stare dokumenty wymagają odświeżenia NER).


### E086 — Wspólny człon nazw mórz pomija dalsze morze (dok. #11321, 2026-12-05)

- **Typ encji:** geogName / placeName.
- **Kategoria:** elipsa wspólnego rzeczownika w koordynacji nazw geograficznych.
- **Zdanie źródłowe:** „Porównał politykę współczesnej Francji i Wielkiej Brytanii do historycznych prób odcięcia Rosji od Morza Bałtyckiego i Czarnego.”
- **Objaw:** rozpoznane Morze Bałtyckie, brak wzmianki Morza Czarnego.
- **Przyczyna źródłowa:** gazetteer dopasowuje pełną nazwę; przymiotnik „Czarnego” nie zawiera wspólnego członu „Morza”.
- **Poprawka:** deterministyczny `coordinated_geo_features.py`, zamknięta walidacja przez gazetteer, dalsze przymiotniki wyłącznie w `scoped_mentions` z cytatem rozdziału. Refresh zastępuje dowody, respektuje wykluczenia i odtwarza decyzje recenzenta; odczyt, scalenia i progi liczą scoped mentions. Dodane Morze Egejskie i Morze Azowskie. Bez zmian danych.
- **Test regresyjny:** `backend/tests/unit/test_coordinated_geo_features.py`: dok. #11321, lista z #853, #345, #8217, #9204, negatywna Argentyna, idempotencja, decyzje człowieka, licznik i podświetlenia rozdziału.
- **Status:** żywy bug naprawiony w kodzie (stare dokumenty wymagają odświeżenia NER).

### E087 — „Czajkowskiego” i „Dostojewskiego” bez powiązanej osoby (dok. #11321, 2026-12-05)

- **Typ encji:** persName.
- **Kategoria:** T56 — znana osoba nie trafia na listę kandydatów.
- **Zdanie źródłowe:** „Pieskow oczywiście rozpamiętywał historię, przywoływał Tołstoja, Dostojewskiego, Czajkowskiego, powiedział, uważają Rosjan za Azjatów.”
- **Objaw:** „Tołstoj” powiązany z Lwem Tołstojem, „Czajkowskiego” i „Dostojewskiego” bez osoby.
- **Przyczyna źródłowa:** spaCy zostawił dopełniacz; `search_persons("Czajkowskiego")` zwraca 2 niezwiązane osoby, więc `confirm_person_with_llm()` nie był wywołany, a jednowyrazowa wzmianka została pominięta. Sam mianownik nie wystarcza: Piotr Czajkowski (Q7315) nie mieści się w pierwszej dziesiątce wyników trafności (181 trafień), a przy `srsort=incoming_links_desc` jest pierwszy.
- **Poprawka:** kod — `person_registry.adjectival_surname_nominative()` (zamknięta lista męskich końcówek `-ski/-cki/-dzki`, tylko jednowyrazowe wzmianki) oraz `wikidata_client.search_persons()` łączące wyniki trafności i popularności.
- **Test regresyjny:** `backend/tests/unit/test_person_adjectival_surnames.py`, `test_wikidata_person_search_merge.py`.
- **Status:** żywy bug naprawiony w kodzie (stare dokumenty wymagają ponownego rozpoznania osób).

### E088 — „Federacji Rosyjskiej”, „Kaliningrada”, „Europy Północnej” i „Nowy Kaliningrad” jako błędne miejsca (dok. #11321, 2026-12-06)

- **Typ encji:** placeName / geogName.
- **Kategoria:** luka w zamkniętym gazetteerze (pełna nazwa kraju, odmiana miasta, makroregion) oraz błąd klasyfikatora kontekstu (medium jako miejsce).
- **Zdanie źródłowe:** „…dla Federacji Rosyjskiej ustępstw…”; „…coś w tym Kaliningradzie jest na rzeczy…”; „…szereg krajów Europy Północnej na czele z Wielką Brytanią…”; „…lokalny portal… nazywa się Nowy Kaliningrad, poinformował…”.
- **Objaw:** „Federacji Rosyjskiej” osobnym miejscem geokodowanym na uniwersytet, „Kaliningrada” duplikatem „Kaliningrad” (15 wzm.), „Europy Północnej” geokodowana na „Ambasadę Macedonii Północnej”, portal „Nowy Kaliningrad” jako wieś w obwodzie.
- **Przyczyna źródłowa:** `canonical_country_name()` nie znał pełnej formy Rosji; spaCy nie zlematyzował „Kaliningradzie”, a geokoder zwraca dla „Kaliningrada” polską nazwę „Królewiec”, więc `is_plausible_match()` daje `resolved=false` i `_canonicalize_and_merge_places()` pomija wiersz; „Europa Północna” nie była w `geopolitical_region_gazetteer.py`; klasyfikator kontekstu dał `place/high` mimo uzasadnienia „portal internetowy”.
- **Poprawka:** oba — `country_gazetteer.py` (`federacj* rosyjsk*`, bez podwójnego zliczania wzmianki), `city_gazetteer.py` (zamknięte formy Kaliningradu, bez przymiotników), `geopolitical_region_gazetteer.py` (Europa Północna); dane: `POST /website_entities/48085/to_organization` (decyzja `place_to_organization` jest odtwarzana po odświeżeniu NER).
- **Test regresyjny:** `backend/tests/unit/test_country_gazetteer.py`, `test_city_gazetteer.py`, `test_geopolitical_region_gazetteer.py`, `test_ner_client.py`.
- **Status:** żywy bug naprawiony w kodzie (stare dokumenty wymagają odświeżenia NER); „Nowy Kaliningrad” tylko dane.

### E089 — „Kosiniak-Kamysz” rozbity na dwie osoby (dok. #11326, 2026-12-09)

- **Typ encji:** persName.
- **Kategoria:** rozcięcie dwuczłonowego nazwiska na łączniku.
- **Zdanie źródłowe:** „W poniedziałek zresztą no jest cytowany Kosiniak-Kamysz w amerykańskich mediach, który powiedział, że nie stać Stanów Zjednoczonych na wycofanie wojsk”.
- **Objaw:** samodzielny „Kosiniak” tworzy osobną grupę i trafia do niewłaściwej osoby w Wikidata (Bronisława Kosiniak).
- **Przyczyna źródłowa:** spaCy zwraca osobne spany „Kosiniak” i „Kamysz”, ale późniejsze „Kosiniaka-Kamysza” jako jeden surowy span `persName` z lematem „Kosiniak-Kamysza”.
- **Poprawka:** kod — `ner_client._join_hyphenated_person_spans()` łączy sąsiednie spany `persName` tylko przez pojedynczy `-` bez spacji i tylko przy potwierdzeniu obu członów pojedynczym surowym spanem z całego dokumentu (casefold, unidecode, do 3 dodatkowych liter odmiany na człon). Potwierdzenia zbierane ze wszystkich okien przed scalaniem; awaria dalszego okna zachowuje częściowy wynik, tryb strict zgłasza błąd. Bez zmian danych ani aliasów.
- **Test regresyjny:** `backend/tests/unit/test_ner_client.py::TestHyphenatedPersons` — cytat #11326 (potwierdzona porażka na niezmienionym kodzie), „Trump-Putin” bez potwierdzenia, inne separatory i potwierdzenie z późniejszego okna.
- **Status:** poprawka lokalna, bez wdrożenia; stary dokument wymaga odświeżenia NER po wdrożeniu.

### E090 — „Demokrata” jako osobna organizacja obok Partii Demokratycznej; scalenie blokowane przez rejestr wydarzeń (dok. #11326, 2026-12-09)

- **Typ encji:** orgName (oraz fałszywe `geogName` „Demokratę”).
- **Kategoria:** T39 (każda odmiana to osobny wpis rejestru) oraz nowa T57 — scalenie organizacji blokowane przez tabelę z kluczem RESTRICT.
- **Zdanie źródłowe:** „No więc jest to istotne w kontekście żądań demokratów, którzy próbują wykorzystać negocjacje budżetowe właśnie do ograniczenia amerykańskich działań wojennych przeciwko Iranowi.” Podobnie w 16 dokumentach: „Jamie Raskin, najwyższej rangą demokrata w Komisji Sądownictwa Izby Reprezentantów”, „Kongresmen Hakim Jeffries, lider Demokratów”.
- **Objaw:** w `/ner/11326` organizacja „Demokrata” (5 wzmianek: Demokrat, Demokraci, Demokratami, Demokratów) osobno od „Partii Demokratycznej”; ta sama amerykańska partia była czterema wpisami rejestru (149 „demokrata” w 16 dokumentach, 1074 „Partii Demokratycznej” w 8, 1614 „Partię Demokratyczną”, 1816 „Partia Demokratyczna”) plus piąty z zepsutym znakiem nowej linii (246); bez opisu, typu dla 149 i linku do Wikipedii. Osobno: „Demokratę” („popierał Demokratę w wyścigu”) jako miejsce, odrzucone `not_place/high`.
- **Przyczyna źródłowa:** rejestr organizacji dopasowuje tylko dokładnie po aliasie lub nazwie (ADR-038), więc zbiorcza forma „demokraci” i nazwa partii nie łączą się same. Przy scalaniu 1074 → 1816 `organization_registry.merge()` zgłosił `IntegrityError`: `geo_event_organizations.organization_id` (RESTRICT) wskazywał 1074 (organizator wydarzenia 68), a `absorb_organization()` tej tabeli nie przepinał. Po scaleniu w dokumentach, które miały już link do celu, link źródła był usuwany, a wiersz encji zostawał bez linku (6 dokumentów).
- **Poprawka:** oba. Dane (za zgodą): `UPDATE geo_event_organizations` wiersza 2 na 1816; scalenie 149, 1074, 1614 i 246 do 1816 (opis i `wikipedia_url` z pl.wikipedia, aliasy Democratic Party i „Partia Demokratyczna USA”, kraj USA `based_in`); 7 osieroconych wierszy encji (dok. 11234, 11237 ×2, 11238, 11274, 11287, 11326) złożonych SQL-em w jednej transakcji do wiersza „Partia Demokratyczna” danego dokumentu (trasa `POST /document/<id>/organizations/merge` odmawia wierszom bez linku, 409); `DELETE /website_entities/48665`. Kod: `organization_location.absorb_organization()` przepina `geo_event_organizations` (duplikaty po wydarzeniu i roli odpadają), `organization_source_sync.merge_preview()` zwraca `event_roles_moved` i `event_roles_in_both`.
- **Test regresyjny:** `backend/tests/unit/test_organization_location.py` — `test_merge_partii_demokratycznej_event_68_into_partia_demokratyczna` (SQLite z włączonym `PRAGMA foreign_keys`, pada na kodzie sprzed poprawki), warianty tej samej roli i różnych ról oraz liczniki podglądu.
- **Status:** żywy bug naprawiony w kodzie (merge z uczestnictwem w wydarzeniu); dane naprawione ręcznie. Znana, nienaprawiona wada: gdy dokument ma już link do celu, `merge()` zostawia wiersz encji źródła bez linku (do osobnej poprawki).

### E091 — „Republikanin” / „Republikanów” jako osobne organizacje zamiast Partii Republikańskiej (dok. #11326, 2026-12-09)

- **Typ encji:** orgName.
- **Kategoria:** rejestr organizacji — brak aliasu łączącego odmiany z partią (dokładne dopasowanie, bez fuzzy auto-merge, ADR-038).
- **Zdanie źródłowe:** „Natomiast wezwał Republikanów do współpracy z Demokratami…”; „Rick Scott, Republikanin z Florydy…”; „…wewnątrz Partii Republikańskiej…”.
- **Objaw:** partia miała w rejestrze 6 osobnych wpisów (id 145 „Republikanin”, 200 „Republikanów”, 2173 „Partii Republikańskiej”, 2236 „Partia Republikańska”, 2250 „Republikanom”, 2228 „Republikanów Izba Reprezentantów”), bez opisu, kraju i `wikipedia_url`; Demokraci byli już jedną organizacją (id 1816).
- **Przyczyna źródłowa:** pierwsza wzmianka w odmienionej formie tworzyła osobną organizację, a nic nie dopisywało aliasów; nie żywy bug kodu (Etap 2b). Span „Republikanów Izba Reprezentantów” to dwie sklejone nazwy.
- **Poprawka:** tylko dane, bez zmian w kodzie. `POST /organizations/<id>/merge` 145, 2173, 2236, 2250 → 200 (źródła informacji scalone automatycznie), `PATCH /organizations/200` (nazwa „Partia Republikańska”, typ `political`, opis, `wikipedia_url`), 9 aliasów (odmiany, GOP, Republican Party), kraj `stany-zjednoczone` (`based_in`), `POST /website_entities` dla dok. #11326 (bez embeddingów), `POST /website_entities/<id>/split_organization` dla „Republikanów Izba Reprezentantów” (→ org 200 + org 191 „Izba Reprezentantów”), `POST /website_entities/<id>/to_organization` dla „Republikanom”, które spaCy po odświeżeniu otypowało jako `placeName`. Wynik: jeden wiersz „Partia Republikańska”, 25 wzmianek, 23 dokumenty. `persName` „Republikanin” (opis Ricka Scotta) zostawiony bez zmian.
- **Test regresyjny:** brak — kod bez zmian.
- **Status:** stare dane w rejestrze, naprawione ręcznie; „Republikanom” jako `placeName` po odświeżeniu NER wymaga decyzji `to_organization` (jest odtwarzana).

### E092 — „Stanom Zjednoczonym Ameryki” jako organizacja zamiast kraju (dok. #11326, 2026-12-09)

- **Typ encji:** orgName (powinien być `placeName` — kraj).
- **Kategoria:** luka w zamkniętym gazetteerze krajów (pełna oficjalna nazwa państwa).
- **Zdanie źródłowe:** „…nie chcą udzielić pieniędzy i wsparcia niezbędnego Stanom Zjednoczonym Ameryki.”
- **Objaw:** encja 49022 `orgName` „Stanom Zjednoczonym Ameryki” (1 wzmianka) z własnym wpisem rejestru organizacji (id 2219, `canonical_matched`) obok poprawnego `placeName` „Stany Zjednoczone” (26 wzmianek).
- **Przyczyna źródłowa:** spaCy zwrócił trzy słowa jako jeden span `orgName`; `ner_client` zamienia taki span w kraj tylko, gdy `canonical_country_name()` dopasuje całą frazę, a wzorce USA (`stan* zjednoczon*`, `amerykansk*`, `usa`) nie obejmowały „Ameryki” (`canonical_country_name("Stanom Zjednoczonym Ameryki")` → `None`). Żywy bug kodu, nie stare dane (gazetteer ostatnio zmieniony 2026-12-06, bez tej formy).
- **Poprawka:** oba — kod: wariant `stan* zjednoczon* ameryk*` we wpisie „Stany Zjednoczone” w `country_gazetteer.py` (nakładające się wzmianki liczone raz; samo „Ameryka”/„Ameryki” nadal nie jest krajem, „Ameryki Północnej” celowo bez wpisu); dane: `POST /website_entities/49022/to_place` (`text` = „Stany Zjednoczone”) i `DELETE /organizations/2219`.
- **Test regresyjny:** `backend/tests/unit/test_country_gazetteer.py::TestUnitedStatesFullNameRegression` (zdanie z dok. #11326; oblewa na niezmienionym kodzie).
- **Status:** żywy bug naprawiony w kodzie (wdrożone na NAS z brancha spoza `main`, PR #1146; stare dokumenty wymagają odświeżenia NER); dane dok. #11326 naprawione 2026-12-09: wzmianka dołączona do `placeName` „Stany Zjednoczone” (26 → 27 wzmianek, nowy wariant), organizacja 2219 usunięta bez zależności.

### E093 — „John Tun” (STT dla John Thune) podpięty do Johna Alexandra Hammertona (dok. #11287, #11326, 2026-12-09)

- **Typ encji:** persName.
- **Kategoria:** T58 — przekręcone przez STT nazwisko dopasowane do nieżyjącej osoby z Wikidata.
- **Zdanie źródłowe:** „Jeśli chodzi o Republikanów, no oni szukają kompromisu, czyli John Tun przed przywódca republikańskiej większości w Senacie potwierdził, że trwają negocjacje dotyczące ograniczenia finansowania wojny z Iranem do operacji defensywnych” (#11326); „Lider większości w senacie John Tun z Dakoty Południowej również zasygnalizował gotowość do negocjacji w tej sprawie.” (#11287).
- **Objaw:** osoba z `/ner/11326` była linkiem do „John Alexander Hammerton” (brytyjski dziennikarz 1871–1949, Q6218580), choć zdanie mówi o liderze większości w Senacie USA.
- **Przyczyna źródłowa:** w #11287 `label_matches_mention()` przepuszczało wybór LLM, bo wystarczało dopasowanie samego imienia („John”), a `confirm_person_with_llm()` widział tylko opis kandydata, bez daty dokumentu i lat życia. Wybór zapisał globalny alias „John Tun” → Hammerton, który w #11326 zadziałał jako `alias_matched`. Dodatkowo w dokumencie #11238 powstała osoba-śmieć „repub Tun” (`manual_review`).
- **Poprawka:** oba — kod: `person_registry.label_matches_mention()` wymaga dopasowania ostatniego tokenu wzmianki wieloczłonowej; `wikidata_client.search_persons()` zwraca `birth_year`/`death_year` (P569/P570, ta sama prośba `wbgetentities`); `article_tagging.confirm_person_with_llm(reference_date=…)` dopisuje rok dokumentu i lata życia kandydatów jako miękką wskazówkę (bez twardego filtra zmarłych — kanały historyczne wspominają zmarłych); `resolve_document_persons()` przekazuje `published_on`, a w razie braku `ingested_at`. Dane: `PATCH /persons/1621` (→ „John Thune”, Q462981, alias „John Tun”, bez aliasu Hammertona), `POST /ner_channel_glossary` (wpis 89, bez fuzzy), odrzucenie linku 1960 („repub Tun”, osoba 1386 usunięta).
- **Test regresyjny:** `backend/tests/unit/test_person_registry.py::TestPersonContextGuard` (cytat #11287, wybór Hammertona nie tworzy linku ani aliasu), `test_article_tagging.py`, `test_wikidata_client.py`, `test_wikidata_person_search_merge.py`.
- **Status:** żywy bug naprawiony w kodzie (PR #1147, wdrożone na NAS 2026-12-09, przetestowane przez użytkownika) oraz stare dane naprawione ręcznie. Ograniczenie: wiersz encji „repub Tun” w #11238 został (wymaga `ner_exclusions` albo `DELETE /website_entities`), a Wikidata nadal nie znajduje Thune'a po „John Tun”, więc kolejne odcinki tego kanału zależą od aliasu i glosariusza.

### E094 — „Republiki Federalnej Niemiec” jako organizacja zamiast kraju Niemcy (dok. #11326, 2026-12-09)

- **Typ encji:** orgName (powinien być `placeName` — kraj Niemcy).
- **Kategoria:** luka w zamkniętym gazetteerze krajów (pełna oficjalna nazwa państwa), jak E047 i E092.
- **Zdanie źródłowe:** „…osłabiły poparcie dla partii rządzących Niemcami od momentu powstania Republiki Federalnej Niemiec. Trzeba pamiętać…”
- **Objaw:** encja 49018 `orgName` „Republiki Federalnej Niemiec” (1 wzmianka) z własnym wpisem rejestru organizacji (id 2233, utworzonym 2026-12-09 przez nocny przebieg) obok `placeName` „Niemcy” (id 48976). Klasyfikator kontekstu trzykrotnie ocenił frazę jako `place/high`, ale encja zostawała `orgName`.
- **Przyczyna źródłowa:** wpis „Niemcy” miał tylko wzorce jednowyrazowe (`niemc*`, `niemiec*`), więc `canonical_country_name("Republiki Federalnej Niemiec")` zwracało `None` i span nie przechodził ścieżki krajów w `ner_client`. Żywy bug kodu, nie stare dane.
- **Poprawka:** oba — kod: warianty `republik* federaln* niemiec*`, `federaln* republik* niemiec*` i `republice federaln* niemiec*` we wpisie „Niemcy” (stem `republik*` nie obejmuje celownika „Republice”); dane: odświeżenie NER dok. #11326 i `DELETE /organizations/2233` (tylko ten dokument do niej linkuje).
- **Test regresyjny:** `backend/tests/unit/test_country_gazetteer_germany_full_name.py` (zdanie z dok. #11326, scalenie z grupą „Niemcy”, brak podwójnego zliczania; oblewa na niezmienionym gazetteerze: 5 niepowodzeń).
- **Status:** kod gotowy w PR (draft); dane dok. #11326 do naprawy po wdrożeniu.

### E095 — „Bundestagu” jako nazwa kanoniczna organizacji (dok. #11326, 2026-12-09)

- **Typ encji:** orgName.
- **Kategoria:** nazwa kanoniczna w formie zależnej (rejestr, nazwa jednowyrazowa); dane, nie kod.
- **Zdanie źródłowe:** „…przewodniczący klubu parlamentarnego w CDU w berlińskim Bundestagu wyraził przekonanie, że żaden z partyjnych kolegów nie prz…”
- **Objaw:** encja 48997 `orgName` „Bundestagu” z organizacją 2101 o `canonical_name` „Bundestagu” (bez aliasów, 2 dokumenty), utworzoną 2026-12-01.
- **Przyczyna źródłowa:** spaCy nie lematyzuje obcych nazw własnych, a `NOMINATIVE_PREFERENCE_TYPES` w `ner_client.py` działa tylko dla nazw wielowyrazowych (`len(surface.split()) >= 2`), więc nic nie sprowadza jednowyrazowego „Bundestagu” do mianownika. Brak nowego mechanizmu do dopisania: pojedyncza nazwa, bez heurystyki.
- **Poprawka:** dane — `PATCH /organizations/2101` (`canonical_name` „Bundestag”, stara forma zostaje aliasem; zmiana nazwy przepisuje encje w obu dokumentach) i aliasy odmian.
- **Test regresyjny:** brak (bez zmiany kodu); przypadek opisany tu.
- **Status:** naprawione na NAS (organizacja 2101 → „Bundestag” z aliasami), zweryfikowane 2026-12-09.

### E096 — „Saksonii Anhalt” rozbite na „Saksonia” i „Anhalt” (dok. #11326, 2026-12-09)

- **Typ encji:** placeName.
- **Kategoria:** luka w zamkniętym gazetteerze (nazwa dwuczłonowa, land Niemiec); brak wpisu `ner_gazetteer_entries`.
- **Zdanie źródłowe:** „Otóż AfD idzie po władzę w Saksonii Anhalt.” oraz „…po zwycięstwie w Saksonii-Anhalt AfD ogłosiła głosowanie…”
- **Objaw:** encja 48920 `placeName` „Saksonia” (6 wzmianek, geokodowana na Saksonię, Sachsen) i 48964 „Anhalt” (2 wzmianki, `resolved=false` w `geocode_cache`) zamiast jednego miejsca Saksonia-Anhalt. Klasyfikator kontekstu: oba `place/high`.
- **Przyczyna źródłowa:** ani `city_gazetteer`, ani `region_gazetteer` nie mają niemieckich landów, więc każdy człon jest geokodowany osobno. Wzorzec `sakson* anhalt*` sprawdzony lokalnie: dopasowuje „Saksonii Anhalt”, „Saksonii-Anhalt” i „Saksonia-Anhalt”, ale nie same człony.
- **Poprawka:** dane — wpis `POST /ner_gazetteer` (`kind=city`, `name_pl` „Saksonia-Anhalt”, `patterns` `sakson* anhalt*`, `source_document_id` 11326). Po odświeżeniu NER miejsca nadal były rozbite: przy pisowni ze spacją spaCy daje dwa spany, przy pisowni z myślnikiem tylko „Saksonii”. Kod — `ner_client._extend_multiword_city_spans()`: wieloczłonowa nazwa z gazetteera znaleziona w tekście wokół spanu miejsca (do 5 słów) tworzy jedną encję.
- **Test regresyjny:** `tests/unit/test_ner_client_multiword_city_span.py` (zdania z dokumentu).
- **Status:** wdrożone na NAS i zweryfikowane 2026-12-10: jedno miejsce „Saksonia-Anhalt” (5 wzmianek). Osobna „Saksonia” (1) pochodziła z uciętego tytułu rozdziału „Saksonii-A” w samym tekście.

### E097 — „Zygmunt” / „Zygmunda” jako osobne osoby obok „Ulrich Sigmund” (dok. #11326, 2026-12-09)

- **Typ encji:** persName.
- **Kategoria:** polska forma imienia obcej osoby (egzonim) jako osobna encja; dane, nie kod.
- **Zdanie źródłowe:** „…No więc Zygmunt może liczyć na 39 głosów AfD. Oczywiście państwo, że nawet jeżeli nie znamy je…”; „…poparli Zygmunda…”; „…wyborem swojego kandydata na premiera Ulricha Sigmunda…”
- **Objaw:** trzy osobne `persName` (49112 „Ulrich Sigmund”, 5 wzmianek; 49122 „Zygmunda”; 48963 „Zygmunt”), choć prowadzący mówi o tym samym polityku AfD; tylko „Ulrich Sigmund” ma link do rejestru (osoba 1807, `manual_review`, bez Wikidata).
- **Przyczyna źródłowa:** formy „Zygmunt” i „Sigmund” nie dzielą nazwiska w rozumieniu `find_document_person()` (porównuje ostatnie tokeny z tolerancją końcówki do 3 liter), a polskie „Zygmunt” to egzonim, którego nie wolno sprowadzać regułą globalną (Zygmunt Solorz, osoba 223).
- **Poprawka:** dane — `POST /document/11326/persons/merge` (obie formy do „Ulrich Sigmund”), tylko w tym dokumencie. Poprawna pisownia osoby 1807 to „Ulrich Siegmund” („Sigmund” to transkrypcja STT): [biografia na stronie Landtagu Saksonii-Anhalt](https://www.landtag.sachsen-anhalt.de/landtag/abgeordnete/abgeordnetensuche/biografien/abgeordneter/ulrich-siegmund) — poprawka rejestru: `PATCH /persons/1807`.
- **Test regresyjny:** brak (bez zmiany kodu).
- **Status:** na NAS scalono formy „Zygmunt”/„Zygmunda” do „Ulrich Sigmund” i poprawiono nazwę osoby 1807 na „Ulrich Siegmund”; formy „Sigmund”/„Sigmunda” do scalenia po odświeżeniu NER.

### E098 — „Sigmunda” podpięta do „Stanislava Sigmunda” z Wikidata (dok. #11326, 2026-12-10)

- **Typ encji:** persName.
- **Kategoria:** dopasowanie wewnątrz dokumentu nie obejmowało wieloczłonowych aliasów.
- **Zdanie źródłowe:** „…wyborem swojego kandydata na premiera Ulricha Sigmunda…” oraz „Sigmund” / „Sigmunda” w dalszej części.
- **Objaw:** po zmianie nazwy osoby 1807 na „Ulrich Siegmund” i odświeżeniu NER samo „Sigmunda” trafiło do nowej osoby 1824 „Stanislav Sigmund” (`wikidata_matched`).
- **Przyczyna źródłowa:** `find_document_person()` porównywał nazwisko z `canonical_name` („Siegmund”), a alias „Ulrich Sigmund” tylko przez identyczność, więc wzmianka przeszła do Wikidata.
- **Poprawka:** kod — aliasy z 2+ słowami dopasowywane jak nazwa kanoniczna (`_matches_person_names()`, także w `person_link_for_mention()`); dane — scalenie wiersza i odrzucenie błędnego linku.
- **Test regresyjny:** `tests/unit/test_person_registry.py` (`test_multiword_alias_*`, `test_alias_surname_resolves_without_network`).
- **Status:** kod gotowy do wdrożenia.

### E099 — „Meklemburgii-Pomorzu Przednim” jako dwa miejsca (dok. #11326, 2026-12-11)

- **Typ encji:** placeName / geogName.
- **Kategoria:** wieloczłonowa nazwa spoza słownika miast.
- **Zdanie źródłowe:** „…mieliśmy dwa tygodnie później porażkę też w Meklemburgii-Pomorzu Przednim…”.
- **Objaw:** dwa miejsca, „Meklemburgia” i nieodmienione „Pomorzu Przednim” (bez geokodu).
- **Przyczyna źródłowa:** NER dzieli nazwę na łączniku; `_extend_multiword_city_spans()` scala tylko nazwy z gazetteera, a tej nie było.
- **Poprawka:** dane — wpisy `kind=city` (`POST /ner_gazetteer`) dla Meklemburgii-Pomorza Przedniego, Nadrenii Północnej-Westfalii, Nadrenii-Palatynatu i Badenii-Wirtembergii; odświeżenie NER.
- **Test regresyjny:** mechanizm pokryty w `tests/unit/test_ner_client_multiword_city_span.py` (E096).
- **Status:** zweryfikowane na NAS — jedno miejsce „Meklemburgia-Pomorze Przednie”.

### E100 — „Xi Jinpingiem” niewykryty jako osoba (dok. #11329, 2026-12-11)

- **Typ encji:** persName.
- **Kategoria:** nazwa pominięta przez spaCy (nowa w taksonomii dla osób).
- **Zdanie źródłowe:** „…trzy tygodnie po spotkaniu Trumpa z prezydentem Rosji Putinem podczas trójstronnego szczytu z Xi Jinpingiem w Shenzhen…”
- **Objaw:** brak Xi Jinpinga na liście osób.
- **Przyczyna źródłowa:** `pl_core_news_lg` oznacza „Xi” jako przymiotnik i w tym zdaniu nie zwraca żadnej encji (w krótszych tylko „Jinpingiem”).
- **Poprawka:** kod — zamknięta lista form w `library/person_mention_gazetteer.py`, scalana w `entity_service._add_person_mentions()`.
- **Test regresyjny:** `tests/unit/test_person_mention_gazetteer.py`, `TestPersonMentionSupplement` w `test_entity_service.py`.
- **Status:** kod gotowy do wdrożenia.

### E101 — portal „Axios” jako osoba i bez przypisania źródła (dok. #11329, 2026-12-11)

- **Typ encji:** persName → orgName.
- **Kategoria:** nazwa medium jako osoba; wzorzec cytowania źródła.
- **Zdanie źródłowe:** „O niedawnej wizycie Patela donosił wcześniej portal Axios.” oraz „…Axios, zresztą powołując się na cztery źródła, informuje o wizycie…”
- **Objaw:** brak „Axios” wśród organizacji i cytowanych źródeł.
- **Przyczyna źródłowa:** spaCy taguje `persName`, klasyfikator kontekstu usuwa jako „nie osobę”; `extract_ner_cited_sources()` nie znał wzorców „donosił … portal X” ani „X, zresztą powołując się na”.
- **Poprawka:** oba — `POST /ner_corrections` (persName „Axios” → orgName, globalnie); dwie reguły w `library/information_provenance.py`.
- **Test regresyjny:** `tests/unit/test_information_provenance.py`.
- **Status:** dane poprawione na NAS, kod gotowy do wdrożenia.

### E102 — „OSINT” jako organizacja, błąd STT w nazwie konferencji (dok. #11329, 2026-12-11)

- **Typ encji:** orgName / placeName; eventName.
- **Kategoria:** skrót pojęcia jako encja; dane, nie kod.
- **Zdanie źródłowe:** zdania z „OSINT” (metoda wywiadu) i „Regan National Defense Forum” (transkrypcja).
- **Objaw:** „OSINT” wśród organizacji i miejsc; konferencja niewykryta.
- **Przyczyna źródłowa:** błędy spaCy i transkrypcji.
- **Poprawka:** dane — `POST /ner_exclusions` (OSINT orgName i placeName), usunięcie wierszy i pustej organizacji; `POST /transcript_corrections/apply` (Reagan); `add_mention` jako `eventName`.
- **Test regresyjny:** brak (czysto danowa poprawka).
- **Status:** naprawione na NAS.

### E103 — „Patel” i „Kash Patel” jako dwie osoby (dok. #11329, 2026-12-11)

- **Typ encji:** persName.
- **Kategoria:** stan operacyjny, nie błąd NER: zadanie wzbogacania nie wystartowało.
- **Zdanie źródłowe:** „O niedawnej wizycie Patela donosił wcześniej portal Axios.”
- **Objaw:** dwa wiersze „Patel” (12) i „Kash Patel” (3), bez powiązania z rejestrem.
- **Przyczyna źródłowa:** admission gate przez 3 h odrzucał wszystkie zadania z powodem `swap_high` (810 MB nieaktywnych stron przy ~4 GB wolnej RAM; ~735 MB należało do `lenie-ner-service`), więc `merge_entities_of_same_person()` nie ruszyło.
- **Poprawka:** restart `lenie-ner-service`; kod — `swap_high` blokuje tylko przy `mem_available` < `WORKER_SWAP_IGNORE_MEM_AVAILABLE_BYTES` (`library/host_admission.py`); potem odświeżenie NER.
- **Test regresyjny:** `tests/unit/test_host_admission.py`.
- **Status:** kod gotowy do wdrożenia.

### E104 — „Moskwy” geokodowana na polską wieś (dok. #11334, 2026-12-12)

- **Typ encji:** placeName.
- **Kategoria:** geokodowanie formy odmienionej.
- **Zdanie źródłowe:** forma „Moskwy” w transkrypcji dok. #11334 (encja „Moskwa”).
- **Objaw:** „Moskwa” z punktem we wsi w gminie Płoty; ten sam wzorzec dla „Kijowa”, „Nowego Jorku”, „Kłajpedy”.
- **Przyczyna źródłowa:** trafienie dla dopełniacza było wiarygodne tekstowo, a zmiana na nazwę kanoniczną nie ponawiała geokodowania.
- **Poprawka:** oba — `resolve_geocode()` pyta też o nazwę kanoniczną; przepięcie wpisów w `geocode_cache`.
- **Test regresyjny:** `tests/unit/test_place_verification.py::TestCanonicalGeocodeRetry`.
- **Status:** wdrożone na NAS 2026-12-12 (PR #1164), dane poprawione.

### E105 — „Darfur” w Minnesocie (dok. #11334, 2026-12-12)

- **Typ encji:** geogName.
- **Kategoria:** region bez wiarygodnego obiektu w geokoderze.
- **Zdanie źródłowe:** „związanych z konfliktem w Darfurze.”
- **Objaw:** punkt „Darfur, Watonwan County, Minnesota”.
- **Przyczyna źródłowa:** LocationIQ zwraca miejscowość o tej samej nazwie.
- **Poprawka:** oba — region „Darfur” w `geopolitical_region_gazetteer.py`; poprawa wpisu w cache.
- **Test regresyjny:** `tests/unit/test_geopolitical_region_gazetteer.py`.
- **Status:** wdrożone na NAS 2026-12-12 (PR #1164), dane poprawione.

### E106 — „Putinem Gierasimow” jako jedna osoba (dok. #11334, 2026-12-12)

- **Typ encji:** persName.
- **Kategoria:** sklejony span dwóch osób.
- **Zdanie źródłowe:** „podczas spotkania z Putinem Gierasimow powiedział” oraz „po konferencji Putina Zełenski powołał się”.
- **Objaw:** sklejone warianty przy Gierasimowie i Zełenskim (też dok. #11263).
- **Przyczyna źródłowa:** spaCy łączy dwie nazwy bez przecinka w jeden `persName`.
- **Poprawka:** oba — `_split_glued_person_spans()` i `tokens` w `ner_service`; usunięcie sklejonych wariantów.
- **Test regresyjny:** `tests/unit/test_ner_client.py`, `ner_service/tests/test_main.py`.
- **Status:** wdrożone na NAS 2026-12-12 (PR #1164), dane poprawione.

### E107 — „koalangu” bez pojęcia „Koalang” (dok. #11334, 2026-12-13)

- **Typ encji:** conceptName.
- **Kategoria:** brak mechanizmu (pojęcia były wyłącznie ręczne).
- **Zdanie źródłowe:** „Tutaj ze względu na cenzurę nie da się go rozbudować bardziej i będziemy używali też koalangu.”
- **Objaw:** brak chipa, mimo że pojęcie jest w rejestrze; słowo w tekstach 80 dokumentów, oznaczony jeden.
- **Przyczyna źródłowa:** odświeżenie NER nie szukało w tekście nazw z rejestru pojęć.
- **Poprawka:** kod — `library/concept_detection.py`; stare dokumenty: `imports/backfill_concept_mentions.py`.
- **Test regresyjny:** `tests/unit/test_concept_detection.py`.
- **Status:** wdrożone na NAS 2026-12-13 (PR #1168); uzupełnienie starych dokumentów nieuruchomione.

### E108 — „rozmów Moskwy z Waszyngtonem”: stolica jako władze państwa (dok. #11334, 2026-12-13)

- **Typ encji:** placeName / orgName.
- **Kategoria:** T28 — metonimia stolicy.
- **Zdanie źródłowe:** „W tle rozmów Moskwy z Waszyngtonem znalazła się również niezapowiedziana podróż dyrektora FBI Kasza Patela do Rosji”.
- **Objaw:** „Moskwy” jako miejsce, obok osobnej organizacji „Moskwa” z innymi formami.
- **Przyczyna źródłowa:** `place_context_classifier` daje jeden werdykt na nazwę i widzi tylko 2 fragmenty (tego zdania nie widział); spaCy dodatkowo dzieli formy odmiany między `orgName` i `placeName`.
- **Poprawka:** `library/capital_metonymy.py` — dla zamkniętej listy stolic ocena każdej wzmianki (reguły składniowe, reszta Bielik `NER_CONTEXT_MODEL`); przy dwóch znaczeniach oba wiersze mają tylko własne `scoped_mentions` (`exclusive`). Stolice pominięte w klasyfikatorze grupowym.
- **Test regresyjny:** `tests/unit/test_capital_metonymy.py`.
- **Status:** wdrożone na NAS 2026-12-13 (PR #1169), NER dok. #11334 odświeżony; przetestowane przez użytkownika 2026-12-13.
- **Uwagi po odświeżeniu:** miejsce „Kijów” dostaje od geokodera pisownię „Kijow”; „Waszyngtonowi” zostaje też jako osobna `persName` (błąd NER, poza tą poprawką).

### E109 — „Darfuru” jako osoba (dok. #11334, 2026-12-14)

- **Typ encji:** geogName / placeName.
- **Kategoria:** T59 — region jako osoba w odmianie.
- **Zdanie źródłowe:** „Gubernator Darfuru zażądał, żeby dowódcy sił szybkiego wsparcia opuścili Sudan.”
- **Objaw:** „Darfuru” bez oznaczenia; encja „Darfur” liczyła 3 wzmianki i miała tylko formę „Darfurze”.
- **Przyczyna źródłowa:** spaCy typuje „Darfuru” jako `persName`; lista regionów była sprawdzana tylko dla typów miejsc, a jednowyrazową „osobę” bez trafienia pomija rejestr osób.
- **Poprawka:** oba — `ner_client.aggregate_entities_detailed()` zmienia `persName` z listy regionów na `placeName`; odświeżenie NER dokumentu.
- **Test regresyjny:** `tests/unit/test_geopolitical_region_gazetteer.py`.
- **Status:** żywy bug naprawiony w kodzie, wdrożone na NAS 2026-12-14 (PR #1175), NER dok. #11334 odświeżony.

### E110 — nazwy stanu, zapór, firmy i systemu jako osoby (dok. #11334, 2026-12-14)

- **Typ encji:** persName → placeName / orgName / productName.
- **Kategoria:** T9 — fałszywy pozytyw spaCy.
- **Zdanie źródłowe:** „wyborców w stanie Ajoa”; „ma w Chillon”; „firmy technologicznej, takie jak Icewarp”; „programu rakiet przeciwbalistycznych o nazwie Freya”; „przekazywanie informacji wywiadowczych Kijawowi”; „projekty hydroenergetyczne, Kishen, Ganga i Ratle”.
- **Objaw:** `Ajoa`, `Chillon`, `Icewarp`, `Freya`, `Kijawowi`, `Kishen` jako osoby; „Ratle” bez encji.
- **Przyczyna źródłowa:** spaCy typuje obce i przekręcone przez STT nazwy jako `persName`.
- **Poprawka:** dane — `to_place` („Iowa”, „Chinon”, „Zapora Kishanganga”), `to_organization` (Icewarp), `to_product` (Freya), jednorazowa zamiana tekstu „Kijawowi” → „Kijowowi” i usunięcie encji, `add_mention` („Zapora Ratle”). Bez wykluczenia `persName` dla Freyi: usunęłoby wzmiankę przed odtworzeniem decyzji.
- **Test regresyjny:** brak — czysto danowa poprawka, decyzje w `entity_review_decisions`.
- **Status:** tylko dane bez zmiany kodu. „Chinon” i obie zapory nie mają punktu na mapie.

### E111 — sklejony Putin i etnonim „Ujgurowie” jako osoba (dok. #11336, 2026-12-15)

- **Typ encji:** `persName`, `ethnicGroup`.
- **Kategoria:** sklejony span osoby z podmiotem zbiorowym oraz T9 — fałszywy pozytyw spaCy.
- **Zdanie źródłowe:** „w ramach umowy Kim Dzong Una z Władimirem Putinem Koreańczycy wysyłani są do pracy” oraz „za którą w większości odpowiadali więzieni Ujgurowie”.
- **Objaw:** `persName` „Władimir Putin Koreańczyk” i osobne `persName` „Ujgurowie”.
- **Przyczyna źródłowa:** spaCy objęło nazwisko i następujący po nim podmiot jednym spanem. Samodzielny etnonim został sklasyfikowany jako nazwisko.
- **Poprawka:** `ner_client._split_glued_person_spans()` rozpoznaje trzy tokeny w tym układzie morfologicznym. `ethnic_groups.py` rozpoznaje pełne odmiany nazwy „Ujgurowie” jako `ethnicGroup`. Ten typ jest dostępny w filtrze wyszukiwania.
- **Test regresyjny:** `tests/unit/test_ner_client.py`, `tests/unit/test_search_sql_filters.py`.
- **Status:** wdrożone na NAS z gałęzi PR #1181. Próba na cytatach w uruchomionym backendzie zwróciła „Władimir Putin” i „Ujgurowie” bez zapisu nowych encji dokumentu.

### E112 — sklejone nazwiska i Donbas jako organizacja (dok. #11342, 2026-12-16)

- **Typ encji:** `persName`, `orgName` / `placeName`.
- **Kategoria:** sklejony span dwóch osób oraz podział wzmianek regionu na miejsce i organizację.
- **Zdanie źródłowe:** „Podczas transmitowanego w telewizji spotkania z Putinem Gierasimow, słynną doktryny Gierasimowa, szef sztabu generalnego wygłosił prezentację” oraz „rosyjskie siły zbrojne zdobędą resztę Donbasu do czerwca”.
- **Przyczyna źródłowa:** spaCy przypisało obu nazwiskom narzędnik i przy samodzielnych wzmiankach podało dwa lematy rodziny „Gierasimow”. Podzieliło wzmianki Donbasu między dwa typy. Zapisany wynik geokodera wskazywał odrzucony budynek w Czechach.
- **Poprawka:** `ner_client._split_glued_person_spans()` rozdziela nazwiska na podstawie niezależnych wzmianek z dokumentu, a `geopolitical_region_gazetteer.py` normalizuje zamknięte formy Donbasu. Agregacja zmienia typ samodzielnego Donbasu na `placeName`; dla regionu geokoder używa przybliżonego punktu.
- **Test regresyjny:** `tests/unit/test_ner_client.py`, `tests/unit/test_place_verification.py`.
- **Status:** PR #1184. Lokalny przebieg z modelem spaCy na rozdziałach 2 i 4 rozdzielił sklejone nazwiska i przypisał 15 wzmianek do jednego miejsca „Donbas”.

### E113 — podzielona wzmianka „Abd al-Fattah as-Sisi” (dok. #11342, 2026-12-16)

- **Typ encji:** `persName`.
- **Kategoria:** rozpoznanie fragmentów zamiast pełnej nazwy osoby.
- **Zdanie źródłowe:** „Przypomnijmy, że w październiku prezydent Egiptu Abd al-Fattah as-Sisi gościł przywódców Erytrei i Somalii oraz dowódcę sudańskiej armii.”
- **Przyczyna źródłowa:** spaCy oznaczyło „Abd al-” i „Sisi” jako osobne encje, pomijając środkowe tokeny. W rejestrze tylko „Sisi” zostało powiązane z właściwą osobą (Q307871).
- **Poprawka:** `person_mention_gazetteer.restore_sisi_mentions()` dopasowuje pełną formę w oknie NER, zastępuje fragmenty mieszczące się w tej wzmiance i zachowuje samodzielne wystąpienia „Sisi”.
- **Test regresyjny:** `tests/unit/test_ner_client.py`.
- **Status:** odtworzono podział w spaCy na rozdziale 6 dokumentu. Poprawkę obejmuje test regresyjny.

### E114 — MIVD jako dwie organizacje, odmieniona SWW i dziennik jako osoba (dok. #11345, 2026-12-17)

- **Typ encji:** `orgName`, `persName`.
- **Kategoria:** opis i skrót jako osobne organizacje, odmieniona nazwa kanoniczna, medium błędnie rozpoznane jako osoba.
- **Zdania źródłowe:** „Istotną rolę mają odgrywać holenderski wywiad wojskowy MIVD oraz Dowództwo Cybernetyczne (Defensie Cyber Commando).” „Były oficer Służby Wywiadu Wojskowego odnosi się w ten sposób do doniesień o operacji "Legoland", która ma być tajną siecią współpracy europejskich służb wywiadowczych przeciwko Rosji.” „Operację ujawnił holenderski dziennik "De Volkskrant".”
- **Przyczyna źródłowa:** reguła krajowa wycięła tylko „holenderski wywiad”, rejestr SWW przejął dopełniacz, a klasyfikator osób ominął dwuwyrazowy tytuł. W audycie #31950 kandydatem był tylko „Korowaj”. Audyt #31955 potwierdził znaczenie skrótu MIVD.
- **Poprawka:** `country_institutions` liczy opis ze skrótem jako jedną wzmiankę. Kontrola tytułu w cudzysłowie po „dziennik”, „gazeta” lub „agencja” przenosi grupę do organizacji. Naprawa rejestru korzysta z dokładnych korekt NER.
- **Test regresyjny:** `tests/unit/test_country_institutions.py`, `tests/unit/test_entity_service.py`, `tests/unit/test_ner_corrections.py`.
- **Status:** diagnoza potwierdzona na NAS, poprawka objęta testami regresyjnymi.

### E115 — Rob Magowan rozpoznany jako osoba bez cytowanego źródła (dok. #11346, 2026-12-17)

- **Typ encji:** `persName` oraz powiązanie ze źródłem informacji.
- **Kategoria:** pominięcie osoby w regułach ustalania źródeł.
- **Zdanie źródłowe:** „Gen. Rob Magowan powiedział stacji Sky News: - Rosja, Chiny, Iran i Korea Północna stanowią zagrożenie dla naszego stylu życia i prowadzą operacje w cyberprzestrzeni.”
- **Przyczyna źródłowa:** NER zapisał Roba Magowana jako osobę, ale reguła cytowań przyjmowała tylko organizacje. Historia dokumentu nie zawierała operacji `information_provenance`.
- **Poprawka:** reguła wykrywa pełną nazwę osoby przed formułą przypisania wypowiedzi. Zapisuje źródło osoby i dosłowny fragment, który panel przypisuje do rozdziału.
- **Test regresyjny:** `backend/tests/unit/test_information_provenance.py`, `web_interface_react/src/modules/shared/components/ChapterSourcesPanel/chapterSourcesPanel.test.tsx`.
- **Weryfikacja widoku:** pierwsze wdrożenie pokazało Centrum 16 w wierszu organizacji cytowanych, a Magowana w osobnym panelu. Oba komponenty poprawnie renderowały swoje dane. Brakowało testu składanego widoku z obiema pozycjami. Wspólny panel korzysta z danych powiązań źródeł i zachowuje menu encji organizacji. `entitiesPanel.test.tsx` wymaga jednej sekcji „Źródła cytowane (2)” i obu pozycji.
- **Status:** odczyt danych z NAS potwierdził zapis źródeł. Testy obejmują wypowiedź, wzmianki bez cytowania oraz wspólną listę.

### E116 — Centrum 16 jako cytowane źródło w zdaniu o zarzucie (dok. #11346, 2026-12-17)

- **Typ encji:** `orgName` oraz powiązanie ze źródłem informacji.
- **Kategoria:** mylne przypisanie źródła przez przyimek.
- **Zdanie źródłowe:** „Za operację obwiniono jednostkę o nazwie Centrum 16, która miała stać także za podobnym atakiem w Polsce w grudniu 2025 r.”
- **Przyczyna źródłowa:** prefiks cytowania dopasowywał „za” w „za operację” i sięgał przez „obwiniono” do nazwy obwinionej jednostki. API wskazało `ner_context_rule` dla błędnego powiązania.
- **Poprawka:** `SOURCE_ATTRIBUTION_END` traktuje „obwiniono” jako granicę atrybucji. Odświeżenie NER przelicza automatyczne cytowania, zachowując organizację jako encję.
- **Test regresyjny:** `backend/tests/unit/test_information_provenance.py` obejmuje oryginalne zdanie i prawdziwe przypisania „według AFP” i „za agencją AFP”.
- **Status:** zdiagnozowane na danych NAS i odtworzone w teście regresyjnym.

### E117 — podzielona pełna nazwa ICE (dok. #11342, 2026-12-18)

- **Typ encji:** `orgName`.
- **Kategoria:** jedna nazwa własna rozbita na kilka encji.
- **Zdanie źródłowe:** „Do zabójstwa Prettiego doszło niespełna trzy tygodnie po tym, jak funkcjonariusz Urzędu do spraw Imigracji i Ceł zastrzelił Rene Good.”
- **Przyczyna źródłowa:** NER zapisał urząd, Imigrację i Ceł jako trzy organizacje, obok istniejącego ICE (ID 775).
- **Poprawka:** `organization_mention_gazetteer.restore_ice_mentions()` odtwarza pełną nazwę, usuwa fragmenty wewnątrz niej i grupuje wzmiankę pod ICE.
- **Test regresyjny:** `backend/tests/unit/test_ner_client.py` obejmuje zdanie, odmiany nazwy, samodzielny fragment i odrębną agencję celną.
- **Status:** diagnoza potwierdzona na NAS, poprawka objęta testami regresyjnymi.

### E118 — dwa departamenty USA bez ustalonego kraju (dok. #11342, 2026-12-18)

- **Typ encji:** `orgName`.
- **Kategoria:** brak rozstrzygnięcia kontekstu instytucji państwowej.
- **Zdania źródłowe:** „Departament Bezpieczeństwa Krajowego określił postawione zarzuty mianem politycznie motywowanego odwetu.” „Pod koniec 2025 roku w ramach operacji Metro Search administracja skierowała do Minneapolis ponad 3000 funkcjonariuszy Departamentu Bezpieczeństwa Krajowego.” „Co więcej, Departament Sprawiedliwości przekazał, że kontynuuje dochodzenie w sprawie śmierci Pretiego.”
- **Przyczyna źródłowa:** reguły `country_institutions` nie przypisują kraju z pośrednich dowodów, mimo że lista krajów rozdziału zawiera USA.
- **Poprawka:** dla nierozstrzygniętych nazwanych instytucji w dokumentach publicznych LLM ocenia każdą wzmiankę z kontekstem i listą krajów rozdziału; akceptowana jest wyłącznie pewność `high` i kraj z listy. Cytaty pozostają lokalne.
- **Test regresyjny:** `backend/tests/unit/test_country_institutions.py` obejmuje trzy wzmianki z rozdziału 9, niejednoznaczność, kilka krajów i ochronę prywatności.
- **Status:** diagnoza potwierdzona na NAS, poprawka objęta testami regresyjnymi.

### E119 — Minnesota rozbita na trzy formy po odmianie (dok. #11342, 2026-12-18)

- **Typ encji:** `placeName`.
- **Kategoria:** błędna lematyzacja odmian nazwy własnej.
- **Zdania źródłowe:** „Greg Abbott zwlekał z podpisaniem dokumentów ekstradycyjnych, które pozwoliłyby na przewiezienie Castro do Minnesoty. Pozew wycofano, gdy Castro ostatecznie stawił się przed sądem federalnym w Minnesocie.”
- **Przyczyna źródłowa:** spaCy zgrupowało „Minnesocie” jako „Minnesot” (4), „Minnesoty” (1) i „Minnesota” (3). Tylko ostatnia grupa miała poprawnie rozstrzygnięte geokodowanie (cache 1740).
- **Poprawka:** wpis `ner_gazetteer` ID 36, `kind=city`, `name_pl=Minnesota`, zamknięte formy `minnesota`, `minnesoty`, `minnesocie`, `minnesote`, `minnesoto`. Bez zmian kodu; odświeżenie NER normalizuje wszystkie formy do jednego stanu.
- **Test regresyjny:** `backend/tests/unit/test_ner_gazetteer_store.py` sprawdza agregację 8 wzmianek i odrzucenie przymiotnika oraz dłuższej nazwy organizacji.
- **Status:** po wpisie słownika nowy przebieg spaCy zwrócił jedną grupę Minnesota ×8. Naprawiono trzy wiersze dokumentu, zachowując poprawne geokodowanie, warianty i 119 embeddingów. Potwierdzono odczytem API rozdziału 9.

### E120 — nazwisko doklejone do nazwy organizacji, „Rady Przywództwa Prezydenckiego Rashad Al-Alimi” (dok. #11342, 2026-12-18)

- **Typ encji:** `orgName` (powinno być `orgName` + `persName`).
- **Kategoria:** jedna encja zlepiona z dwóch różnych bytów.
- **Zdanie źródłowe:** „Przewodniczący jemeńskiej Rady Przywództwa Prezydenckiego Rashad Al-Alimi przedstawił te postulaty podczas rozmów z Timem Hoperem, …”
- **Przyczyna źródłowa:** spaCy zwrócił jeden span `orgName`, a rejestr utworzył z niego organizację 2712 obok istniejącej „Prezydenckiej Rady Przywództwa Jemenu” (838). Nazwisko „Al-Alimi” występowało w dokumencie także osobno jako `persName`, bez powiązania z osobą 1510. Przymiotnik „jemeńskiej” nie jest encją (rzeczownikowe demonimy nie obejmują przymiotników), a organizacja 838 nie miała powiązania z krajem.
- **Poprawka:** `ner_client._split_org_person_tail()` rozcina taki span, gdy ostatni wyraz jest osobną wzmianką osoby w dokumencie. Dane dok. #11342 naprawiane osobno, bo dokument ma embeddingi.
- **Test regresyjny:** `backend/tests/unit/test_ner_org_person_tail.py` cytuje zdanie źródłowe; przypadki bez rozcięcia: „Rada Bezpieczeństwa ONZ”, „Ministerstwo Obrony Narodowej Polski”, brak dowodu osobnej wzmianki.
- **Status:** kod wdrożony na NAS (PR #1203). Dane dok. #11342 naprawione bez odświeżania NER (119 embeddingów): usunięto zlepioną encję i organizację 2712, dodano wzmiankę „jemeńskiej Rady Przywództwa Prezydenckiego” → organizacja 838 (z powiązaniem `based_in` Jemen), wzmiankę „Rashad Al-Alimi” → osoba 1510, a „Al-Alimi” i „Al-Alimiego” scalono z nią. Poza zakresem zostaje „Biuro Al-Alimiego” (organizacja 2713).

### E121 — agencja Saba i Al-Wadżli jako jedna osoba (dok. #11342, PR n/d, 2026-12-18)

- **Typ encji:** `persName` → `orgName` + `persName`.
- **Kategoria:** T1 — sklejony span NER.
- **Zdanie źródłowe:** „Według jemeńskiej agencji Saba Al-Wadżli zapowiedział, że dowództwo nadal będzie wspierać jemeńską radę...”
- **Objaw:** panel encji pokazywał „Saba Al-Wadżli” jako jedną osobę zamiast osobnych wzmianek agencji i generała.
- **Przyczyna źródłowa:** spaCy objęło nazwę agencji i następujące po niej nazwisko jednym spanem `persName`. Reguły w `ner_client._split_glued_person_spans()` obsługiwały układy z przypadkiem zależnym.
- **Poprawka:** kod i dane. `ner_client._split_glued_person_spans()` rozdziela span po wskaźniku medium, gdy offsety są zgodne, pierwszy człon zaczyna się wielką literą, a nazwisko potwierdza samodzielna wzmianka lub pełna wzmianka o osobie w tym samym oknie. Zapisane wzmianki dokumentu poprawiono ręcznie przez REST.
- **Test regresyjny:** `backend/tests/unit/test_ner_client.py::TestGluedPersons::test_document_11342_splits_agency_and_person`. Pierwsza wersja reguły pomijała ten span, bo przez łącznik w „Al-Wadżli” spaCy zwraca cztery tokeny dla dwóch słów, a test podawał dwa tokeny, dlatego testy NER powinny używać rzeczywistych tokenów z `ner_service`. Druga wersja też zawiodła, bo poza sklejonym spanem w dokumencie nazwisko występuje wyłącznie w pełnej wzmiance „Fadjat Al-Wadżli”, dlatego regułę trzeba sprawdzać lokalnym spaCy na pełnym tekście dokumentu.
- **Status:** poprawka kodu niewdrożona. Dane dok. #11342 naprawione ręcznie przez REST.

### E122 — „Unii Afrykańskiej” zamiast „Unia Afrykańska” i błędy STT w osobach (dok. #11342 rozdz. 11, 2026-12-18)

- **Typ encji:** `orgName`, `persName`.
- **Kategoria:** T11 — stare dane pod już naprawionym mechanizmem (organizacje); T23 i T22 — warianty STT jednej osoby i słowo STT jako osoba.
- **Zdanie źródłowe (organizacja):** „Prezydent wymienił Stany Zjednoczone, Katar, Togo, Unię Afrykańską i Szwajcarię jako tych partnerów zaangażowanych w działania pokojowe.” W tekście nie ma formy „Unii Afrykańskiej”.
- **Przyczyna źródłowa:** rejestr organizacji miał osobne wpisy 831 „Unii Afrykańskiej” (dopełniacz), 834 „Unię Afrykańską” (biernik) i 835 „Unia Afrykańska”, utworzone w jednej partii 2026-10-07 przy dok. #10330. Alias „Unię Afrykańską” (id 768, `ner_observed`) wskazywał na 831, więc dokumenty trafiały na złą organizację, a `entity_service` podmienia nazwę encji na `canonical_name` z rejestru. Kod nie był zepsuty; nie sprawdzono wersji kodu na NAS ani świeżego przebiegu NER.
- **Przyczyna źródłowa (osoby):** „Felixa Czisekedi” (STT od Tshisekedi) i „emery Okundi” obok „Emeri Okurdżi” (ta sama osoba w tym samym rozdziale, ta sama rola i wypowiedź) były osobnymi encjami; „o Rendzie” („o Rwandzie”) typowano jako `persName`; `canonical_name` osoby 2239 zapisano małą literą i z błędną pisownią STT („Jean-Pier muteby”, poprawnie Jean-Pierre Muteba).
- **Poprawka:** tylko dane, bez zmian kodu. Scalono organizacje 831→835 i 834→835 (`POST /organizations/<id>/merge`, stare formy zostały aliasami), zmieniono nazwę organizacji 2677 na „Rada Pokoju i Bezpieczeństwa Unii Afrykańskiej”, scalono w dokumencie Czisekedi→Tshisekedi i Okundi→Emeri Okurdżi (`POST /document/11342/persons/merge`), poprawiono `canonical_name` osoby 2239 na „Jean-Pierre Muteba” (pisownia z relacji RFI z 2026-12-15; „Jean-Pier Muteby” zostało aliasem), ustawiono prawdziwe imię i nazwisko „Bernard Maingain” dla „Mainażen” (`POST /website_entities/59336/real_name`, nowa osoba 2348, adwokat z zawiadomienia z lipca 2025), dodano wykluczenie `persName` „Rendzie” w zakresie dokumentu (`ner_exclusions` id 58) i usunięto wiersz encji 59351. W organizacjach: wiersz „RFI aktywista” (sklejenie źródła z rzeczownikiem w zdaniu „Według relacji RFI aktywista mówił…”) scalono z „RFI” (`POST /document/11342/organizations/merge`, `make_global_alias=false`, RFI ma 3 wzmianki), a organizację 2715 „Unię Narodu” przemianowano na „Święta Unia Narodu” (`PATCH /organizations/2715`, razem z powiązanym źródłem informacji 471; nazwa wynika ze zdania „prezydencką świętą Unię Narodu”, bez weryfikacji w źródłach). Osierocona organizacja 2716 „RFI aktywista” pozostaje w rejestrze.
- **Test regresyjny:** brak — poprawka dotyczy wyłącznie danych rejestru i dokumentu, nie kodu.
- **Status:** wdrożone na NAS 2026-12-18 i sprawdzone odczytem `chapter_entities` rozdziału 11. Wiersz encji „Jean-Pier muteby” zmieni zapis tekstu dopiero po odświeżeniu NER. Pisownię nazwisk Muteba i Maingain ustalono z artykułu RFI znalezionego przez `firecrawl_search` (`includeDomains: rfi.fr`, zapytanie po francusku o przeszukania z 14 października i „La Libre Belgique”); wcześniej zapisano „Jean-Pier Muteby” z samej transkrypcji i trzeba było to poprawiać drugi raz (https://www.rfi.fr/fr/afrique/20261215-rdc-belgique-questions-autour-des-perquisitions-dans-le-cercle-familial-du-pr%C3%A9sident-tshisekedi).

### E123 — Norwegia znana tylko z przymiotnika, bez kraju w spisie (dok. #11355, 2026-12-21)

- **Typ encji:** kraj (wykrywanie państw, tag `kraj-*`).
- **Kategoria:** T21 — wzmianka, której generator kandydatów nie widzi (gazetteer krajów bez rdzenia przymiotnikowego).
- **Zdanie źródłowe:** „…komendanta policji w Oslo oraz szefa norweskiej policji.”; „…w marcowej rozmowie z norweską telewizją publiczną…”
- **Objaw:** artykuł o norweskiej rodzinie królewskiej miał tylko tag `kraj-stany-zjednoczone` (z „amerykańskim milionerem”); Norwegii nie było w spisie krajów.
- **Przyczyna źródłowa:** wpis „Norwegia” w `country_gazetteer._COUNTRY_DATA` miał jedynie wzorzec `norweg*`, który nie pasuje do rdzenia „norwesk-”. Rzeczownik „Norwegia” w tekście nie padł, więc kraj nie był kandydatem i nie trafił do LLM (`GET /document/11355/country_detections`: kandydat tylko Stany Zjednoczone). „Oslo” jest celowo poza gazetteerem.
- **Poprawka:** kod. Dodano wzorzec `norwesk*` do wpisu Norwegii; dotyczy wszystkich dokumentów z przymiotnikową Norwegią. Stary dokument wymaga ponownego wykrycia państw.
- **Test regresyjny:** `backend/tests/unit/test_country_gazetteer.py::TestNorwayAdjectiveRegression` (trzy zdania z dok. #11355 → 3 wzmianki; „Oslo” bez dopasowania; „w Norwegii” nadal pasuje).
- **Status:** wdrożone na NAS 2026-12-21 (PR #1237); państwa dok. #11355 wykryte ponownie, tag `kraj-norwegia` dodany i potwierdzony przez użytkownika.

### E124 — pominięty „dwór królewski” (dok. #11355, rozdz. 0, PR n/d, 2026-12-21)

- **Typ encji:** `orgName`.
- **Kategoria:** T21 — wzmianka, której spaCy nie zgłasza.
- **Zdanie źródłowe:** „Dwór królewski przedstawił inną wersję: o ochronę prywatności rodziny zabiegał ówczesny król Harald V.” oraz „Po wydaniu tej opinii dwór królewski wezwał na spotkanie komendanta policji w Oslo oraz szefa norweskiej policji.”
- **Objaw:** w rozdziale 0 brakuje obu wzmianek o norweskim dworze królewskim.
- **Przyczyna źródłowa:** spaCy rozpoznaje rzeczownik i przymiotnik (`NOUN` i `ADJ`) bez etykiety encji. `aggregate_entities_detailed()` odrzuciłoby też drugą wzmiankę ze względu na małą literę na początku.
- **Poprawka:** `country_institutions.py` wykrywa odmiany frazy jako instytucję `royal_court` i tworzy jedną encję na kraj, np. „Dwór królewski (Norwegia)”. Kraj wynika ze wzmianki lub z wcześniejszej wzmianki w rozdziale. W dokumentach publicznych pozostałe wzmianki może rozstrzygnąć kontekstowy LLM. Bez rozstrzygnięcia nazwa to „Dwór królewski (kraj nieustalony)”.
- **Stare dane:** odświeżenie NER dokumentu. Osobne naprawy rejestru to zmiana nazwy organizacji 2949 na „Dwór królewski (Norwegia)” i usunięcie jej nieaktualnego globalnego aliasu „Dwór królewski”.
- **Test regresyjny:** `backend/tests/unit/test_country_institutions.py` sprawdza oba cytaty z dokumentu, wariant bez rozstrzygniętego kraju, jawne wskazanie kraju, dziedziczenie kraju w rozdziale, rozdzielenie dworów Norwegii i Hiszpanii oraz zachowanie dłuższej nazwy własnej.
- **Status:** implemented, not deployed

### E130 — „sama księżna” nieprzypisana do Mette-Marit (dok. #11355, 2026-12-22)

- **Kategoria:** sam tytuł (rzeczownik pospolity) zamiast nazwiska.
- **Zdanie źródłowe:** „Według ustaleń stacji usunięcia informacji miała żądać sama księżna.”
- **Przyczyna:** NER rozpoznaje nazwy, a `scoped_mentions` nie były liczone ani podświetlane dla osób.
- **Poprawka:** `person_title_mentions.py` przypisuje tytuł do osoby z dokumentu na podstawie kontekstu (tylko pewność `high`, tylko gdy wszystkie wystąpienia formy w rozdziale wskazują tę samą osobę).

### E126 — „rodziny królewskiej” bez pojęcia „Rodzina królewska” (dok. #11355, PR n/d, 2026-12-21)

- **Typ encji:** `conceptName`.
- **Kategoria:** T3 — przypadek zależny poza wzorcem wykrywania.
- **Fragment źródłowy:** „ochrony rodziny królewskiej”.
- **Objaw:** wzmianka nie była wykrywana z nazwy „Rodzina królewska”. Obejściem było ręczne dodanie odmienionych aliasów.
- **Przyczyna źródłowa:** `_word_pattern()` w `library/concept_detection.py` nie tworzył formy „królewskiej” dla „królewska” ani „rodzinie” dla „rodzina”.
- **Poprawka:** kod. Wzorzec dodaje `-ej` dla zamkniętej listy końcówek przymiotnikowych i `-iej` po `k` dla końcówek `-ska`, `-cka`, `-dzka`. Dla wyrazów na `-ina` dodaje miejscownik na `-inie`. Istniejące dokumenty można sprawdzić przez `imports/backfill_concept_mentions.py` w trybie podglądu.
- **Test regresyjny:** `backend/tests/unit/test_concept_detection.py` sprawdza cztery formy „Rodziny królewskiej” bez aliasów oraz odrzucenie „rodziny ministerialnej” i „rodzinej królewskiej”.
- **Status:** poprawka lokalna, oczekuje na wdrożenie.
### E125 — pominięte wzmianki o norweskiej policji (dok. #11355, 2026-12-21)

- **Typ encji:** `orgName`.
- **Kategoria:** pominięcie rzeczownika pospolitego przed klasyfikacją kraju z kontekstu.
- **Zdanie źródłowe:** „Jak ustaliła NRK, policja początkowo zamierzała zachować raporty z 2016 r.”
- **Objaw:** „Policja (Norwegia)” miała dwie wzmianki z przymiotnikiem, a formy bez jawnego określenia kraju zostały pominięte.
- **Przyczyna źródłowa:** `detect_institutions()` odrzucało wzmianki `named=False` bez kraju przed wywołaniem `resolve_unknown`.
- **Poprawka:** w dokumentach publicznych klasyfikator ocenia do 40 takich nieblokowanych wzmianek na rozdział. Wymaga jednoznacznego kontekstu i pewności `high` dla kraju obecnego w rozdziale. Potwierdzone wzmianki trafiają do `scoped_mentions` z cytatem. Wzmianki bez rozstrzygniętego kraju są pomijane.
- **Test regresyjny:** `backend/tests/unit/test_country_institutions.py::test_police_mentions_in_document_11355` sprawdza pięć wzmianek z cytatami. Pozostałe testy obejmują brak rozstrzygnięcia, dokument prywatny i limit kandydatów na rozdział.
- **Status:** poprawka kodu, niewdrożone.

### E127 — pominięta rodzina królewska (dok. #11355, PR n/d, 2026-12-22)

- **Typ encji:** `orgName`.
- **Kategoria:** pominięcie rzeczownika pospolitego przed klasyfikacją kraju z kontekstu (jak w E125).
- **Zdanie źródłowe:** „Dwór królewski przedstawił inną wersję: o ochronę prywatności rodziny zabiegał ówczesny król Harald V.” Odrębna wzmianka z tego dokumentu to „ochrony rodziny królewskiej” (E126).
- **Objaw:** wzmianki o rodzinie królewskiej nie miały własnej encji organizacji. Wcześniej jako obejście dodano pojęcie nr 4 z rejestru `/concepts`.
- **Przyczyna źródłowa:** `country_institutions.py` rozpoznawał dwór królewski i pomijał odmiany frazy „rodzina królewska”, więc wzmianki o rodzinie nie trafiały do `resolve_unknown`.
- **Poprawka:** kod. `royal_family` tworzy osobny wpis „Rodzina królewska (<kraj>)” i zastępuje obejście z pojęciem nr 4. Kraj wynika z przymiotnika, dopełnienia lub kontekstu rozdziału w dokumencie publicznym. Wzmianka bez ustalonego kraju jest pomijana.
- **Test regresyjny:** `backend/tests/unit/test_country_institutions.py::test_royal_family_mentions_in_document_11355` sprawdza cytaty przypisane rodzinie i odrębny wpis dworu. Pozostałe testy sprawdzają brak rozstrzygnięcia, kwalifikatory miejsca oraz zastąpienie grupy `orgName` z NER.
- **Status:** implemented, not deployed


### E128 — opisowa nazwa norweskiej jednostki nadzoru nad policją (dok. #11355, 2026-12-22)

- **Typ encji:** `orgName`.
- **Kategoria:** T21 — wzmianka, której spaCy nie zgłasza.
- **Zdanie źródłowe:** „Sprawę bada policyjna kontrola wewnętrzna, ale ewentualna odpowiedzialność karna uległa przedawnieniu.” oraz „Sprawą rejestrów z 2016 r. zajęła się jednostka kontroli wewnętrznej norweskiej policji.”
- **Objaw:** brak organizacji; z drugiej frazy liczone było tylko „norweskiej policji” w „Policja (Norwegia)”. Zgłoszone razem „komendant policji” to stanowisko, a „Policyjni prawnicy” to grupa osób z przymiotnikiem, więc nie są organizacjami.
- **Przyczyna źródłowa:** artykuł opisuje Spesialenheten for politisaker słowami i nie podaje nazwy własnej. Żaden mechanizm nie łączy opisu z instytucją.
- **Poprawka:** tylko dane. Dodano organizację 2977 „Spesialenheten for politisaker” z obiema frazami (`POST /document/11355/entities/add_mention`) i usunięto globalne aliasy utworzone z tych fraz, bo „policyjna kontrola wewnętrzna” w innym kraju oznacza inną instytucję. Jednostka nie należy do policji ([regjeringen.no](https://www.regjeringen.no/no/dep/jd/org/tilknyttede/spesialenheten-for-politisaker/id426362/)), więc nie dodano relacji „jest częścią”, tylko „powiązanie z” do „Policja (Norwegia)” (relacja 21, notatka „bada sprawy przeciwko pracownikom policji”, `POST /entity_relations`).
- **Test regresyjny:** brak — poprawka dotyczy wyłącznie danych dokumentu.
- **Status:** wpisane na NAS 2026-12-22. Po ponownym otwarciu dokumentu do edycji odtworzenie ręcznej encji utworzy aliasy od nowa i trzeba je ponownie usunąć.

### E129 — „norweska telewizja publiczna” bez powiązania z NRK (dok. #11355, PR n/d, 2026-12-22)

- **Typ encji:** `orgName`.
- **Kategoria:** opisowe określenie organizacji niewykrywane przez NER.
- **Zdanie źródłowe:** „Jak podaje norweska telewizja publiczna NRK…” oraz „W marcowej rozmowie z norweską telewizją publiczną przyznała…”.
- **Objaw:** podświetlona była tylko nazwa „NRK”.
- **Przyczyna źródłowa:** fraza składa się z rzeczownika pospolitego i przymiotników, więc spaCy nie tworzy z niej encji, a rejestr nie ma takiego aliasu.
- **Poprawka:** kod. `public_broadcasters.py` przypisuje „przymiotnik kraju + telewizja publiczna” do organizacji nazwanej tuż za frazą w tym samym rozdziale, a gdy go brak, do jedynej tak nazwanej w dokumencie. Fraza z nazwą jest jedną wzmianką, sama fraza trafia do `scoped_mentions`. Bez globalnego aliasu; samo „telewizja” nie jest przypisywane.
- **Test regresyjny:** `backend/tests/unit/test_public_broadcasters.py`.
- **Status:** implemented, not deployed

### E131 — „chińskie państwo” pominięte w liczniku wzmianek o Chinach (dok. #11365, PR #1281, 2026-12-23)

- **Typ encji:** `placeName`.
- **Kategoria:** T21 — miejsce, którego spaCy nie zgłasza jako encji.
- **Zdanie źródłowe:** „Zbiór wiadomości wydobytych z urządzeń brytyjskiego biznesmana zamieszanego w spisek ujawnia skalę wspieranej przez chińskie państwo operacji wywiadowczej.”
- **Objaw:** fraza „chińskie państwo” nie zwiększała licznika wzmianek o Chinach i nie trafiała do wariantów tej encji.
- **Przyczyna źródłowa:** `aggregate_entities_detailed()` pomija przymiotniki kraju zapisane małą literą, a potok NER nie rozpoznawał frazy z rzeczownikiem „państwo”.
- **Poprawka:** kod. `country_state_mentions.detect_country_state_mentions()` sprawdza zgodność w liczbie pojedynczej i rodzaju nijakim oraz rozpoznaje kraj przez `country_institutions._from_adjective()`. `entity_service._add_country_state_mentions()` dopisuje wzmiankę i wariant do grupy kraju lub tworzy `placeName`.
- **Test regresyjny:** `backend/tests/unit/test_country_state_mentions.py::test_document_11365` oraz `backend/tests/unit/test_entity_service.py::test_refresh_includes_country_state_mentions`.
- **Status:** deployed and verified

### E132 — nazwy organizacji w przypadkach zależnych i pominięte wzmianki (dok. #11365, 2026-12-23)

- **Typ encji:** `orgName`, `placeName`, `eventName`.
- **Kategoria:** nazwa bez mianownika w tekście; wzmianka niezgłaszana przez spaCy; błędna klasyfikacja miejsce/organizacja.
- **Zdania źródłowe:** „zwrócono się do Koronnej Służby Prokuratorskiej”, „w sprawy krajów zachodnich”, „przed Biblioteką Ronalda Reagana”, „DBAJCIE NAJPIERW O AMERYKĘ”, „Londyńska policja antyterrorystyczna”, „ds. regionu Indo-Pacyfiku”, „z Ministerstwem Bezpieczeństwa Państwowego w Pekinie”, „na szczycie … (APEC)”, „Gazecie "The Telegraph"”.
- **Objaw:** organizacje nazwane formą odmienioną, brak wzmianek o Państwach Zachodu, Ukrainie, USA i szczycie, „Biblioteką” i osoba osobno, przymiotnik i region jako organizacje, instytucja liczona podwójnie, słowo „gazeta” poza podświetleniem.
- **Przyczyna źródłowa:** rejestr nazywał nową organizację powierzchnią z tekstu; spaCy pomija frazy małą literą i hasła wersalikami oraz dzieli nazwę z patronem; prompt klasyfikatora miejsc nie obejmował przymiotnika od miejsca i regionu w nazwie stanowiska.
- **Poprawka:** kod (mechanizmy opisane w `backend/library/CLAUDE.md`: `org_nominative.py`, dodatki po dok. #11365, `named_event_detector.py`); istniejące wiersze wymagają naprawy danych i odświeżenia NER.
- **Test regresyjny:** `backend/tests/unit/test_ner_doc11365.py`; ewaluacja miejsc w `tests/fixtures/place_context_cases.json`.
- **Status:** implemented

### E133 — baza lotnicza Kleine-Brogel jako zwykłe miejsce (dok. #11416, 2026-12-26)

- **Typ encji:** `placeName`, obiekt infrastruktury.
- **Fragment źródłowy:** „W bazie lotniczej Kleine-Brogel, położonej…”.
- **Objaw:** jedna wzmianka o miejscu pod nazwą Kleine-Brogel, bez podtypu bazy lotniczej.
- **Przyczyna źródłowa:** istniejący mechanizm `facility_service` rozpoznawał m.in. elektrownie i lotniska. Zwrot „w bazie lotniczej” nie należał do jego reguł.
- **Poprawka:** reguły baz oparte na frazie w tekście, z osobną tożsamością obiektu i liczeniem wzmianek w rozdziałach. W spisie miejsc dostępne są filtry typu i regionu.
- **Test regresyjny:** `test_facility_service.py` i test mieszanego widoku w `entitiesPanel.test.tsx`.
- **Status:** implemented

### E134 — „Rafale” nie jest produktem ani niczym innym (dok. #11416, 2026-12-26)

- **Typ encji:** productName (spaCy: persName).
- **Kategoria:** T27 — produkt/usługa/system bez kategorii encji.
- **Zdanie źródłowe:** „Porozumienie nie zakłada rozmieszczenia francuskich samolotów bojowych Rafale na terytorium Belgii.”
- **Objaw:** brak encji dla samolotu.
- **Przyczyna źródłowa:** spaCy oznacza „Rafale” jako osobę, `person_context_classifier` słusznie ją odrzuca (`not_person`), a `product_detection` zna tylko nazwy z rejestru.
- **Poprawka:** kod (`library/named_weapon_detector.py`, `entity_service._add_named_weapons()`) i dane (jednoznaczne nazwy w rejestrze produktów). Cała fraza jest formą powierzchniową produktu.
- **Test regresyjny:** `backend/tests/unit/test_named_weapon_detector.py`.
- **Status:** żywy bug naprawiony w kodzie.

### E135 — odmiany miejsc i składniki nazw organizacji (dok. #11423, 2026-12-30)

- **Typ encji:** `placeName`, `orgName`.
- **Fragmenty źródłowe:** „we Lwowie”, „w Sztokholmie”, „dla Szwedów”, „Policji Myśli”, „NASK (Naukowa i Akademicka Sieć Komputerowa)”.
- **Objaw:** miejsca bez punktów, mieszkańcy podpięci do polskiej miejscowości, odniesienie literackie jako organizacja, osobne nazwy tej samej organizacji i brak propozycji kraju z kontekstu.
- **Przyczyna źródłowa:** brak reakcji na pełną nazwę miejsca i werdykt `phrase`, luka w odmianach etnonimu, niezależne rozwiązywanie nazw organizacji i sugestie oparte na tagach dokumentu.
- **Poprawka:** ponowne geokodowanie nazwy potwierdzonej kontekstem i formą wzmianki, zamknięta lista odmian etnonimu, podwójne potwierdzenie `phrase`, lokalne łączenie par z nawiasu i propozycje siedziby z cytatem.
- **Test regresyjny:** `test_place_verification.py`, `test_ner_client.py`, `test_org_person_classifier.py`, `test_entity_service.py`, `test_organization_seat_suggestions.py` i `organizationGroups.test.tsx`. Publiczny przypadek ewaluacji miejsc zachowuje kolejność paczki z audytu 35208 oraz skrócony cytat.
- **Status:** zaimplementowane.

### E136 — „Ruski mir” rozpoznany jako osoba (dok. #11423, 2026-12-30)

- **Typ encji:** `conceptName` (spaCy: `persName`).
- **Fragment źródłowy:** „zmierzyć się z ideą Ruskiego Miru”.
- **Objaw:** „Ruski miru” wśród osób, bez powiązania z pojęciem.
- **Przyczyna źródłowa:** spaCy rozpoznawało formę zależną jako nazwę osoby. Rejestr nie zawierał pojęcia, a wzorzec mianownika „Ruski mir” nie dopasowuje krótkiej formy „Miru”.
- **Poprawka:** pojęcie 17 „Ruski mir” z aliasem „Ruskiego Miru”. Globalne reguły 86 i 87 obejmują tylko `persName` dla obu pełnych form. Kolejne dokumenty z aliasem skorzystają z rejestru przy pierwszym NER.
- **Weryfikacja:** świeży NER dokumentu #11423 zapisał jedną wzmiankę `conceptName` powiązaną z pojęciem 17. Błędnej encji `persName` brak. Wzbogacanie zakończone bez ostrzeżeń.
- **Status:** naprawione w danych NAS.

### E137 — stolica liczona dwa razy po błędnym lemacie (dok. #11443, 2027-01-01)

- **Typ encji:** `placeName`.
- **Fragment źródłowy:** „gotowość do współpracy z Kijowem”.
- **Objaw:** obok organizacji „Kijów” osobne miejsce „Kijoew”.
- **Przyczyna źródłowa:** spaCy daje dla „Kijowem” lemat „Kijoew”, a `capital_metonymy` dobierało wiersze tylko po nazwie grupy.
- **Poprawka:** kod (`library/capital_metonymy.py`): wiersz miejsca, którego wszystkie formy w tekście są odmianami stolicy, należy do tej stolicy.
- **Test regresyjny:** `test_capital_metonymy.py`.
- **Status:** naprawione w kodzie.

### E138 — geokoder odbiera polskie znaki: „Kijow” (dok. #11443, 2027-01-01)

- **Typ encji:** `placeName`.
- **Fragment źródłowy:** „Byłem w Kijowie”.
- **Objaw:** encja „Kijów” przemianowana na „Kijow”.
- **Przyczyna źródłowa:** odpowiedź geokodera „Kijow, Ukraina” i `canonical_place_name()`, które brało jej pisownię.
- **Poprawka:** kod (`library/locationiq_client.py`, `library/place_verification.py`): pisownia z polskimi znakami wygrywa z tą samą nazwą bez nich.
- **Test regresyjny:** `test_locationiq_client.py`, `test_place_verification.py`.
- **Status:** naprawione w kodzie.

### E139 — mianownik nazwy organizacji nie działał (dok. #11443, 2027-01-01)

- **Typ encji:** `orgName`.
- **Fragmenty źródłowe:** „w Instytucie Stosunków Międzynarodowych…”, „Uniwersytetu Wileńskiego”.
- **Objaw:** nowe organizacje zapisane w formie odmienionej.
- **Przyczyna źródłowa:** Bielik v3.2 z wymuszonym schematem JSON powtarzał odmienioną nazwę (zwykle z „: ” na początku); w 81 zapisanych wywołaniach nie było użytecznej odpowiedzi.
- **Poprawka:** kod (`library/org_nominative.py`, `prompt_templates.py`): prompt z przykładami i odpowiedź zwykłym tekstem. W próbie 12 na 12 nazw poprawnych.
- **Test regresyjny:** `test_ner_doc11365.py`.
- **Status:** naprawione w kodzie.

### E140 — odmienione imię i nazwisko bez mianownika (dok. #11443, 2027-01-01)

- **Typ encji:** `persName`.
- **Fragmenty źródłowe:** „z prezydentem Finlandii Alexandrem Stubbem”, „prezydenta Ukrainy Wołodymyra Zełenskiego”.
- **Objaw:** nowe osoby „Alexandr Stubbem” i „Wołodymira Zełenskiego” obok właściwych.
- **Przyczyna źródłowa:** błędny lemat spaCy i brak kroku do mianownika dla nazw wieloczłonowych.
- **Poprawka:** kod (`library/person_registry.py`, prompt `ner_person_nominative`): gdy Wikidata nic nie znajduje, mianownik jest sprawdzany w rejestrze i Wikidata.
- **Test regresyjny:** `test_person_registry.py`.
- **Status:** naprawione w kodzie.

