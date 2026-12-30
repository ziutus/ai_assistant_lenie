# Workflow diagnozy encji NER (miejsca / osoby / organizacje)

## Cel

Użytkownik zauważa w czytniku (`/read/:id`) albo w panelu encji błędnie
rozpoznaną, niepowiązaną, zduplikowaną albo brakującą encję —
`geogName`/`placeName` (miejsce), `persName` (osoba) lub `orgName`
(organizacja). Workflow prowadzi diagnozę od konkretnego przypadku do
poprawki w kodzie, tak jak przy dokumencie #9394 ("Al-Faszirze Emiraty",
PR #535): znajdź encję → znajdź zdanie źródłowe → ustal, który mechanizm
pipeline'u zawiódł (albo: czy w ogóle zawiódł, czy to stare dane pod już
naprawionym mechanizmem) → **wyjaśnij przyczynę i zaproponuj poprawkę,
zaczekaj na zgodę użytkownika** → **deleguj implementację do Codex, oceń
wynik** → zregresuj → wdróż → zweryfikuj na żywym dokumencie →
zaktualizuj dokumentację.

Gdy tę procedurę wykonuje sam Codex, nie deleguje Etapu 4: implementuje poprawkę i test regresji samodzielnie, a potem sprawdza własny diff względem zatwierdzonego zakresu. Reguła delegowania niżej dotyczy Claude Code.

