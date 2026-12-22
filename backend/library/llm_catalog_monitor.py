"""Daily catalog snapshots. Failed checks never change the last successful snapshot."""

import datetime as dt
from decimal import Decimal

import requests
from sqlalchemy import select, text

from library import default_models, llm_model_store
from library.api.openrouter import openrouter_catalog
from library.config_loader import load_config
from library.db.models import LlmCatalogModel, LlmCatalogProvider, LlmModel, LlmPricing

PROVIDERS = ("cloudferro", "openrouter")


def _now():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def matches(provider, catalog_id, model_id):
    if provider == "openrouter":
        return catalog_id == model_id.removeprefix("openrouter/")
    return catalog_id == model_id or ("/" not in model_id and catalog_id.split("/", 1)[-1] == model_id)


def _price(value):
    if value is None:
        return None
    result = Decimal(str(value))
    if not result.is_finite() or result < 0:
        raise ValueError("Invalid catalog price")
    return (result * 1_000_000).quantize(Decimal("0.000001"))


def _fetch(provider):
    if provider == "openrouter":
        # get_catalog deliberately swallows failures and returns stale data; a monitor must not do that.
        return {key: dict(
            context_length=value.context_length, deprecation_date=None, currency=value.currency,
            input_price_per_million=value.input_price_per_million,
            output_price_per_million=value.output_price_per_million,
        ) for key, value in openrouter_catalog._fetch().items()}
    response = requests.get(
        "https://api-sherlock.cloudferro.com/openai/v1/models",
        headers={"Authorization": f"Bearer {load_config().require('CLOUDFERRO_SHERLOCK_KEY')}"}, timeout=15,
    )
    response.raise_for_status()
    result = {}
    for item in response.json()["data"]:
        model_id = item["id"]
        if not isinstance(model_id, str) or not model_id.strip():
            raise ValueError("Invalid model id")
        retirement = item.get("deprecation_date")
        pricing = item.get("pricing") or {}
        result[model_id] = dict(
            deprecation_date=dt.datetime.fromisoformat(retirement.replace("Z", "+00:00")).date()
            if retirement else None,
            context_length=item.get("context_length"), currency="EUR",
            input_price_per_million=_price(pricing.get("input")),
            output_price_per_million=_price(pricing.get("output")),
        )
    return result


def check_catalogs(session):
    """Commit each provider independently; serialize manual and worker checks on PostgreSQL."""
    outcome = {}
    for provider in PROVIDERS:
        try:
            if session.get_bind().dialect.name == "postgresql":
                session.execute(text("SELECT pg_advisory_xact_lock(918273648)"))
            state = session.get(LlmCatalogProvider, provider)
            if state is None:
                state = LlmCatalogProvider(provider=provider)
                session.add(state)
            now = _now()
            state.last_checked_at = now
            try:
                catalog = _fetch(provider)
                if not catalog:
                    raise ValueError("Empty catalog")
            except (Exception, SystemExit) as exc:
                # Exception messages may contain credentials or request URLs; persist only the safe type.
                state.last_error = type(exc).__name__
                session.commit()
                outcome[provider] = {"error": state.last_error}
                continue
            models = session.scalars(select(LlmModel).where(LlmModel.provider == provider)).all()
            if provider == "openrouter":
                catalog = {key: value for key, value in catalog.items()
                           if any(matches(provider, key, model.model_id) for model in models)}
            existing = session.scalars(select(LlmCatalogModel).where(LlmCatalogModel.provider == provider)).all()
            by_id = {row.model_id: row for row in existing}
            baseline = state.baseline_at is None
            changed = False
            for key, values in catalog.items():
                row = by_id.get(key)
                if row is None:
                    row = LlmCatalogModel(provider=provider, model_id=key, first_seen_at=now,
                                          acknowledged_at=now if baseline else None)
                    session.add(row)
                row.last_seen_at = now
                row.missing_since = None
                for field, value in values.items():
                    setattr(row, field, value)
                if row.deprecation_date:
                    for model in models:
                        if model.status not in llm_model_store.HIDDEN_STATUSES and matches(provider, key, model.model_id):
                            model.retires_on = row.deprecation_date
                            model.status = "deprecated"
                            model.updated_at = now
                            changed = True
            for row in existing:
                if row.model_id not in catalog:
                    row.missing_since = row.missing_since or now
            state.baseline_at = state.baseline_at or now
            state.last_success_at = now
            state.last_error = None
            session.commit()
            if changed:
                llm_model_store.invalidate_cache()
            outcome[provider] = {"models": len(catalog)}
        except Exception:
            session.rollback()
            raise
    return outcome


