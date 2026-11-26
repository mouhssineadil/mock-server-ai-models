# Mock Expected Results ("Scenarios") Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a tester upload expected result files to the mock server under an id, pass that id as the pipeline extra `mock_scenario_id`, and have the mock return those files (instead of the fixed samples) when the Lingopal / Camb.AI job completes.

**Architecture:** The mock stores scenario files in blob storage (`mock-scenarios/{id}/{kind}/{lang}.{kind}`) behind a small `ScenarioStore` interface (blob in prod, in-memory in tests). The Azure Function adds an `X-Mock-Scenario` header on the job-creating request when `options.mock_scenario_id` is set; the mock saves it on the job and a single resolver picks the scenario file (exact language → `source` → default sample) at download time. Camb.AI JSON transcript endpoints convert the scenario VTT into segments.

**Tech Stack:** Python 3.13, FastAPI, pytest + pytest-asyncio (auto mode), httpx ASGI client, azure-storage-blob (aio); Function side: Azure Durable Functions, httpx, respx.

**Spec:** `docs/superpowers/specs/2026-10-22-mock-expected-results-design.md` (in `mock-server-ai-models`)

**Repos:**
- `MOCK` = `/Users/adil.mouhssine/work/mock-server-ai-models` — Tasks 1–6
- `FUNC` = `/Users/adil.mouhssine/work/ai-connect-cloud-functions` — Tasks 7–8
- `mk-brain` — Task 9 (manual end-to-end check, no code)

**Prerequisites (decide before Task 1):**
- `MOCK` has **no commits yet** (everything untracked). Make a baseline commit of the current code first (or tell the executor to skip the commit steps) so this feature's commits are reviewable on their own.
- `FUNC` is on `bug_fix_issue_with_env_variable` with uncommitted changes in `build/run_local.sh` and `local.settings.json`. Branch from `main` (e.g. `feat/mock-scenario-header`) and do not commit those two files.

Run tests with `uv run pytest -q` from each repo root (MOCK baseline: 128 passed; FUNC baseline: 141 passed).

## Global Constraints

- Header name: `X-Mock-Scenario`. Pipeline extra / Function option name: `mock_scenario_id`.
- Scenario id: `^[A-Za-z0-9_-]{1,64}$`. Language: `^[A-Za-z0-9_-]{1,16}$` (provider language code, or `source`). Kind: one of `vtt`, `mp4`, `mp3`, `wav`.
- Blob layout: `mock-scenarios/{id}/{kind}/{lang}.{kind}` in `settings.blob_container`; `created_at` stored as blob metadata.
- Admin scenario routes are open (no API key), like existing `/admin/*`.
- Resolution order: exact language → `source` → current default sample; missing scenario file never fails a job (warning log only).
- Jobs without the header / option behave exactly as today; real providers never get the header unless the option is set.
- Header is sent on the **job-creation** request only (`start_job`, and the Camb.AI transcription upload).
- Camb.AI segments from VTT: `{"start": ms, "end": ms, "text": str, "speaker": "Speaker 1"}`; multi-line cue text joined with a space; cue ids and `NOTE` blocks ignored.
- No automatic expiry in this iteration.

## Review Focus

1. **Blob storage unreachable at download time** (no SAS credential, network error) → the job still returns the default sample (302 as today), never a 500. Test in Task 4 (`test_storage_error_falls_back_to_default`).
2. **Malformed `X-Mock-Scenario` header** (spaces, `/`, >64 chars) → header ignored, job created normally with no scenario. Test in Task 3 (`test_invalid_header_is_ignored`).
3. **Unsafe `language` query on download** (`../x`, `a/b`) → never used to build a blob name; treated as `source`. Test in Task 4 (`test_unsafe_language_is_treated_as_source`).
4. **Real-world VTT quirks** (UTF-8 BOM, CRLF, hour-less timestamps `00:01.000`, cue settings after the end time) → parsed correctly. Test in Task 1 (`test_handles_bom_crlf_short_timestamps_and_settings`).
5. **Scenario VTT with zero cues** used for Camb.AI JSON endpoints → fall back to the default segments with a warning, not an empty transcript. Test in Task 4 (`test_resolve_segments_with_no_cues_returns_none`).

---

## File Structure

MOCK:
- Create `src/vtt.py` — pure VTT → segments conversion.
- Create `src/storage/scenario_store.py` — `ScenarioStore` protocol, `MemoryScenarioStore`, `BlobScenarioStore`, `ScenarioStorageError`.
- Create `src/scenarios.py` — admin router, header parsing, `resolve_result_url`, `resolve_segments`, module-level `scenario_store`.
- Modify `src/config.py` — `scenario_max_bytes`.
- Modify `src/main.py` — mount the scenarios router.
- Modify `src/lingopal.py` — record scenario on create; resolve on downloads.
- Modify `src/cambai.py` — record scenario on create; resolve files and segments.
- Modify `tests/conftest.py` — `scenario_store` (autouse) and `broken_scenario_store` fixtures.
- Create `tests/test_vtt.py`, `tests/test_scenarios_admin.py`, `tests/test_scenario_resolution.py`, `tests/test_functional_scenarios.py`.
- Modify `README.md` — tester workflow.

FUNC:
- Create `mock_scenario.py` — `mock_scenario_headers()`.
- Modify `provider_client.py` (`_make_request`), `file_transfer_service.py` (`upload_to_provider_direct`, `transfer_to_provider_with_fields`), `activities.py` (`upload_file_activity`), `orchestrator.py` (upload activity input).
- Create `tests/test_mock_scenario.py`; extend `tests/test_provider_client.py`, `tests/test_file_transfer_service.py`, `tests/test_activities.py`.

---

### Task 1: VTT → Camb.AI segments converter (MOCK)

**Files:**
- Create: `src/vtt.py`
- Test: `tests/test_vtt.py`

**Interfaces:**
- Produces: `vtt_to_segments(text: str, speaker: str = "Speaker 1") -> list[dict]` — each dict `{"start": int, "end": int, "text": str, "speaker": str}`, times in ms.

- [ ] **Step 1: Write the failing tests**

`tests/test_vtt.py`:

```python
"""Tests for the WebVTT -> Camb.AI segment converter."""
from vtt import vtt_to_segments


def test_converts_cues_to_ms_segments():
    text = (
        "WEBVTT\n\n"
        "00:00:00.000 --> 00:00:01.500\nHello\n\n"
        "00:00:01.500 --> 00:01:02.250\nWorld\n"
    )

    assert vtt_to_segments(text) == [
        {"start": 0, "end": 1500, "text": "Hello", "speaker": "Speaker 1"},
        {"start": 1500, "end": 62250, "text": "World", "speaker": "Speaker 1"},
    ]


def test_ignores_cue_ids_and_note_blocks_and_joins_lines():
    text = (
        "WEBVTT\n\n"
        "NOTE this is a comment\nspanning lines\n\n"
        "cue-1\n00:00:01.000 --> 00:00:02.000\nfirst line\nsecond line\n"
    )

    assert vtt_to_segments(text) == [
        {"start": 1000, "end": 2000, "text": "first line second line", "speaker": "Speaker 1"},
    ]


def test_handles_bom_crlf_short_timestamps_and_settings():
    text = "﻿WEBVTT\r\n\r\n00:01.000 --> 00:02.000 align:start line:0\r\nBonjour\r\n"

    assert vtt_to_segments(text) == [
        {"start": 1000, "end": 2000, "text": "Bonjour", "speaker": "Speaker 1"},
    ]


def test_hours_are_supported():
    text = "WEBVTT\n\n01:00:00.000 --> 01:00:00.001\nlate\n"

    assert vtt_to_segments(text)[0]["start"] == 3_600_000
    assert vtt_to_segments(text)[0]["end"] == 3_600_001


def test_cue_without_text_is_skipped_and_no_cues_gives_empty_list():
    assert vtt_to_segments("WEBVTT\n\n00:00:00.000 --> 00:00:01.000\n\n") == []
    assert vtt_to_segments("not a vtt at all") == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_vtt.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'vtt'`

