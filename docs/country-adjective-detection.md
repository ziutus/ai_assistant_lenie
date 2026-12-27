# Wykrywanie przymiotników państwowych („szwedzkim interesom”)

Analiza z 2026-12-27, bez zmian w kodzie. Pytanie: dlaczego „szwedzkim”, „rosyjskich” czy „chińskie” nie są
wykrywane w tekście tak jak „Szwecja”, jak to zacząć robić i co dalej z wynikiem.

## Wniosek i rekomendacja

Przymiotniki są już częściowo **liczone**, ale prawie nigdy **pokazywane**:

- tagowanie `kraj-*` widzi większość z nich (gazetteer dopasowuje rdzeń `szwedz*`),
- na `/ner/:id` nie są zaznaczane, bo potok NER odrzuca je po części mowy, choć model spaCy je znajduje.

**Rekomendacja:** jeden wspólny moduł `library/country_adjectives.py` (zamknięty słownik lematów, formy z Morfeusza),
najpierw zaznaczanie w tekście liczone przy odczycie (etap 1), potem te same przymiotniki w liczeniu tagów (etap 2).
Bez LLM, bez migracji, bez ponownego przebiegu NER. Roli „sprawca / przedmiot” i relacji państwo–państwo nie
wyprowadzać automatycznie.

## 1. Stan obecny

| Warstwa | Co dzieje się z „szwedzkim” |
|---|---|
| spaCy `pl_core_news_lg` | Etykiety: `date`, `geogName`, `orgName`, `persName`, `placeName`, `time` (nie ma `NORP`). Przymiotnik państwowy dostaje zwykle `placeName` z częścią mowy `ADJ` i lematem przymiotnika („szwedzki”). |
| `ner_client.aggregate_entities_detailed()` | Odrzuca wzmianki, których rdzeń nie jest `NOUN`/`PROPN`. Przymiotnik nie trafia do `document_entities`, więc nie ma chipa ani wariantu do podświetlenia. |
| Uzupełnienia tekstowe | Obsługują tylko wąskie zwroty: „chińskie państwo” (`country_state_mentions`), „wody libijskie” (`country_waters`), instytucje („rosyjskie MSZ”, `country_institutions`). |
| `country_gazetteer` | Dopasowuje rdzeń po usunięciu diakrytyków, więc „szwedzkim” liczy się do Szwecji. Braki: nieregularne tematy (Indie, Egipt, Holandia, Korea, Emiraty) i męskoosobowe „amerykańscy”. |
| Tag `kraj-*` | Powstaje tylko po uruchomieniu wykrywania krajów: od `COUNTRY_AUTO_CONFIRM_MENTIONS = 5` wzmianek automatycznie, poniżej po potwierdzeniu LLM. |
| `/ner/:id` | Wiersz „Państwa” i podświetlenia biorą się z encji `is_country`, więc kraj występujący tylko jako przymiotnik tam nie istnieje. |
| `/read/:id` | Lista krajów rozdziału to tagi dokumentu ∩ gazetteer, więc Szwecja może się pojawić, ale słowo w tekście nie jest oznaczone. |

W kodzie są już **dwie** listy przymiotników: rdzenie w `country_gazetteer._COUNTRY_DATA` i
`country_institutions._ADJECTIVE_STEMS` (bez form na „-cy” i „-ą”). Trzeciej nie należy dodawać.

## 2. Skala na danych z NAS

Odczyt z produkcyjnej bazy (tylko `SELECT`): 3137 dokumentów z treścią powyżej 200 znaków, bez prywatnych i bez
przepisów. Przymiotniki wyszukane słownikiem około 150 lematów jednoznacznie państwowych, formy z Morfeusza.
Odfiltrowane homografy i części nazw („Polska”, „Arabia Saudyjska”, „Federacja Rosyjska”).

| Miara | Wartość |
|---|---|
| Wystąpienia przymiotników państwowych | **40 487** |
| Dokumenty z co najmniej jednym | **1885** (60%) |
| Pary dokument–kraj z przymiotnikiem | 9014 |
| Pary, w których kraj występuje **tylko** jako przymiotnik | **1699** (19%) |
| Dokumenty z co najmniej jednym takim krajem | **1010** |
| Dokumenty, w których żaden kraj z przymiotnika nie pada z nazwy | 130 |
| Pary „tylko przymiotnik”: z tagiem `kraj-*` / z ≥ 2 wzmiankami / z ≥ 5 i bez tagu | 36 / 352 / 22 |
| Przymiotniki niewidoczne dla gazetteera | 1543 (3,8%) |
| Przymiotniki zaznaczalne dziś (w dokumentach z encjami miejsc i organizacji) | 704 z 10 875 (**6,5%**) |

- Najczęściej: Rosja 7213, USA 6459, Polska 6245, Chiny 3121, Ukraina 2638, Iran 2070.
- Kraj tylko jako przymiotnik: Wielka Brytania 145, Polska 131, Niemcy 105, USA 95, Rosja 84, Francja 74.
- Gazetteer nie widzi: „amerykańscy” 353, „indyjski” w różnych formach ponad 300, „północnokoreański”, „egipski”,
  „holenderski”, „emiracki”.