def watched_models() -> set[str]:
    """CloudFerro models used outside the ``llm_models`` allowlist: the default, embeddings and vision."""
    from library.ai import SHERLOCK_VISION_MODELS

    try:
        embedding = load_config().get("EMBEDDING_MODEL")
    except (Exception, SystemExit):
        embedding = None
    return {default_models.DEFAULT_LLM_MODEL, *SHERLOCK_VISION_MODELS, *([embedding] if embedding else [])}


def alerts(session):
    """Compute alerts without altering the allowlist or immutable pricing history."""
    now = _now()
    models = session.scalars(select(LlmModel)).all()
    rows = session.scalars(select(LlmCatalogModel)).all()
    states = {row.provider: row for row in session.scalars(select(LlmCatalogProvider)).all()}
    prices = session.scalars(select(LlmPricing).where(
        LlmPricing.pricing_mode == "per_token", LlmPricing.effective_from <= now.date(),
        (LlmPricing.effective_to.is_(None)) | (LlmPricing.effective_to > now.date()),
    )).all()
    result = []
    retiring = set()
    watched = watched_models()
    for model in models:
        used = model.status not in llm_model_store.HIDDEN_STATUSES or model.model_id == default_models.DEFAULT_LLM_MODEL
        if not used:
            continue
        found = next((row for row in rows if row.provider == model.provider
                      and matches(row.provider, row.model_id, model.model_id)), None)
        date = (found.deprecation_date if found else None) or model.retires_on
        base = dict(provider=model.provider, model_id=model.model_id, catalog_id=found.id if found else None)
        if date:
            result.append(dict(base, kind="retiring", deprecation_date=date.isoformat(),
                               days_left=(date - now.date()).days))
            retiring.add((model.provider, model.model_id))
        state = states.get(model.provider)
        if state and state.last_success_at and (found is None or found.missing_since):
            result.append(dict(base, kind="missing"))
    for row in rows:
        base = dict(provider=row.provider, model_id=row.model_id, catalog_id=row.id)
        known = [model for model in models if model.provider == row.provider
                 and matches(row.provider, row.model_id, model.model_id)]
        is_watched = row.provider == "cloudferro" and any(matches(row.provider, row.model_id, n) for n in watched)
        if is_watched and not any((model.provider, model.model_id) in retiring for model in known):
            if row.deprecation_date:
                result.append(dict(base, kind="retiring", deprecation_date=row.deprecation_date.isoformat(),
                                   days_left=(row.deprecation_date - now.date()).days))
            if row.missing_since and not known:
                result.append(dict(base, kind="missing"))
        state = states.get(row.provider)
        if (not known and not row.missing_since and not row.acknowledged_at and state and state.baseline_at
                and row.first_seen_at > state.baseline_at):
            result.append(dict(base, kind="new"))
        if row.missing_since:
            continue
        for price in prices:
            if (price.provider == row.provider and price.currency == row.currency
                    and matches(row.provider, row.model_id, price.model)):
                fields = ("input_price_per_million", "output_price_per_million")
                if any(getattr(row, field) is not None and getattr(row, field) != getattr(price, field)
                       for field in fields):
                    result.append(dict(base, kind="price", currency=row.currency,
                                       catalog_prices={f: str(getattr(row, f)) for f in fields},
                                       active_prices={f: str(getattr(price, f)) for f in fields}))
    for provider in PROVIDERS:
        state = states.get(provider)
        if state and state.last_error:
            result.append(dict(kind="check_failed", provider=provider, error=state.last_error))
        if not state or not state.last_success_at or now - state.last_success_at > dt.timedelta(days=3):
            result.append(dict(kind="stale", provider=provider,
                               last_success_at=state.last_success_at.isoformat() if state and state.last_success_at else None))
    return result