- [ ] **Step 3: Implement**

`src/vtt.py` (copy the copyright header block from `src/admin.py` lines 1-18 to the top, then):

```python
"""Minimal WebVTT -> Camb.AI segment conversion for scenario transcripts."""
import re
from typing import Dict, List

_TIMING = re.compile(
    r"^\s*((?:\d+:)?\d{2}:\d{2}\.\d{3})\s+-->\s+((?:\d+:)?\d{2}:\d{2}\.\d{3})"
)


def _to_ms(timestamp: str) -> int:
    parts = timestamp.split(":")
    hours = int(parts[0]) if len(parts) == 3 else 0
    minutes = int(parts[-2])
    seconds = float(parts[-1])
    return round(((hours * 60 + minutes) * 60 + seconds) * 1000)


def vtt_to_segments(text: str, speaker: str = "Speaker 1") -> List[Dict]:
    """Convert WebVTT cues to ``{start, end, text, speaker}`` segments (ms).

    Blocks without a timing line (header, NOTE, STYLE) are skipped, as are cue
    identifiers and cues with no text. Multi-line cue text is joined with a space.
    """
    text = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    segments: List[Dict] = []
    for block in re.split(r"\n\s*\n", text):
        lines = [line for line in block.split("\n") if line.strip()]
        for index, line in enumerate(lines):
            match = _TIMING.match(line)
            if not match:
                continue
            body = " ".join(part.strip() for part in lines[index + 1:])
            if body:
                segments.append({
                    "start": _to_ms(match[1]),
                    "end": _to_ms(match[2]),
                    "text": body,
                    "speaker": speaker,
                })
            break
    return segments
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_vtt.py -q`
Expected: 5 passed

- [ ] **Step 5: Commit**

```bash
git add src/vtt.py tests/test_vtt.py
git commit -m "feat: add WebVTT to Camb.AI segment converter"
```

---

### Task 2: Scenario store and admin API (MOCK)

**Files:**
- Create: `src/storage/scenario_store.py`
- Create: `src/scenarios.py`
- Modify: `src/config.py` (Settings, after `sample_vtt_filename`)
- Modify: `src/main.py:34-40` (imports) and `:131-135` (routers)
- Modify: `tests/conftest.py` (append fixtures)
- Test: `tests/test_scenarios_admin.py`

**Interfaces:**
- Consumes: `vtt_to_segments` (Task 1) — imported here, used in Task 4.
- Produces (used by Tasks 3–5):
  - `storage.scenario_store.ScenarioStorageError(Exception)`
  - `storage.scenario_store.MemoryScenarioStore` with async `put(scenario_id, kind, lang, content: bytes) -> str`, `find(scenario_id, kind, lang) -> Optional[str]`, `read(scenario_id, kind, lang) -> Optional[bytes]`, `list_files(scenario_id) -> list[dict]`, `delete(scenario_id) -> int`. Memory URLs look like `memory://mock-scenarios/{id}/{kind}/{lang}.{kind}`.
  - `storage.scenario_store.BlobScenarioStore` — same methods, URLs `{settings.blob_base_url}/mock-scenarios/...`.
  - `scenarios.scenario_store` (module global, swapped by tests), `scenarios.SCENARIO_HEADER = "X-Mock-Scenario"`, `scenarios.LANG_PATTERN`, `scenarios.scenario_id_from_header(value: Optional[str]) -> Optional[str]`, `scenarios.router`.
  - Fixtures `scenario_store` (autouse, returns the `MemoryScenarioStore`) and `broken_scenario_store`.

- [ ] **Step 1: Add the test fixtures**

Append to `tests/conftest.py`:

```python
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
```

- [ ] **Step 2: Write the failing tests**

`tests/test_scenarios_admin.py`:

```python
"""Tests for the scenario admin API (/admin/scenarios/*)."""
import pytest

from config import settings

VTT = b"WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nHi\n"


async def _put(client, path: str, content: bytes = VTT):
    return await client.put(f"/admin/scenarios/{path}", content=content)


async def test_put_stores_file_and_list_shows_it(client):
    response = await _put(client, "roi-1/files/vtt/fr-FR")

    assert response.status_code == 201
    assert response.json() == {
        "scenario_id": "roi-1",
        "kind": "vtt",
        "lang": "fr-FR",
        "size": len(VTT),
        "url": "memory://mock-scenarios/roi-1/vtt/fr-FR.vtt",
    }
    listed = await client.get("/admin/scenarios/roi-1")
    assert listed.status_code == 200
    files = listed.json()["files"]
    assert [(f["kind"], f["lang"], f["size"]) for f in files] == [("vtt", "fr-FR", len(VTT))]
    assert files[0]["created_at"]


async def test_put_again_replaces_the_file(client, scenario_store):
    await _put(client, "roi-1/files/vtt/source", b"WEBVTT\n\nold")
    await _put(client, "roi-1/files/vtt/source", b"WEBVTT\n\nnew")

    assert await scenario_store.read("roi-1", "vtt", "source") == b"WEBVTT\n\nnew"


async def test_delete_removes_all_files(client):
    await _put(client, "roi-1/files/vtt/source")
    await _put(client, "roi-1/files/mp4/fr-FR", b"\x00\x01")

    deleted = await client.delete("/admin/scenarios/roi-1")

    assert deleted.status_code == 200
    assert deleted.json() == {"scenario_id": "roi-1", "deleted": 2}
    assert (await client.get("/admin/scenarios/roi-1")).status_code == 404


async def test_unknown_scenario_is_404(client):
    assert (await client.get("/admin/scenarios/nope")).status_code == 404
    assert (await client.delete("/admin/scenarios/nope")).status_code == 404


@pytest.mark.parametrize("path", [
    "bad.id/files/vtt/source",          # id with a dot
    f"{'a' * 65}/files/vtt/source",     # id too long
    "roi-1/files/srt/source",           # unsupported kind
    "roi-1/files/vtt/fr.FR",            # lang with a dot
    f"roi-1/files/vtt/{'a' * 17}",      # lang too long
])
async def test_invalid_path_parts_are_422(client, path):
    assert (await _put(client, path)).status_code == 422


async def test_empty_body_is_422(client):
    assert (await _put(client, "roi-1/files/vtt/source", b"")).status_code == 422


async def test_too_large_body_is_413(client, monkeypatch):
    monkeypatch.setattr(settings, "scenario_max_bytes", 4)

    assert (await _put(client, "roi-1/files/vtt/source", b"12345")).status_code == 413


@pytest.mark.usefixtures("broken_scenario_store")
async def test_storage_failure_is_503(client):
    assert (await _put(client, "roi-1/files/vtt/source")).status_code == 503
    assert (await client.get("/admin/scenarios/roi-1")).status_code == 503
    assert (await client.delete("/admin/scenarios/roi-1")).status_code == 503


def test_header_parsing():
    from scenarios import scenario_id_from_header

    assert scenario_id_from_header("roi-1") == "roi-1"
    assert scenario_id_from_header("  roi-1 ") == "roi-1"
    assert scenario_id_from_header(None) is None
    assert scenario_id_from_header("") is None
    assert scenario_id_from_header("a/b") is None
    assert scenario_id_from_header("a" * 65) is None
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `uv run pytest tests/test_scenarios_admin.py -q`
Expected: errors with `ModuleNotFoundError: No module named 'scenarios'` (the autouse fixture imports it).

- [ ] **Step 4: Add the size setting**

In `src/config.py`, inside `Settings`, after `sample_vtt_filename`:

```python
    # Largest expected-result file accepted by PUT /admin/scenarios/... (bytes)
    scenario_max_bytes: int = 200 * 1024 * 1024