- Rzeczowniki po przymiotniku: firma 733, media 519, armia 472, siły 463, żołnierze 425, władze 406, atak 393,
  służby 381, urzędnik 379, rząd 367, wywiad 343. „Interes” 92.
- Złożenia („rosyjsko-ukraińskiej”, „polsko-białoruskiej”) to dodatkowe 997 wystąpień, nieujętych wyżej.

Przykłady:

- #572: „Sikorski apeluje do opozycji. »Czy to służy polskim interesom?«”
- #1224: „Ceny ropy reagują na ukraińskie ataki na rafinerie w Rosji”
- #503: „na podstawie informacji zebranych przez niemiecki wywiad”
- #9258: Demokratyczna Republika Konga tylko jako przymiotnik, 6 razy, bez tagu.

Ograniczenia pomiaru: miarą odniesienia jest sam słownik, nie ręczna anotacja. W losowej próbce 100 trafień
przymiotniki wskazywały właściwy kraj poza jednym („narody tureckie” = ludy tiurskie); błędami były głównie
„Polska” i „Arabia Saudyjska”, które po próbce odfiltrowałem regułami i nie sprawdziłem nową próbką. „1200 par
osiąga próg 5 wzmianek dzięki przymiotnikom” to górne oszacowanie, więc nie ma go w tabeli.

## 3. Warianty wykrywania

| Wariant | Trafność | Koszt | Ocena |
|---|---|---|---|
| **A. Słownik lematów + Morfeusz** (`generate()` daje wszystkie formy) | Deterministyczny; przy jednoznacznych lematach błędy to głównie homografy i części nazw. Znał wszystkie lematy poza „emiracki” (formy dopisane regułą). | Zero za wywołanie; `morfeusz2` jest już zależnością backendu. Jednorazowo słownik ~200 krajów. | **Wybrany** |
| A′. Obecne rdzenie z gazetteera | Nadmiarowe dopasowania (niżej), braki przy nieregularnych tematach. | Zero | Nie nadaje się do zaznaczania |
| A″. Tabela w bazie (jak ADR-029) | Jak A | Migracja, API, cache | Później, tylko jeśli słownik trzeba będzie zmieniać bez wdrożenia |
| B. `placeName` + `ADJ` ze spaCy | Na 2000 losowych trafień słownika: 95,1% jako `placeName`, 98,6% w jakiejkolwiek encji. | Zero; wymaga ponownego NER dla starych dokumentów | Model nie mówi, który to kraj, więc słownik i tak jest potrzebny. Przydatny do wyszukania braków. |
| C. LLM | Nie mierzone. Może rozstrzygnąć „koreański”, „angielski”, rolę w zdaniu. | Płatny, per dokument, nowy wersjonowany prompt | Tylko dla przypadków dwuznacznych i relacji, na żądanie |

Na płatne modele wydano w tej analizie **0 USD**.

### Pułapki

| Przypadek | Skala w danych | Zasada |
|---|---|---|
| „język polski”, „po polsku” | 245 (w tym „po polsku” 100) | Zaznaczać jako język albo pomijać; nie liczyć do tagu. |
| „frank szwajcarski”, „ser szwajcarski” („dziurawy jak…”), „klucz francuski”, „ruskie pierogi” | 13, 3, 1, 0 | Krótka lista stałych zwrotów wykluczonych z liczenia. |
| „Kongo”, „kongijski” (dwa państwa) | „Kongo” 112 | Kraj nieustalony, chyba że dokument nazywa jedno z dwóch. |
| „amerykański” | 6459 liczone jako USA | Domyślnie USA; „południowo-”, „łacińsko-”, „północnoamerykański” to nie USA. |
| „koreański” | 233 | Bez przymiotnika kierunkowego: kraj z kontekstu dokumentu, inaczej nieustalony. |
| „angielski”, „brytyjski”, „szkocki” | „angielski” 319 | „brytyjski” = Wielka Brytania; „angielski” to głównie język, nie przypisywać. |
| „ruski”, „perski”, „arabski” | 67, 561, 1260 | Bez kraju („Zatoka Perska” to nazwa, „arabski” to nie państwo). |
| „radziecki”, „sowiecki”, „osmański”, „jugosłowiański” | ZSRR 608 | `historical_state_gazetteer`, nie dzisiejszy kraj. |
| „europejski”, „unijny”, „natowski”, „afrykański” | 4514, 520, 109, 322 | Organizacja albo region, nie kraj. |
| Nazwy własne („Polska Grupa Zbrojna”, „Bank Amerykański”) | nie mierzone | Pomijać przymiotnik wewnątrz dłuższej encji. |
| „Federacja Rosyjska”, „Arabia Saudyjska”, „Chińska Republika Ludowa” | 8459 odfiltrowanych (z „Polską”) | To nazwa państwa, nie przymiotnik. |
| „rosyjsko-ukraiński” | 997 | Dwa kraje z jednego słowa. |
| „tureckie ludy”, mniejszości („polska diaspora”) | pojedyncze w próbce | Akceptowany błąd; etniczność to osobny temat (`ethnicGroup`). |

