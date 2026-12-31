"""Isolation of a NAS test slot (library/deploy_slot.py, ADR-043)."""

import re
from pathlib import Path

import pytest

from library import chunk_review_routes, deploy_slot
from library.job_queue import JOB_TYPES
from library.storage import storage_from_config

SLOT_VARS = (
    "LENIE_SLOT",
    "LENIE_SLOT_DB_MODE",
    "LENIE_SLOT_POSTGRESQL_DATABASE",
    "LENIE_SLOT_STORAGE_ACCESS_KEY",
    "LENIE_SLOT_STORAGE_SECRET_KEY",
)


class Cfg(dict):
    def require(self, key, default=None):
        return self.get(key, default)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in SLOT_VARS:
        monkeypatch.delenv(name, raising=False)


def cfg(**extra):
    return Cfg(POSTGRESQL_DATABASE="lenie-ai", **extra)


def slot(monkeypatch, mode, database=None):
    monkeypatch.setenv("LENIE_SLOT", "1")
    monkeypatch.setenv("LENIE_SLOT_DB_MODE", mode)
    if database:
        monkeypatch.setenv("LENIE_SLOT_POSTGRESQL_DATABASE", database)


def test_outside_a_slot_nothing_changes():
    deploy_slot.check_worker({"feed_daily"}, scheduler=True)
    assert deploy_slot.database_name(cfg()) == "lenie-ai"
    assert deploy_slot.storage_credentials("key", "secret") == ("key", "secret")
    assert deploy_slot.consumes_analysis_queue()
    deploy_slot.validate(cfg(STORAGE_BACKEND="minio"))


@pytest.mark.parametrize("name", SLOT_VARS[1:])
def test_slot_setting_without_slot_number_is_refused(monkeypatch, name):
    monkeypatch.setenv(name, "own")
    with pytest.raises(deploy_slot.SlotConfigError):
        deploy_slot.database_name(cfg())


@pytest.mark.parametrize(("number", "mode"), [("5", "own"), ("1", ""), ("1", "copy")])
def test_bad_slot_number_or_mode_is_refused(monkeypatch, number, mode):
    monkeypatch.setenv("LENIE_SLOT", number)
    monkeypatch.setenv("LENIE_SLOT_DB_MODE", mode)
    with pytest.raises(deploy_slot.SlotConfigError):
        deploy_slot.validate(cfg())


def test_own_mode_uses_the_slot_database(monkeypatch):
    slot(monkeypatch, "own", "lenie-slot1")
    assert deploy_slot.database_name(cfg()) == "lenie-slot1"
    assert deploy_slot.consumes_analysis_queue()


@pytest.mark.parametrize("database", [None, "lenie-ai"])
def test_own_mode_never_falls_back_to_production(monkeypatch, database):
    slot(monkeypatch, "own", database)
    with pytest.raises(deploy_slot.SlotConfigError):
        deploy_slot.database_name(cfg())


def test_shared_mode_uses_production_and_leaves_its_queue(monkeypatch):
    slot(monkeypatch, "shared")
    assert deploy_slot.database_name(cfg()) == "lenie-ai"
    assert not deploy_slot.consumes_analysis_queue()


def test_shared_mode_with_a_database_override_is_refused(monkeypatch):
    slot(monkeypatch, "shared", "lenie-slot1")
    with pytest.raises(deploy_slot.SlotConfigError):
        deploy_slot.database_name(cfg())


def test_slot_with_object_storage_needs_its_own_credentials(monkeypatch):
    slot(monkeypatch, "shared")
    config = cfg(STORAGE_BACKEND="minio", STORAGE_BUCKET="b", STORAGE_ACCESS_KEY="rw", STORAGE_SECRET_KEY="rw")
    with pytest.raises(deploy_slot.SlotConfigError):
        deploy_slot.validate(config)
    with pytest.raises(deploy_slot.SlotConfigError):
        storage_from_config(config)

    monkeypatch.setenv("LENIE_SLOT_STORAGE_ACCESS_KEY", "ro")
    monkeypatch.setenv("LENIE_SLOT_STORAGE_SECRET_KEY", "ro-secret")
    deploy_slot.validate(config)
    storage = storage_from_config(config)
    credentials = storage.client._request_signer._credentials
    assert (credentials.access_key, credentials.secret_key) == ("ro", "ro-secret")


