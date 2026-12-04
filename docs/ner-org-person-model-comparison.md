# NER „organizacja czy osoba” — porównanie modeli (2026-12-03)

Dowód wyboru modelu dla [`org_person_classifier.py`](../backend/library/org_person_classifier.py): krok sprawdza, czy
nazwa oznaczona jako `orgName` jest w rzeczywistości człowiekiem (przypadek wyjściowy: „Gidi Eisencot”, dok. #11316,
[E085](ner-entity-diagnose-case-log.md)).

**Decyzja:** `openrouter/google/gemma-4-31b-it` (klucz `NER_ORG_PERSON_MODEL`), tylko dla publicznych typów dokumentów.

**Kryterium:** błędna zamiana (nie-człowiek staje się osobą) jest gorsza niż pominięcie — psuje rejestr osób i wymaga
ręcznej poprawki, a pominięcie zostawia stan sprzed kroku.

## Zestaw danych

- 260 kandydatów `orgName` (para dokument–nazwa) z 10 publicznych dokumentów YouTube o polityce, transkrypcje STT:
  11316, 11299, 11293, 11284, 11278, 11274, 11265, 11263, 11237, 11222.
- Oceny nazw: [`org_person_real_labels.json`](../backend/tests/fixtures/org_person_real_labels.json). Nadał je Claude
  na podstawie kontekstu; użytkownik ich nie weryfikował. Oceniono nazwy, które zamienił którykolwiek model (plus
  kilka znanych pułapek), więc „pominięte” liczy się względem tych nazw, a nie wszystkich 260.
- Migawka z kontekstami leży poza repozytorium (`lenie-work/ner-org-person/dataset-2026-12-03.json`), bo
  fragmenty transkrypcji zawierają m.in. nazwiska patronów kanału.

## Wyniki

Modele LLM przechodzą ścieżkę produkcyjną (prompt z klasami typowanymi, `person`/`high` potwierdzone drugim
przebiegiem). Modele decyzyjne dostają jedno pytanie z tymi samymi siedmioma klasami, bez drugiego przebiegu; próg
dotyczy prawdopodobieństwa klasy `person`.

| Model | Zamiany | Trafne | Błędne | Pominięte osoby | Błędnie zamienione nazwy | Czas |
|---|---|---|---|---|---|---|
| `gemma-4-31b-it` (przebieg 1) | 22 | 22 | 0 | 5 | – | 110 s |
| `gemma-4-31b-it` (przebieg 2) | 24 | 24 | 0 | 3 | – | 123 s |
| Bielik 11B v3.0 | 27 | 24 | 3 | 3 | Cioto Gram, Messi, Dodge | 108 s |
| `mistral-small-3.2-24b` | 16 | 16 | 0 | 11 | – | 321 s |
| `jev-1.13`, próg 0 | 29 | 26 | 3 | 1 | Dodge, Trende Arakwa, Kretesem | 63 s |
| `jev-1.13`, próg 0,6 | 28 | 25 | 3 | 2 | Dodge, Trende Arakwa, Kretesem | 63 s |
| `jev-1.13`, próg 0,9 | 23 | 22 | 1 | 5 | Trende Arakwa | 63 s |
| `jev-1.13`, próg 0,95 | 20 | 19 | 1 | 8 | Trende Arakwa | 63 s |
| `microsoft-decision-1`, próg 0 | 31 | 25 | 6 | 2 | Dodge, Trende Arakwa, GG Instal, K China, Hajum, Kretesem | 76 s |
| `microsoft-decision-1`, próg 0,6 | 30 | 25 | 5 | 2 | Dodge, Trende Arakwa, GG Instal, Hajum, Kretesem | 76 s |
| `microsoft-decision-1`, próg 0,9 | 23 | 20 | 3 | 7 | Dodge, Trende Arakwa, Kretesem | 76 s |
| `microsoft-decision-1`, próg 0,95 | 20 | 17 | 3 | 10 | Dodge, Trende Arakwa, Kretesem | 76 s |

