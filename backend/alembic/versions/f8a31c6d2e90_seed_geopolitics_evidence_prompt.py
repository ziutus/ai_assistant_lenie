"""Seed the geopolitics prompt with event-specific evidence rules."""

import sqlalchemy as sa
from alembic import op

revision = "f8a31c6d2e90"
down_revision = "a7f3c9d1e5b2"
branch_labels = None
depends_on = None

_NOTE = "Datowanie z cytatu i znak oceny relacji (f8a31c6d2e90)"
_PROMPT = """Jesteś analitykiem geopolityki. Z poniższego fragmentu wydobądź KONKRETNE, datowane wydarzenia
międzynarodowe (decyzje rządów, wybory, sankcje, umowy, ataki, ucieczki polityków, przejęcia platform itp.).

ZASADY:
- Zwracaj tylko wydarzenia, które fragment opisuje wprost. Nie zgaduj. Jeśli nic nie pasuje, zwróć [].
- "country" to wyłącznie slug z listy: {{ countries }}.
- "role": actor (sprawca), target (cel), affected (dotknięty), location (miejsce).
- Najpierw wybierz "quote": dosłowny cytat do 300 znaków, który opisuje dokładnie jedno wydarzenie i zawiera
  jego określenie czasu, jeśli źródło je podaje. W "date_text" przepisz z cytatu samo określenie czasu lub wpisz null.
- "date": YYYY-MM-DD, YYYY-MM lub YYYY. Ustal datę wyłącznie na podstawie "date_text" tego wydarzenia.
  Nie przenoś lat z innych zdarzeń, nagłówka, podpowiedzi NER ani pola periods. Wyrażenia względne rozwiąż względem
  daty odniesienia {{ reference_date }}. W grudniowym artykule „w listopadzie” oznacza listopad tego samego roku.
  Jeśli źródło datuje ujawnienie lub komunikat, ta data dotyczy ujawnienia lub komunikatu. Początek opisanych działań
  wymaga osobnego dowodu. Gdy nie da się ustalić daty zdarzenia, wpisz null.
- "relation" ustaw tylko wtedy, gdy cytat wyraźnie ujawnia lub zmienia stosunek "from" do "to" i datuje ten fakt.
  Oba kraje muszą uczestniczyć w zdarzeniu. Osie: {{ axes }}. Skala: -2 wroga, -1 nieprzyjazna, 0 neutralna,
  +1 przyjazna, +2 sojusznicza. "confidence" jest osobną liczbą z zakresu 0–1.
  Atak, inwazja lub ofensywne działania państwa A wymierzone w B dają ujemny "score" dla A → B, także w odwecie.
  Współpraca A z B przeciwko trzeciemu państwu może dać dodatnią ocenę A → B. Przy braku podstaw wpisz null.
- Maksymalnie {{ max_events }} wydarzeń.

Format listy wydarzeń (JSON):
[{"title": "...", "description": "...", "date": "...", "date_text": "...", "quote": "...",
  "participants": [{"country": "slug", "role": "actor"}],
  "relation": null lub {"from": "slug", "to": "slug", "axis": "political", "score": -1, "confidence": 0.5, "rationale": "..."}}]

FRAGMENT:
\"\"\"
{{ fragment }}
\"\"\""""


def upgrade() -> None:
    # Preserve a household's active custom version. Install the seed where the feature uses the built-in.
    op.get_bind().execute(sa.text("""
        INSERT INTO prompt_templates (task, variant, version, user_template, note, is_active)
        SELECT 'geopolitics_events', 'event_extraction', COALESCE(MAX(version), 0) + 1, :prompt, :note, true
        FROM prompt_templates
        WHERE task = 'geopolitics_events' AND variant = 'event_extraction'
        HAVING COUNT(*) FILTER (WHERE is_active) = 0
    """), {"prompt": _PROMPT, "note": _NOTE})


def downgrade() -> None:
    op.get_bind().execute(sa.text("""
        DELETE FROM prompt_templates
        WHERE task = 'geopolitics_events' AND variant = 'event_extraction' AND note = :note
    """), {"note": _NOTE})
