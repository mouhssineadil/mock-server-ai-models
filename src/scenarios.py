"""
This software has been developed by Mediakind.

Copyright (c) 2026 Mediakind.

COPYRIGHT:
    This file is the property of Mediakind.
    It cannot be copied, used, or modified without obtaining
    an authorization from the authors or a mandated
    member of Mediakind.
    If such an authorization is provided, any modified version or
    copy of the software must contain this header.

 WARRANTIES:
    This software is made available by the authors in the hope
    that it will be useful, but without any warranty.
    Mediakind.com is not liable for any consequence related to the
    use of the provided software.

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
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > settings.scenario_max_bytes:
        raise HTTPException(status_code=413, detail="File too large")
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
    if kind not in FileKind.__members__:
        logger.warning("Scenario %s: unsupported file type %r; using default",
                       scenario_id, kind)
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
        logger.warning("Scenario %s VTT for %s has no cues", scenario_id, candidate)
    logger.warning("Scenario %s has no usable vtt for language %s; using default",
                   scenario_id, lang)
    return None
