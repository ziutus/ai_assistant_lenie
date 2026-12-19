"""Tagowanie artykułów przez LLM: klasyfikacja tematyczna i ekstrakcja krajów.

Model LLM jest konfigurowalny przez zmienną TAGGING_MODEL (config_loader),
domyślnie Bielik.
"""

import datetime
import re
from library.default_models import DEFAULT_LLM_MODEL

DEFAULT_TAGGING_MODEL = DEFAULT_LLM_MODEL

THEMATIC_TAGS = [
    "wojsko", "gospodarka", "geopolityka", "ideologia",
    "religia", "demografia", "etniczne", "soft-power-religijny",
    "ustroj", "sluzby-specjalne", "technologia", "internet",
    "finanse-publiczne", "sojusze",
]

# Tagi tematyczne, które wyzwalają automatyczną ekstrakcję krajów
COUNTRY_TAG_TRIGGERS = {"geopolityka", "wojsko", "sojusze", "sluzby-specjalne", "finanse-publiczne", "gospodarka"}


def _tagging_model() -> str:
    """Model LLM do tagowania — z configa (TAGGING_MODEL) lub domyślny Bielik."""
    from library.config_loader import load_config
    return load_config().get("TAGGING_MODEL") or DEFAULT_TAGGING_MODEL


def tag_article_with_llm(text: str, title: str) -> list[str]:
    """Klasyfikuj artykuł według kategorii tematycznych. Zwraca listę tagów."""
    from library.ai import ai_ask

    tags_list = ", ".join(THEMATIC_TAGS)
    prompt = (
        f"Przeczytaj poniższy artykuł i wybierz kategorie tematyczne, które są w nim WYRAŹNIE omawiane.\n\n"
        f"Dostępne kategorie: {tags_list}\n\n"
        f"Zwróć TYLKO listę wybranych kategorii oddzielonych przecinkami, bez żadnych wyjaśnień.\n"
        f"Jeśli żadna kategoria nie pasuje, zwróć pustą odpowiedź.\n\n"
        f"TYTUŁ: {title}\n\nTREŚĆ:\n{text[:3000]}"
    )
    try:
        response = ai_ask(prompt, model=_tagging_model(), temperature=0.0, max_token_count=100,
                          operation="thematic_tagging")
        raw = response.response_text.strip().lower()
        found = [t.strip() for t in raw.split(",") if t.strip() in THEMATIC_TAGS]
        return found
    except Exception as e:
        print(f"  OSTRZEŻENIE: klasyfikacja tematyczna nie powiodła się: {e}")
        return []


def extract_countries_with_llm(text: str, title: str) -> list[str]:
    """Wyciągnij nazwy krajów z artykułu. Zwraca listę tagów w formacie 'kraj-nazwa'."""
    from library.ai import ai_ask

    prompt = (
        f"Przeczytaj poniższy artykuł i wymień kraje, które są w nim WYRAŹNIE omawiane.\n\n"
        f"Zwróć TYLKO listę nazw krajów oddzielonych przecinkami, małymi literami, po polsku, bez wyjaśnień.\n"
        f"Nazwy wielowyrazowe zapisuj z myślnikiem (np. korea-polnocna, arabia-saudyjska).\n"
        f"Jeśli żaden kraj nie jest wyraźnie omawiany, zwróć pustą odpowiedź.\n\n"
        f"TYTUŁ: {title}\n\nTREŚĆ:\n{text[:3000]}"
    )
    try:
        response = ai_ask(prompt, model=_tagging_model(), temperature=0.0, max_token_count=150,
                          operation="country_tagging")
        raw = response.response_text.strip().lower()
        if not raw:
            return []
        countries = []
        for item in raw.split(","):
            name = item.strip().replace(" ", "-")
            if name and re.match(r'^[a-zà-žąćęłńóśźż-]+$', name):
                countries.append(f"kraj-{name}")
        return countries
    except Exception as e:
        print(f"  OSTRZEŻENIE: ekstrakcja krajów nie powiodła się: {e}")
        return []


def _mention_snippets(text: str, mention: str, window: int = 200, max_snippets: int = 2) -> str:
    """Fragmenty tekstu wokół wystąpień wzmianki — kontekst dla LLM.

    Dla długich dokumentów (transkrypty 50-100k znaków) obcięcie do text[:3000]
    gubiło kontekst wzmianek z dalszych części — LLM odpowiadał NONE dla osób
    i miejsc realnie omawianych (defekt znaleziony w E2E 2026-07-10, doc 9216).
    Dopasowanie po prefiksie bez wielkości liter, więc odmiana ("Macrona")
    znajduje się po formie bazowej ("Macron").
    """
    lowered = text.lower()
    needle = mention.lower()
    snippets = []
    start = 0
    while len(snippets) < max_snippets:
        idx = lowered.find(needle, start)
        if idx == -1:
            break
        snippets.append(text[max(0, idx - window):idx + len(needle) + window].strip())
        start = idx + len(needle)
    return "\n[...]\n".join(snippets)


