"""
Fixtures for the in-process test suite (no running server required).

The live-server scripts in this directory are marked ``live`` and are skipped
by default; see ``[tool.pytest.ini_options]`` in pyproject.toml.
"""
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio

_TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(_TESTS_DIR))
sys.path.insert(0, str(_TESTS_DIR.parent / "src"))


@pytest.fixture
def keys_file(tmp_path: Path) -> Path:
    """Throwaway key store path, so the real data/api_keys.json is untouched."""
    return tmp_path / "api_keys.json"


@pytest_asyncio.fixture
async def client(keys_file: Path, monkeypatch: pytest.MonkeyPatch):
    """An ASGI client talking to the app in-process, with an empty key store."""
    import auth
    from main import app

    monkeypatch.setattr(auth, "key_store", auth.ApiKeyStore(keys_file))
    monkeypatch.setattr(auth.settings, "auth_enabled", True)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest_asyncio.fixture
async def keys(client: httpx.AsyncClient) -> dict[str, str]:
    """Provision one user and return its per-provider keys."""
    response = await client.post("/auth/users", json={"name": "fixture-user"})
    return response.json()["keys"]


# ---------------------------------------------------------------------------
# Functional-test fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def clean_stores():
    """Every test starts and ends with no jobs, uploads or Azure translations."""
    import azure_dubbing
    import jobs

    jobs.jobs_store.clear()
    jobs.uploads_store.clear()
    azure_dubbing.clear_store()
    yield
    jobs.jobs_store.clear()
    jobs.uploads_store.clear()
    azure_dubbing.clear_store()


@pytest.fixture
def blob_copies(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """Replace the Azure copy with a fake that records each call.

    Returns the list of recorded calls; each result URL encodes its arguments
    so tests can assert on the redirect target.
    """
    from storage.blob_utils import blob_manager

    calls: list[dict] = []

    async def fake_copy(source_url, prefix, file_extension, language=None):
        calls.append({
            "source_url": source_url,
            "prefix": prefix,
            "file_extension": file_extension,
            "language": language,
        })
        return f"https://blob.test/{prefix}_{language}.{file_extension}"

    monkeypatch.setattr(blob_manager, "copy_blob_with_new_name", fake_copy)
    return calls


@pytest.fixture
def instant_jobs(monkeypatch: pytest.MonkeyPatch):
    """Run the real job lifecycle with no delays.

    The ASGI transport awaits background tasks before returning, so a job is
    already completed by the time its create request comes back.
    """
    import jobs

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(jobs, "asyncio", SimpleNamespace(sleep=no_sleep))


@pytest.fixture
def stalled_jobs(monkeypatch: pytest.MonkeyPatch):
    """Never advance jobs, so they stay pending for the whole test."""
    import jobs

    async def do_nothing(_job_id, _duration_seconds=5):
        return None

    monkeypatch.setattr(jobs, "simulate_job_processing", do_nothing)


@pytest.fixture
def lingopal_headers(keys: dict[str, str]) -> dict[str, str]:
    return {"X-API-Key": keys["lingopal"]}


@pytest.fixture
def cambai_headers(keys: dict[str, str]) -> dict[str, str]:
    return {"x-api-key": keys["cambai"]}


@pytest.fixture
def azure_headers(keys: dict[str, str]) -> dict[str, str]:
    return {"Ocp-Apim-Subscription-Key": keys["azure"]}


@pytest.fixture
def instant_azure(monkeypatch: pytest.MonkeyPatch):
    """Azure translations and iterations succeed as soon as they are created."""
    from config import settings

    monkeypatch.setattr(settings, "azure_start_delay", 0.0)
    monkeypatch.setattr(settings, "azure_translation_processing_time", 0.0)
    monkeypatch.setattr(settings, "azure_iteration_processing_time", 0.0)


# ---------------------------------------------------------------------------
# Scenario fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def scenario_store(monkeypatch: pytest.MonkeyPatch):
    """In-memory scenario storage, so no test ever reaches real blob storage."""
    import scenarios
    from storage.scenario_store import MemoryScenarioStore

    store = MemoryScenarioStore()
    monkeypatch.setattr(scenarios, "scenario_store", store)
    return store


@pytest.fixture
def broken_scenario_store(monkeypatch: pytest.MonkeyPatch):
    """Scenario storage that fails every call, like a missing SAS credential."""
    import scenarios
    from storage.scenario_store import ScenarioStorageError

    class BrokenStore:
        async def _fail(self, *args, **kwargs):
            raise ScenarioStorageError("no SAS credential")

        put = find = read = list_files = delete = _fail

    store = BrokenStore()
    monkeypatch.setattr(scenarios, "scenario_store", store)
    return store