```

- [ ] **Step 5: Implement the store**

`src/storage/scenario_store.py` (copyright header from `src/admin.py`, then):

```python
"""
Storage for per-test expected results ("scenarios").

Files live in blob storage under ``mock-scenarios/{id}/{kind}/{lang}.{kind}`` so
every replica sees them. ``MemoryScenarioStore`` is the drop-in used by tests.
"""
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Dict, List, Optional, Protocol

from config import settings
from .blob_async import AzureBlobStorageManager
from .blob_utils import blob_manager

logger = logging.getLogger(__name__)

SCENARIO_PREFIX = "mock-scenarios"
CONTENT_TYPES = {
    "vtt": "text/vtt",
    "mp4": "video/mp4",
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
}


class ScenarioStorageError(Exception):
    """Scenario storage is not configured or not reachable."""


def blob_name(scenario_id: str, kind: str, lang: str) -> str:
    return f"{SCENARIO_PREFIX}/{scenario_id}/{kind}/{lang}.{kind}"


def _parse_blob_name(name: str) -> Optional[Dict[str, str]]:
    parts = name.split("/")
    if len(parts) != 4 or parts[0] != SCENARIO_PREFIX:
        return None
    lang, _, _ = parts[3].rpartition(".")
    return {"kind": parts[2], "lang": lang}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ScenarioStore(Protocol):
    async def put(self, scenario_id: str, kind: str, lang: str, content: bytes) -> str: ...
    async def find(self, scenario_id: str, kind: str, lang: str) -> Optional[str]: ...
    async def read(self, scenario_id: str, kind: str, lang: str) -> Optional[bytes]: ...
    async def list_files(self, scenario_id: str) -> List[Dict]: ...
    async def delete(self, scenario_id: str) -> int: ...


class MemoryScenarioStore:
    """Process-local store for tests."""

    def __init__(self):
        self._files: Dict[str, Dict] = {}

    async def put(self, scenario_id: str, kind: str, lang: str, content: bytes) -> str:
        name = blob_name(scenario_id, kind, lang)
        self._files[name] = {"content": content, "created_at": _now()}
        return f"memory://{name}"

    async def find(self, scenario_id: str, kind: str, lang: str) -> Optional[str]:
        name = blob_name(scenario_id, kind, lang)
        return f"memory://{name}" if name in self._files else None

    async def read(self, scenario_id: str, kind: str, lang: str) -> Optional[bytes]:
        entry = self._files.get(blob_name(scenario_id, kind, lang))
        return entry["content"] if entry else None

    async def list_files(self, scenario_id: str) -> List[Dict]:
        prefix = f"{SCENARIO_PREFIX}/{scenario_id}/"
        return [
            {**_parse_blob_name(name), "size": len(entry["content"]),
             "created_at": entry["created_at"]}
            for name, entry in sorted(self._files.items())
            if name.startswith(prefix)
        ]

    async def delete(self, scenario_id: str) -> int:
        prefix = f"{SCENARIO_PREFIX}/{scenario_id}/"
        names = [name for name in self._files if name.startswith(prefix)]
        for name in names:
            del self._files[name]
        return len(names)


class BlobScenarioStore:
    """Scenario files in the configured blob container (shared by all replicas)."""

    @asynccontextmanager
    async def _container(self):
        container_url = settings.blob_base_url
        token = await blob_manager.resolve_sas_token(container_url)
        if not token:
            raise ScenarioStorageError(f"No SAS credential for {container_url}")
        try:
            async with AzureBlobStorageManager.create(
                container_url, token.lstrip("?")
            ) as manager:
                yield manager._client.get_container_client(settings.blob_container)
        except ScenarioStorageError:
            raise
        except Exception as e:
            raise ScenarioStorageError(str(e)) from e

    @staticmethod
    def _url(name: str) -> str:
        return f"{settings.blob_base_url}/{name}"

    async def put(self, scenario_id: str, kind: str, lang: str, content: bytes) -> str:
        from azure.storage.blob import ContentSettings

        name = blob_name(scenario_id, kind, lang)
        async with self._container() as container:
            await container.upload_blob(
                name,
                content,
                overwrite=True,
                metadata={"created_at": _now()},
                content_settings=ContentSettings(content_type=CONTENT_TYPES.get(kind)),
            )
        return self._url(name)

    async def find(self, scenario_id: str, kind: str, lang: str) -> Optional[str]:
        name = blob_name(scenario_id, kind, lang)
        async with self._container() as container:
            exists = await container.get_blob_client(name).exists()
        return self._url(name) if exists else None

    async def read(self, scenario_id: str, kind: str, lang: str) -> Optional[bytes]:
        name = blob_name(scenario_id, kind, lang)
        async with self._container() as container:
            blob = container.get_blob_client(name)
            if not await blob.exists():
                return None
            stream = await blob.download_blob()
            return await stream.readall()

    async def list_files(self, scenario_id: str) -> List[Dict]:
        files: List[Dict] = []
        async with self._container() as container:
            async for props in container.list_blobs(
                name_starts_with=f"{SCENARIO_PREFIX}/{scenario_id}/", include=["metadata"]
            ):
                parsed = _parse_blob_name(props.name)
                if parsed:
                    files.append({
                        **parsed,
                        "size": props.size,
                        "created_at": (props.metadata or {}).get("created_at"),
                    })
        return files

    async def delete(self, scenario_id: str) -> int:
        async with self._container() as container:
            names = [
                props.name
                async for props in container.list_blobs(
                    name_starts_with=f"{SCENARIO_PREFIX}/{scenario_id}/"
                )
            ]
            for name in names:
                await container.delete_blob(name)
        return len(names)
```

- [ ] **Step 6: Implement the router and header parsing**

`src/scenarios.py` (copyright header from `src/admin.py`, then):

```python
"""
Per-test expected results ("scenarios").

A tester uploads expected files under an id, sets ``mock_scenario_id`` in the
pipeline extras, and the Azure Function forwards it as ``X-Mock-Scenario`` on
job creation. Downloads for that job then return the scenario's files instead
of the default samples (see ``resolve_result_url`` / ``resolve_segments``).
"""
import logging
import re
from enum import Enum
from typing import Dict, List, Optional

from fastapi import APIRouter, HTTPException, Path, Request

from config import settings
from storage.scenario_store import BlobScenarioStore, ScenarioStorageError, ScenarioStore
from vtt import vtt_to_segments

logger = logging.getLogger(__name__)

router = APIRouter(tags=["scenarios"])

SCENARIO_HEADER = "X-Mock-Scenario"
SCENARIO_ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"
LANG_PATTERN = r"^[A-Za-z0-9_-]{1,16}$"

# Swapped for a MemoryScenarioStore in tests; always looked up on the module.
scenario_store: ScenarioStore = BlobScenarioStore()


class FileKind(str, Enum):
    vtt = "vtt"
    mp4 = "mp4"
    mp3 = "mp3"
    wav = "wav"


def scenario_id_from_header(value: Optional[str]) -> Optional[str]:
    """Return a valid scenario id from the header value, or None."""
    if not value or not value.strip():
        return None
    value = value.strip()
    if re.fullmatch(SCENARIO_ID_PATTERN, value):
        return value
    logger.warning("Ignoring invalid %s header: %r", SCENARIO_HEADER, value[:80])
    return None


