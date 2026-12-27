# Przegląd jakości embeddingów i plan poprawy

Stan na 2026-12-27, baza NAS `lenie-ai`, tabela `document_embeddings`, model `BAAI/bge-multilingual-gemma2`
(11 671 wierszy, 2 314 dokumentów; dodatkowo 14 historycznych wierszy `bge-m3`). Analiza tylko do odczytu,
bez zmian w kodzie produkcyjnym.

## Wnioski

1. **Główna przyczyna krótkich fragmentów to dzielenie tekstu** (`md_split_for_emb`): potrafi tylko dzielić,
   nigdy nie scala. Z 1 098 fragmentów krótszych niż 50 znaków 905 powstało przy dzieleniu. Pozostałe 193 to
   całe, bardzo krótkie notatki.
2. **Podobieństwo w tym modelu mocno zależy od długości fragmentu.** Fragmenty poniżej 50 znaków to 9,4%
   wierszy, ale 67% wyników w top 20 na zapytaniach kontrolnych.
3. **Rekomendacja:** jeden wspólny podział, który łączy zdania do ok. 1 200 znaków, z tytułem dokumentu i
   tematem rozdziału w embeddowanym tekście, wdrożony **na całym korpusie naraz**.
4. **Koszt przeliczenia:** ok. 3,3 mln tokenów, ok. **1,63 PLN netto**.

## 1. Stan

### Długości fragmentów

| Znaki | Wiersze | Udział |
|---|---:|---:|
| < 10 | 168 | 1,4% |
| 10–49 | 930 | 8,0% |
| 50–199 | 2 796 | 23,9% |
| 200–499 | 2 379 | 20,4% |
| 500–1 499 | 4 793 | 41,0% |
| 1 500–3 999 | 359 | 3,1% |
| 4 000–11 999 | 195 | 1,7% |
| 12 000–23 999 | 59 | 0,5% |
| ≥ 24 000 | 6 | 0,05% |

Mediana to 428 znaków, maksimum 58 555. Trzecia część wierszy ma mniej niż 200 znaków.

### Skąd pochodzą fragmenty krótsze niż 50 znaków

Mechanizm ustalono, uruchamiając produkcyjny `md_split_for_emb` na źródłach (chunki, `text_md`) i dopasowując
wynik do zapisanych tekstów.

| Ścieżka | Mechanizm | < 50 zn. | Wszystkie wiersze ścieżki |
|---|---|---:|---:|
| Chunki, transkrypcje (YouTube) | cięcie na pojedyncze zdania | 508 | 3 106 |
| Chunki, transkrypcje | nagłówek lub resztka przed długim akapitem | 56 | |
| Chunki, artykuły | cięcie na zdania | 112 | 3 293 |
| Chunki, artykuły | cięcie po `**`, nagłówkach i inne | 18 | |
| Notatki Obsidian | cięcie po nagłówkach H1–H3 i `**` bez scalania | 167 | 4 162 |
| Notatki Obsidian | cięcie na zdania i akapity | 43 | |
| Notatki Obsidian | cała notatka ma mniej niż 50 znaków | 193 | |
| Cały dokument (strona) | nagłówek | 1 | 383 |
| Linki (tytuł + opis), stare wektory | — | 0 | 727 |

Według typu dokumentu: `youtube` 564, `obsidian_note` 403, `webpage` 113, `text` 13, `social_media_post` 5.

Według miesiąca utworzenia wiersza: 03–06: 0, 07: 414, 08: 35, 09: 289, 10: 276, 11: 41, 12: 43.
**Problem powstaje nadal.**

**193 dokumenty mające wyłącznie krótkie fragmenty** to same notatki Obsidian, z których 192 mają mniej niż
50 znaków treści. Ich nie stworzył podział.

### Hipoteza „krótkie embeddingi biorą się z automatycznego dzielenia”

**Potwierdzona dla 82% przypadków (905 z 1 098).** Winny nie jest jednak podział na chunki analizy, tylko
drugi etap: cięcie chunka na kawałki do embeddingu. Zatwierdzony chunk transkrypcji daje średnio 12,5
fragmentu z cięcia zdaniowego (mediana 124 znaki).

Przykłady (publiczne materiały): „Zobaczymy”, „I co dalej”, „Dla XA”, „No co jeszcze, proszę państwa”,
„Do połowy lat 90” (cięcie po liczbie porządkowej), „Warto przeczytać:”, „Salwador walczy na Haiti”
(sam nagłówek).