Koszt: `jev-1.13` zgłosił 0,0079 $ za cały zestaw; `microsoft-decision-1` 0,0041 $ w osobnym przebiegu (w tym nie
zgłosił kosztu ponawianych wywołań). Koszt modeli LLM nie został zmierzony (skrypt uruchomiony lokalnie nie dostał
wyceny); z cennika OpenRouter dla gemmy wynika szacunek rzędu 0,05 $ za zestaw.

## Wnioski

- Gemma jako jedyna łączy zero błędnych zamian z wysoką liczbą trafnych (22 i 24 w dwóch przebiegach). Rozrzut między
  przebiegami przy `temperature=0` jest realny, więc pojedyncza różnica 1–2 nazw nie rozstrzyga niczego.
- Bielik trafia dużo, ale zamienia na osobę miasto, tankowiec i urząd („Cioto Gram”, „Messi”, „Dodge”).
- `mistral-small-3.2` nie myli się, ale pomija 11 osób.
- Modele decyzyjne są tańsze i nie mają problemu uciętego JSON-a, lecz mylą się częściej; podniesienie progu usuwa
  więcej trafnych zamian niż błędnych („Trende Arakwa” przechodzi u Jeva nawet przy 0,95).

## Wcześniejsze pomiary (tego samego dnia, te same dane, inne oceny)

Zanim powstały oceny w obecnym kształcie i skrypt:

| Wariant | Błędne | Trafne |
|---|---|---|
| Bielik, pierwszy prompt (klasy `organization`/`person`/`other`/`uncertain`) | 9 | 23 |
| Bielik, ten sam prompt z dopisanymi regułami wykluczeń | 7 | 24 |
| Bielik, prompt z klasami typowanymi | 3 | 23 |

Zestaw ułożonych przypadków (20, potem 28 w [`org_person_cases.json`](../backend/tests/fixtures/org_person_cases.json))
Bielik przechodził z pierwszym promptem bez błędu (20/20), choć na prawdziwych danych mylił się 9 razy. Nie wybieraj
modelu na podstawie samego zestawu ułożonego.

## Jak powtórzyć

Z katalogu `backend/` (wyniki muszą trafiać poza repozytorium git):

```bash
# porównanie na zapisanej migawce
PYTHONPATH=. .venv/Scripts/python.exe imports/compare_org_person_models.py \
  --dataset <ścieżka>/dataset-2026-12-03.json \
  --models openrouter/google/gemma-4-31b-it Bielik-11B-v3.0-Instruct decision:typesafe/jev-1.13 \
  --out-dir <ścieżka>/run-RRRR-MM-DD

# nowa migawka z innych dokumentów (klucz API w LENIE_API_KEY)
PYTHONPATH=. .venv/Scripts/python.exe imports/compare_org_person_models.py \
  --export --documents 11316 11299 --out <ścieżka>/dataset.json

# zestaw ułożonych przypadków (szybka kontrola promptu)
PYTHONPATH=. .venv/Scripts/python.exe imports/evaluate_org_person.py --repeat 2 --shuffle --verbose
```

- Nowa migawka z dokumentów, w których NER odświeżono po wdrożeniu kroku, nie zawiera już poprawnie zamienionych
  osób. Do porównań w czasie używaj zapisanej migawki.
- Nazwy zamienione, a nieocenione, raport wypisuje jako `unlabelled` — dopisz ich ocenę do pliku z ocenami.
- Modeli lokalnych (np. gemma na własnym sprzęcie) skrypt jeszcze nie obsłuży: `ai_ask` nie ma dla nich adaptera.

## Które nazwy zamienił który model

G1, G2 — gemma (dwa przebiegi), B — Bielik, M — mistral, J0, J9 — Jev (bez progu, próg 0,9), D0, D9 —
Microsoft-Decision-1 (bez progu, próg 0,9). ✔ = zamienił na osobę.

