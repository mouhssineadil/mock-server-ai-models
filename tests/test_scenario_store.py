"""BlobScenarioStore against the real SDK, with storage unreachable."""
import time

import pytest

from config import settings
from storage.blob_utils import blob_manager
from storage.scenario_store import BlobScenarioStore, ScenarioStorageError


@pytest.fixture
def unreachable_storage(monkeypatch: pytest.MonkeyPatch):
    async def fake_token(_url):
        return "?sv=fake"

    monkeypatch.setattr(settings, "blob_endpoint", "http://127.0.0.1:9/devstoreaccount1")
    monkeypatch.setattr(blob_manager, "resolve_sas_token", fake_token)


@pytest.mark.usefixtures("unreachable_storage")
async def test_unreachable_storage_fails_fast():
    """A lookup must fail well within the Function's 30s request timeout."""
    store = BlobScenarioStore()

    started = time.monotonic()
    with pytest.raises(ScenarioStorageError):
        await store.find("s", "vtt", "source")

    assert time.monotonic() - started < 5


async def test_missing_sas_credential_raises(monkeypatch):
    async def no_token(_url):
        return None

    monkeypatch.setattr(blob_manager, "resolve_sas_token", no_token)

    with pytest.raises(ScenarioStorageError):
        await BlobScenarioStore().find("s", "vtt", "source")