def confirm_places_with_llm(text: str, title: str, candidate_names: list[str]) -> list[str]:
    """Z listy zweryfikowanych geokoderem miejsc wybierz te WYRAŹNIE omawiane w artykule.

    Ten sam wzorzec co extract_countries_hybrid: LLM dostaje zamkniętą listę
    kandydatów (nie może wymyślić miejsca spoza niej) i ocenia wyłącznie
    istotność w kontekście artykułu — fakt istnienia miejsca potwierdził już
    geokoder (library/place_verification.py). Zwraca podzbiór candidate_names.
    """
    from library.ai import ai_ask

    if not candidate_names:
        return []

    # Kontekst: fragmenty wokół wzmianek każdego kandydata zamiast początku
    # tekstu — dla długich transkryptów początek nie zawiera wzmianek
    snippet_parts = []
    for name in candidate_names:
        snippet = _mention_snippets(text, name, max_snippets=1)
        if snippet:
            snippet_parts.append(f"--- {name} ---\n{snippet}")
    context = "\n\n".join(snippet_parts) if snippet_parts else text[:3000]

    names = ", ".join(candidate_names)
    prompt = (
        f"Poniżej są fragmenty artykułu wokół wzmianek miejsc-kandydatów. Wybierz TYLKO te miejsca,\n"
        f"które są WYRAŹNIE omawiane (nie tylko przelotnie wspomniane).\n\n"
        f"Kandydaci: {names}\n\n"
        f"Zwróć TYLKO wybrane nazwy dokładnie tak, jak podano na liście kandydatów, oddzielone przecinkami.\n"
        f"Jeśli żaden z kandydatów nie jest wyraźnie omawiany, zwróć pustą odpowiedź.\n\n"
        f"TYTUŁ: {title}\n\nFRAGMENTY:\n{context[:6000]}"
    )
    try:
        response = ai_ask(prompt, model=_tagging_model(), temperature=0.0, max_token_count=150,
                          operation="place_relevance")
        raw = response.response_text.strip()
        if not raw:
            return []
        by_lower = {n.lower(): n for n in candidate_names}
        result = []
        for item in raw.split(","):
            name = by_lower.get(item.strip().lower())
            if name and name not in result:
                result.append(name)
        return result
    except Exception as e:
        print(f"  OSTRZEŻENIE: potwierdzenie miejsc nie powiodło się: {e}")
        return []


def confirm_person_with_llm(text: str, title: str, mention: str, candidates: list[dict], *,
                            reference_date: datetime.date | None = None,
                            periods: list[str] | None = None) -> str | None:
    """Wybierz, który kandydat z Wikidaty to osoba wspomniana w artykule.

    Kandydaci: [{"qid", "label", "description"}, ...] — opis (zawód/funkcja)
    jest kontekstem do disambiguacji (np. Donald Tusk polityk vs jego ojciec).
    LLM dostaje zamkniętą listę i może odpowiedzieć NONE — wtedy None (osoba
    z artykułu to ktoś inny niż wszyscy kandydaci). Zwraca QID lub None.
    """
    from library.ai import ai_ask

    if not candidates:
        return None

    # Kontekst wokół wzmianek tej osoby — początek długiego dokumentu często
    # w ogóle jej nie zawiera i LLM błędnie odpowiadał NONE
    context = _mention_snippets(text, mention) or text[:3000]
    listing = "\n".join(f"{c['qid']}: {c['label']} — {c['description'] or 'brak opisu'}" for c in candidates)
    date_context = ""
    if reference_date is not None:
        rows = []
        for c in candidates:
            birth, death = c.get("birth_year"), c.get("death_year")
            years = ""
            if birth is not None and death is not None:
                years = f" ({birth}-{death})"
            elif birth is not None:
                years = f" (ur. {birth})"
            elif death is not None:
                years = f" (zm. {death})"
            rows.append(f"{c['qid']}: {c['label']}{years} — {c['description'] or 'brak opisu'}")
        listing = "\n".join(rows)
        date_context = (
            f"DATA DOKUMENTU: {reference_date.year}\n"
            "Kandydat zmarły przed datą dokumentu pasuje tylko, gdy fragmenty mówią o jego historycznej roli.\n"
            "Jeśli fragmenty opisują BIEŻĄCĄ funkcję (np. lider większości w senacie, prezydent), "
            "a kandydat tej funkcji nie pełnił lub nie żyje, zwróć NONE.\n"
            "Wzmianka może być przekręcona przez automatyczną transkrypcję; samo podobieństwo imienia nie wystarcza.\n\n"
        )
    if periods:
        date_context += (
            f"OKRESY, O KTÓRYCH MOWA W ROZDZIAŁACH Z TĄ WZMIANKĄ: {'; '.join(periods)}\n"
            "Kandydat musi pasować do okresu, o którym mówi fragment: osoba urodzona po jego zakończeniu nie pasuje, "
            "a osoba zmarła przed datą dokumentu pasuje, jeśli żyła w tym okresie.\n\n"
        )
    prompt = (
        f'Poniżej są fragmenty artykułu wokół wzmianek osoby "{mention}".\n'
        f"Z listy kandydatów wybierz tego, o którym faktycznie mowa w artykule.\n\n"
        f"{date_context}"
        f"Kandydaci:\n{listing}\n\n"
        f"Zwróć TYLKO identyfikator wybranego kandydata (np. Q946), bez wyjaśnień.\n"
        f"Jeśli żaden kandydat nie pasuje do kontekstu artykułu, zwróć NONE.\n\n"
        f"TYTUŁ: {title}\n\nFRAGMENTY:\n{context[:3000]}"
    )
    try:
        response = ai_ask(prompt, model=_tagging_model(), temperature=0.0, max_token_count=20,
                          operation="place_candidate_selection")
        raw = response.response_text.strip().upper()
        valid = {c["qid"] for c in candidates}
        for token in re.findall(r"Q\d+", raw):
            if token in valid:
                return token
        return None
    except Exception as e:
        print(f"  OSTRZEŻENIE: disambiguacja osoby nie powiodła się: {e}")
        return None