## 2. Przyczyny w kodzie

| Miejsce | Zachowanie |
|---|---|
| `backend/library/lenie_markdown.py:203-212` | Dzieli po nagłówkach i `**`, gdy część ma ≥ 200 słów. Każdy kawałek zostaje osobnym fragmentem, także jednowyrazowy. |
| `backend/library/lenie_markdown.py:250-253` | Akapit > 200 słów idzie do `split_text_by_sentences`, a wynik trafia wprost do listy. Dotyczy 285 z 381 zatwierdzonych chunków transkrypcji (211 nie ma żadnej pustej linii). |
| `backend/library/lenie_markdown.py:215-234` | Każde zdanie to osobny fragment, bez pakowania do limitu. Tnie po `". "`, także po skrótach i liczbach, i usuwa znaki interpunkcyjne. |
| `backend/library/lenie_markdown.py:250-262` | Przy długim akapicie zebrany bufor nie jest opróżniany, więc bywa sklejany z dalszym, niesąsiadującym akapitem. |
| `backend/library/lenie_markdown.py:266` | `md_remove_markdown` usuwa tylko `#`. Zostają URL-e, linki Markdown, `[linkN]`, `[imgN]`. |
| `backend/library/document_analysis_service.py:1384` | Embeddowany jest sam kawałek, bez tytułu i tematu chunka. |

### Ścieżki tworzenia embeddingów

| Ścieżka | Podział | Różnice |
|---|---|---|
| Zatwierdzone chunki: `document_analysis_service.py:1305` | `md_split_for_emb` | Usuwa podpisy zdjęć, ustawia `chunk_id`; przed embeddingiem może wołać LLM (paragrafowanie). |
| Pipeline bez chunków: `documents_pipeline.py:364` | `md_split_for_emb` | Cały dokument, bez filtra REKLAMA/SZUM. |
| Obsidian: `obsidian_reimport_service.py:201` | `md_split_for_emb` | Bez czyszczenia linków i URL-i. |
| Przepisy: `imports/book_import_recipes_insulinoopornosc.py:132` | jak Obsidian | |
| Linki: `documents_pipeline.py:432` | brak | Tytuł + opis jako jeden tekst. |
| `document_md_decode.py:502-540` (stary skrypt) | `md_split_for_emb` | Embedduje tekst oczyszczony, zapisuje surowy; model wpisany na sztywno. |

## 3. Pozostałe problemy

- **Zbyt długie.** Limit modelu to 8 192 tokeny (ok. 29 tys. znaków; zmierzone 3,5–3,6 znaku na token).
  128 wierszy ma > 8 000 znaków, 6 ma > 24 000. To stare wektory (03–06.2026) jednego dokumentu w całości.
  Tekst 58 555 znaków API dziś odrzuca (HTTP 400), więc takich wektorów nie da się odtworzyć bez podziału.
- **Niepełne pokrycie.** 75 transkrypcji YouTube z marca 2026 ma po jednym wektorze obejmującym medianowo
  3% tekstu.
- **Duplikaty.** 172 powtórzone teksty, 356 nadmiarowych wierszy (223 z nich < 50 znaków), 33 grupy między
  dokumentami. Po odrzuceniu krótkich problem jest mały. Dwa dokumenty mają wektory z więcej niż jednego runu,
  14 miesza wiersze z chunkami i bez.
- **Śmieci.** Surowe URL-e w 1 481 wierszach (1 304 z notatek), linki Markdown w 938, `[linkN]`/`[imgN]` w 473,
  frazy „czytaj też / newsletter / partner odcinka” w 108, prośby o subskrypcję w 21, `[muzyka]` itp. w 16,
  `>>` w 28. Bloki REKLAMA i SZUM są już pomijane na ścieżce chunków.
- **Urwane zdania.** 529 z 3 106 fragmentów transkrypcji zaczyna się małą literą (17%). Same chunki rzadko są
  urwane (13 z 381), więc to skutek drugiego podziału. Brak kropki na końcu nie jest tu miarą, bo splitter ją
  usuwa.
- **Brak kontekstu.** 44% fragmentów nie zawiera żadnego słowa z tytułu dokumentu, 49% fragmentów z tematem
  chunka żadnego słowa z tematu (porównanie po 5-literowych rdzeniach).

### Dokumenty bez embeddingów