def _unavailable(e: ScenarioStorageError) -> HTTPException:
    logger.error("Scenario storage unavailable: %s", e)
    return HTTPException(status_code=503, detail=f"Scenario storage unavailable: {e}")


@router.put("/admin/scenarios/{scenario_id}/files/{kind}/{lang}", status_code=201)
async def put_scenario_file(
    request: Request,
    kind: FileKind,
    scenario_id: str = Path(pattern=SCENARIO_ID_PATTERN),
    lang: str = Path(pattern=LANG_PATTERN),
):
    content = await request.body()
    if not content:
        raise HTTPException(status_code=422, detail="Empty file")
    if len(content) > settings.scenario_max_bytes:
        raise HTTPException(status_code=413, detail="File too large")
    try:
        url = await scenario_store.put(scenario_id, kind.value, lang, content)
    except ScenarioStorageError as e:
        raise _unavailable(e)
    logger.info("Scenario file stored: %s %s/%s (%d bytes)",
                scenario_id, kind.value, lang, len(content))
    return {
        "scenario_id": scenario_id,
        "kind": kind.value,
        "lang": lang,
        "size": len(content),
        "url": url,
    }


@router.get("/admin/scenarios/{scenario_id}")
async def get_scenario(scenario_id: str = Path(pattern=SCENARIO_ID_PATTERN)):
    try:
        files = await scenario_store.list_files(scenario_id)
    except ScenarioStorageError as e:
        raise _unavailable(e)
    if not files:
        raise HTTPException(status_code=404, detail="Scenario not found")
    return {"scenario_id": scenario_id, "files": files}


@router.delete("/admin/scenarios/{scenario_id}")
async def delete_scenario(scenario_id: str = Path(pattern=SCENARIO_ID_PATTERN)):
    try:
        deleted = await scenario_store.delete(scenario_id)
    except ScenarioStorageError as e:
        raise _unavailable(e)
    if not deleted:
        raise HTTPException(status_code=404, detail="Scenario not found")
    logger.warning("Scenario deleted: %s (%d files)", scenario_id, deleted)
    return {"scenario_id": scenario_id, "deleted": deleted}
```

(`vtt_to_segments`, `Dict`, `List` are used by Task 4's resolvers in this same module; if flake8 complains about unused imports before Task 4, add them in Task 4 instead.)

- [ ] **Step 7: Mount the router**

In `src/main.py`, add `import scenarios` after `import lingopal` (line 37), and after `app.include_router(admin.router)`:

```python
app.include_router(scenarios.router)
```

- [ ] **Step 8: Run tests**

Run: `uv run pytest tests/test_scenarios_admin.py -q` → all pass.
Run: `uv run pytest -q` → 128 + new tests pass, nothing else changes.

- [ ] **Step 9: Commit**

```bash
git add src/storage/scenario_store.py src/scenarios.py src/config.py src/main.py tests/conftest.py tests/test_scenarios_admin.py
git commit -m "feat: add scenario store and admin API for expected results"
```

---

### Task 3: Record the scenario id on job creation (MOCK)

**Files:**
- Modify: `src/lingopal.py` — `lingopal_create_video_job` (job dict ~`:255`), `lingopal_create_subtitle_job` (job dict ~`:375`)
- Modify: `src/cambai.py` — imports (`:13-22`), `cambai_create_dub_job` (`:44`), `cambai_create_transcribe_job` (`:180`)
- Test: `tests/test_functional_scenarios.py` (new; Tasks 4–5 append to it)

**Interfaces:**
- Consumes: `scenarios.SCENARIO_HEADER`, `scenarios.scenario_id_from_header` (Task 2).
- Produces: every Lingopal / Camb.AI job dict has key `"scenario_id": Optional[str]`.

- [ ] **Step 1: Write the failing tests**

`tests/test_functional_scenarios.py`:

```python
"""
End-to-end behaviour of scenarios: X-Mock-Scenario on job creation selects the
expected files returned at download time.
"""
import pytest

import jobs
from config import settings

pytestmark = pytest.mark.usefixtures("blob_copies")

SCENARIO = {"X-Mock-Scenario": "roi-1"}
VTT = b"WEBVTT\n\n00:00:00.000 --> 00:00:02.000\nExpected line\n"


async def _lingopal_video(client, headers) -> str:
    response = await client.post("/v1/videos/", headers=headers, json={
        "name": "n", "languages": "fr-FR", "source_url": "https://example.com/v.mp4",
    })
    assert response.status_code == 200
    return response.json()["id"]


async def _lingopal_subtitles(client, headers) -> str:
    response = await client.post("/v1/subtitles/", headers=headers, json={
        "languages": "fr-FR", "source_url": "https://example.com/v.mp4",
    })
    assert response.status_code == 200
    return response.json()["id"]


async def _cambai_dub(client, headers) -> str:
    response = await client.post("/apis/dub", headers=headers, json={
        "video_url": "https://example.com/v.mp4", "target_languages": [76],
    })
    assert response.status_code == 200
    return response.json()["task_id"]


async def _cambai_transcribe(client, headers) -> str:
    response = await client.post("/apis/transcribe", headers=headers, data={
        "language": "1", "media_url": "https://example.com/a.mp4",
    })
    assert response.status_code == 200
    return response.json()["task_id"]


# ---------------------------------------------------------------------------
# Job creation records the scenario
# ---------------------------------------------------------------------------

@pytest.mark.usefixtures("stalled_jobs")
@pytest.mark.parametrize("create, headers_fixture", [
    (_lingopal_video, "lingopal_headers"),
    (_lingopal_subtitles, "lingopal_headers"),
    (_cambai_dub, "cambai_headers"),
    (_cambai_transcribe, "cambai_headers"),
])
async def test_create_records_scenario_id(client, request, create, headers_fixture):
    headers = request.getfixturevalue(headers_fixture)

    with_header = await create(client, {**headers, **SCENARIO})
    without_header = await create(client, headers)

    assert jobs.jobs_store[with_header]["scenario_id"] == "roi-1"
    assert jobs.jobs_store[without_header]["scenario_id"] is None


@pytest.mark.usefixtures("stalled_jobs")
async def test_invalid_header_is_ignored(client, lingopal_headers):
    job_id = await _lingopal_video(client, {**lingopal_headers, "X-Mock-Scenario": "a/b c"})

    assert jobs.jobs_store[job_id]["scenario_id"] is None
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_functional_scenarios.py -q`
Expected: FAIL with `KeyError: 'scenario_id'`

- [ ] **Step 3: Implement — Lingopal**

In `src/lingopal.py` add to imports:

```python
from scenarios import SCENARIO_HEADER, scenario_id_from_header
```

In `lingopal_create_video_job`, inside the `jobs_store[job_id] = {...}` dict, after `"experimental_force_accent": ...,` add:

```python
        "scenario_id": scenario_id_from_header(request.headers.get(SCENARIO_HEADER)),
```

In `lingopal_create_subtitle_job`, inside its job dict, after `"languages": language_list,` add the same line.

- [ ] **Step 4: Implement — Camb.AI**

In `src/cambai.py` add `Header` to the `from fastapi import (...)` list, and:

```python
from scenarios import scenario_id_from_header
```

Change the `cambai_create_dub_job` signature to:

```python
async def cambai_create_dub_job(
    request_body: CambAIDubRequest,
    background_tasks: BackgroundTasks,
    x_mock_scenario: Optional[str] = Header(None),
):
```

and add to its job dict after `"ai_optimization": ...,`:

```python
        "scenario_id": scenario_id_from_header(x_mock_scenario),