### Przy okazji: fałszywe trafienia gazetteera

Krótkie rdzenie łapią zwykłe słowa: `komor*` — „komórka”, „komornik” (większość z 486 trafień), `dani*` — „Daniel”,
„danie” (ponad 200), `wlos*` — „włosy” (ponad 90). Z 3 dokumentów z tagiem `kraj-komory` 2 nie zawierają nazwy
Komorów; z 13 z `kraj-dania` 3 nie mają ani nazwy, ani przymiotnika. To istniejący błąd, do naprawienia osobno.

## 4. Co dalej z wykrytym przymiotnikiem

| Etap | Zakres | Zaleta | Koszt i ryzyko |
|---|---|---|---|
| 0 | Dokładne formy zamiast rdzeni dla Komorów, Danii, Włoch | Usuwa błędne tagi | Mały; osobna poprawka |
| **1** | Moduł + zaznaczanie na `/ner/:id` i `/read/:id` oraz wiersz „Państwa” rozdziału, liczone przy odczycie (jak `country_groups`) | Od razu widać, gdzie mowa o kraju; działa dla starych dokumentów | Mały–średni; nic nie zapisuje |
| **2** | Gazetteer i `country_institutions` korzystają ze słownika modułu; język i stałe zwroty nie liczą się | +1543 wzmianek, jedna lista zamiast trzech | Średni; zmienia tagi przy ponownym wykrywaniu, wymaga porównania przed/po |
| 3 | Na stronie kraju: z jakimi rzeczownikami występuje przymiotnik (atak, firma, interes…) | Przegląd „co rosyjskiego” bez LLM | Średni; potrzebne przechowywanie wyników i backfill |
| 4 | Rola (sprawca / przedmiot) i propozycje relacji | Zasila geopolitykę (ADR-033) | Duży; LLM, ręczna akceptacja |

**Tag i próg.** Przymiotnik liczy się jak nazwa, tak jak dziś. Próg 5 i potwierdzanie LLM bez zmian; przy etapie 2
sprawdzić na próbce, czy „polski” w polskich mediach nie dodaje zbędnych `kraj-polska`.

**Mapa.** Nie dodawać osobnych punktów ani geokodowania z przymiotników; mapa dalej korzysta z tagów.

**Sprawca i przedmiot.** Sam rzeczownik nie wystarcza: „rosyjskie ataki” to sprawca, „rosyjskie rafinerie” w zdaniu
o ukraińskim ataku to cel, „rosyjskie sankcje” bywają nałożone przez Rosję albo na nią. Lista rzeczowników może dać
tylko **podpowiedź** (`actor` dla: atak, agresja, inwazja, propaganda, wywiad; `target` dla: interes, bezpieczeństwo;
`affiliation` dla: firma, rząd, rynek). Relacja państwo–państwo powstaje wyłącznie jako propozycja z cytatem i
zatwierdzeniem, nigdy z samego przymiotnika.

## 5. Wspólny moduł dla „ataków informacyjnych”

Branch `information-attacks-relations` potrzebuje kraju sprawcy z przymiotnika. Powinien użyć tego samego modułu;
rozpoznawanie pojęcia „atak informacyjny” i decyzja o roli zostają po jego stronie.

```python
# library/country_adjectives.py — bez bazy, sieci i LLM
@dataclass(frozen=True)
class AdjectiveMention:
    start: int                  # offset w oryginalnym tekście
    end: int
    surface: str                # "rosyjskich"
    countries: tuple[str, ...]  # slugi jak w kraj-<slug>; dwa dla "rosyjsko-ukraiński"; pusto, gdy nieustalony
    kind: str                   # state | ambiguous | supranational | historical | language | fixed_phrase
    head: str | None            # lemat sąsiedniego rzeczownika: "atak"
    head_span: tuple[int, int] | None

def detect_country_adjectives(text: str) -> list[AdjectiveMention]: ...
def country_of_adjective(word: str) -> str | None: ...   # tylko jednoznaczne formy
```

- Słownik lematów jest jedynym źródłem form; `country_institutions._from_adjective()` przechodzi na
  `country_of_adjective()`.
- Moduł nie zwraca roli. Wywołujący dostaje `head` i sam decyduje, czy „rosyjski atak informacyjny” to sprawca.
- Jeśli tamten branch potrzebuje modułu wcześniej, niech doda ten plik z powyższym interfejsem (minimum:
  `country_of_adjective()` ze słownikiem), zamiast własnej listy rdzeni.

## Decyzje do podjęcia

1. Czy przymiotnik ma być zaznaczany tym samym stylem co nazwa kraju, czy słabszym (rekomendacja: słabszym)?
2. „język polski” i „po polsku”: nie zaznaczać wcale, czy zaznaczać jako język (rekomendacja: nie zaznaczać)?
3. Czy przymiotniki mają się liczyć do tagu tak jak nazwy (rekomendacja: tak, jak dziś), czy np. po pół?
4. „amerykański” domyślnie jako USA (rekomendacja: tak)?
5. Czy naprawić fałszywe trafienia `komor*`/`dani*`/`wlos*` i przejrzeć istniejące tagi (to zmiana danych)?