- 92 zatwierdzone chunki TEMAT nie mają wektora (8 dokumentów nie ma żadnego).
- Bez wektora i z tekstem ≥ 200 znaków: 900 stron, 255 YouTube, 508 linków. Większość stron i filmów czeka na
  ręczny przegląd lub pobranie, co jest zamierzone.
- **Niespójny status `EMBEDDING_EXIST` bez wektora:** 6 615 linków, 166 stron, 7 filmów (dokumenty z lat
  2023–2026). Nie ma ich w wyszukiwaniu semantycznym. `get_documents_needing_embedding` by je wybrał, więc
  pipeline nie był dla nich uruchamiany. Prawdopodobnie to ślad zmiany modelu; tego nie sprawdzono.

## 4. Pomiar

### Zestaw i metryki

40 zapytań z jednym oczekiwanym dokumentem (załącznik), 28 publicznych dokumentów: 5 transkrypcji i 23
artykuły. Ranking po dokumencie (najlepszy fragment), dokładne przeszukanie cosinusowe poza bazą.
Metryki: hit@1, recall@5, recall@10, MRR@10 oraz udział krótkich fragmentów w top 20.

### Warianty

- **A** — obecne wektory z bazy.
- **A1** — A z filtrem < 50 znaków z PR #1327.
- **B** — nowy podział: zdania z interpunkcją pakowane do ok. 1 200 znaków (maks. ok. 1 600), małe sekcje
  scalane, URL-e i znaczniki usunięte.
- **C** — B z nagłówkiem „tytuł dokumentu + temat chunka lub rozdziału”.

### Tylko dokumenty z próbki (porównanie uczciwe: wszystkie w tym samym schemacie)

| Wariant | Wiersze | hit@1 | R@5 | R@10 | MRR@10 | top20 < 200 zn. |
|---|---:|---:|---:|---:|---:|---:|
| A | 1 271 | 0,54 | 0,90 | 0,98 | 0,66 | 91% |
| A1 | 1 030 | 0,61 | 0,95 | 0,98 | 0,75 | 82% |
| B | 440 | 0,93 | 0,95 | 0,98 | 0,94 | 0% |
| C | 440 | **0,95** | **1,00** | **1,00** | **0,96** | 0% |

### Cały korpus (próbka przeliczona, reszta po staremu)

| Wariant | hit@1 | R@5 | R@10 | MRR@10 | top20 < 50 zn. |
|---|---:|---:|---:|---:|---:|
| A | 0,42 | 0,59 | 0,63 | 0,49 | 67% |
| A1 | 0,46 | 0,61 | 0,71 | 0,53 | 1% |
| B | 0,27 | 0,44 | 0,51 | 0,34 | 1% |
| C | 0,32 | 0,56 | 0,66 | 0,43 | 1% |

**Częściowa migracja pogarsza wyniki przeliczonych dokumentów.** Nowe, dłuższe fragmenty przegrywają z
krótkimi fragmentami reszty korpusu:

| Długość fragmentu | < 50 | 50–199 | 200–499 | 500–999 | 1 000–1 499 |
|---|---:|---:|---:|---:|---:|
| Średnie podobieństwo do zapytania | 0,45 | 0,39 | 0,32 | 0,28 | 0,29 |

Wniosek: przełączać cały korpus naraz. Filtr z PR #1327 pomaga (R@10 0,63 → 0,71), ale nie usuwa hubów
o długości 50–199 znaków ani dokumentów, które mają tylko krótkie fragmenty.

### Ograniczenia pomiaru

- Próbka jest mała i łatwa: R@10 bliski 1,0 we wszystkich wariantach, więc rozróżnia głównie hit@1 i MRR.
- Zapytania napisał autor analizy, częściowo na podstawie tytułów. To sprzyja wariantowi C.
- Nie zmierzono przewagi nowego podziału na całym przeliczonym korpusie ani wpływu na wynik hybrydowy
  (`SearchService`); mierzono samą nogę semantyczną.

## 5. Proponowana metoda

Jedna funkcja podziału (np. `library/embedding_chunking.py`) używana przez wszystkie ścieżki.

1. **Czyszczenie:** linki Markdown → sam opis; usunąć URL-e, `[linkN]`, `[imgN]`, `[muzyka]`, `>>`, `**`,
   linie typu „Czytaj też:”.