Implementację (Etap 4) robi Codex, nie Claude Code bezpośrednio — Claude
Code diagnozuje (Etapy 1-3), formułuje zadanie dla Codex, a potem ocenia
wynik (poprawność, zakres, jakość testu regresyjnego) zamiast pisać kod
samodzielnie. To ustalony pattern repo: "Codex koduje, Claude review"
(`docs/agent/windows-codex-sandbox.md`, sekcja "Historia dla tego
repozytorium", 2026-07-13).

To diagnoza pojedynczych, zgłoszonych przypadków, nie audyt hurtowy. Nie
przeszukuj całej bazy w poszukiwaniu podobnych błędów, chyba że użytkownik
o to poprosi.

## Wspólne dane wejściowe

Potrzebny jest `document_id` i albo dokładny tekst encji (`entity_text`),
albo rozdział/fragment, w którym użytkownik ją zauważył. Jeśli którekolwiek
brakuje, dopytaj zanim zaczniesz.

## Etap 1: zbierz dowody (wspólne dla wszystkich typów)

Zapytanie i surową odpowiedź modelu dla wywołania odczytasz przez `GET /llm_usage/<id>/payload` (klucz user/service). `usage_log_id` to `id` w `llm_usage_logs`, dostępne też jako `response.usage.usage_log_id`; historia `/llm_costs?document_id=...` wskazuje dostępność przez `has_payload`. `payload: null` oznacza brak zachowanego audytu (np. retencję albo wyłączenie zapisu).

Połącz się z bazą NAS przez psql (`docs/CICD/NAS_Deployment.md`,
`psql -h 192.168.200.7 -p 5434 -U postgres -d lenie-ai`).

1. Znajdź wiersz encji:

   ```sql
   SELECT id, entity_type, entity_text, mention_count, variants, geocode_id, source
   FROM document_entities
   WHERE document_id = :doc_id AND entity_text ILIKE '%fragment%';
   ```

2. Znajdź zdanie źródłowe — samo `entity_text` rzadko wystarcza, trzeba
   zobaczyć kontekst (interpunkcja, sąsiednie zdania):

   ```sql
   SELECT id, position, COALESCE(corrected_text, original_text)
   FROM document_chunks
   WHERE document_id = :doc_id AND original_text ILIKE '%fragment%';
   ```

3. Sprawdź, czy przypadek jest już objęty istniejącą regułą korekcyjną:

   ```sql
   SELECT * FROM ner_exclusions WHERE entity_text ILIKE '%fragment%';
   SELECT * FROM ner_corrections WHERE match_lemma ILIKE '%fragment%';
   ```

   `ner_exclusions` usuwa encję całkowicie (fałszywy pozytyw spaCy — np.
   fragment transkrypcji STT rozpoznany jako osoba). `ner_corrections`
   przemianowuje encję na inny tekst/typ (`library/ner_corrections.py`,
   `library/entity_service.py`). Obie tabele mają REST API: `GET/POST
   /ner_exclusions`, `GET/POST /ner_corrections`.

   Zanim uznasz, że dla błędu STT brakuje mechanizmu, sprawdź jeszcze
   `ner_channel_glossary` (aliasy i warianty fonetyczne nazw per kanał,
   stosowane tylko na kopii tekstu przed NER — nie zmieniają tekstu w czytniku)
   i `transcript_corrections` (literalne zamiany całych fraz stosowane przy
   zapisie transkrypcji, czyli poprawiają tekst widoczny w czytniku i w NER):

   ```sql
   SELECT * FROM transcript_corrections WHERE pattern ILIKE '%fragment%';
   ```

   Wybór: zła nazwa własna/wariant fonetyczny kanału → glosariusz; zła
   forma gramatyczna lub pisownia frazy w tekście → `transcript_corrections`;
   fałszywa encja → `ner_exclusions`.

Na tym etapie powinieneś już wiedzieć: czy encja w ogóle istnieje, jak
wygląda zdanie źródłowe, i czy to nowy przypadek, czy coś, co powinna była
złapać istniejąca reguła (a nie złapała — to osobny bug do zdiagnozowania).

## Etap 2: zdiagnozuj mechanizm specyficzny dla typu

### Miejsca (`geogName` / `placeName`)

Pipeline: `library/place_verification.py` (dokumentacja pipeline'u w jego
module docstring i w `docs/ner-integration-plan.md` /
`docs/adr/adr-018-geo-place-ner-locationiq.md`).

```sql
SELECT * FROM geocode_cache WHERE query = 'dokładny_entity_text';
SELECT * FROM ner_context_classifications
WHERE document_id = :doc_id AND entity_text ILIKE '%fragment%';
```

Typowe kategorie i gdzie naprawiać:

| Objaw | Przyczyna | Gdzie naprawić |
|---|---|---|
| „W bazie lotniczej Kleine-Brogel” jest tylko zwykłym miejscem | Sama nazwa z NER może oznaczać miejscowość, a typ obiektu wynika z bezpośrednio poprzedzającego określenia | `facility_service.base_mentions()` wykrywa bazy lotnicze, lądowe, morskie i wojskowe bez podtypu. `document_facilities` przechowuje ich wzmianki po odświeżeniu NER. `/ner` pokazuje bazę w Miejscach i rozlicza wzmianki o miejscowości osobno. `/places` filtruje także rurociągi potwierdzone przez istniejący mechanizm Overpass. |
| Odmieniona nazwa („Moskwy”, „Nowego Jorku”) ma punkt w polskiej imienniczce, choć encja ma poprawną nazwę | Geokoder dostał formę zależną i trafił w wieś; `canonical_place_name()` poprawił nazwę, punkt został | `place_verification.resolve_geocode()` (E104): jedno dodatkowe zapytanie o nazwę kanoniczną, wygrywa trafienie ważniejsze o ≥0,2. Stare wpisy `geocode_cache` przepiąć i usunąć |
| „wodach libijskich” (przymiotnik kraju po „wody” małą literą) bez encji | Filtry małej litery i POS=ADJ w `aggregate_entities_detailed` odrzucają wzmiankę | `country_waters.py` (E084, T54): deterministyczny suplement dla zamkniętej listy form „wody” i następującego słowa kraju małą literą; stare dane: odświeżenie NER dokumentu |
| „chińskie państwo” pominięte w liczniku wzmianek o Chinach | Agregacja NER pomija przymiotnik kraju pisany małą literą | `country_state_mentions.py` (E131) dopisuje wzmiankę i wariant do kraju, gdy przymiotnik i „państwo” zgadzają się w liczbie pojedynczej i rodzaju nijakim |
| Kraj o nazwie dwuwyrazowej (np. „Sri Lanki”) znika, bo root spaCy ma `POS=X` | Filtr POS odrzuca wzmiankę przed kanonikalizacją kraju, mimo trafienia w zamkniętym gazetteerze | Filtr POS w `ner_client.aggregate_entities_detailed` zwalnia wyłącznie `POS=X` dla krajów z gazetteera (`COUNTRY_CHECK_TYPES` + `canonical_country_for_surface(surface)`); inne POS (np. ADJ „Polski”) i filtr małej litery pozostają bez zmian (T30, E043) |
| Kraj w pełnej oficjalnej formie („Republiki Dominikańskiej”) jest `placeName` z `geocode_id` trafiającym w ambasadę/ulicę, bez `kraj-*` | `canonical_country_name()` zwraca `None`: brak wariantu „republik* …” we wpisie kraju, końcówka dłuższa niż 4 znaki przekracza limit `stem*`, albo szeroki pień innego kraju (`dominik*` vs `dominikan*`) daje dwa trafienia i niejednoznaczność | `_COUNTRY_DATA` w `country_gazetteer.py`: dopisz wariant i zawężaj pień drugiego kraju do zamkniętej listy form; sprawdź `canonical_country_name()` dla mianownika i przypadków zależnych (E047, T32). Pełna nazwa „Republika Federalna Niemiec” (dok. #11326) obsłużona wariantami `republik* federaln* niemiec*`, `federaln* republik* niemiec*` i `republice federaln* niemiec*` (stem `republik*` nie łapie celownika) w `country_gazetteer.py` (E094). |
| „Federacji Rosyjskiej”, odmiany Kaliningradu i „Europy Północnej” pozostają osobnymi lub błędnie geokodowanymi miejscami | Brak pełnej nazwy kraju, zamkniętych form miasta i makroregionu w gazetteerach | Dodano `federacj* rosyjsk*` (bez podwójnego zliczania), zamknięte formy Kaliningradu bez przymiotników oraz Europę Północną z centroidem; testy regresyjne zdań z dok. #11321, rozdz. 2 (PR #TBD) |
| Etnonim oznaczony jako miejsce, np. „Izraelczyków” / „Amerykanów”, odrzucany jako `not_place` | Odmieniona nazwa mieszkańców powinna liczyć się jako metonimiczna wzmianka kraju | `demonym_patterns` w `backend/library/ner_normalization_rules.json` mapuje ją na kraj przed weryfikacją miejsc; rozszerzaj tę listę wyłącznie o rdzeń i zamknięty zestaw końcówek (liczba pojedyncza/mnoga, obie płcie, wszystkie przypadki), nigdy otwarte `.*` ani `\w*`. Dopasowanie pełnej formy po `unidecode().casefold()`; „Polkowice” nie może pasować do „Polka”. Testuj sam matcher oraz scalanie liczników i wariantów w `ner_client`; zachowaj filtry POS/małej litery i dokładną listę `demonyms`. Etnonim kontynentalny nie oznacza kraju: zamknięta lista `non_place_demonym_patterns` obejmuje wyłącznie rodzinę „Europejczyk”/„Europejka” i odrzuca ją dla `PLACE_TYPES` przed normalizacją kraju; „Europa” pozostaje miejscem (T16, E029) |
| Kraj ma tylko krótką formę („Stany”, „w Stanach”), pełnej nazwy („Stany Zjednoczone”) brak, mimo że spaCy ją znajduje | Reguła `ner_exclusions` na etnonim („Amerykanin”) pasowała do lematu włączonego do grupy kraju przez `demonym_patterns` i kasowała całą grupę | Naprawione w `refresh_document_entities`: wykluczenie pasujące wyłącznie przez wzmianki etnonimowe (`country_mentions` z `aggregate_entities_detailed`) usuwa tylko te wzmianki; nazwa kraju i warianty niebędące etnonimami nadal kasują grupę (T32, E047). Sprawdź najpierw `ner_exclusions` na etnonimy i `document_relationship_removals` |
| Osobne miejsce „Stany” („w Stanach”) obok „Stany Zjednoczone” w tym samym dokumencie | Gazetteer krajów zna tylko `stan* zjednoczon*` / `usa`, a geokoder dla gołego „Stany” zostawia propozycję `resolved=false`, więc krótka forma jest osobnym miejscem | `entity_service._apply_bare_stany()` (E075, T48): scala grupę miejsca złożoną wyłącznie z form Stany/Stanów/Stanom/Stanami/Stanach (wielką literą) z istniejącą grupą „Stany Zjednoczone”; bez pełnej nazwy w dokumencie i dla `orgName` celowo nic. Stare dane: odświeżenie NER |
| Generyczna nazwa „Huty” / „Huti” / „Huta” / „Południe” ma propozycję geokodera, ale status `needs_review` | Cała nazwa lub wariant pasuje do `generic_place_names`; trafienie geokodera nie dowodzi znaczenia wzmianki | W panelu sprawdź pełną propozycję i wybierz „Zatwierdź tę lokalizację” (`POST /website_entities/<id>/confirm_place`); odrzucenie przez istniejące DELETE. Liczba wzmianek i LLM nie zdejmują blokady. Rekonsyliacja starych tagów: `imports/reconcile_generic_place_tags.py`, domyślnie dry-run |
| `geocode_cache.resolved=false`, `entity_text` wygląda jak dwa zlepione zdania (brak przecinka/kropki w źródle) | NER połączył miejsce z sąsiednią wzmianką kraju w jeden span | Już obsługiwane przez `country_gazetteer.strip_country_edge()` + `place_verification._retry_after_stripping_country()` (PR #535) — sprawdź, czy backend na NAS ma tę wersję kodu (`git log -1 -- backend/library/place_verification.py`), a nie że trzeba pisać nową regułę. Ucięte „Arabię/Arabii” przed „Saudyjsk*” rozszerza `ner_client.py` na podstawie offsetów w bieżącym oknie, przed kanonikalizacją kraju (E026). |
| Nazwa wieloczłonowa rozbita na dwa miejsca („Saksonii Anhalt” → „Saksonia” i „Anhalt”) albo ucięta przed myślnikiem („Saksonii-Anhalt” → „Saksonia”) | spaCy zgłasza człony osobno lub gubi człon po myślniku; sam wpis w gazetteerze nie scala spanów | `ner_client._extend_multiword_city_spans()` (E096): wieloczłonowa nazwa z `city_gazetteer` (seed lub baza, do 5 słów, spacja/NBSP/myślnik) obejmująca span miejsca staje się jedną encją i przejmuje spany w środku. Wystarczy wpis `kind=city` (`POST /ner_gazetteer`, np. `sakson* anhalt*`) i odświeżenie NER |
| „Lwowo” lub „Sztokholmie” bez punktu (dok. #11423) | Geokoder nie rozwiązał formy z NER, choć model rozpoznał miasto | `place_verification.py` próbuje zaproponowanej nazwy przy wysokiej pewności i zgodności z formą tekstową. Wynik geokodera musi nazywać to samo miejsce. Dopiero wtedy działa zwykłe scalanie i ocena istotności. |
| „Szwedy” z tekstowego „Szwedów” (dok. #11423) | Brak odmiany etnonimu skierował wzmianki do geokodera | Zamknięte formy w `demonym_patterns` łączą etnonim ze Szwecją. Miejscowość „Szwedy” zachowuje własną nazwę. |
| `entity_text` to rzadka odmiana obcojęzycznego miasta/cieśniny/zatoki, geokoder nie widzi w niej mianownika | spaCy nie zlemmatyzowało nazwy, brak wpisu w gazetteerze | Miasto/stan: dopisz wpis `kind=city` przez `POST /ner_gazetteer` (klucz `service`, **bez deployu**, [ADR-029](../adr/adr-029-ner-gazetteer-db-backed.md); wzorce `stem*`, np. `{"kind":"city","name_pl":"Luizjana","patterns":["luizjan*","luisian*"],"source_document_id":10872}`, działa po ≤60 s). Morza/cieśniny/zatoki/kanały nadal w `library/geo_feature_gazetteer.py` (kod + PR). Wpis w dzienniku przypadków nadal wymagany (E031). |
| `geocode_cache.raw` pokazuje trafienie w zupełnie inne miejsce, albo `resolved=false` mimo poprawnej polskiej pisowni | LocationIQ/OSM indeksuje miejsce pod inną transliteracją (patrz `library/geocode_aliases.py` — case Al-Faszir/El Fasher, Kaliningrad → Królewiec (doc #10872)) | Zweryfikuj ręcznie `geocode()`/`is_plausible_match()` (patrz docstring modułu — próg 0.75) i dopisz alias przez `POST /ner_gazetteer` (`kind=geocode_alias`, `name_pl`, `geocode_alias`, ADR-029). Seed w `library/geocode_aliases.py` ma pierwszeństwo. Zapis aliasu automatycznie usuwa ujemne wiersze cache tej nazwy. Następnie odśwież NER dokumentu (`POST /document/<id>/reopen_editing` + `POST /website_entities`). Ta operacja usuwa chunki i embeddingi, więc wymaga zgody. |
| Region (np. „Darfuru”) znika z części wzmianek, choć jest na liście regionów | spaCy typuje dopełniacz jako `persName`, lista regionów była sprawdzana tylko dla typów miejsc, a rejestr osób pomija jednowyrazową „osobę” (E109) | `ner_client.aggregate_entities_detailed()`: `persName` w całości pasujący do `geopolitical_region_gazetteer` staje się `placeName` (`orgName` bez zmian). `ner_gazetteer` `place_mention` tego nie naprawi: pomija formy już zgłoszone przez spaCy. Stare dane: odświeżenie NER |
| „Donbas” występuje jako miejsce i organizacja w tym samym dokumencie (#11342) | spaCy przypisuje różne typy tej samej nazwie regionu. W cache geokodera była również odrzucona propozycja budynku w Czechach | Zamknięte formy w `geopolitical_region_gazetteer.py` i zmiana typu na `placeName` w `ner_client.aggregate_entities_detailed()`; dłuższe nazwy, np. „Batalion Donbas”, zachowują swój typ. Wzbogacanie aktualizuje cache przybliżonym punktem regionu. Stare dane: odświeżenie NER |
| Kraj omawiany tylko przymiotnikiem („norweskiej policji”) bez tagu `kraj-*`, nie ma go wśród kandydatów w `country_detections` | Wpis w `country_gazetteer._COUNTRY_DATA` ma tylko rdzeń rzeczownika (`norweg*`), a przymiotnik ma inny rdzeń (`norwesk-`); mniejsze kraje często nie mają drugiego wzorca | Dopisz wzorzec przymiotnikowy do wpisu kraju (Norwegia: `norwesk*`, dok. #11355, E123); sprawdź `count_country_mentions()` na zdaniu źródłowym. Stare dane: ponowne wykrycie państw |
| Kraj wyraźnie omawiany (dziesiątki wzmianek) bez tagu `kraj-*` | Filtr LLM widział tylko próbkę tekstu | Próg `COUNTRY_AUTO_CONFIRM_MENTIONS = 5` w `article_tagging` potwierdza kraj bez LLM; diagnoza: `GET /document/<id>/country_detections` — licznik, decyzja, pełny prompt i surowa odpowiedź (E054, T36). Stare dane wymagają ponownego wykrycia państw po wdrożeniu. |
| Miejsce geokoduje się poprawnie, ale nie dostaje tagu `miejsce-*` | `NerContextClassification` odrzuciło je jako nie-miejsce (homonim, np. system uzbrojenia "Wisła-Narew-Pilica"), albo LLM (`article_tagging.confirm_places_with_llm`) uznał wzmiankę za nieistotną | Sprawdź `context_excerpt`/`rationale` w `ner_context_classifications`; werdykt `not_place` z wysoką pewnością ustawia też `place_verification_status='rejected'` i `place_review_reason='context_not_place'` na encji (także bez rozwiązanego geokodowania), z wyjątkiem `confirmed`/`source='manual'`. Jeśli klasyfikacja jest błędna, to bug w `library/place_context_classifier.py`, nie w geokodowaniu. **Brak wiersza dla encji w `ner_context_classifications`** i wpis „Contextual place verification failed for document <id>; retaining batch” w logach `lenie-worker` = ucięta odpowiedź paczki; od E042 paczka ma 8 kandydatów i przy błędzie JSON jest dzielona na połowy (`_classify_with_split()`), więc to stare dane z przebiegu sprzed wdrożenia — odśwież NER dokumentu. Nazwa miejsca użyta we frazeologizmie/eufemizmie („odsyła do Jerozolimy” = zabija) dostaje `not_place` z reguły w prompcie |
| „Zachód/Zachodzie” pisane wielką literą oznaczone jako miejsce | Klasyfikator kontekstu myli blok polityczno-kulturowy z kierunkiem geograficznym | Prompt w `library/place_context_classifier.py` klasyfikuje blok jako `organization`; aliasy organizacji „Państwa Zachodu” (org 106) rozwiązują wzmiankę w rejestrze. Aliasy i kraje bloku są danymi rejestru organizacji, nie listą w kodzie; kierunek i fragment nazwy „Polskie Siły Zbrojne na Zachodzie” pozostają `not_place` |
| Nazwa telewizji/gazety/agencji rozpoznana jako `geogName`, `not_place`, brak `orgName` | Prompt klasyfikatora kontekstu traktował media jako `not_place` | `organization` w `place_context_classifier._SYSTEM_PROMPT` obejmuje media; stare dane: `POST /website_entities` albo `POST /website_entities/<id>/to_organization` |
| Ten sam realny obiekt widoczny dwa razy pod różną pisownią/typem (`geogName` vs `placeName`) | `_canonicalize_and_merge_places()` nie scaliło — geokoder zwrócił różne `display_name` dla obu wariantów | Sprawdź `canonical_place_name()` w `library/locationiq_client.py`; zwykle wystarczy, że oba wiersze mają ten sam `geocode_id` |
| Miejsce faktycznie nie istnieje w LocationIQ (nie tylko po polsku) | Limit danych geokodera, nie bug; `library/locationiq_client.py` rozróżnia brak trafienia od awarii | Zostaw jako `verified=false`; nie twórz reguły na siłę |
| duże znane miasto (Kraków, Łódź) `resolved=false`, `raw=null` w `geocode_cache` | awaria chwilowa geokodera zapisana jako brak trafienia (do tej poprawki) | kod nie cache'uje awarii; stary wpis napraw ponownym geokodowaniem (`imports/regeocode_negative_cache.py`) |
| Brak drugiego morza w „Morza Bałtyckiego i Czarnego” | Wspólny rzeczownik, gazetteer wymaga pełnej nazwy | `coordinated_geo_features.py` (E086): dalsze przymiotniki zweryfikowane gazetteerem trafiają do `scoped_mentions` z cytatem. Nigdy nie dopisuj „Czarnego” do wariantów ani aliasów. Odśwież NER; sprawdź licznik i `chapter_variants`, decyzje użytkownika oraz wykluczenia pełnej nazwy. |
| Morze w transkrypcji jest fałszywą osobą („na morzu Kaspińskim” → `persName` „Kaspiński”), brak encji miejsca | spaCy nie obejmuje spanem „morzu” pisanego małą literą i bierze sam przymiotnik za nazwisko (przy poprawnym „Kaspijskim” daje `ADJ`, który odrzuca filtr POS); gazetteer mórz działa tylko na całej frazie w spanie miejsca | `POST /ner_gazetteer` `kind=place_mention` (`morz* kaspijsk*`, `morz* kaspinsk*`; bez deployu) + `ner_exclusions` `persName` w zakresie autora; wariant STT dla spanu „Morzu Kaspińskim” w `geo_feature_gazetteer.py` (E076) |
| Region lub miejsce w transkrypcji STT w ogóle nie ma encji („zaporoże” małą literą, „Hersońszczyzna”), `document_entities` puste | spaCy nie oznacza słowa (tag VERB/NOUN bez encji); małą literą odrzuca je też filtr `surface[0].islower()` w `ner_client.py` | `POST /ner_gazetteer` `kind=place_mention` (zamknięta lista form, np. `zaporoze`, `zaporozu`; nie `zaporoz*`, bo łapie „zaporożec”) + `kind=geocode_alias`, gdy geokoder nie zna polskiej nazwy (doc #11278). Jeśli dodajesz tylko `place_mention` i potrzebujesz ponowić geokodowanie nazwy z ujemnym wpisem w `geocode_cache`, usuń ten wpis ręcznie po uzyskaniu zgody (klucze obce mają `ON DELETE SET NULL`). Dodanie aliasu usuwa ujemny wpis automatycznie. Odśwież NER dokumentu zgodnie z procedurą powyżej. |
| Etap `verify_places` kończy się `needs_intervention`, błąd `UniqueViolation` na `(document_id, entity_type, entity_text)` | Zmiana nazwy na kanoniczną kolidowała z innym żywym wierszem dokumentu, który sam zmieniał nazwę w tym samym przebiegu („Kijowa” → „Kijów”, gdy „Kijów” → „Kijow”, doc #11278) | Naprawione w `place_verification._canonicalize_and_merge_places()`: zmiany nazw po scaleniach i `flush`, kolizja z dowolnym żywym wierszem (także kandydatem innej grupy) scala wiersz zamiast go przemianowywać; test `TestCanonicalizeAndMergePlaces` |

### Osoby (`persName`)

Jeżeli osoba jest widoczna w NER, a brakuje jej w źródłach rozdziału, sprawdź
`GET /document/<id>/information_sources?include_rejected=1` oraz cytat zapisany
w powiązaniu. `information_provenance.extract_ner_cited_people()` wykrywa
pełną nazwę osoby w pozycji podmiotu przed bezpośrednim przypisaniem wypowiedzi
(np. „Rob Magowan powiedział stacji Sky News: …”, dok. #11346). Zapisuje
`source_type=person`, `role=cited` i dosłowny fragment. Odświeżenie NER
wykonuje tę regułę bez modelu i zachowuje zatwierdzone i odrzucone powiązania.
Sekcja „Źródła cytowane” na `/ner/:id` obejmuje organizacje, osoby i inne
źródła z rolą `cited` we wspólnej liście i liczniku rozdziału. Zapisany
fragment wskazuje rozdział. Starsze powiązanie organizacji bez cytatu korzysta
z przypisania encji do rozdziału. Przy diagnozie porównaj wpisy z API z
widoczną listą i jej licznikiem. Samo wystąpienie nazwiska w artykule nie
tworzy źródła.

Pipeline: `library/person_registry.py` (kaskada: alias/canoniczne dopasowanie
→ Wikidata + `article_tagging.confirm_person_with_llm` → filtr
jednowyrazowych wzmianek bez trafienia w Wikidata → fuzzy pg_trgm →
`manual_review`).

```sql
SELECT dp.id, dp.raw_mention, dp.confidence, p.canonical_name, p.wikidata_qid
FROM document_persons dp JOIN persons p ON p.id = dp.person_id
WHERE dp.document_id = :doc_id AND dp.raw_mention ILIKE '%fragment%';

SELECT * FROM persons WHERE canonical_name ILIKE '%fragment%';
SELECT * FROM person_aliases WHERE alias ILIKE '%fragment%';
```

| Objaw | Przyczyna | Gdzie naprawić |
|---|---|---|
| Dwie osoby w jednym wariancie („Putinem Gierasimow”, „Putina Zełenski”) | spaCy skleja dopełnienie i podmiot bez przecinka. W #11342 przypisało obu członom narzędnik | `ner_client._split_glued_person_spans()` (E106): wymaga zgodnego rodzaju, samodzielnych wzmianek obu członów i `tokens` z `ner_service`. Przy dwóch zgodnych przypadkach zależnych i liczbie pojedynczej przyjmuje drugi człon jako podmiot tylko wtedy, gdy jest nieodmieniony i pojawia się samodzielnie w mianowniku, a lemat pierwszego członu występuje jako nazwisko w pełnej nazwie osoby w tym dokumencie |
| „agencji Saba Al-Wadżli” jako jedna osoba (dok. #11342) | spaCy skleja nazwę medium i nazwisko w jeden `persName` | `ner_client._split_glued_person_spans()` (E121) rozdziela dwuwyrazowy span na `orgName` i `persName`, gdy poprzedza go wskaźnik medium z zamkniętej listy, pierwszy człon zaczyna się wielką literą, tokeny i offsety są zgodne, a nazwisko występuje samodzielnie w dokumencie |
| „Władimirem Putinem Koreańczycy” jako jedna osoba | spaCy obejmuje podmiot w liczbie mnogiej tym samym spanem co imię i nazwisko w przypadku zależnym | `ner_client._split_glued_person_spans()` sprawdza zgodną odmianę dwóch pierwszych tokenów i ostatni token z zamkniętej listy etnonimów w mianowniku liczby mnogiej. Zachowuje powierzchnię i lemat imienia z nazwiskiem. Dotychczasowy podział dwóch osób dalej wymaga potwierdzenia w innych wzmiankach. |
| „Ujgurowie” jako osoba albo brak wzmianki | spaCy typuje samodzielny etnonim jako nazwisko lub go pomija | `library/ethnic_groups.py` rozpoznaje pełne formy z zamkniętego słownika, zastępuje błędne samodzielne spany i dodaje brakujące jako `ethnicGroup`. Panel pokazuje grupy etniczne. Filtr „Grupa etniczna” w wyszukiwaniu zaawansowanym korzysta z zapisanych encji i normalizuje znaną odmianę zapytania. Starsze dokumenty wymagają odświeżenia NER. |
| Samo nazwisko („Sigmunda”) trafia do obcej osoby z Wikidata, choć w dokumencie jest już ta osoba pod inną pisownią | Nazwisko porównywano tylko z `canonical_name`; po zmianie nazwy na poprawną pisownię forma z transkrypcji została wieloczłonowym aliasem, który wymagał identyczności | `person_registry._matches_person_names()` (E098): aliasy z 2+ słowami dopasowują nazwisko i odmiany jak nazwa kanoniczna. Błędny link usuń przez `PATCH /document_persons/<id>` `{"action":"reject"}` przed odświeżeniem NER |
| Przekręcone STT nazwisko obcej osoby wspomnianej w doniesieniu prasowym („Jean-Piera Muteby”, prawnik „Mainażen”, dok. #11342, E122) | Transkrypcja zapisuje nazwisko fonetycznie; pisownia nie wynika z samego tekstu, a rejestr zapamiętuje to, co dostanie | Zanim nadasz `canonical_name`, znajdź artykuł, który autor cytuje (`firecrawl_search` z `includeDomains`, np. `rfi.fr`, zapytanie po francusku/angielsku z datą i tematem), i weź pisownię z niego (tu: Jean-Pierre Muteba, Bernard Maingain). Potem `PATCH /persons/<id>` (stara nazwa zostaje aliasem) albo `POST /website_entities/<id>/real_name`; osoby tego samego dokumentu o tej samej roli: `POST /document/<id>/persons/merge`. Zapisana pisownia z błędem trafia do rejestru globalnie, więc nie zgaduj. |
| Przekręcone STT nazwisko ("John Tun") podpięte do innej, nieżyjącej osoby z Wikidata (Hammerton) | Dopasowanie samego imienia wystarczało, a LLM nie dostawał daty dokumentu ani lat życia kandydata | PR #1147: `person_registry.label_matches_mention()` wymaga ostatniego tokenu przy wieloczłonowej wzmiance; `wikidata_client.search_persons()` pobiera P569/P570 w tym samym żądaniu, a `article_tagging.confirm_person_with_llm()` dostaje lata życia i datę dokumentu jako miękki kontekst historyczny, bez twardego filtra zmarłych. |
| „Kosiniak-Kamysz” rozbity na dwie osoby, „Kosiniak” powiązany z Bronisławą Kosiniak (doc #11326, E089) | spaCy zwraca dwa sąsiednie spany `persName`, choć odmienione nazwisko występuje jako jeden span | `ner_client._join_hyphenated_person_spans()` łączy wyłącznie spany rozdzielone pojedynczym `-` bez spacji, potwierdzone pojedynczym surowym spanem w dowolnym oknie dokumentu (bez różnic wielkości liter i diakrytyków, do 3 dodatkowych liter odmiany na człon). Bez potwierdzenia „Trump-Putin” pozostaje dwiema osobami. |
| „Czajkowskiego” / „Dostojewskiego” bez osoby (doc #11321) | Odmienione nazwisko nie daje właściwego kandydata, a znana osoba może wypaść poza wyniki według trafności | `person_registry.py`: tylko jednowyrazowe męskie formy z zamkniętej listy `-skiego/-skiemu/-skim`, `-ckiego/-ckiemu/-ckim`, `-dzkiego/-dzkiemu/-dzkim` przechodzą na mianownik dla wyszukiwania i filtrów nazwiska. LLM, alias, `raw_mention` i tekst encji zachowują oryginał. `wikidata_client.py`: wyniki trafności uzupełnia `incoming_links_desc`, deduplikacja QID, jedno zapytanie o encje; awaria jednego wyszukiwania zachowuje drugie. Testy: `test_person_adjectival_surnames.py`, `test_wikidata_person_search_merge.py`. |
| Kraj w dopełniaczu + nazwisko („prezydent Salvadoru Bukele”) rozpoznany jako osobna osoba | spaCy skleja kraj i nazwisko w jeden `persName`, a lemat całej frazy tworzy osobną grupę (E053, T1) | `country_gazetteer.strip_leading_oblique_country()` i `ner_client.aggregate_entities_detailed()` odcinają kraj w formie nie-mianownikowej tylko przy potwierdzeniu reszty samodzielną wzmianką osoby; pełny surface zostaje w `variants`, bez osobnej wzmianki kraju. Pisownia przez „v” jest tylko w prywatnej liście `strip_leading_oblique_country()`; publiczny gazetteer pozostaje bez zmian, ponieważ `entity_sense_classifier.candidate_country()` oddaje dokładne trafienia gazetteera innej ścieżce. Dane starego dokumentu: `POST /document/<id>/persons/merge` (encja z krajem → samodzielna encja nazwiska) |
| Encja w ogóle nie trafiła do `document_persons` | Filtr jednowyrazowych wzmianek bez trafienia w Wikidata (`person_registry.py`) potraktował ją jako szum | Sprawdź czy to faktycznie osoba; jeśli tak, ale mało znana/lokalna — to oczekiwane, wpis i tak trafi do rejestru bez QID przy kolejnym wystąpieniu z pełniejszym kontekstem |
| `confidence='manual_review'`, ktoś inny niż powinien | LLM (`confirm_person_with_llm`) źle rozstrzygnął ujednoznacznienie (kilku kandydatów w Wikidata o tym samym nazwisku) | To do ręcznej decyzji w `GET/PATCH /persons_review`, nie automatyczna reguła |
| Ta sama osoba pod dwiema pisowniami/odmianami jako różne wpisy w `persons` | Brak aliasu łączącego formy | `POST /persons/<id>/aliases`, albo `merge_review_link()` jeśli to już przeszło przez `manual_review` |
| Znane nazwisko („Meloni”) widoczne jako `placeName` (często odrzucone `context_not_place`), osoby brak lub bez linku | spaCy typuje to samo słowo raz jako osobę, raz jako miejsce; reguła `_drop_persons_named_like_places()` wybierała miejsce przy remisie (E074, T47) | `entity_service._fold_places_into_registry_surnames()`: pisownia będąca ostatnim członem wieloczłonowej nazwy osoby z `wikidata_qid` wygrywa jako osoba (nie dla nazw z gazetteerów); stare dane: odświeżenie NER, błędną pisownię STT najpierw popraw (`transcript_corrections` / glosariusz) |
| Dopełniacz obcego nazwiska („Haftara” obok „Haftar”) jako osobna osoba | spaCy oznacza formę jako mianownik i nie zmienia lematu (E077, T50) | `ner_client.aggregate_entities_detailed()` włącza jednowyrazową grupę „X+a” w „X” tylko, gdy w tej samej partii jest gołe „X” i forma „X+owi”/„X+em”, rdzeń ma ≥4 litery i kończy się spółgłoską, a żadna wzmianka nie ma `Gender=Fem`; formy wieloczłonowe poza zakresem |
| Bez linku zostaje samo nazwisko, gdy w dokumencie są dwie osoby o tym nazwisku (ojciec i syn) | `find_document_person()` / `person_link_for_mention()` celowo nie zgadują; alias na osobie tego nie rozstrzyga. Błędny wpis rejestru w formie zależnej („Halify Haftara”) dodaje kolejnego kandydata i łapie następne dokumenty przez alias | Dane: `POST /document/<id>/persons/merge` do właściwej osoby po sprawdzeniu zdań, błędne wpisy rejestru przez `PATCH /document_persons/<link_id>` (`merge`). Automatyzacja wyboru jest odłożona: [ADR-040](../adr/adr-040-bare-surname-disambiguation-among-document-persons.md) (Proposed) |
| Nazwa osoby kończy się kropką ze zdania („Abdullah Hamida DBEba.”), często przekręcona przez STT | spaCy włącza kropkę do spanu (E078) | Kropkę usuwa `ner_client._strip_person_final_period()` (inicjały i „Jr.”/„Sr.” zostają); przekręcone nazwisko: `PATCH /persons/<id>` i alias w `POST /ner_channel_glossary`. Nazwę kanoniczną glosariusza sprawdź w spaCy (z „ad-Dubajba” ucina span do „Abd al-Hamid”) i nadaj osobie tę samą pisownię, inaczej chip nie złapie istniejącego linku |
| Nazwa kraju zapisana przez STT jak imię („Salvador” zamiast Salwador) jest `persName` | spaCy typuje jednowyrazowe słowo jako osobę, rejestr osób pomija samo imię, gazetteer krajów nie zna pisowni z „v” (E048, T33) | `entity_sense_classifier.apply_country_sense()` (Basal → OpenRouter decisions → LLM, tylko kandydaci bliscy dokładnie jednemu krajowi); ręcznie: `POST /website_entities/<id>/to_place` z `text` = poprawna nazwa; dla całego kanału alias w glosariuszu (`POST /ner_channel_glossary`) |
| Błąd STT w samej frazie źródłowej (np. doc #10872: "pięto Achillesa" zamiast "pięta Achillesa") | Błąd pisowni lub odmiany w transkrypcji; to poprawka tekstu, nie encji | `POST /transcript_corrections` — literalna zamiana całej frazy (opcjonalnie `scope=author`); podgląd i backfill jednego dokumentu: `POST /transcript_corrections/apply` (domyślnie `dry_run`). `ner_exclusions` służy do fałszywie pozytywnej encji, nie do naprawy tekstu źródłowego |
| Miejsce o nazwie zaczynającej się od imienia („Karolina Północna / Południowa”, stany USA) rozpoznane jako `persName` z lematem w rodzaju męskim; w rejestrze osób powstają fałszywe wpisy `manual_review` | spaCy bierze „Karolinę” za imię (E046). Relabel w `ner_client.aggregate_entities_detailed` obejmuje teraz `persName` i `orgName`, gdy cała fraza pasuje do `city_gazetteer` | Dopisz nazwę do `city_gazetteer._CITY_DATA` (kod, test z cytatem zdania) albo `POST /ner_gazetteer` `kind=city`; stary rekord napraw `POST /website_entities/<id>/to_place`, a osieroconą osobę usuń z rejestru. Nie dopisuj stanów „na zapas” |
| Coś ewidentnie nie-osobowego rozpoznane jako `persName` (artefakt STT, homograf) | Fałszywy pozytyw spaCy | `POST /ner_exclusions` (`entity_type='persName'`, ew. `scope='author'` dla artefaktów jednego kanału/podcastu) |
| Nazwa produktu/usługi/systemu (np. „Starshielda” — wojskowa wersja Starlinka) rozpoznana jako `persName` | spaCy nie ma typu „produkt”, obca nazwa w odmianie wygląda jak osoba (E040) | `POST /ner_exclusions` dla wszystkich form (`Starshield`, `Starshielda`), a nazwę, jeśli jest ważna dla tekstu, dodaj ręcznie jako „🛰️ Produkt / system” z menu zaznaczenia na `/ner/:id` (`productName`, `POST /document/<id>/entities/add_mention`) |
| Uzbrojenie („samolotów bojowych Rafale”, „systemy Patriot”) bez encji albo jako osoba / organizacja / miejsce | spaCy nie ma typu „produkt”; rejestr produktów zna tylko swoje nazwy (E134) | `library/named_weapon_detector.py` wykrywa nazwę po rzeczowniku wskazującym i zachowuje całą frazę jako wariant; nazwa użyta bez wskaźnika wymaga wpisu w rejestrze (`POST /products`). Stare dane: odświeżenie NER |
| Obce imię i nazwisko („Xi Jinpingiem”) w ogóle nie jest encją albo jest nią tylko drugi człon | spaCy bierze „Xi” za przymiotnik (E100) | Zamknięta lista form w `library/person_mention_gazetteer.py` (dopisuj tylko z cytatem zdania i testem) |
| „Abd al-Fattah as-Sisi” rozpoznane osobno jako „Abd al-” i „Sisi” (#11342, E113) | spaCy pomija środek pełnej nazwy, a do rejestru trafiają dwa fragmenty | `person_mention_gazetteer.restore_sisi_mentions()` odtwarza pełną nazwę w oknie NER przed agregacją. Zastępuje fragmenty w granicach dopasowania i zachowuje samodzielne wzmianki. Stare dane: odświeżenie NER |
| Portal lub agencja („Axios”) jako `persName`, znika po klasyfikatorze, brak w źródłach | spaCy typuje nazwę medium jako osobę (E101) | `POST /ner_corrections` (persName → orgName); jeśli brakuje samego źródła, uzupełnij wzorzec w `information_provenance.extract_ner_cited_sources()` |
| Wielowyrazowy tytuł prasowy („De Volkskrant”) jako osoba ze znakiem „?” | Weryfikacja LLM osób obejmuje tylko jednowyrazowych kandydatów (E114) | Przed weryfikacją osób `explicit_media_candidates()` rozpoznaje dokładny wielowyrazowy tytuł w cudzysłowie po „dziennik”, „gazeta” lub „agencja”. Grupa trafia do organizacji. Zatwierdzona korekta dokładnej nazwy obejmuje też wzmianki bez tego kontekstu. |
| Brak scalania osób i innych skutków wzbogacania („Patel” obok „Kash Patel”) | Zadanie `entity_enrichment` czeka w kolejce, bo worker odracza claim (E103) | Zanim zaczniesz szukać błędu NER, sprawdź `SELECT status, count(*) FROM jobs ...` i logi workera („job claim deferred reason=…”) |

### Organizacje (`orgName`)

Pipeline: `library/organization_registry.py` — celowo prostszy niż osoby:
tylko dopasowanie dokładne (alias/kanoniczna nazwa), bez Wikidata/LLM, bez
fuzzy auto-merge (`docs/adr/adr-038-organization-registry-global-aliases.md`).

Gdy encja jest rozpoznana poprawnie, a brakuje tylko danych w rejestrze
(duplikat pod innym przekładem, opis, aliasy, typ, kraje, linki), przejdź do
[`/lenie-organization-enrich`](../../.agents/skills/lenie-organization-enrich/SKILL.md).
Po naprawie rozpoznawania organizacji zaproponuj jego uruchomienie.

```sql
SELECT do_.id, do_.confidence, o.canonical_name
FROM document_organizations do_ JOIN organizations o ON o.id = do_.organization_id
WHERE do_.document_id = :doc_id;

SELECT * FROM organizations WHERE canonical_name ILIKE '%fragment%';
SELECT * FROM organization_aliases WHERE alias ILIKE '%fragment%';
SELECT * FROM organization_ambiguous_aliases WHERE alias ILIKE '%fragment%';
```

| Objaw | Przyczyna | Gdzie naprawić |
|---|---|---|
| Pospolita nazwa instytucji „dwór królewski” nie trafia do `orgName` (dok. #11355, E124) | spaCy widzi rzeczownik i przymiotnik bez encji. Agregacja odrzuciłaby też wariant zaczynający się małą literą | `country_institutions.py` wykrywa odmiany frazy jako instytucję `royal_court`, np. „Dwór królewski (Norwegia)”. Kraj wynika ze wzmianki lub z wcześniejszej wzmianki w rozdziale, a w dokumentach publicznych może go ustalić kontekstowy LLM. Stare dane wymagają odświeżenia NER. Zmiana nazwy organizacji 2949 i usunięcie jej nieaktualnego globalnego aliasu „Dwór królewski” to osobne naprawy danych |
| „Rodzina królewska” i „dwór królewski” w tym samym dokumencie (E127) | Rodzina oznacza grupę osób, a dwór instytucję | `country_institutions.py` wykrywa je jako dwie osobne instytucje krajowe (`royal_family`, `royal_court`). |
| Sam tytuł („sama księżna”, „król”) nieprzypisany do osoby z dokumentu (#11355, E130) | NER rozpoznaje nazwy, nie rzeczowniki pospolite | `person_title_mentions.py` przypisuje tytuł na podstawie kontekstu do `scoped_mentions`; nie dodawaj tytułu jako aliasu osoby. |
| Osoba („Gidi Eisencot”, dok. #11316) rozpoznana jako organizacja i utrwalona pustym wpisem rejestru | Błąd spaCy/STT; sam wpis rejestru nie potwierdza typu | `org_person_classifier.py`: dwa przebiegi person/high (model `NER_ORG_PERSON_MODEL`, domyślnie gemma-4-31b przez OpenRouter, tylko publiczne typy dokumentów) przenoszą grupę do `persName` przed rozwiązywaniem organizacji; wpis z typem/opisem i decyzje ręczne mają pierwszeństwo. Stare dane: odświeżenie NER |
| Zagraniczna nazwa medium „The New Arab” znika lub nie jest źródłem (dok. #11299, E079) | Korzeń „The” ma POS=X; brak atrybucji po wtrąceniach; czasowe „za czasów” fałszywie przypisuje źródło | `ner_client.aggregate_entities_detailed()` przepuszcza X tylko dla `orgName` zaczynającego się dokładnie od „The” z co najmniej jednym dalszym słowem, każde z wielkiej litery; `extract_ner_cited_sources()` rozpoznaje „nazwa, [maks. dwa wtrącenia po 40 znaków,] powołując się na”; `SOURCE_PREFIX` zachowuje „za agencją X” / „za X”, wykluczając „za czasów/czasu/czasy” |
| Huti jako źródło po „LM News poinformował”, odrzucone źródło wraca po odświeżeniu (dok. #11299, E080) | Prefiks obejmował nazwy po czasowniku kończącym atrybucję; odświeżenia usuwały `rejected` | `information_provenance` sprawdza każdy sygnał prefiksu i czasowniki między jego końcem a wzmianką; trzy odświeżenia zachowują `approved` i `rejected`, nie duplikują pary źródło–rola, także wydawcy; pominięte linki nie trafiają do zwracanej listy `sources` |
| „Za operację obwiniono … Centrum 16” nadaje oskarżonej organizacji rolę źródła (dok. #11346, E116) | `za` pasuje do prefiksu cytowania, a `obwiniono` otwiera część zdania z obiektem zarzutu | `SOURCE_ATTRIBUTION_END` w `information_provenance.py` kończy atrybucję przed `obwiniono`. Odświeżenie NER przelicza automatyczne powiązania i zachowuje encję organizacji. |
| „Policji Myśli” jako organizacja (dok. #11423) | Werdykt `phrase` był tylko w audycie | Zgodne werdykty `phrase/high` z dwóch przebiegów usuwają grupę przed rozwiązywaniem w rejestrze. Wpisy ręczne i zatwierdzone pozostają chronione. |
| Skrót lub tłumaczenie w nawiasie powtarza organizację (dok. #11423) | Rejestr rozwiązuje nazwy osobno | `org_parenthetical_names.py` rozpoznaje jawne pary i zachowuje drugi człon jako wariant lokalny. Jeżeli nazwy wskazują różne wpisy rejestru albo są niejednoznaczne, trafiają do zwykłego rozwiązywania. |
| Organizacja bez kraju mimo wskazówki w zdaniu (dok. #11423) | Tagi krajów dotyczą całego dokumentu | Formularz kraju siedziby pokazuje osobne propozycje z cytatem, np. na podstawie przymiotnika bezpośrednio przy nazwie instytucji. Przypisanie wymaga zapisu przez użytkownika. |
| Rzeczownik pospolity (np. „Aresztowania”, „demokrata”) jest `orgName` i tworzy organizację w rejestrze | Brak weryfikacji kontekstu organizacji, rejestr dopasowuje tylko po aliasie | `org_context_classifier` (tylko podejrzane: jednowyrazowe nie-akronimy, których rejestr nie zna lub są zapisane wyłącznie małą literą — lemat zaczyna się małą literą i żaden wariant wielką); stare dane: `ner_exclusions` + `DELETE /website_entities/<id>` + `DELETE /organizations/<id>` |
| Skrót AI w odmianie zapisany przez STT jako `AIU` jest organizacją | spaCy typuje odmianę jako `orgName`, rejestr tworzy osobną organizację | `ai_abbreviation_forms.normalize_ai_forms` na kopii tekstu przed NER; stare dane: odświeżenie NER dokumentu, osierocona organizacja przez `DELETE /organizations/<id>` |
| Dwie nazwy w jednym spanie, np. „Departamentu Obrony na Departament Wojny” | spaCy skleja opis zmiany nazwy przez „na” | Wąski podział przed agregacją w `ner_client._split_rename_org_spans`: jedno małe „ na ”, wielkie litery obu części i całe krótsze pierwsze słowo jako prefiks dłuższego (min. 6 znaków); T18/E030 |
| Nazwisko doklejone na końcu organizacji, np. „Rady Przywództwa Prezydenckiego Rashad Al-Alimi” (dok. #11342, E120) | spaCy zwraca jeden span `orgName`; w rejestrze powstaje fałszywa organizacja, a osoba nie jest powiązana | `ner_client._split_org_person_tail()`: span `orgName` z ≥4 słowami, wszystkie poza ostatnim wielką literą, którego ostatni wyraz (nie akronim) jest osobną wzmianką `persName` w dokumencie, dzieli się na organizację (nazwa bez dwóch ostatnich słów) i osobę (dwa ostatnie słowa); bez dowodu osobnej wzmianki albo przy niezgodnych offsetach nic się nie zmienia. Stare dane: osobna naprawa wierszy (dokument z embeddingami nie przyjmie `POST /website_entities`) |
| „Urzędu do spraw Imigracji i Ceł” jako trzy encje organizacji (#11342, E117) | spaCy dzieli pełną nazwę ICE na fragmenty | `organization_mention_gazetteer.restore_ice_mentions()` rozpoznaje zamknięte formy pełnej nazwy przed agregacją, zastępuje fragmenty w granicach dopasowania i łączy wzmiankę z grupą ICE. Stare dane: odświeżenie NER |
| Pierwsze wystąpienie nowej organizacji, brak opisu | Oczekiwane — rejestr rośnie z każdym nowym dokumentem | `PATCH /organizations/<id>` żeby dopisać opis, nie bug |
| Ten sam skrót oznacza różne organizacje w różnych dokumentach (np. "SAF") | Skrót niejednoznaczny kontekstowo | `organization_ambiguous_aliases` + `select_ambiguous_alias_candidate_with_llm()` — sprawdź czy skrót ma tam wpis, jeśli nie, to feature do dodania, nie fix |
| Kraj rozpoznany jako `orgName` zamiast `geogName`/`placeName` (spaCy gubi się na imiesłowach, np. "Zjednoczone Emiraty Arabskie") | `COUNTRY_CHECK_TYPES` w `ner_client.py` powinno to złapać przez `country_gazetteer` — ale do PR #550 (2026-08-23) było znane, świadomie zaakceptowane ograniczenie: jeśli *wszystkie* wzmianki danego kraju w dokumencie spaCy oznaczyło jako `orgName` (ani razu `geogName`/`placeName`), głosowanie etykiet w `aggregate_entities_detailed()` nie miało kandydata do wygrania i zostawiało `orgName` (przypadek doc #9394, "Arabia Saudyjska" — sprawdź `git log -1 -- backend/library/ner_client.py` po tekście "is_country" żeby potwierdzić, że backend na NAS ma tę wersję) | Jeśli backend na NAS **nie ma** PR #550 — to nadal żywy bug, wdróż. Jeśli **ma** PR #550, a mimo to kraj wciąż jest `orgName` — sprawdź najpierw, czy nazwa w ogóle ma wpis w `country_gazetteer.py` (to już inny, osobny bug — brakujący gazetteer, nie fallback głosowania) |
| „Stanom Zjednoczonym Ameryki” (pełna oficjalna nazwa USA) jako osobny `orgName` z własnym wpisem rejestru obok `placeName` „Stany Zjednoczone” (doc #11326, E092) | `canonical_country_name()` dopasowuje całą frazę, a wzorzec USA (`stan* zjednoczon*`) nie obejmował trzeciego słowa „Ameryki”, więc relabel `orgName` → kraj w `aggregate_entities_detailed()` nie zadziałał | `country_gazetteer.py`: wariant `stan* zjednoczon* ameryk*` (bez podwójnego zliczania); test `TestUnitedStatesFullNameRegression`. Stare dane: `POST /website_entities/<id>/to_place` z `text` = „Stany Zjednoczone” + `DELETE /organizations/<id>` osieroconej organizacji |
| Dwie sąsiednie wzmianki zlepione w jeden span `orgName` bez łącznika, np. „NATO Moskwa” (przy łączniku „A na B” działa reguła T18) | spaCy skleja kolejne nazwy własne bez przecinka; granicy nie da się ustalić regułą | W panelu encji menu chipa → „Podziel na kilka organizacji…” (`POST /website_entities/<id>/split_organization`): części przechodzą przez rejestr, decyzja jest audytowana i odtwarzana po odświeżeniu NER (T19, E032) |
| Scalenie organizacji (`POST /organizations/<id>/merge`) kończy się 500 „DB error”, w logu `referenced from table "geo_event_organizations"` | Organizacja jest uczestnikiem wydarzenia z rejestru (FK RESTRICT), a `merge()` nie przepinał tej tabeli | `absorb_organization()` przepina uczestnictwo (duplikaty po wydarzeniu i roli odpadają); podgląd scalenia pokazuje `event_roles_moved`/`event_roles_in_both`. Stare dane przy wdrożeniu bez poprawki: `UPDATE geo_event_organizations SET organization_id=<cel>` przed scaleniem (doc #11326, organizacja 1074 → 1816) |
| Ta sama organizacja w kilku formach przypadków jako osobne wpisy rejestru, a nazwa w dokumencie to dopełniacz/biernik („Unii Afrykańskiej” zamiast „Unia Afrykańska”, dok. #11342, E122) | Wpisy utworzone w jednej partii (ten sam `created_at`) przed obecną preferencją mianownika; alias `ner_observed` kieruje nowe dokumenty na wpis w formie zależnej, a `entity_service` podstawia `canonical_name` z rejestru | To stare dane (Etap 2b), nie bug kodu. `GET /organizations/<id>/merge_preview?target_id=` sprawdza skutki, potem `POST /organizations/<zależna>/merge` `{target_organization_id: <mianownik>}` (formy zależne zostają aliasami); pozostałe wpisy z tą samą wadą (np. „Rady Pokoju i Bezpieczeństwa Unii Afrykańskiej”) przemianuj `PATCH /organizations/<id>` |
| Nazwa medium sklejona z rzeczownikiem jako osobna organizacja i źródło („RFI aktywista” w „Według relacji RFI aktywista mówił…”, dok. #11342, E122) | spaCy obejmuje jednym spanem medium i następujące słowo | `POST /document/<id>/organizations/merge` z `target_entity_id` wiersza medium i `make_global_alias=false` (słowo nie może zostać globalnym aliasem). Powstała organizacja i jej źródło znikają same, gdy nic na nie nie wskazuje |
| Dwie różne pisownie tej samej organizacji jako osobne wpisy | Brak aliasu | `POST /organizations/<id>/aliases`, albo `POST /organizations/<id>/merge` |
| „holenderski wywiad wojskowy MIVD” jako „Wywiad (Holandia)” obok „MIVD” (E114) | Ogólna reguła krajowa obejmowała tylko początek opisu | `country_institutions.fold_mivd_mentions()` zlicza opis ze skrótem jako jedną wzmiankę MIVD. Opis zostaje wariantem lokalnym. Sam „holenderski wywiad” wciąż może tworzyć wpis ogólny. Przy scaleniu starego duplikatu użyj `make_global_alias=false`. |
| „Departament Bezpieczeństwa Krajowego (kraj nieustalony)” i „Departament Sprawiedliwości (kraj nieustalony)” mimo kontekstu USA (#11342, E118) lub pominięta goła „policja” w rozdziale o Norwegii (#11355, E125) | Reguły wymagają określenia kraju przy wzmiance lub, dla nazw własnych, wcześniejszej wzmianki tej samej instytucji z krajem | W dokumentach publicznych `country_institution_context.classify_institution_countries()` ocenia każdą nierozstrzygniętą wzmiankę, w tym do 40 gołych rzeczowników pospolitych na rozdział. Akceptuje tylko `high` dla kraju z rozdziału. Po niejednoznacznej odpowiedzi lub błędzie nazwa własna pozostaje bez powiązania, a rzeczownik pospolity jest pomijany. Potwierdzone wzmianki trafiają do `scoped_mentions` z cytatem, bez globalnych aliasów. |
| Ta sama organizacja jako pełna nazwa i jej skrócona forma w jednym dokumencie | Wielowyrazowy prefiks, także odmieniony, pozostaje osobną grupą NER (doc #11278: Międzynarodowego Trybunału) | `library/org_short_names.py`, bezpośrednio po `merge_compound_org_names`: model `NER_CONTEXT_MODEL` wybiera jedną pełną nazwę na podstawie kontekstu, także przy jednym kandydacie. Scala tylko przy high/medium; none/uncertain, błąd lub low pozostawiają grupy. Bez globalnych aliasów, jednowyrazowe skróty poza zakresem. Test: `test_org_short_names.py` |
| „sojusz” / „Zachodniego Sojuszu Wojskowego” obok NATO (doc #11287) | Opisowe odwołanie pozostaje osobną grupą NER | `library/org_descriptors.py` po `org_short_names`: zamknięta lista form, do 6 wzmianek i 12 organizacji z dokumentu; model scala tylko przy high/medium i wspólnym znaczeniu wszystkich wzmianek. „Sojusz z USA” jako relacja (doc #11142) → none; mieszane znaczenia → uncertain. Warianty zostają do podświetlania, ale nie uruchamiają wykluczeń/korekt ani rozwiązywania i zapisu aliasów w rejestrze. Niepotwierdzony deskryptor nadal podlega `ner_exclusions`. Testy: `test_org_descriptors.py`, `TestOrgDescriptors` w `test_entity_service.py` |
| Gołe „koalicja” po pełnej nazwie (doc #11299, E081) | Globalne wykluczenie usuwa rzeczownik, ale nie powinno usuwać lokalnych odwołań do konkretnej organizacji | `org_bare_heads.py`: tylko rozdział z nazwą jednej kwalifikującej się koalicji; model ocenia osobno wzmianki (true + high/medium). `scoped_mentions` przechowuje formę i cytat, bez aliasu ani zmiany wariantów/licznika w bazie, także dla manualnych wierszy. Odczyt dolicza wzmianki, filtr rozdziału wymaga cytatu; Hiszpania nie dziedziczy koalicji jemeńskiej. Błąd zachowuje poprzednią wartość. Testy: `test_org_bare_heads.py`. |
| „Platforma” jako partia albo zwykły rzeczownik (E082) | Gołe słowo tworzy fałszywą organizację i źródło informacji | `org_ambiguous_words.py`: usuwa gołe grupy przed rejestrem; do 48 wzmianek z wielkiej litery, osobne decyzje JEV (`NER_ORG_SENSE_DECISION_MODEL`) z progiem 0,6. Modele tylko dla `youtube`, `webpage`, `link`, `movie`; fallback `NER_CONTEXT_MODEL` tylko dla tych typów. Wszystkie pozostałe typy: bez wywołań modeli, udany pusty wynik, sprzątanie pustych zachowanych wierszy NER i niezatwierdzonych linków z audytem (manualne wiersze, zatwierdzone linki i inne dowody chronione). Tylko potwierdzona partia dostaje `scoped_mentions`, nigdy alias gołego słowa; wiersz może mieć bazowy licznik 0. Wykluczenia i decyzje recenzenta blokują krok, awaria zachowuje stare dowody, także po przebudowie. Pomiar: JEV 24/25, próg bez fałszywej partii; Bielik 22/25 (2 fałszywe partie), krótkie etykiety 11/25. Pomiar przez kod produkcyjny: JEV 8/8 partii, 0 fałszywych; Bielik 8/8 partii, 3 fałszywe z 13 rzeczowników — prywatne dokumenty wyłączone. Testy: `test_org_ambiguous_words.py`. Zaimplementowane, niewdrożone. |
| Bare Republika missing or classified as a place (doc #11299) | Common noun/lowercase filtered by NER | `library/common_word_media.py`: closed forms, media context gate, per-mention Bielik television/high or medium verdict; excludes longer names and ordinals. Adds document-only `descriptor_variants`, never automatic global aliases. Tests: `test_common_word_media.py`; evaluation: `imports/evaluate_common_word_media.py` |
| Stolica w znaczeniu rządu w narzędniku („między Kijowem i Waszyngtonem”) jako osobne `placeName` obok `orgName` „Kijów” | spaCy nie sprowadza narzędnika do mianownika; mianownik jest organizacją w rejestrze (E041) | `POST /organizations/<id>/aliases` (`alias_kind=inflection`) dla odmiany, potem `POST /website_entities/<id>/to_organization` na wierszu miejsca — dołącza do istniejącej organizacji |
| Nazwisko („Trump”) jako `orgName` obok `persName` i organizacja w rejestrze z aliasami odmian | rejestr sprowadza odmienione formy aliasami do „Trump” już po wykluczeniu, więc samo wykluczenie „Trump” nie wystarcza (E041) | `ner_exclusions` `orgName` dla każdej formy (Trump, Trumpa, Trumpowi, …); dokumenty bez embeddingów odśwież (`POST /website_entities`), w tych z embeddingami usuń sam wiersz (`DELETE /website_entities/<id>`, nigdy „reopen”, który kasuje chunki i embeddingi); organizację usuń przez `DELETE /organizations/<id>` dopiero gdy nic do niej nie linkuje, **także źródło informacji** (`information_sources.organization_id`) — odpięcie jest tylko w SQL |
| `canonical_name` to bezsensowna, małymi literami, niezgramatyczna fraza (np. "europejski rada sprawa zagraniczny" dla "Europejskiej Rady Spraw Zagranicznych") | Surowy, mangled lemat spaCy (`Span.lemma_` konkatenuje lematy per-token i gubi odmianę przymiotnika) trafił wprost do `canonical_name` przy tworzeniu organizacji | Sprawdź NAJPIERW Etap 2b — `NOMINATIVE_PREFERENCE_TYPES` w `ner_client.py` (Faza 1/5, PR #517) już to naprawia dla nowych/odświeżanych wpisów; jeśli organizacja jest starsza niż wdrożenie tej poprawki, to stara dana, nie żywy bug — napraw przez `PATCH /organizations/<id>` (ustawia nową `canonical_name`, stara zostaje aliasem) + `POST /website_entities` (żeby przepisać `document_entities.entity_text`, bo to on jest wyświetlany w `/read`, nie `organizations.canonical_name`) |

### Pojęcia (`conceptName`)

`library/concept_detection.py`: odświeżenie NER szuka w tekście nazw i aliasów z rejestru pojęć bez LLM,
na podstawie zamkniętego zestawu końcówek fleksyjnych. Przy braku chipa sprawdź, czy wzorzec obejmuje
odmianę z tekstu (np. „Rodzina królewska” → „w rodzinie królewskiej”, z `-ie` dla `-ina` oraz `-iej`
po `k` w wybranych przymiotnikach żeńskich). Sprawdź też alias w `concept_aliases`, wcześniejszą decyzję czytelnika w
`entity_review_decisions`, odrzucone powiązanie i `ner_exclusions`. Stare dokumenty:
`imports/backfill_concept_mentions.py` (domyślnie dry-run).

## Etap 2b: to żywy bug, czy stare dane pod już naprawionym mechanizmem?

Zanim zaproponujesz jakąkolwiek poprawkę, sprawdź, czy nie trafiłeś na
przypadek, który mechanizm w obecnym kodzie **już poprawnie obsługuje** — a
zepsuty rekord po prostu powstał, zanim ta poprawka została wdrożona.

1. Znajdź commit, który jako ostatni naprawiał tę klasę błędu (najczęściej
   widoczny w komentarzach/docstringach w tabeli z Etapu 2 — np.
   "Faza 1/5", numer PR). `git log --oneline -- <plik>` żeby potwierdzić datę
   i treść.
2. Sprawdź, czy backend na NAS faktycznie ma tę wersję pliku (`ssh
   admin@192.168.200.7 "$DOCKER exec lenie-ai-server grep -n
   '<charakterystyczny_fragment>' /app/library/<plik>.py"` — `reference_nas_deploy.md`
   w pamięci). Brak → to nadal żywy bug, poprawka nie dotarła na produkcję.
3. Jeśli kod na NAS ma już poprawkę, porównaj datę utworzenia zepsutego
   rekordu (`organizations.created_at`, `persons.created_at`, `geocode_cache.created_at`
   itp.) z datą wdrożenia poprawki. Rekord starszy niż wdrożenie → to stare,
   zepsute dane pod już naprawionym mechanizmem, NIE żywy bug kodu. Napraw
   sam rekord (PATCH/REST/SQL + w razie potrzeby refresh), nie pisz nowego kodu.
4. Napisz krótki test odtwarzający dokładnie ten kształt danych z Etapu 1
   (typ encji, liczba wzmianek, przypadek gramatyczny) i sprawdź, czy
   przechodzi na obecnym kodzie BEZ zmian. Jeśli przechodzi — masz dowód, że
   to przypadek 3, nie nowy bug; dopisz ten test do zestawu regresyjnego jako
   dokumentację tego konkretnego przypadku (patrz Etap 4 pkt 3), zamiast
   zmieniać logikę.

## Etap 3: wyjaśnij i zaproponuj — czekaj na zgodę

Diagnoza (Etapy 1-2b) nie jest zielonym światłem do działania. Zanim
dotkniesz kodu, danych produkcyjnych na NAS albo cokolwiek wdrożysz,
przedstaw użytkownikowi w rozmowie:

1. **Dlaczego błąd się pojawił** — konkretny mechanizm z Etapu 2/2b: który
   plik/funkcja zawiodła (albo: nie zawiodła, tylko rekord jest starszy niż
   poprawka), z cytatem zdania źródłowego z Etapu 1.
2. **Jak ograniczysz pracę przy nowych dokumentach** — nazwij klasę błędu
   i wskaż najwcześniejszy etap, na którym można mu wiarygodnie zapobiec.
   Najpierw przedstaw trwałą poprawkę produktu. Może to być reguła w bazie,
   uzupełnienie rejestru używanego także dla nowych dokumentów albo zmiana
   pipeline'u (ze wskazaniem zakresu, testu regresyjnego, PR i deployu na NAS).
   Opisz wynik pierwszej analizy nowego dokumentu z takim samym problemem,
   sposób jego weryfikacji i przypadki, które nadal wymagają decyzji
   użytkownika. Przy niejednoznaczności wskaż przykład, który powinien
   zachować dotychczasowe zachowanie. Osobno opisz naprawę istniejących danych
   oraz to, czy potrzebne będzie odświeżenie zgłoszonego dokumentu.
3. Zaczekaj na wyraźną zgodę użytkownika, zanim przejdziesz do Etapu 4.
   Użytkownik może mieć inną sugestię co do podejścia — nie zakładaj, że
   zaproponowany kierunek jest jedynym słusznym.

**Nie wykonuj żadnej zmiany w kodzie, żadnego deployu na NAS ani żadnej
bezpośredniej mutacji danych produkcyjnych (PATCH/POST/UPDATE przez REST
albo SQL na `192.168.200.7`) bez wyraźnej zgody użytkownika na TĘ
konkretną propozycję.** Sam odczyt/diagnoza (SELECT, GET) nie wymaga zgody.

## Etap 4: deleguj implementację do Codex, oceń wynik (dopiero po zgodzie z Etapu 3)

Claude Code w tym etapie nie edytuje kodu produkcyjnego samodzielnie —
formułuje zadanie i ocenia wynik. Kod pisze Codex.

1. Feature branch (nigdy commit wprost na `main`) — załóż go przed
   przekazaniem zadania Codeksowi, żeby jego zmiany od razu trafiały na
   właściwy branch.
2. Zbuduj jedno precyzyjne zadanie dla Codex, oparte wyłącznie na tym, co
   zaakceptował użytkownik w Etapie 3:
   - dokładny plik i mechanizm z tabeli w Etapie 2 (gazetteer / alias /
     registry / klasyfikator kontekstu),
   - konkretny, potwierdzony przypadek (encja, dokument, dokładne zdanie
     źródłowe z Etapu 1) — Codex ma dopisać pojedynczy wpis do tego
     przypadku, **nie** budować ogólnej heurystyki "na zapas". Gazetteery
     (`city_gazetteer.py`, `geo_feature_gazetteer.py`,
     `country_gazetteer.py`) i `geocode_aliases.py` to zamknięte, ręcznie
     kuratorowane listy,
   - wymóg testu regresyjnego cytującego dokładnie to zdanie źródłowe
     (wzór: `test_place_verification.py`, `test_country_gazetteer.py`,
     `test_city_gazetteer.py`, `test_geocode_aliases.py` — regresje tam
     cytują dokument/zdanie, które je spowodowało),
   - wymóg zielonych testów celowanych i czystego `ruff check` na
     zmienionych plikach.
3. Przekaż zadanie przez `Agent` (`subagent_type: "codex:codex-rescue"`),
   tryb write-capable (domyślny dla tego subagenta — nie trzeba dodawać
   `--write` ręcznie). Skill `gpt-5-4-prompting` pomaga wyostrzyć prompt
   przed wywołaniem. Jedno wywołanie na zadanie; ewentualne poprawki
   (pkt 5) — kolejne wywołanie z `--resume`, nie ręczna edycja przez
   Claude.
4. Oceń wynik Codeksa, zanim cokolwiek pójdzie dalej (PR/deploy):
   - diff dotyka wyłącznie pliku(ów) ustalonych w pkt 2 — żadnych
     "przy okazji" refaktorów czy dodatkowych, niezaakceptowanych zmian,
   - dopisany wpis/zmiana odpowiada dokładnie zaakceptowanemu przypadkowi,
     nie uogólnia go,
   - test regresyjny faktycznie cytuje dokument/zdanie z Etapu 1 i realnie
     odtwarza zepsute dane (nie jest tautologiczny — sprawdź, że failowałby
     bez zmiany),
   - testy celowane i `ruff check` przechodzą; uruchom sam, jeśli Codex nie
     podał wyniku wprost albo wynik budzi wątpliwość:

     ```powershell
     cd backend
     $env:PYTHONPATH='.'
     .\.venv\Scripts\python.exe -m pytest tests\unit\test_<dotyczący_plik>.py -q
     uv run ruff check library/<plik>.py tests/unit/test_<plik>.py
     ```

5. Jeśli wynik jest niepełny, błędny albo wykracza poza ustalony zakres —
   nie poprawiaj tego cicho sam. Wróć do Codeksa z konkretną, punktową
   korektą (`Agent` + `codex:codex-rescue`, `--resume`; patrz skill
   `codex-result-handling` co do prezentowania wyniku). Zaimplementuj
   poprawkę bezpośrednio sam wyłącznie jeśli delegacja do Codeksa nie jest
   dostępna (np. sandbox bez prawa zapisu na tej maszynie,
   `docs/agent/windows-codex-sandbox.md`) — i powiedz to wprost
   użytkownikowi zamiast ukrywać, że ominąłeś Codeksa.

## Etap 5: PR, deploy, weryfikacja

1. `gh pr create` + `gh pr merge` po zielonych checkach (repo convention —
   zawsze PR, nawet dla małej poprawki).
2. Wdróż na NAS:
   - Zmienione tylko pliki `.py`, bez nowych zależności → hotfix `docker cp`
     do `lenie-ai-server`, `lenie-worker`, `lenie-document-worker`
     (`reference_nas_deploy.md` w pamięci / `docs/CICD/NAS_Deployment.md`),
     potem restart tych kontenerów.
   - Nowe zależności/migracja Alembic → pełny `infra/docker/nas-deploy.ps1`.
3. Napraw konkretny, już zepsuty przypadek w danych — nowy kod w pipeline'ie
   naprawia tylko *przyszłe* przebiegi NER, nie cofa się wstecz:
   - jeśli encja ma ustawiony `geocode_id`/link do rejestru z poprzedniego
     (błędnego) przebiegu, sama się nie naprawi — geokodowanie i rejestr
     person/organization pomijają już-połączone encje;
   - najprostsza poprawka: usuń zepsutą encję (`DELETE
     /website_entities/<id>` — obsługuje też sprzątanie osieroconych tagów
     `miejsce-*`) jeśli poprawny wpis już istnieje pod inną encją (tak jak
     w #9394 — "Al-Faszir" już miał osobny, poprawny wiersz);
   - jeśli poprawnego wpisu jeszcze nie ma, `POST /website_entities` wymusi
     pełny refresh NER (uwaga: zwraca 409, jeśli dokument ma już
     embeddingi — trzeba go najpierw "reopen" do edycji), albo popraw
     ręcznie przez SQL/REST, jeśli wynik nowej reguły jest jednoznaczny.
4. Zweryfikuj w przeglądarce na `http://192.168.200.7:3000/read/<id>` (albo
   `?chapter=<n>`), że encja już nie pojawia się błędnie, i podaj ten URL
   użytkownikowi do potwierdzenia.

## Etap 6: zaktualizuj dokumentację

Cel: żeby kolejna diagnoza od razu rozpoznała ten mechanizm jako już
naprawiony w Etapie 2b, zamiast powtarzać tę samą analizę od zera — tak jak
dziś działają wiersze o PR #535 i #517 w tabelach Etapu 2.

1. Jeśli poprawka zmieniła albo doprecyzowała "Przyczynę"/"Gdzie naprawić"
   dla objawu w tabeli właściwej dla typu encji (Etap 2: miejsca / osoby /
   organizacje) — zaktualizuj ten wiersz w tym pliku: numer PR, plik,
   krótki opis mechanizmu, tak samo jak istniejące wpisy.
2. Jeśli mechanizm jest opisany też gdzie indziej — osobnym planie
   (`docs/adr/adr-018-geo-place-ner-locationiq.md`, `docs/ner-integration-plan.md`,
   `docs/adr/adr-038-organization-registry-global-aliases.md`) albo w docstringu modułu
   (`library/place_verification.py`, `library/person_registry.py`,
   `library/organization_registry.py` itd.) — zaktualizuj też tam, nie
   tylko w tym workflow. Nie zostawiaj dwóch rozjeżdżających się opisów
   tego samego mechanizmu.
3. Zmiany w dokumentacji wchodzą do tego samego PR co kod (Etap 5 pkt 1),
   nie osobnym PR-em — Codex może je dopisać razem z kodem w Etapie 4, albo
   dopisz je sam po review, jeśli Codex ich nie uwzględnił.
4. Jeśli to był wyłącznie przypadek z Etapu 2b (stare dane pod już
   naprawionym mechanizmem, bez zmiany kodu) — nie ma nowego mechanizmu do
   udokumentowania; pomiń ten etap. Test regresyjny dodany w Etapie 4 już
   dokumentuje ten przypadek.

## Etap 7: dopisz wpis do dziennika przypadków

Cel: [`docs/ner-entity-diagnose-case-log.md`](../ner-entity-diagnose-case-log.md)
to osobny, chronologiczny zapis zdiagnozowanych przypadków — uzupełnienie,
nie duplikat tabel Etapu 2 (które opisują *obecny* stan mechanizmu i są
nadpisywane). Dziennik nigdy nie jest nadpisywany, tylko rozszerzany;
służy jako materiał do prezentacji "jakie błędy popełnia automatyczne
rozpoznawanie miejsc/osób/organizacji" oraz jako pełny ślad audytowy.

1. Po zakończeniu Etapu 5 (i Etapu 6, jeśli dotyczy) dopisz jeden wpis wg
   szablonu z sekcji "Szablon wpisu" tego dziennika — kolejny numer
   (`E0NN`), dokładny cytat zdania źródłowego z Etapu 1, kategoria
   z sekcji "Taksonomia przyczyn błędów" (jeśli żadna nie pasuje, dopisz
   nową kategorię zamiast na siłę dopasowywać istniejącą).
2. Dopisuj wpis niezależnie od tego, czy przypadek zakończył się zmianą
   kodu, czy okazał się przypadkiem z Etapu 2b (stare dane pod już
   naprawionym mechanizmem) — oznacz `Status` zgodnie z tym, co faktycznie
   się wydarzyło.
3. Jeśli zmieniałeś kod pipeline'u w sposób, który zmienia przepływ z
   diagramów mermaid w tym dokumencie (nowy krok/fallback, nowa tabela) —
   popraw też odpowiedni diagram w tym samym PR, nie tylko tabelę Etapu 2.
4. Commituj wpis w tym samym PR co kod/dokumentacja (jak Etap 6); dla
   przypadków czysto danowych bez własnego PR — jako osobny mały PR
   dokumentacyjny.

### Regresja klasyfikatora kontekstu miejsc

Jeśli audyt potwierdza błędny werdykt `ner_place_context_verification`,
dodaj przypadek do [zestawu JSON](../../backend/tests/fixtures/place_context_cases.json)
w ramach zaakceptowanej pracy. Już w diagnozie ustal oczekiwaną etykietę
i odszukaj oryginalną odpowiedź modelu przez `GET /llm_usage/<id>/payload`.

- Zachowaj ID i tytuł dokumentu oraz wejściową paczkę kandydatów w oryginalnej
  kolejności. Pole `expected` wpisz przy ręcznie zweryfikowanych przykładach.
  Pozostałe pozycje zachowują skład paczki i nie są punktowane.
- W `baseline` zapisz identyfikator modelu z wersją podaną w audycie,
  dostawcę, ID i czas wywołania, SHA-256 system promptu oraz oryginalne
  werdykty z pewnością i uzasadnieniami. Jeśli kompletny audyt jest
  niedostępny, odnotuj brak w dzienniku przypadków.
- Do repozytorium dodawaj wyłącznie konteksty, które można w nim udostępnić.
- Sprawdź zapisany wynik poleceniem `python -X utf8 imports/evaluate_place_context.py`
  z katalogu `backend/`. Powtórzenie `--model` porównuje modele na tym samym wejściu.

## Pułapki środowiska (Windows, sesja w worktree)

- `psql -c` z Basha psuje polskie znaki w argumencie (`invalid byte sequence`).
  Używaj wzorców bez diakrytyków (`%chilles%`) albo narzędzia PowerShell z
  `$env:PGCLIENTENCODING='UTF8'`. Odczyty REST z polskim JSON-em wysyłaj jako
  bajty UTF-8.
- Sesja izolowana w worktree odrzuca złożone polecenia Basha (`cd … &&`,
  prefiksy zmiennych, przekierowania). Uruchamiaj proste, osobne polecenia.
  Po zmianie katalogu sprawdź bieżący (`backend/` zmienia ścieżki do
  `infra/docker/nas-deploy.sh` i do `git add`; używaj `git add -A ':/backend'`).
- `PATCH`/`POST` z polskimi znakami wpisanymi wprost w poleceniu Basha mogą zwrócić `success` bez zmiany
  (dok. #11342: zmiana nazwy organizacji 2677 zadziałała dopiero za drugim razem). Zapisz JSON do pliku
  UTF-8 (`python -X utf8`, `ensure_ascii=False`) i wyślij `curl --data-binary @plik.json` z
  `Content-Type: application/json`; po zapisie zawsze odczytaj rekord i porównaj pole.
- Wywołania REST na NAS wymagają klucza serwisowego (`LENIE_API_KEY` w profilu
  użytkownika); `POST` bez niego zwraca 401.
- Jeśli Codex padł w połowie (np. limit użycia), nie zakładaj ani sukcesu, ani
  porażki: obejrzyj `git status`/`git diff` w worktree, uruchom testy i `ruff`
  sam i dokończ lub zleć resztę po resecie limitu — powiedz to wprost
  użytkownikowi.

## Kryterium ukończenia

- zdiagnozowana kategoria i lokalizacja przyczyny są jednoznaczne, poparte
  konkretnym zdaniem źródłowym, nie domysłem,
- ustalone w Etapie 2b, czy to żywy bug kodu, czy stare dane pod już
  naprawionym mechanizmem,
- użytkownik dostał w Etapie 3 wyjaśnienie przyczyny i propozycję poprawki
  i wyraził na nią zgodę, zanim ruszyła implementacja/mutacja danych na NAS,
- implementację (jeśli zakres obejmował zmianę kodu) wykonał Codex przez
  `codex:codex-rescue`, a Claude Code jej wynik ocenił względem zakresu
  zaakceptowanego w Etapie 3 (Etap 4 pkt 4) — nie napisał kodu sam, chyba że
  delegacja była niedostępna i zostało to wprost powiedziane użytkownikowi,
- poprawka ma test regresyjny cytujący dokument/zdanie, które ją
  spowodowało — również wtedy, gdy okazało się, że kod już działa poprawnie
  i zmiana ograniczyła się do naprawy danych (Etap 2b pkt 4),
- jeśli zakres obejmował zmianę kodu: PR zmergowany, backend wdrożony na
  NAS; jeśli to był wyłącznie przypadek z Etapu 2b (stare dane pod już
  naprawionym mechanizmem), sam test dokumentujący przypadek wystarcza —
  nie twórz kodu na siłę tam, gdzie nic nie jest złamane,
- konkretny zgłoszony przypadek jest naprawiony w danych (nie tylko w
  kodzie na przyszłość) i zweryfikowany w przeglądarce,
- dokumentacja (Etap 6) jest zaktualizowana, jeśli poprawka wprowadziła
  albo doprecyzowała mechanizm — kolejna diagnoza tego samego objawu
  powinna trafić od razu na Etap 2b, a nie odkrywać to samo od nowa,
- wpis w dzienniku przypadków (Etap 7,
  `docs/ner-entity-diagnose-case-log.md`) jest dopisany wg szablonu,
  niezależnie od tego, czy przypadek zakończył się zmianą kodu.