```

Add `x_mock_scenario: Optional[str] = Header(None),` as the last parameter of `cambai_create_transcribe_job` (after `audio_url`), and add the same `"scenario_id": ...` line to its job dict after `"folder_id": folder_id,`.

(FastAPI maps `x_mock_scenario` to the `x-mock-scenario` header; header names are case-insensitive.)

- [ ] **Step 5: Run tests**

Run: `uv run pytest tests/test_functional_scenarios.py -q` → pass. `uv run pytest -q` → all pass.

- [ ] **Step 6: Commit**

```bash
git add src/lingopal.py src/cambai.py tests/test_functional_scenarios.py
git commit -m "feat: record X-Mock-Scenario on Lingopal and Camb.AI job creation"
```

---

### Task 4: Result resolver + Lingopal downloads (MOCK)

**Files:**
- Modify: `src/scenarios.py` (add resolvers)
- Modify: `src/lingopal.py` — `lingopal_download_video` (`:293-330`), `lingopal_download_subtitle` (`:400-...`)
- Test: `tests/test_scenario_resolution.py` (new), `tests/test_functional_scenarios.py` (append)

**Interfaces:**
- Consumes: `scenario_store` methods, `vtt_to_segments`, job dict `scenario_id`.
- Produces:
  - `async resolve_result_url(job: dict, kind: str, lang: str, default_url: str) -> str`
  - `async resolve_segments(job: dict, lang: str) -> Optional[list[dict]]` (None = use the default segments)

- [ ] **Step 1: Write failing resolver tests**

`tests/test_scenario_resolution.py`:

```python
"""Unit tests for scenario result resolution."""
import pytest

import scenarios

JOB = {"scenario_id": "s"}
VTT = b"WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nHi\n"


async def test_job_without_scenario_gets_default(scenario_store):
    await scenario_store.put("s", "vtt", "fr", VTT)

    assert await scenarios.resolve_result_url({}, "vtt", "fr", "default") == "default"


async def test_exact_language_wins_over_source(scenario_store):
    await scenario_store.put("s", "vtt", "fr", VTT)
    await scenario_store.put("s", "vtt", "source", VTT)

    url = await scenarios.resolve_result_url(JOB, "vtt", "fr", "default")

    assert url == "memory://mock-scenarios/s/vtt/fr.vtt"


async def test_falls_back_to_source_language(scenario_store):
    await scenario_store.put("s", "vtt", "source", VTT)

    url = await scenarios.resolve_result_url(JOB, "vtt", "de", "default")

    assert url == "memory://mock-scenarios/s/vtt/source.vtt"


async def test_missing_file_gets_default():
    assert await scenarios.resolve_result_url(JOB, "mp4", "fr", "default") == "default"


@pytest.mark.usefixtures("broken_scenario_store")
async def test_storage_error_falls_back_to_default():
    assert await scenarios.resolve_result_url(JOB, "vtt", "fr", "default") == "default"
    assert await scenarios.resolve_segments(JOB, "fr") is None


@pytest.mark.parametrize("lang", ["../x", "a/b", "x" * 17])
async def test_unsafe_language_is_treated_as_source(scenario_store, lang):
    await scenario_store.put("s", "vtt", "source", VTT)

    url = await scenarios.resolve_result_url(JOB, "vtt", lang, "default")

    assert url == "memory://mock-scenarios/s/vtt/source.vtt"


async def test_resolve_segments_reads_scenario_vtt(scenario_store):
    await scenario_store.put("s", "vtt", "source", VTT)

    assert await scenarios.resolve_segments(JOB, "fr") == [
        {"start": 0, "end": 1000, "text": "Hi", "speaker": "Speaker 1"},
    ]


async def test_resolve_segments_with_no_cues_returns_none(scenario_store):
    await scenario_store.put("s", "vtt", "source", b"WEBVTT\n")

    assert await scenarios.resolve_segments(JOB, "fr") is None


async def test_resolve_segments_without_scenario_returns_none():
    assert await scenarios.resolve_segments({}, "fr") is None
```

- [ ] **Step 2: Append failing Lingopal download tests**

Append to `tests/test_functional_scenarios.py`:

```python
# ---------------------------------------------------------------------------
# Lingopal downloads
# ---------------------------------------------------------------------------

async def _download(client, headers, path, **params):
    response = await client.get(path, headers=headers, params=params)
    assert response.status_code == 302
    return response


@pytest.mark.usefixtures("instant_jobs")
async def test_lingopal_subtitles_return_scenario_vtt(
    client, lingopal_headers, scenario_store, blob_copies
):
    await scenario_store.put("roi-1", "vtt", "fr-FR", VTT)
    job_id = await _lingopal_subtitles(client, {**lingopal_headers, **SCENARIO})

    await _download(client, lingopal_headers,
                    f"/v1/subtitles/{job_id}/download/vtt", language="fr-FR")

    assert blob_copies[-1]["source_url"] == "memory://mock-scenarios/roi-1/vtt/fr-FR.vtt"


@pytest.mark.usefixtures("instant_jobs")
async def test_lingopal_video_returns_scenario_mp4(
    client, lingopal_headers, scenario_store, blob_copies
):
    await scenario_store.put("roi-1", "mp4", "fr-FR", b"\x00video")
    job_id = await _lingopal_video(client, {**lingopal_headers, **SCENARIO})

    await _download(client, lingopal_headers,
                    f"/v1/videos/{job_id}/download/mp4", language="fr-FR")

    assert blob_copies[-1]["source_url"] == "memory://mock-scenarios/roi-1/mp4/fr-FR.mp4"


@pytest.mark.usefixtures("instant_jobs")
async def test_lingopal_without_scenario_returns_samples(
    client, lingopal_headers, scenario_store, blob_copies
):
    await scenario_store.put("roi-1", "vtt", "source", VTT)
    subtitles = await _lingopal_subtitles(client, lingopal_headers)
    video = await _lingopal_video(client, lingopal_headers)

    await _download(client, lingopal_headers, f"/v1/subtitles/{subtitles}/download/vtt")
    await _download(client, lingopal_headers, f"/v1/videos/{video}/download/mp4")

    assert [c["source_url"] for c in blob_copies] == [
        settings.sample_vtt_url, settings.sample_video_url,
    ]


@pytest.mark.usefixtures("instant_jobs", "broken_scenario_store")
async def test_lingopal_storage_error_returns_sample(client, lingopal_headers, blob_copies):
    job_id = await _lingopal_subtitles(client, {**lingopal_headers, **SCENARIO})

    await _download(client, lingopal_headers, f"/v1/subtitles/{job_id}/download/vtt")

    assert blob_copies[-1]["source_url"] == settings.sample_vtt_url
```

- [ ] **Step 3: Run to verify failure**

Run: `uv run pytest tests/test_scenario_resolution.py tests/test_functional_scenarios.py -q`
Expected: FAIL with `AttributeError: module 'scenarios' has no attribute 'resolve_result_url'`, and the Lingopal download tests fail on `source_url` mismatch.

- [ ] **Step 4: Implement the resolvers**

Append to `src/scenarios.py` (ensure `Dict`, `List`, `vtt_to_segments` imports are present):

```python
def _candidate_langs(lang: Optional[str]) -> List[str]:
    """Exact language first (only if safe for a blob name), then ``source``."""
    if lang and re.fullmatch(LANG_PATTERN, lang) and lang != "source":
        return [lang, "source"]
    return ["source"]