2. **Sekcje** według nagłówków; nagłówek trafia do kontekstu, nigdy nie jest osobnym fragmentem.
3. **Zdania** dzielone z zachowaniem interpunkcji i listą skrótów (np., dr, tys., prof., m.in., inicjały).
4. **Pakowanie:** cel 1 200 znaków, twardy limit 1 600; resztka < 300 znaków doklejana do poprzedniego
   fragmentu; fragmenty nie przekraczają granicy chunka (zostaje `chunk_id`). Bez nakładania w pierwszej
   wersji.
5. **Pomijanie:** nie embeddować dokumentu lub fragmentu, który po czyszczeniu ma < 50 znaków (ok. 269
   notatek; nadal znajdzie je wyszukiwanie po słowach).
6. **Kontekst:** embeddować `tytuł\ntemat lub rozdział\n\ntreść`, a w `text` zapisywać samą treść (fragmenty
   w wynikach i porównanie w reimporcie Obsidian pozostają bez zmian). Skutek: zmiana tytułu wymaga
   przeliczenia dokumentu.

## 6. Plan migracji

### Szacunek (nowy podział uruchomiony lokalnie na całym korpusie)

| Grupa | Dokumenty | Wiersze dziś | Po zmianie | Tokeny (szac.) | PLN netto |
|---|---:|---:|---:|---:|---:|
| Zatwierdzone chunki | 188 | 6 415 | 3 738 | 1,18 mln | 0,59 |
| Cały dokument (bez chunków) | 707 | 827 | 5 053 | 1,55 mln | 0,78 |
| Notatki Obsidian | 1 152 | 4 162 | 2 759 | 0,53 mln | 0,26 |
| Linki (bez przeliczania) | 267 | 267 | 267 | 0 | 0 |
| **Razem** | 2 314 | 11 671 | **11 817** | **3,27 mln** | **1,63** |

Wiersze grupy „cały dokument” rosną, bo stare długie wektory zostaną podzielone, a częściowo pokryte
transkrypcje dostaną pełne pokrycie.

Cena z `llm_pricing` (`cloudferro-bge-2026-07-18`): 0,50 PLN za 1 mln tokenów wejściowych, netto. Dla
porównania `llm_usage_logs`: 11 813 udanych wywołań od 2026-08-13 to 2,49 mln tokenów i 1,24 PLN.

**Osobna decyzja — zaległości bez wektorów** (bez linków): 1 178 dokumentów, ok. 28 tys. fragmentów, ok.
4,6 PLN. Nie należy tego robić hurtem: część czeka na ręczny przegląd, a razem przekroczyłoby próg 25 tys.
wierszy z [ADR-020](adr/adr-020-search-indexing-deferred.md).

### Etapy

1. **Scalić PR #1327** (najlepszy fragment na dokument, filtr < 50 znaków). Doraźna poprawa bez kosztu.
2. **Pomiar w repo:** zestaw zapytań i skrypt tylko do odczytu; rozszerzyć do 80–100 zapytań, w tym
   z rzeczywistych logów wyszukiwania (prywatnych nie commitować) i z pytaniami o szczegóły ze środka
   transkrypcji. Zapisać wynik bazowy.
3. **Schemat:** kolumna wersji indeksu (np. `index_version`) w `document_embeddings`, aby v1 i v2 istniały
   obok siebie, a wyszukiwanie czytało jedną z nich (ok. 90 MB więcej na czas migracji).
4. **Wspólny podział** we wszystkich ścieżkach, z testami. **Uwaga:** `obsidian_reimport_service.py:279-283`
   porównuje zapisane fragmenty z nowym podziałem, więc samo wdrożenie nowej funkcji sprawi, że kolejny pełny
   przebieg usunie i przeliczy wszystkie 1 152 notatki naraz. Porównanie musi uwzględniać wersję, zanim kod
   trafi na NAS.
5. **Backfill v2** osobnym skryptem: tryb dry-run z szacunkiem, partie po 32 teksty, możliwość wznowienia,
   zapis do `llm_usage_logs`. Nie wołać `generate_embeddings_from_run`, bo uruchamia płatne paragrafowanie
   LLM. Notatki w małych partiach ([procedura](deployment/nas/obsidian-batch-backfill.md)).
6. **Pomiar na pełnym v2** i kalibracja: próg `minimal_similarity = 0.30`
   (`document_repository.py`, `get_similar`) i wagi 0,65/0,35 w `search_service.py`. Dłuższe fragmenty mają
   niższe podobieństwo, więc obecny próg może odcinać trafne wyniki.