COUNTRY_AUTO_CONFIRM_MENTIONS = 5
# Countries whose name is also a common given name (Kuba = Jakub): never confirmed by the mention count
# alone, they always go through the LLM relevance check.
COUNTRIES_REQUIRING_CONFIRMATION = frozenset({"Kuba"})
_COUNTRY_EXCERPT_CHARS = 3000


def extract_countries_hybrid(text: str, title: str, audit: dict | None = None, *,
                             use_llm: bool = True, model: str | None = None) -> list[str]:
    """Kraje z gazetteera potwierdzone przez LLM plus kraje ukryte za dwuznacznymi skrótami.

    Skrót wspólny z czymś innym ("DRK": Kongo albo niemiecki Czerwony Krzyż) daje tag kraju tylko
    wtedy, gdy kontekstowa weryfikacja LLM (library.country_abbreviations) potwierdzi państwo.
    """
    from library.country_abbreviations import confirmed_country_abbreviations
    from library.country_gazetteer import canonical_country_name, country_tag_for

    if audit is not None:
        audit.update(text_chars=len(text), threshold=COUNTRY_AUTO_CONFIRM_MENTIONS,
                     llm=dict(model=None, prompt=None, response=None, usage_log_id=None, error=None, called=False),
                     decisions=[])
    tags = (_extract_countries_from_gazetteer(text, title, audit) if use_llm and model is None else
            _extract_countries_from_gazetteer(text, title, audit, use_llm=use_llm, model=model))
    if not use_llm:
        if audit is not None:
            from library.country_abbreviations import find_abbreviation_candidates

            # Ambiguous abbreviations remain candidates, never threshold-confirmed.
            for candidate in find_abbreviation_candidates(text):
                tag = country_tag_for(candidate["country"])
                if tag and not any(d["slug"] == tag[5:] for d in audit["decisions"]):
                    audit["decisions"].append(dict(
                        slug=tag[5:], name_pl=canonical_country_name(candidate["country"]),
                        mention_count=candidate["count"], decision="llm_skipped",
                        snippets=candidate["context"].split("\n[...]\n"),
                    ))
        return tags
    abbreviations = (confirmed_country_abbreviations(text, title, model=model) if model is not None
                     else confirmed_country_abbreviations(text, title))
    for abbreviation, info in abbreviations.items():
        tag = country_tag_for(info["country"]) if canonical_country_name(info["country"]) else None
        if tag and tag not in tags:
            tags.append(tag)
        if tag and audit is not None:
            slug = tag[5:]
            decision = next((d for d in audit["decisions"] if d["slug"] == slug), None)
            if decision is None:
                decision = dict(slug=slug, name_pl=canonical_country_name(info["country"]),
                                mention_count=0, snippets=[])
                audit["decisions"].append(decision)
            decision["mention_count"] += info["count"]
            decision["decision"] = "abbreviation_confirmed"
            snippet = _mention_snippets(text, abbreviation, window=160)
            if snippet:
                decision["snippets"].extend(snippet.split("\n[...]\n"))
    return tags