async def resolve_result_url(
    job: Dict, kind: str, lang: Optional[str], default_url: str
) -> str:
    """URL of the scenario file for this job, or ``default_url``."""
    scenario_id = job.get("scenario_id")
    if not scenario_id:
        return default_url
    for candidate in _candidate_langs(lang):
        try:
            url = await scenario_store.find(scenario_id, kind, candidate)
        except ScenarioStorageError as e:
            logger.error("Scenario %s lookup failed (%s); using default", scenario_id, e)
            return default_url
        if url:
            logger.info("Scenario %s: using %s/%s", scenario_id, kind, candidate)
            return url
    logger.warning("Scenario %s has no %s file for language %s; using default",
                   scenario_id, kind, lang)
    return default_url


async def resolve_segments(job: Dict, lang: Optional[str]) -> Optional[List[Dict]]:
    """Camb.AI segments from the scenario's VTT, or None to keep the defaults."""
    scenario_id = job.get("scenario_id")
    if not scenario_id:
        return None
    for candidate in _candidate_langs(lang):
        try:
            content = await scenario_store.read(scenario_id, "vtt", candidate)
        except ScenarioStorageError as e:
            logger.error("Scenario %s read failed (%s); using default", scenario_id, e)
            return None
        if content is None:
            continue
        segments = vtt_to_segments(content.decode("utf-8", errors="replace"))
        if segments:
            return segments
        logger.warning("Scenario %s VTT for %s has no cues; using default",
                       scenario_id, candidate)
        return None
    logger.warning("Scenario %s has no vtt file for language %s; using default",
                   scenario_id, lang)
    return None
```

- [ ] **Step 5: Use it in Lingopal downloads**

In `src/lingopal.py` extend the scenarios import:

```python
from scenarios import SCENARIO_HEADER, resolve_result_url, scenario_id_from_header
```

In `lingopal_download_video`, replace

```python
    source_url = (
        settings.sample_video_url if file_type in ("mp4", "mp3", "wav")
        else settings.sample_vtt_url
    )
```

with

```python
    default_url = (
        settings.sample_video_url if file_type in ("mp4", "mp3", "wav")
        else settings.sample_vtt_url
    )
    source_url = await resolve_result_url(job, file_type, language, default_url)
```

In `lingopal_download_subtitle`, before the `copy_blob_with_new_name` call add

```python
    source_url = await resolve_result_url(job, file_type, language, settings.sample_vtt_url)
```

and pass `source_url` instead of `settings.sample_vtt_url` as the first argument of `copy_blob_with_new_name`.

- [ ] **Step 6: Run tests**

Run: `uv run pytest -q` → all pass.

- [ ] **Step 7: Commit**

```bash
git add src/scenarios.py src/lingopal.py tests/test_scenario_resolution.py tests/test_functional_scenarios.py
git commit -m "feat: return scenario files from Lingopal downloads"
```

---

### Task 5: Camb.AI results from scenarios (MOCK)

**Files:**
- Modify: `src/cambai.py` — `cambai_get_dub_result` (`:108-150`), `cambai_get_transcript` (`:153`, `data_type == "file"` branch), `cambai_get_transcription_result` (`:261`)
- Test: `tests/test_functional_scenarios.py` (append)

**Interfaces:**
- Consumes: `resolve_result_url`, `resolve_segments` (Task 4); `scenario_id` on jobs (Task 3).
- Camb.AI scenario language keys are Camb.AI numeric language ids as strings (e.g. `"76"`), or `source`.

- [ ] **Step 1: Append failing tests**

```python
# ---------------------------------------------------------------------------
# Camb.AI results
# ---------------------------------------------------------------------------

EXPECTED_SEGMENTS = [
    {"start": 0, "end": 2000, "text": "Expected line", "speaker": "Speaker 1"},
]


async def _camb_run_id(client, headers, path) -> int:
    response = await client.get(path, headers=headers)
    assert response.json()["status"] == "SUCCESS"
    return response.json()["run_id"]


@pytest.mark.usefixtures("instant_jobs")
async def test_cambai_dub_result_uses_scenario(
    client, cambai_headers, scenario_store, blob_copies
):
    await scenario_store.put("roi-1", "mp4", "76", b"\x00video")
    await scenario_store.put("roi-1", "mp3", "76", b"\x00audio")
    await scenario_store.put("roi-1", "vtt", "76", VTT)
    task_id = await _cambai_dub(client, {**cambai_headers, **SCENARIO})
    run_id = await _camb_run_id(client, cambai_headers, f"/apis/dub/{task_id}")

    result = await client.get(f"/apis/dub-result/{run_id}", headers=cambai_headers)

    assert [c["source_url"] for c in blob_copies] == [
        "memory://mock-scenarios/roi-1/mp4/76.mp4",
        "memory://mock-scenarios/roi-1/mp3/76.mp3",
    ]
    assert result.json()["transcript"] == EXPECTED_SEGMENTS


@pytest.mark.usefixtures("instant_jobs")
async def test_cambai_transcription_result_uses_scenario_vtt(
    client, cambai_headers, scenario_store
):
    await scenario_store.put("roi-1", "vtt", "source", VTT)
    task_id = await _cambai_transcribe(client, {**cambai_headers, **SCENARIO})
    run_id = await _camb_run_id(client, cambai_headers, f"/apis/transcribe/{task_id}")

    plain = await client.get(f"/apis/transcription-result/{run_id}", headers=cambai_headers)
    words = await client.get(
        f"/apis/transcription-result/{run_id}",
        headers=cambai_headers,
        params={"word_level_timestamps": "true"},
    )

    assert plain.json() == {"transcript": EXPECTED_SEGMENTS}
    assert [w["text"] for w in words.json()["transcript"][0]["words"]] == ["Expected", "line"]


@pytest.mark.usefixtures("instant_jobs")
async def test_cambai_transcript_file_uses_scenario(
    client, cambai_headers, scenario_store, blob_copies
):
    await scenario_store.put("roi-1", "vtt", "fr", VTT)
    task_id = await _cambai_dub(client, {**cambai_headers, **SCENARIO})
    run_id = await _camb_run_id(client, cambai_headers, f"/apis/dub/{task_id}")

    response = await client.get(
        f"/apis/transcript/{run_id}/fr",
        headers=cambai_headers,
        params={"format_type": "vtt", "data_type": "file"},
    )

    assert response.status_code == 200
    assert blob_copies[-1]["source_url"] == "memory://mock-scenarios/roi-1/vtt/fr.vtt"


@pytest.mark.usefixtures("instant_jobs")
async def test_cambai_without_scenario_keeps_defaults(client, cambai_headers, blob_copies):
    task_id = await _cambai_dub(client, cambai_headers)
    run_id = await _camb_run_id(client, cambai_headers, f"/apis/dub/{task_id}")

    result = await client.get(f"/apis/dub-result/{run_id}", headers=cambai_headers)

    assert [c["source_url"] for c in blob_copies] == [settings.sample_video_url] * 2
    assert result.json()["transcript"][0]["text"] == "Sample dubbed text in language 76"
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_functional_scenarios.py -q -k cambai`
Expected: the three scenario tests FAIL (sample URLs / default segments returned); `test_cambai_without_scenario_keeps_defaults` passes.

- [ ] **Step 3: Implement**

In `src/cambai.py` extend the import:

```python
from scenarios import resolve_result_url, resolve_segments, scenario_id_from_header
```

In `cambai_get_dub_result`, replace the two `copy_blob_with_new_name` calls' first argument and the hard-coded transcript:

```python
    video_source = await resolve_result_url(job, "mp4", lang_label, settings.sample_video_url)
    audio_source = await resolve_result_url(job, "mp3", lang_label, settings.sample_video_url)

    video_url = await blob_manager.copy_blob_with_new_name(
        video_source, "cambai_dubbed", "mp4", language=lang_label,
    )
    audio_url = await blob_manager.copy_blob_with_new_name(
        audio_source, "cambai_dubbed", "mp3", language=lang_label,
    )

    transcript = await resolve_segments(job, lang_label) or [
        # ... keep the three existing default segment dicts here, unchanged ...
    ]

    return {
        "video_url": video_url,
        "audio_url": audio_url,
        "transcript": transcript,
    }
