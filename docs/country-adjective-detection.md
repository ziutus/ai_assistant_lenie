# Przymiotniki państwowe („szwedzkim interesom”)

Jak Lenie rozpoznaje kraj nazwany przymiotnikiem i czego jeszcze nie robi.

## Stan obecny

`backend/library/country_adjectives.py` to zamknięta lista rdzeni przymiotników (bez LLM, bez bazy). Korzystają
z niej także wykrywanie instytucji, zwrotów typu „chińskie państwo”, mediów publicznych i wrogich działań.

| Miejsce | Zachowanie |
|---|---|
| `/ner/:id`, `/read/:id` | Przymiotnik jest zaznaczany słabszym stylem niż nazwa kraju, a kraj trafia do wiersza „Państwa” rozdziału. Liczone przy odczycie, nic nie jest zapisywane. |
| Tag `kraj-*` | Liczy `country_gazetteer` według własnych rdzeni, nie listy przymiotników. |

Zasady zaznaczania:

- „język polski”, „po polsku”, „frank szwajcarski”, „klucz francuski” nie wskazują kraju;
- przymiotnik wielką literą obok wyrazu wielką literą to część nazwy („Arabia Saudyjska”);
- „rosyjsko-ukraiński” daje dwa kraje, a „południowo-amerykański” żadnego;
- „amerykański” to USA;
- bez kraju zostają m.in. „koreański”, „angielski”, „arabski”, „europejski”.

## Otwarte: etap 2, przymiotniki w tagach

Gazetteer ma przejść na listę z `country_adjectives`, z tymi samymi wyjątkami. Dziś nie widzi m.in.
„amerykańscy”, „indyjski”, „północnokoreański”, „egipski”, „holenderski”, „emiracki”.

Przymiotnik ma się liczyć jak nazwa (próg i potwierdzanie LLM bez zmian). Zmiana wpływa na tagi przy ponownym
wykrywaniu, więc wymaga porównania przed i po, w tym sprawdzenia, czy „polski” w polskich mediach nie dodaje
zbędnych `kraj-polska`.

## Otwarte: błędne tagi w bazie

Dawne rdzenie łapały zwykłe słowa („komórka” jako Komory, „Daniel” jako Dania, „włosy” jako Włochy). Rdzenie są
poprawione, ale zapisane wcześniej tagi zostały. Przed ich zmianą trzeba pokazać listę i uzyskać zgodę.
Wyrażenie „komory gazowe” nadal pasuje do Komorów.

## Skala na danych z NAS (pomiar z 2026-12-27)

3137 dokumentów z treścią powyżej 200 znaków (bez prywatnych i przepisów), słownik około 150 lematów,
formy z Morfeusza. Sam odczyt.

| Miara | Wartość |
|---|---|
| Wystąpienia przymiotników państwowych | 40 487 |
| Dokumenty z co najmniej jednym | 1885 (60%) |
| Pary dokument–kraj, w których kraj występuje tylko jako przymiotnik | 1699 z 9014 (19%) |
| Z nich: z tagiem `kraj-*` / z ≥ 2 wzmiankami / z ≥ 5 i bez tagu | 36 / 352 / 22 |
| Przymiotniki niewidoczne dla gazetteera | 1543 (3,8%) |
| Złożenia typu „rosyjsko-ukraiński” (poza powyższymi liczbami) | 997 |

## Dalsze pomysły

- Na stronie kraju: z jakimi rzeczownikami występuje przymiotnik (atak, firma, interes).
- Rola sprawcy lub celu tylko jako propozycja z cytatem i zatwierdzeniem. Sam przymiotnik jej nie określa:
  „rosyjskie sankcje” mogą być nałożone przez Rosję albo na nią.