@pytest.mark.parametrize(("mode", "database", "started"), [("shared", None, 0), ("own", "lenie-slot1", 1)])
def test_analysis_thread_starts_only_with_an_own_queue(monkeypatch, mode, database, started):
    slot(monkeypatch, mode, database)
    threads = []

    class FakeThread:
        def __init__(self, **kwargs):
            pass

        def start(self):
            threads.append(1)

    monkeypatch.setattr(chunk_review_routes, "_analysis_worker_started", False)
    monkeypatch.setattr(chunk_review_routes.threading, "Thread", FakeThread)
    chunk_review_routes.start_analysis_worker()
    assert len(threads) == started


def test_slot_never_reaches_the_whatsapp_bridge(monkeypatch):
    config = cfg(WHATSAPP_BRIDGE_URL="http://bridge", WHATSAPP_BRIDGE_TOKEN="t")
    assert deploy_slot.whatsapp_bridge(config) == ("http://bridge", "t")
    slot(monkeypatch, "own", "lenie-slot1")
    assert deploy_slot.whatsapp_bridge(config) == (None, None)


def test_slot_uses_only_its_own_openrouter_key(monkeypatch):
    config = cfg(OPENROUTER_API_KEY="prod-key", OPENROUTER_SLOT_API_KEY="slot-key")
    assert deploy_slot.openrouter_api_key(config) == "prod-key"
    slot(monkeypatch, "shared")
    assert deploy_slot.openrouter_api_key(config) == "slot-key"
    assert deploy_slot.openrouter_api_key(cfg(OPENROUTER_API_KEY="prod-key")) is None


@pytest.mark.parametrize(("mode", "database", "expected"), [("shared", None, "k"), ("own", "lenie-slot1", None)])
def test_shopping_sync_is_off_with_a_database_copy(monkeypatch, mode, database, expected):
    slot(monkeypatch, mode, database)
    assert deploy_slot.shopping_cloud_key(cfg(SHOPPING_CLOUD_SERVICE_ACCOUNT_KEY="k")) == expected


@pytest.mark.parametrize(("mode", "database"), [(None, None), ("shared", None)])
def test_migrate_refuses_outside_an_own_database_slot(monkeypatch, mode, database):
    if mode:
        slot(monkeypatch, mode, database)
    with pytest.raises(deploy_slot.SlotConfigError):
        deploy_slot.migrate()


def test_slot_worker_runs_only_listed_types_on_its_own_database(monkeypatch):
    slot(monkeypatch, "own", "lenie-slot1")

    deploy_slot.check_worker({"entity_enrichment", "link_embedding"}, scheduler=False)


@pytest.mark.parametrize(
    "job_type",
    ["feed_check", "feed_daily", "obsidian_reimport", "whatsapp_sync", "legacy_aws_pull", "gcp_ingest_pull",
     "document_prepare"],
)
def test_slot_worker_refuses_types_that_act_outside_its_database(monkeypatch, job_type):
    slot(monkeypatch, "own", "lenie-slot1")

    with pytest.raises(deploy_slot.SlotConfigError, match=job_type):
        deploy_slot.check_worker({job_type}, scheduler=False)


@pytest.mark.parametrize("mode, scheduler", [("shared", False), ("own", True)])
def test_slot_worker_refuses_shared_database_and_scheduler(monkeypatch, mode, scheduler):
    slot(monkeypatch, mode, "lenie-slot1" if mode == "own" else None)

    with pytest.raises(deploy_slot.SlotConfigError):
        deploy_slot.check_worker({"link_embedding"}, scheduler=scheduler)


def test_deploy_script_has_the_same_worker_types():
    script = Path(__file__).parents[3] / "infra" / "docker" / "nas-deploy-slot.sh"
    match = re.search(r'^SLOT_WORKER_JOB_TYPES="([^"]+)"', script.read_text(encoding="utf-8"), re.MULTILINE)

    assert set(match.group(1).split()) == deploy_slot.WORKER_JOB_TYPES
    assert deploy_slot.WORKER_JOB_TYPES <= JOB_TYPES