def _extract_countries_from_gazetteer(text: str, title: str, audit: dict | None = None, *,
                                     use_llm: bool = True, model: str | None = None) -> list[str]:
    """Wykryj kraje: najpierw gazetteer (bez LLM), potem LLM potwierdza kandydatów.

    Tańsze i bardziej precyzyjne niż extract_countries_with_llm(): gazetteer
    (library.country_gazetteer) wyszukuje kraje po nazwie/przymiotniku bez
    wywołania LLM. Jeśli nic nie znajdzie, LLM w ogóle nie jest wywoływany.
    Jeśli znajdzie kandydatów, LLM dostaje zamkniętą listę do potwierdzenia,
    które z nich są WYRAŹNIE omawiane (a nie tylko przelotnie wspomniane) —
    zamiast open-ended ekstrakcji LLM nie może "wymyślić" kraju spoza listy.
    """
    from library.ai import ai_ask
    from library.country_gazetteer import count_country_mentions, mention_snippets

    counted = count_country_mentions(f"{title}\n{text}")

    def is_auto_confirmed(c, count):
        return count >= COUNTRY_AUTO_CONFIRM_MENTIONS and c.name_pl not in COUNTRIES_REQUIRING_CONFIRMATION

    result = [f"kraj-{c.slug}" for c, count in counted if is_auto_confirmed(c, count)]
    candidates = [c for c, count in counted if not is_auto_confirmed(c, count)]
    if audit is not None:
        snippets = mention_snippets(f"{title}\n{text}", [c for c, _ in counted])
        audit["decisions"] = [dict(
            slug=c.slug, name_pl=c.name_pl, mention_count=count,
            decision="auto_threshold" if is_auto_confirmed(c, count) else (
                "llm_rejected" if use_llm else "llm_skipped"),
            snippets=snippets.get(c.name_pl, []),
        ) for c, count in counted]
    if not candidates or not use_llm:
        return result

    candidate_names = ", ".join(c.name_pl for c in candidates)
    # The LLM sees only the start of the text; show where countries first mentioned later are discussed.
    later = mention_snippets(text, candidates, start=_COUNTRY_EXCERPT_CHARS)
    later_block = "".join(
        f"\n- {name}: " + " … ".join(snippets) for name, snippets in later.items()
    )
    later_section = f"\n\nFRAGMENTY Z DALSZEJ CZĘŚCI TEKSTU:{later_block}" if later_block else ""
    prompt = (
        f"Przeczytaj poniższy artykuł. Z listy krajów-kandydatów wybierz TYLKO te, które są w nim\n"
        f"WYRAŹNIE omawiane (nie tylko przelotnie wspomniane).\n\n"
        f"Kandydaci: {candidate_names}\n\n"
        f"Zwróć TYLKO wybrane nazwy dokładnie tak, jak podano na liście kandydatów, oddzielone przecinkami.\n"
        f"Jeśli żaden z kandydatów nie jest wyraźnie omawiany, zwróć pustą odpowiedź.\n\n"
        f"TYTUŁ: {title}\n\nTREŚĆ:\n{text[:_COUNTRY_EXCERPT_CHARS]}{later_section}"
    )
    try:
        model = model if model is not None else _tagging_model()
        if audit is not None:
            audit["llm"].update(model=model, prompt=prompt, called=True)
        response = ai_ask(prompt, model=model, temperature=0.0, max_token_count=150,
                          operation="infrastructure_relevance")
        if audit is not None:
            audit["llm"].update(response=response.response_text,
                                usage_log_id=getattr(getattr(response, "usage", None), "usage_log_id", None))
        raw = response.response_text.strip()
        by_name = {c.name_pl.lower(): c.slug for c in candidates}
        for item in raw.split(","):
            slug = by_name.get(item.strip().lower())
            if slug and f"kraj-{slug}" not in result:
                result.append(f"kraj-{slug}")
        if audit is not None:
            for decision in audit["decisions"]:
                if decision["decision"] != "auto_threshold":
                    decision["decision"] = "llm_confirmed" if f"kraj-{decision['slug']}" in result else "llm_rejected"
        return result
    except Exception as e:
        print(f"  OSTRZEŻENIE: potwierdzenie krajów nie powiodło się: {e}")
        if audit is not None:
            audit["llm"].update(prompt=prompt, error=str(e))
            for decision in audit["decisions"]:
                if decision["decision"] != "auto_threshold":
                    decision["decision"] = "llm_error"
        return result
