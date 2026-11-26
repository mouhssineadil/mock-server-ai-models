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

Camb.AI mock endpoints (/apis/*).

Dubbing and translation: POST /apis/dub -> GET /apis/dub/{task_id} ->
GET /apis/dub-result/{run_id} or GET /apis/transcript/{run_id}/{language}.
Transcription: POST /apis/transcribe -> GET /apis/transcribe/{task_id} ->
GET /apis/transcription-result/{run_id}.
Languages: GET /apis/source-languages and /apis/target-languages (id catalogue).
"""
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    UploadFile,
)
from fastapi.responses import JSONResponse, PlainTextResponse

# The lifecycle task is looked up on the module so tests can swap it.
import jobs
from auth import require_cambai_key
from config import settings
from jobs import find_job_by_run_id, generate_job_id, jobs_store, next_run_id
from models import CAMBAI_LANGUAGES, CambAIDubRequest, CambAILanguage, CambAIStatus
from scenarios import resolve_result_url, resolve_segments, scenario_id_from_header
from storage.blob_utils import blob_manager

logger = logging.getLogger(__name__)

router = APIRouter(tags=["cambai"])

CAMBAI_STATUS_MAP = {
    "pending": CambAIStatus.PENDING,
    "processing": CambAIStatus.PENDING,
    "completed": CambAIStatus.SUCCESS,
    "failed": CambAIStatus.ERROR,
}


@router.post("/apis/dub", dependencies=[Depends(require_cambai_key)])
async def cambai_create_dub_job(
    request_body: CambAIDubRequest,
    background_tasks: BackgroundTasks,
    x_mock_scenario: Optional[str] = Header(None),
):
    """Create Camb.AI dubbing job."""
    task_id = generate_job_id("dub_")
    run_id = next_run_id()

    jobs_store[task_id] = {
        "id": task_id,
        "run_id": run_id,
        "type": "dubbing",
        "provider": "cambai",
        "video_url": request_body.video_url,
        "source_language": request_body.source_language,
        "target_languages": request_body.target_languages,
        "project_name": request_body.project_name,
        "project_description": request_body.project_description,
        "folder_id": request_body.folder_id,
        "ai_optimization": request_body.ai_optimization,
        "scenario_id": scenario_id_from_header(x_mock_scenario),
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    background_tasks.add_task(jobs.simulate_job_processing, task_id, 10)
    logger.info("Camb.AI dub created: %s -> languages %s", task_id, request_body.target_languages)

    return {"task_id": task_id}


@router.get(
    "/apis/source-languages",
    dependencies=[Depends(require_cambai_key)],
    response_model=List[CambAILanguage],
)
async def cambai_source_languages():
    """List the languages a source media can be in."""
    return CAMBAI_LANGUAGES


@router.get(
    "/apis/target-languages",
    dependencies=[Depends(require_cambai_key)],
    response_model=List[CambAILanguage],
)
async def cambai_target_languages():
    """List the languages a job can dub or translate into."""
    return CAMBAI_LANGUAGES


@router.get("/apis/dub/{task_id}", dependencies=[Depends(require_cambai_key)])
async def cambai_get_dub_status(task_id: str):
    """Get Camb.AI dubbing job status."""
    if task_id not in jobs_store:
        raise HTTPException(status_code=404, detail="Task not found")

    job = jobs_store[task_id]
    status = CAMBAI_STATUS_MAP.get(job.get("status", "pending"), CambAIStatus.PENDING)

    response: Dict[str, Any] = {"status": status}
    if status == CambAIStatus.SUCCESS:
        response["run_id"] = job.get("run_id")
    return response


@router.get("/apis/dub-result/{run_id}", dependencies=[Depends(require_cambai_key)])
async def cambai_get_dub_result(run_id: int):
    """Get Camb.AI dubbing result."""
    job = find_job_by_run_id(run_id)
    if not job:
        raise HTTPException(status_code=404, detail="Run not found")
    if job.get("status") != "completed":
        raise HTTPException(status_code=400, detail="Job not completed")

    target_langs = job.get("target_languages", [1])
    lang_label = str(target_langs[0]) if target_langs else "1"

    video_source = await resolve_result_url(job, "mp4", lang_label, settings.sample_video_url)
    audio_source = await resolve_result_url(job, "mp3", lang_label, settings.sample_video_url)

    video_url = await blob_manager.copy_blob_with_new_name(
        video_source, "cambai_dubbed", "mp4", language=lang_label,
    )
    audio_url = await blob_manager.copy_blob_with_new_name(
        audio_source, "cambai_dubbed", "mp3", language=lang_label,
    )

    transcript = await resolve_segments(job, lang_label) or [
        {
            "start": 0,
            "end": 5000,
            "text": f"Sample dubbed text in language {lang_label}",
            "speaker": "Speaker 1"
        },
        {
            "start": 5000,
            "end": 10000,
            "text": "Second segment of dubbed content",
            "speaker": "Speaker 1"
        },
        {
            "start": 10000,
            "end": 15000,
            "text": "Third segment of dubbed content",
            "speaker": "Speaker 2"
        },
    ]

    return {
        "video_url": video_url,
        "audio_url": audio_url,
        "transcript": transcript,
    }


@router.get("/apis/transcript/{run_id}/{language}", dependencies=[Depends(require_cambai_key)])
async def cambai_get_transcript(
    run_id: int,
    language: str,
    format_type: str = Query(default="txt"),
    data_type: str = Query(default="raw"),
):
    """Get Camb.AI translation transcript."""
    job = find_job_by_run_id(run_id)
    if not job:
        raise HTTPException(status_code=404, detail="Run not found")
    if job.get("status") != "completed":
        raise HTTPException(status_code=400, detail="Job not completed")

    ext = format_type if format_type in ("srt", "vtt", "txt") else "txt"

    if data_type == "file":
        source_url = await resolve_result_url(job, ext, language, settings.sample_vtt_url)
        result_url = await blob_manager.copy_blob_with_new_name(
            source_url, "transcript", ext, language=language,
        )
        return result_url

    # raw data — return plain text content
    if ext == "vtt":
        content = (
            "WEBVTT\n\n"
            f"00:00:00.000 --> 00:00:05.000\nSample transcript in {language}\n\n"
            f"00:00:05.000 --> 00:00:10.000\nSecond line of transcript\n"
        )
        media_type = "text/vtt"
    elif ext == "srt":
        content = (
            f"1\n00:00:00,000 --> 00:00:05,000\nSample transcript in {language}\n\n"
            f"2\n00:00:05,000 --> 00:00:10,000\nSecond line of transcript\n"
        )
        media_type = "application/x-subrip"
    else:
        content = f"Sample transcript in {language}\nSecond line of transcript\n"
        media_type = "text/plain"

    return PlainTextResponse(content=content, media_type=media_type)


@router.post("/apis/transcribe", dependencies=[Depends(require_cambai_key)])
async def cambai_create_transcribe_job(
    background_tasks: BackgroundTasks,
    language: int = Form(...),
    project_name: Optional[str] = Form(None),
    project_description: Optional[str] = Form(None),
    folder_id: Optional[int] = Form(None),
    media_file: Optional[UploadFile] = File(None),
    media_url: Optional[str] = Form(None),
    file: Optional[UploadFile] = File(None),
    audio_url: Optional[str] = Form(None),
    x_mock_scenario: Optional[str] = Header(None),
):
    """Create Camb.AI transcription job (multipart form)."""
    # Resolve media source: prefer non-deprecated fields
    uploaded_file = media_file or file
    source = media_url or audio_url
    if uploaded_file:
        source = f"uploaded_file_{uploaded_file.filename}"
    elif not source:
        raise HTTPException(
            status_code=422,
            detail=[{
                "loc": ["body"],
                "msg": "media_file or media_url is required",
                "type": "value_error"
            }],
        )

    task_id = generate_job_id("transcribe_")
    run_id = next_run_id()

    jobs_store[task_id] = {
        "id": task_id,
        "run_id": run_id,
        "type": "transcription",
        "provider": "cambai",
        "source": source,
        "language": language,
        "project_name": project_name,
        "project_description": project_description,
        "folder_id": folder_id,
        "scenario_id": scenario_id_from_header(x_mock_scenario),
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    background_tasks.add_task(jobs.simulate_job_processing, task_id, 5)
    logger.info("Camb.AI transcribe created: %s, language: %d", task_id, language)

    return {"task_id": task_id}


@router.get("/apis/transcribe/{task_id}", dependencies=[Depends(require_cambai_key)])
async def cambai_get_transcribe_status(task_id: str):
    """Get Camb.AI transcription job status."""
    if task_id not in jobs_store:
        raise HTTPException(status_code=404, detail="Task not found")

    job = jobs_store[task_id]
    status = CAMBAI_STATUS_MAP.get(job.get("status", "pending"), CambAIStatus.PENDING)

    response: Dict[str, Any] = {"status": status}
    if status == CambAIStatus.SUCCESS:
        response["run_id"] = job.get("run_id")
    return response


@router.get("/apis/transcription-result/{run_id}", dependencies=[Depends(require_cambai_key)])
async def cambai_get_transcription_result(
    run_id: int,
    word_level_timestamps: bool = Query(default=False),
):
    """Get Camb.AI transcription result: ``{"transcript": [segments]}``."""
    job = find_job_by_run_id(run_id)
    if not job:
        raise HTTPException(status_code=404, detail="Run not found")
    if job.get("status") != "completed":
        raise HTTPException(status_code=400, detail="Job not completed")

    segments = await resolve_segments(job, str(job.get("language", ""))) or [
        {
            "start": 0,
            "end": 5000,
            "text": "First segment of transcription",
            "speaker": "Speaker 1"
        },
        {
            "start": 5000,
            "end": 10000,
            "text": "Second segment of transcription",
            "speaker": "Speaker 1"
        },
        {
            "start": 10000,
            "end": 15000,
            "text": "Third segment of transcription",
            "speaker": "Speaker 2"
        },
    ]

    if word_level_timestamps:
        for seg in segments:
            words = seg["text"].split()
            step = (seg["end"] - seg["start"]) // max(len(words), 1)
            seg["words"] = [
                {
                    "start": seg["start"] + i * step,
                    "end": seg["start"] + (i + 1) * step,
                    "text": w
                }
                for i, w in enumerate(words)
            ]

    return JSONResponse(content={"transcript": segments})
