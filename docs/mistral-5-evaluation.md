# Mistral 5 — gdzie mógłby pasować w Lenie

Analiza z 2026-12-20. Ogłoszenie na mistral.ai nie było dostępne w środowisku analizy (host poza listą
dozwolonych), więc dane o modelu pochodzą z wyszukiwarki i dokumentacji modeli, nie z ogłoszenia. Jakość
po polsku **nie jest zweryfikowana**.

## Co wiadomo o modelu

- Publiczne preview z 2026-12-17: **Mistral 5 Flash** i **Mistral 5 Nano**.
- Kontekst 1M tokenów, maksymalna odpowiedź 256K.
- Ceny z agregatorów (OpenRouter, Vercel; nie z oficjalnej strony cen): Flash 0,21 USD wejście / 0,60 USD
  wyjście za 1M tokenów, Nano 0,105 / 0,30.
- Flash ma otwarte wagi (MoE 422B, 24B aktywnych), licencja „Mistral Ecosystem Open-Weight"; firmy z
  przychodem powyżej 1 mld USD potrzebują osobnej umowy.
- Źródła: [Flash](https://docs.mistral.ai/models/mistral-5-flash),
  [Nano](https://docs.mistral.ai/models/mistral-5-nano).

## Gdzie Mistral jest dziś w Lenie

| Miejsce | Model | Uwagi |
|---|---|---|
| Kuracja feedów (`FEED_DEFAULT_MODEL`) | `openrouter/mistralai/mistral-small-3.2-24b-instruct` | domyślny model |
| `entity_sense_classifier.py` | Mistral Small 3.2 (OpenRouter) | domyślny model |
| `transcript_spellcheck.py` | Mistral Small 3.2 | tylko zapasowy; Bielik wypadł lepiej na dokumencie #11263 |
| OCR skanów (`docs/ocr.md`) | `mistral-ocr-latest` | eksperyment, osobna rodzina |
| Modele wizyjne Sherlock (`ai.py`) | `Mistral-Small-4-119B-2603` | CloudFerro |

Embeddingi `e5-mistral-7b-instruct` (`docs/embeddings.md`) to inna rodzina i Mistral 5 ich nie zastępuje.

## Kandydackie zastosowania

1. **Podmiana Small 3.2 tam, gdzie jest domyślny** (kuracja feedów, sens encji). Najtańsze wdrożenie:
   modele są wierszami `llm_models` ([ADR-032](adr/adr-032-llm-models-db-backed.md)), więc to REST i
   `app_settings`, bez deployu. Kandydat: Nano (zadania krótkie, masowe).
2. **Długie teksty w jednym przebiegu**: transkrypcje YouTube, rozdziały książek, spisy treści. Przy 1M
   kontekstu odpada dzielenie na fragmenty. Jakość na długim kontekście do sprawdzenia na własnych
   dokumentach.
3. **Ekstrakcja relacji i zdarzeń (geopolityka)**, kandydat: Flash. Small 3.2 wypadł tu słabo
   ([relacje](relation-extraction-model-comparison.md): 0,37–0,43; [zdarzenia](event-detection-model-comparison.md):
   odrzucony cytat „54" → „1954"). Te same benchmarki można puścić ponownie.
4. **Hosting w UE** (CloudFerro/Sherlock) dla otwartych wag; NAS odpada (422B).

## Gdzie nie

- NER osób i organizacji: spaCy i Gemma ([porównanie](ner-org-person-model-comparison.md)); Small 3.2
  pomijał osoby.
- Korekta transkrypcji: Bielik jest wbudowanym wyborem.
- Embeddingi.

## Zasady oceny

- Ten sam zestaw testowy co przy Bieliku i Gemmie, żeby sprawdzić polski.
- Ścisła walidacja cytatów ([llm-features-howto.md](llm-features-howto.md), §4): model musi ją przejść.
- Preview: cena i identyfikator na OpenRouterze mogą się zmienić; do domyślnego modelu nadaje się dopiero
  wersja ogólnodostępna.
- Dodanie modeli do `llm_models` i zmiana domyślnego to zmiany produkcyjne: wymagają zgody użytkownika.

## Wyniki pierwszych testów (2026-12-20)

- Ekstrakcja relacji: Nano 35 i 29, Flash 31 i 24 z 57; Gemma 4 31B 46 i 49
  ([tabela](relation-extraction-model-comparison.md#mistral-5-2026-12-20-podpowiedź-i-wzorzec-jak-w-porównaniu-z-dnia---max-tokens-8000)).
  Nadal co piąta odpowiedź (29 ze 150 przez API Mistrala) jest nieczytelna. Nie jest kandydatem do tego zadania.
- API Mistrala (`mistral/<model>` w Lenie) działa lepiej niż OpenRouter, gdy ustawiony jest
  `reasoning_effort=low`. Rozumowania nie da się wyłączyć, `temperature` jest odrzucane.
- Niesprawdzone: zdarzenia, kuracja feedów, długie teksty, `--max-tokens` powyżej 8000.

`entity_sense_classifier.py` bierze model z konfiguracji `ENTITY_SENSE_FALLBACK_MODELS`, nie z `llm_models`.
