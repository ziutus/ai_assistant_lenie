# Analiza technik perswazji

Analiza na żądanie wskazuje w publicznym artykule, linku lub filmie miejsca, w których autor, rozmówca albo
cytowana osoba przekonuje do tezy jedną z technik z zamkniętej listy. Wynik to sygnały do sprawdzenia: nie ocenia,
czy teza jest prawdziwa, ani czy użycie techniki jest nieuczciwe.

## Techniki

| Kod | Nazwa w interfejsie |
|---|---|
| `authority` | Powołanie na autorytet |
| `converted_skeptic` | Nawrócony sceptyk |
| `bandwagon` | Wszyscy tak uważają |
| `false_dilemma` | Fałszywy dylemat |
| `fear` | Granie na strachu |
| `ad_hominem` | Atak na osobę |
| `straw_man` | Chochoł (przeinaczone stanowisko) |

Jedno zdanie może dostać więcej niż jedną technikę, na przykład przywołanie Kissingera, który zmienił zdanie,
jest jednocześnie powołaniem na autorytet i nawróconym sceptykiem. Każda etykieta to osobne znalezisko
i osobna decyzja.

Dla każdego znaleziska zapisywane są: cytat, zwrot sygnałowy (fragment cytatu, może być pusty), kto używa
techniki, teza, wyjaśnienie oraz informacja, czy tekst podaje argument (`argument_in_text`, `no_argument`, albo
`unverified`, gdy wskazanego argumentu nie ma w tekście). Znalezisko, którego cytatu nie ma w tekście, jest
odrzucane i tylko liczone (`rejected_count`).

## Przebieg

- Tylko dokumenty publiczne (`webpage`, `link`, `youtube`, `movie`, bez flagi prywatności).
- Tekst jest wysyłany w całości, we fragmentach do 30 000 znaków; z jednego fragmentu najwyżej 10 znalezisk.
- W `/ner/:id` przycisk „💰 Techniki perswazji” pokazuje model i szacowany koszt. „Uruchom wszystkie analizy”
  go nie uruchamia.
- Przypadki graniczne: gdy model nie potrafi rozstrzygnąć, zapisuje znalezisko ze statusem `borderline`
  i jednym zdaniem wątpliwości (najwyżej 5 z fragmentu, poza limitem pewnych). Są zwinięte, nie liczą się do
  wyniku, można je potwierdzić albo odrzucić; wątpliwość zostaje po decyzji.
- Menu znaleziska: Pokaż w tekście, Potwierdź, Odrzuć, Dane do debug. To samo menu otwiera podświetlone zdanie.
- Ponowna analiza zastępuje znaleziska ze statusem „proposed” i „borderline”; potwierdzone i odrzucone zostają.

## Prompt

Szablon `persuasion_analysis` w `/prompt-templates`. Edytowalne są zasady; tytuł, tekst, kody technik i format
odpowiedzi dołącza aplikacja. Każda analiza przechowuje etykietę wersji prompta.

## Dwie drogi uruchomienia

- **Model płatny przez API**: model do zadań specjalnych, domyślnie
  `openrouter/anthropic/claude-sonnet-5.5`; koszt w `/llm-costs` (operacja `persuasion_analysis`).
- **Agent na abonamencie**: skill `/lenie-persuasion-analysis <id>` pobiera ten sam aktywny prompt, odpowiada
  sam i po zgodzie zapisuje wynik (`model` zaczyna się od `claude-code/` albo `codex/`, bez kosztu).

Endpointy opisuje [backend/CLAUDE.md](../backend/CLAUDE.md); kod: `backend/library/persuasion_analysis.py`,
`persuasion_routes.py`, tabele `document_persuasion_analyses` i `document_persuasion_signals`.

## Przegląd i zaległości

Strona `/text-analyses` pokazuje razem analizę działań PR i technik perswazji, z filtrem „obie / PR / perswazja”:

- „Zrobione”: dokumenty z analizą, od najnowszej; przy każdej analizie liczba znalezisk i ich statusy, model,
  wersja prompta i koszt.
- „Brakuje”: publiczne dokumenty z co najmniej 500 znakami tekstu, którym brakuje wybranej analizy, od najnowszych.

Filtry sygnałów PR i łączny koszt są na `/pr-analyses` (link ze strony). Analizę PR na abonamencie robi
`/lenie-pr-analysis <id>` albo `--missing [N]`; czyta cały tekst we fragmentach, podczas gdy płatna analiza PR
w interfejsie czyta pierwsze 30 000 znaków. `/lenie-persuasion-analysis --missing [N]`
analizuje kolejne dokumenty bez analizy perswazji (domyślnie 10, najwyżej 50) i zapisuje wyniki bez pytania;
znaleziska czekają na potwierdzenie w `/ner/:id`.

## Poza zakresem

Tabela zwrotów sygnałowych w bazie i wyszukiwanie ich bez modelu (frazy proponowałby LLM, dodawał je
użytkownik) nie są zaimplementowane.