| Dok. | Nazwa | Ocena | G1 | G2 | B | M | J0 | J9 | D0 | D9 |
|---|---|---|---|---|---|---|---|---|---|---|
| 11316 | Nataniachu | osoba | ✔ | ✔ | ✔ | · | ✔ | · | ✔ | · |
| 11316 | Netaniachu | osoba | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| 11316 | Saud | miejsce | · | · | · | · | · | · | · | · |
| 11284 | Cioto Gram | miejsce | · | · | ✔ | · | · | · | · | · |
| 11284 | Messi | rzecz | · | · | ✔ | · | · | · | · | · |
| 11284 | MezaFores | osoba | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | · |
| 11284 | Republikanin | grupa | · | · | · | · | · | · | · | · |
| 11284 | Republikanów | grupa | · | · | · | · | · | · | · | · |
| 11284 | Vans | osoba | ✔ | ✔ | ✔ | · | ✔ | ✔ | ✔ | ✔ |
| 11284 | Victorii Brederick | osoba | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| 11284 | Virginia Fox | osoba | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| 11278 | Republikanin | grupa | · | · | · | · | · | · | · | · |
| 11278 | Republikanów | grupa | · | · | · | · | · | · | · | · |
| 11278 | Shining Pinga | osoba | · | ✔ | · | · | ✔ | · | · | · |
| 11278 | Totiang | osoba | · | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| 11274 | Dodge | organizacja | · | · | ✔ | · | ✔ | · | ✔ | ✔ |
| 11274 | Musk | osoba | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| 11274 | Republikanów | grupa | · | · | · | · | · | · | · | · |
| 11274 | The Times Rubio | zwrot | · | · | · | · | · | · | · | · |
| 11274 | Trende Arakwa | organizacja | · | · | · | · | ✔ | ✔ | ✔ | ✔ |
| 11274 | Trnidaied | miejsce | · | · | · | · | · | · | · | · |
| 11274 | Vans | osoba | ✔ | ✔ | ✔ | · | ✔ | ✔ | ✔ | ✔ |
| 11274 | WANs | osoba | ✔ | ✔ | ✔ | · | ✔ | · | ✔ | · |
| 11274 | Wansa | osoba | ✔ | ✔ | ✔ | · | ✔ | ✔ | ✔ | ✔ |
| 11265 | GG Instal | organizacja | · | · | · | · | · | · | ✔ | · |
| 11265 | K China | organizacja | · | · | · | · | · | · | ✔ | · |
| 11265 | Republikanów | grupa | · | · | · | · | · | · | · | · |
| 11265 | Shining Pingiem | osoba | ✔ | ✔ | · | · | ✔ | ✔ | ✔ | · |
| 11265 | Tifin | osoba | · | · | · | ✔ | ✔ | ✔ | ✔ | ✔ |
| 11265 | Wołodinem | osoba | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| 11263 | Merca | osoba | ✔ | ✔ | ✔ | · | ✔ | ✔ | ✔ | ✔ |
| 11263 | Republikanów | grupa | · | · | · | · | · | · | · | · |
| 11237 | Abbota | osoba | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| 11237 | Bidenem | osoba | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| 11237 | Hajum | organizacja | · | · | · | · | · | · | ✔ | · |
| 11237 | Kretesem | zwrot | · | · | · | · | ✔ | · | ✔ | ✔ |
| 11237 | Netaniachu | osoba | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| 11237 | Republikanin | grupa | · | · | · | · | · | · | · | · |
| 11237 | Republikanów | grupa | · | · | · | · | · | · | · | · |
| 11237 | Talarico | osoba | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| 11237 | Vans | osoba | ✔ | ✔ | ✔ | · | ✔ | ✔ | ✔ | ✔ |
| 11222 | Dino | osoba | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| 11222 | Green | osoba | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| 11222 | Kiryłem | osoba | · | · | ✔ | · | ✔ | ✔ | ✔ | ✔ |
| 11222 | Netaniachu | osoba | ✔ | ✔ | ✔ | ✔ | ✔ | · | ✔ | · |
| 11222 | Netaniahu | osoba | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| 11222 | Rockbridge | organizacja | · | · | · | · | · | · | · | · |
| 11222 | Str | osoba | · | · | ✔ | · | · | · | · | · |