7. **Przełączenie** na v2, a po teście użytkownika usunięcie v1. Alarm w `nas-health` na nowe fragmenty
   < 50 znaków.
8. **Sprzątanie:** niespójne statusy `EMBEDDING_EXIST`, zapis embeddingów w `document_md_decode.py`,
   decyzja o zaległościach.

## 7. Czego nie sprawdzono

- Jakości na całym korpusie po pełnej migracji (przeliczenie przekraczało budżet próby).
- Innych rozmiarów fragmentu, nakładania, innych modeli ani rerankera.
- Jak powstały wektory dłuższe niż limit modelu (obcięte czy liczone przez inny endpoint).
- Wpływu obecnego paragrafowania na świeże transkrypcje osobno od starszych.
- Dlaczego dokumenty ze statusem `EMBEDDING_EXIST` nie mają wektorów.

## Załącznik: koszt próby i zapytania

Próba: 272 195 tokenów, **0,14 PLN netto** (ok. 0,04 USD przy kursie 3,6–4 PLN/USD; kursu nie pobierano).
Wywołania poszły bezpośrednio do API, więc nie ma ich w `llm_usage_logs`.

| Zapytanie | Dokument |
|---|---:|
| jak sprawdzić czy ktoś wykupił polisę OC na moje nazwisko | 11184 |
| powiadomienia z UFG o nowej umowie ubezpieczenia pojazdu | 11184 |
| czy zastrzeżenie PESEL chroni przed fałszywą umową kupna samochodu | 11184 |
| blokowanie treści w internecie bez wyroku sądu | 11178 |
| co Urząd Komunikacji Elektronicznej będzie robił w ramach DSA | 11178 |
| kto może wnioskować o zablokowanie nielegalnego wpisu | 11178 |
| atak Huti na pałac w Adenie | 10874 |
| bomba penetrująca GBU-57 i MOAB przeciwko Iranowi | 10874 |
| drony atakują chemikaliowce w pobliżu Rumunii i Bułgarii | 10874 |
| Raul Gandhi petycja do Sądu Najwyższego | 10874 |
| wybory w Izraelu a służba wojskowa charedim | 11223 |
| rosyjski tankowiec płynie z paliwem do USA przed wyborami | 11223 |
| cyfrowa armia zwolenników Luli w Brazylii | 11223 |
| Bangladesz wyprzedza Indie pod względem PKB na mieszkańca | 11223 |
| plenum Komitetu Centralnego chińskiej partii komunistycznej | 11223 |
| Iran odrzuca propozycję rozejmu | 9356 |
| nowe cła Trumpa na towary z 80 krajów | 9356 |
| odwołany egzamin w Indiach po wycieku pytań | 9356 |
| technologia starożytnego Egiptu sprzed faraonów | 379 |
| neandertalczycy odkrycie w jaskini w Turcji | 9220 |
| Putin powitany w Chinach niżej rangą niż Trump | 11273 |
| rola Turcji w NATO i polityka Erdogana | 9213 |
| zakaz trujących samochodów zmniejszył liczbę zgonów | 9260 |
| czy Polska przekaże Ukrainie myśliwce MiG | 9156 |
| europejska operacja przeciwko Rosji pod kryptonimem Legoland | 11346 |
| obowiązkowe badania i egzaminy dla starszych kierowców | 9238 |
| drony zmieniają sposób prowadzenia wojny na Ukrainie | 9215 |
| działania hybrydowe poniżej progu wojny | 9179 |
| dlaczego dłużnicy nie płacą alimentów | 9212 |
| bezdomna poprosiła o cukier do herbaty, niewdzięczność | 9265 |
| zablokowane konta protestujących przeciw kurortowi zięcia Trumpa | 10471 |
| Armenia odzyskuje znaczenie dla Kremla | 9256 |
| hejt na Igę Świątek i autorytety psychologiczne | 9389 |
| dlaczego w Polsce nie powstała oligarchia | 10480 |
| drogie ceny na europejskiej wyspie dla turystów | 9211 |
| szef FBI z wizytą w Moskwie | 9270 |
| człowiek Orbana pracuje w chińskiej firmie | 9246 |
| nieoczekiwane skutki wojny z Iranem dla Trumpa | 9169 |
| zatrucie ołowiem a seryjni mordercy | 10752 |
| kontrowersje wokół wizyty Nawrockiego w USA | 10738 |
| Polka koszmar w Arabii Saudyjskiej | 9268 |