```

(Move the existing three default segment dicts verbatim into the `or [...]` list.)

In `cambai_get_transcript`, in the `if data_type == "file":` branch:

```python
    if data_type == "file":
        source_url = await resolve_result_url(job, ext, language, settings.sample_vtt_url)
        result_url = await blob_manager.copy_blob_with_new_name(
            source_url, "transcript", ext, language=language,
        )
        return result_url
```

In `cambai_get_transcription_result`, change `segments = [ ...defaults... ]` to

```python
    segments = await resolve_segments(job, "source") or [
        # ... the three existing default segment dicts, unchanged ...
    ]
```

The `word_level_timestamps` block below it stays as is (it works on whichever segments were chosen).

- [ ] **Step 4: Run tests**

Run: `uv run pytest -q` → all pass (including the existing `test_dubbing_workflow` and transcription tests).

- [ ] **Step 5: Commit**

```bash
git add src/cambai.py tests/test_functional_scenarios.py
git commit -m "feat: return scenario files and transcripts from Camb.AI results"
```

---

### Task 6: Tester docs + live blob check (MOCK)

**Files:**
- Modify: `README.md` (new section "Expected results per test (scenarios)")

- [ ] **Step 1: Add the README section**

```markdown
## Expected results per test (scenarios)

Upload the files a test expects, then pass the id as the pipeline extra
`mock_scenario_id`. The Azure Function forwards it as the `X-Mock-Scenario`
header when it creates the provider job; downloads for that job return your
files instead of the default samples.

    # 1. Upload expected files (kind: vtt|mp4|mp3|wav, lang: provider code or "source")
    curl -X PUT --data-binary @expected_fr.vtt \
      https://<mock>/admin/scenarios/roi-smoke/files/vtt/fr-FR
    curl -X PUT --data-binary @expected.vtt \
      https://<mock>/admin/scenarios/roi-smoke/files/vtt/source

    # 2. Run the pipeline with the extra argument:  mock_scenario_id = roi-smoke

    # 3. Inspect / clean up
    curl https://<mock>/admin/scenarios/roi-smoke
    curl -X DELETE https://<mock>/admin/scenarios/roi-smoke

Lookup order: exact language → `source` → default sample (a warning is logged
when a scenario file is missing). Lingopal languages are locales (`fr-FR`);
Camb.AI languages are numeric ids (`76`). Camb.AI JSON transcripts are built
from the scenario VTT, so compare cues (timings + text), not raw bytes.
Files are stored in blob storage under `mock-scenarios/{id}/...` and are not
expired automatically.
```

- [ ] **Step 2: Live check of `BlobScenarioStore` (not covered by unit tests)**

With real `data/credentials.json`:

```bash
make run   # in one terminal
printf 'WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nHi\n' > /tmp/s.vtt
curl -s -X PUT --data-binary @/tmp/s.vtt localhost:8000/admin/scenarios/live-check/files/vtt/source
curl -s localhost:8000/admin/scenarios/live-check
curl -s -X DELETE localhost:8000/admin/scenarios/live-check
```

Expected: 201 with a `https://stmkiouk.blob.core.windows.net/.../mock-scenarios/live-check/vtt/source.vtt` URL, a list with one file, then `{"deleted": 1}`. If PUT returns 503, the SAS in `credentials.json` lacks write/list/delete permission on the container — fix the credential, not the code.

- [ ] **Step 3: Commit**

```bash
git add README.md
git commit -m "docs: document per-test expected results (scenarios)"
```

---

### Task 7: Forward `mock_scenario_id` as a header on start_job (FUNC)

**Files:**
- Create: `mock_scenario.py`
- Modify: `provider_client.py:342-346` (`_make_request` headers)
- Test: `tests/test_mock_scenario.py` (new), `tests/test_provider_client.py` (append to `TestProviderApiClient`)

**Interfaces:**
- Produces: `mock_scenario.mock_scenario_headers(values: Optional[Mapping[str, Any]]) -> Dict[str, str]` — `{"X-Mock-Scenario": <stripped value>}` when `values["mock_scenario_id"]` is a non-empty string, else `{}`. Constants `MOCK_SCENARIO_OPTION = "mock_scenario_id"`, `MOCK_SCENARIO_HEADER = "X-Mock-Scenario"`.

- [ ] **Step 1: Write failing tests**

`tests/test_mock_scenario.py`:

```python
"""Tests for forwarding the tester's mock scenario id."""
import pytest

from mock_scenario import mock_scenario_headers


def test_header_built_from_option():
    assert mock_scenario_headers({"mock_scenario_id": " roi-1 "}) == {"X-Mock-Scenario": "roi-1"}


@pytest.mark.parametrize("values", [None, {}, {"mock_scenario_id": ""},
                                    {"mock_scenario_id": "   "}, {"mock_scenario_id": 42}])
def test_no_header_without_a_usable_value(values):
    assert mock_scenario_headers(values) == {}
```

Append to `TestProviderApiClient` in `tests/test_provider_client.py`:

```python
    @pytest.mark.asyncio
    async def test_start_job_forwards_mock_scenario_header(self, client, mock_provider_start_success):
        job_request = JobRequest(
            provider="test_provider",
            job_type=JobType.TRANSCRIPTION,
            source_url="https://example.com/video.mp4",
            source_language="en",
            options={"mock_scenario_id": "roi-1"},
        )

        await client.start_job(job_request)

        request = mock_provider_start_success.calls.last.request
        assert request.headers["X-Mock-Scenario"] == "roi-1"

    @pytest.mark.asyncio
    async def test_start_job_without_option_sends_no_mock_header(self, client, mock_provider_start_success):
        job_request = JobRequest(
            provider="test_provider",
            job_type=JobType.TRANSCRIPTION,
            source_url="https://example.com/video.mp4",
            source_language="en",
        )

        await client.start_job(job_request)

        request = mock_provider_start_success.calls.last.request
        assert "X-Mock-Scenario" not in request.headers

    @pytest.mark.asyncio
    async def test_get_status_never_sends_mock_header(self, client, mock_provider_status_processing):
        await client.get_status("provider-job-123")

        request = mock_provider_status_processing.calls.last.request
        assert "X-Mock-Scenario" not in request.headers
```

(Check `mock_provider_status_processing` in `tests/conftest.py` for the job id its route expects and use that id in `get_status`.)

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_mock_scenario.py tests/test_provider_client.py -q`
Expected: `ModuleNotFoundError: No module named 'mock_scenario'`; after creating an empty module, the forwarding test fails with `KeyError: 'x-mock-scenario'`.

- [ ] **Step 3: Implement**

`mock_scenario.py` (same file header style as the other Function modules):

```python
"""
Forward a tester's mock scenario id to the mock provider server.

mk-brain passes pipeline extras through as job ``options``; when
``mock_scenario_id`` is set, the job-creating provider request carries it as
the ``X-Mock-Scenario`` header so the mock can return the expected results.
Real providers never see the header unless a tester sets the option.
"""
from typing import Any, Dict, Mapping, Optional

