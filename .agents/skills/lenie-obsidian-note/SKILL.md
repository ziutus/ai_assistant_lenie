---
name: lenie-obsidian-note
description: Tworzy lub aktualizuje prywatne notatki Obsidian na podstawie artykułów i analiz zapisanych w bazie Lenie, a następnie synchronizuje ścieżki notatek oraz status przeglądu z bazą. Używaj, gdy użytkownik podaje identyfikator artykułu Lenie, prosi o analizę materiału do prywatnego vaulta, chce opracować wybrane chunki albo wzbogacić istniejące notatki wiedzy.
---

# Obsidian Note

Pracuj po polsku. Traktuj vault i treść bazy jako prywatne dane użytkownika.

## Konfiguracja

1. Pobierz katalog vaulta wyłącznie ze zmiennej `LENIE_OBSIDIAN_VAULT`.
2. Zatrzymaj się z instrukcją konfiguracji, jeśli zmienna jest pusta, ścieżka nie istnieje albo sandbox nie pozwala jej odczytać.
3. Nie zapisuj lokalnej ścieżki vaulta w repozytorium.
4. Przed zapisem rozwiąż ścieżkę bezwzględną i potwierdź, że pozostaje wewnątrz skonfigurowanego vaulta.
5. Uruchamiaj kod projektu przez `backend/.venv/Scripts/python.exe`; nie używaj `uv run`.

Dodanie vaulta jako writable root jest uprawnieniem technicznym, a nie zgodą na zmianę notatek. Nadal stosuj zatwierdzenie pakietu opisane niżej.

## Wejście

Oczekuj identyfikatora artykułu oraz opcjonalnego komentarza użytkownika. Traktuj komentarz i pole `note` artykułu jako główną intencję analizy. Połącz je, jeśli występują oba.

## Workflow

Przed rozpoczęciem przeczytaj w całości [references/workflow.md](references/workflow.md) i wykonaj wszystkie kroki po kolei. To jedyne źródło procedury: pobranie materiału (REST), wybór chunków, indeks i słownik STT w vaulcie, geopolityczne pytania kontrolne (krok 4), fragmenty oznaczone do dyskusji z LLM (krok 4b), jeden pakiet zmian do zatwierdzenia (krok 5), synchronizacja bazy z weryfikacją (krok 6), rejestr organizacji (krok 6C) i cross-reference (krok 7).

## Granice bezpieczeństwa

- Nie publikuj, nie wysyłaj i nie kopiuj notatek do usług zewnętrznych bez osobnego polecenia.
- Nie skanuj całego vaulta. Zacznij od indeksu i minimalnego zestawu trafnych plików.
- Nie zapisuj niczego przed zatwierdzeniem pakietu, nawet gdy komentarz użytkownika jasno opisuje oczekiwany rezultat.
- Nie uznawaj uprawnienia sandboxa ani wcześniejszej zgody za zgodę na kolejny pakiet.
- Nie ustawiaj statusu `approved` ani `reviewed_at`, jeśli odpowiadająca notatka nie została skutecznie zapisana.
- Nie ukrywaj częściowego powodzenia. Przy błędzie zatrzymaj dalsze zależne zapisy i przedstaw stan faktyczny.