MOCK_SCENARIO_OPTION = "mock_scenario_id"
MOCK_SCENARIO_HEADER = "X-Mock-Scenario"


def mock_scenario_headers(values: Optional[Mapping[str, Any]]) -> Dict[str, str]:
    """``{"X-Mock-Scenario": id}`` if ``values`` holds a usable id, else ``{}``."""
    if not values:
        return {}
    value = values.get(MOCK_SCENARIO_OPTION)
    if isinstance(value, str) and value.strip():
        return {MOCK_SCENARIO_HEADER: value.strip()}
    return {}
```

In `provider_client.py`, import `from mock_scenario import mock_scenario_headers` and in `_make_request` right after the `if endpoint.headers: ...` block:

```python
        # Only start_job merges job options into the context, so this is
        # limited to the job-creating request.
        headers.update(mock_scenario_headers(full_context))
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest -q` → all pass.

- [ ] **Step 5: Commit**

```bash
git add mock_scenario.py provider_client.py tests/test_mock_scenario.py tests/test_provider_client.py
git commit -m "feat: forward mock_scenario_id as X-Mock-Scenario on start_job"
```

---

### Task 8: Forward the header on the Camb.AI transcription upload (FUNC)

Camb.AI transcription creates its task during the multipart upload and skips `start_job` (`orchestrator.py:187`), so the header must ride on that upload too.

**Files:**
- Modify: `orchestrator.py:122-130` (upload activity input)
- Modify: `activities.py:28-110` (`upload_file_activity`, Camb.AI transcription branch)
- Modify: `file_transfer_service.py` — `upload_to_provider_direct` (`:319`), `transfer_to_provider_with_fields` (`:504`)
- Test: `tests/test_file_transfer_service.py`, `tests/test_activities.py` (append)

**Interfaces:**
- Consumes: `mock_scenario_headers` (Task 7).
- Produces: `upload_to_provider_direct(..., extra_headers: Optional[Dict[str, str]] = None)`, `transfer_to_provider_with_fields(..., extra_headers: Optional[Dict[str, str]] = None)`; upload activity input key `"mock_scenario_id"`.

- [ ] **Step 1: Write failing tests**

Append to the test class in `tests/test_file_transfer_service.py`, next to the existing `upload_to_provider_direct` test (reuse its setup: same `service`, `sample_provider_config`, `mock_httpx` fixtures, temp file and `EndpointConfig`):

```python
    @pytest.mark.asyncio
    async def test_upload_direct_sends_extra_headers(self, service, sample_provider_config, mock_httpx, tmp_path):
        sample_provider_config.upload_file = EndpointConfig(
            url_template="{base_url}/files/upload",
            method="POST",
            response_mapping={"task_id": "task_id"},
        )
        route = mock_httpx.post("https://api.test-provider.com/v1/files/upload").mock(
            return_value=httpx.Response(200, json={"task_id": "t-1"})
        )
        path = tmp_path / "v.mp4"
        path.write_bytes(b"fake")

        with open(path, "rb") as file_obj:
            await service.upload_to_provider_direct(
                file_obj, "v.mp4", 4, sample_provider_config,
                sample_provider_config.upload_file, api_key="k",
                extra_headers={"X-Mock-Scenario": "roi-1"},
            )

        assert route.calls.last.request.headers["X-Mock-Scenario"] == "roi-1"
```

(If the existing class does not have a `service` fixture, construct the service the same way the neighbouring `upload_to_provider_direct` test does.)

Append to `tests/test_activities.py`:

```python
@pytest.mark.asyncio
async def test_cambai_transcription_upload_forwards_mock_scenario():
    from unittest.mock import AsyncMock, MagicMock, patch
    import activities

    transfer = MagicMock()
    transfer.transfer_to_provider_with_fields = AsyncMock(
        return_value={"task_id": "t-1", "duration_seconds": 1.0, "file_size": 4}
    )
    provider_config = MagicMock(upload_file=MagicMock())

    with patch.object(activities, "get_provider_config", return_value=provider_config), \
         patch.object(activities, "get_file_transfer_service", return_value=transfer):
        result = await activities.upload_file_activity({
            "provider": "cambai",
            "source_url": "https://blob/v.mp4",
            "job_type": "transcription",
            "source_language_id": 1,
            "api_key": "k",
            "mock_scenario_id": "roi-1",
        })

    assert result["success"] is True
    kwargs = transfer.transfer_to_provider_with_fields.call_args.kwargs
    assert kwargs["extra_headers"] == {"X-Mock-Scenario": "roi-1"}
```

(Check the import style at the top of `tests/test_activities.py`; if activities are called through a wrapper, follow the existing tests' pattern for invoking them.)

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_file_transfer_service.py tests/test_activities.py -q`
Expected: `TypeError: ... unexpected keyword argument 'extra_headers'` and `KeyError: 'extra_headers'`.

- [ ] **Step 3: Implement**

`file_transfer_service.py`:
- Add `extra_headers: Optional[Dict[str, str]] = None,` as the last parameter of `upload_to_provider_direct`; document it ("Extra request headers, e.g. X-Mock-Scenario"); change the post to `headers={**auth_header, **(extra_headers or {})},`.
- Add `extra_headers: Optional[Dict[str, str]] = None,` as the last parameter of `transfer_to_provider_with_fields` and pass `extra_headers=extra_headers,` to its `upload_to_provider_direct` call.

`activities.py`:
- `from mock_scenario import mock_scenario_headers`
- In the Camb.AI transcription branch, pass `extra_headers=mock_scenario_headers(activity_input),` to `transfer_to_provider_with_fields`. Add `mock_scenario_id` to the docstring's "Input" list.

`orchestrator.py` — in the `upload_file_activity` input dict add:

```python
                "mock_scenario_id": job_request.options.get("mock_scenario_id"),
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest -q` → all pass (141 baseline + new).

- [ ] **Step 5: Commit**

```bash
git add orchestrator.py activities.py file_transfer_service.py tests/test_file_transfer_service.py tests/test_activities.py
git commit -m "feat: forward X-Mock-Scenario on Camb.AI transcription upload"
```

---

### Task 9: End-to-end check through mk-brain (manual)

No code unless step 2 fails.

- [ ] **Step 1:** Deploy the mock (Task 1–6) and the Function (Tasks 7–8) to the test environment pointing at the mock (`providers.mock.json` / cloud equivalent).
- [ ] **Step 2:** Upload a distinctive VTT: `curl -X PUT --data-binary @expected.vtt https://<mock>/admin/scenarios/e2e-1/files/vtt/source`. Run a Lingopal transcription pipeline (based on `api/pipelines/Predefined_CustomModelMockServer.json`) with an extra argument `{"name": "mock_scenario_id", "value": "e2e-1"}`. If the control plane rejects the unknown argument, add to `api/models/Predefined_CustomModel*.json` → `spec.arguments`:

```json
{
    "name": "mock_scenario_id",
    "description": "Test only: id of the expected results uploaded to the mock provider server.",
    "type": "str",
    "required": false,
    "contexts": ["runtime", "global"]
}
```

- [ ] **Step 3:** Confirm the output VTT has the uploaded cues, and the mock log shows `Scenario e2e-1: using vtt/source`. Repeat with a Camb.AI transcription (cues must match; bytes may differ).
- [ ] **Step 4:** Run once without the extra and confirm the default sample is returned. `curl -X DELETE https://<mock>/admin/scenarios/e2e-1`.
- [ ] **Step 5:** Note: `providers.mock.json` Lingopal `get_result.url_template` points at the real `api.lingopal.ai` with a fixed id; if Lingopal results do not come from the mock, that template is why (out of scope here; fix separately).
