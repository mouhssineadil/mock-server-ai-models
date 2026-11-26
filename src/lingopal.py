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

Lingopal mock endpoints (/v1/*), built from data/lingopal_OpenApi.json.

Dubbing: POST /v1/videos/ (direct file, or source_url from the presigned
upload flow) -> GET /v1/videos/{id}/ -> GET /v1/videos/{id}/download/{type}.
Transcription/translation: same flow under /v1/subtitles/.
"""
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
)
from fastapi.responses import RedirectResponse

# The lifecycle task is looked up on the module so tests can swap it.
import jobs
from auth import require_lingopal_key
from config import settings
from jobs import generate_job_id, jobs_store, uploads_store
from models import (
    GetUploadUrlResponse,
    LanguageInfo,
    MediaMetadata,
    MediaTranslationResponse,
    TranslationLanguage,
    TranslationStatus,
)
from request_utils import get_base_url
from scenarios import SCENARIO_HEADER, resolve_result_url, scenario_id_from_header
from storage.blob_utils import blob_manager

logger = logging.getLogger(__name__)

router = APIRouter(tags=["lingopal"])

STATUS_MAP = {
    "pending": TranslationStatus.PROCESSING,
    "processing": TranslationStatus.PROCESSING,
    "completed": TranslationStatus.COMPLETED,
    "failed": TranslationStatus.PROCESSING,
}


def _build_languages_status(
    languages: List[str], internal_status: str
) -> List[TranslationLanguage]:
    """Build the TranslationLanguage list from a job's language codes and status."""
    mapped = STATUS_MAP.get(internal_status, TranslationStatus.PROCESSING)
    return [
        TranslationLanguage(
            status=mapped,
            language=LanguageInfo(
                locale=lang,
                language=lang.split("-")[0] if "-" in lang else lang,
            ),
        )
        for lang in languages
    ]


def _job_to_media_response(
    job_id: str, job: Dict[str, Any], default_duration: float = 120.0
) -> MediaTranslationResponse:
    """Convert an internal job dict to MediaTranslationResponse."""
    status = job.get("status", "pending")
    created = job.get("created_at")
    return MediaTranslationResponse(
        metadata=MediaMetadata(duration=default_duration) if status == "completed" else None,
        message=f"Processing {status}",
        id=job_id,
        name=job.get("name", ""),
        created_on=datetime.fromisoformat(created) if created else None,
        languages=_build_languages_status(job.get("languages", []), status),
    )


async def _parse_body(request: Request) -> Dict[str, Any]:
    """Parse request body as JSON or form data depending on Content-Type."""
    ct = request.headers.get("content-type", "")
    if "application/json" in ct:
        return await request.json()

    # Form data – values come back as str; convert booleans manually.
    form = await request.form()
    data: Dict[str, Any] = {}
    for key in form:
        val = form[key]
        # UploadFile objects are kept as-is; strings are converted
        if hasattr(val, "read"):  # UploadFile
            data[key] = val
        else:
            sval = str(val)
            if sval.lower() in ("true", "false"):
                data[key] = sval.lower() == "true"
            else:
                data[key] = sval
    return data


@router.get("/v1/uploads/", dependencies=[Depends(require_lingopal_key)])
async def lingopal_get_upload_url(
    request: Request,
    file_ext: str = Query(default="mp4"),
):
    """Get upload URL (OpenAPI: GET /v1/uploads/)."""
    upload_id = generate_job_id("upload_")
    base_url = get_base_url(request)
    upload_url = f"{base_url}/v1/uploads/{upload_id}"
    source_url = f"{base_url}/v1/uploads/{upload_id}/source"

    uploads_store[upload_id] = {
        "id": upload_id,
        "upload_url": upload_url,
        "source_url": source_url,
        "file_ext": file_ext,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "pending",
        "file_uploaded": False,
    }
    logger.info("Upload URL created: %s", upload_id)
    return GetUploadUrlResponse(upload_url=upload_url, source_url=source_url)


@router.head("/v1/uploads/{upload_id}")
async def lingopal_check_upload(upload_id: str):
    """HEAD check for upload status."""
    if upload_id not in uploads_store:
        raise HTTPException(status_code=404, detail="Upload ID not found")

    upload = uploads_store[upload_id]
    headers = {
        "X-Upload-Status": upload.get("status", "pending"),
        "X-File-Uploaded": str(upload.get("file_uploaded", False)),
    }
    if upload.get("file_uploaded"):
        headers["Content-Length"] = str(upload.get("size", 0))
    return Response(content="", headers=headers)


@router.put("/v1/uploads/{upload_id}")
async def lingopal_upload_file(
    request: Request,
    upload_id: str,
    content_type: Optional[str] = Header(None),
):
    """PUT raw binary file upload (as per OpenAPI: curl --data-binary)."""
    if upload_id not in uploads_store:
        raise HTTPException(status_code=404, detail="Upload ID not found")

    content = await request.body()
    file_size = len(content)
    file_ext = uploads_store[upload_id].get("file_ext", "mp4")
    filename = f"upload_{upload_id}.{file_ext}"

    uploads_store[upload_id].update({
        "filename": filename,
        "size": file_size,
        "content_type": content_type or f"video/{file_ext}",
        "uploaded_at": datetime.now(timezone.utc).isoformat(),
        "status": "completed",
        "file_uploaded": True,
        "url": settings.sample_video_url,
    })
    logger.info("File uploaded: %s (%d bytes)", upload_id, file_size)
    return {"message": "File uploaded successfully", "upload_id": upload_id,
            "filename": filename, "size": file_size}


@router.get("/v1/uploads/{upload_id}/source")
async def lingopal_get_source(upload_id: str):
    """Get source URL for an uploaded file."""
    if upload_id not in uploads_store:
        raise HTTPException(status_code=404, detail="Upload ID not found")

    upload = uploads_store[upload_id]
    if not upload.get("file_uploaded", False):
        raise HTTPException(status_code=400, detail="File not yet uploaded")

    return {
        "source_url": upload.get("url", settings.sample_video_url),
        "filename": upload.get("filename", "unknown"),
        "size": upload.get("size", 0),
    }


@router.get("/v1/videos/", dependencies=[Depends(require_lingopal_key)])
async def lingopal_get_videos_list():
    """List all dubbing videos."""
    results = [
        _job_to_media_response(jid, j)
        for jid, j in jobs_store.items()
        if j.get("provider") == "lingopal" and j.get("type") == "dubbing"
    ]
    logger.info("Listed %d videos", len(results))
    return results


@router.post("/v1/videos/", dependencies=[Depends(require_lingopal_key)])
async def lingopal_create_video_job(
    request: Request,
    background_tasks: BackgroundTasks,
):
    """Create dubbing job. Accepts JSON or form data."""
    data = await _parse_body(request)

    name = data.get("name")
    languages = data.get("languages")
    if not name or not languages:
        raise HTTPException(status_code=422, detail="'name' and 'languages' are required")

    source_url = data.get("source_url")
    file = data.get("file")
    if file and hasattr(file, "filename"):
        video_source = f"uploaded_file_{file.filename}"
    elif source_url:
        video_source = str(source_url)
    else:
        raise HTTPException(status_code=400, detail="'file' or 'source_url' required")

    language_list = [lang.strip() for lang in str(languages).split(",")]

    subtitle_urls_raw = data.get("subtitles_file_urls")
    subtitle_urls: list = []
    if subtitle_urls_raw:
        if isinstance(subtitle_urls_raw, list):
            subtitle_urls = subtitle_urls_raw
        else:
            subtitle_urls = [u.strip() for u in str(subtitle_urls_raw).split(",")]

    job_id = generate_job_id("video_")
    jobs_store[job_id] = {
        "id": job_id,
        "name": str(name),
        "type": "dubbing",
        "provider": "lingopal",
        "source": video_source,
        "languages": language_list,
        "burn_subtitles": data.get("burn_subtitles", False),
        "burn_subtitles_on_source": data.get("burn_subtitles_on_source", False),
        "remove_background_audio": data.get("remove_background_audio", False),
        "subtitles_file_urls": subtitle_urls,
        "prepend_ai_warning": data.get("prepend_ai_warning", False),
        "skip_translate": data.get("skip_translate", False),
        "enhance": data.get("enhance", False),
        "context_for_translation": data.get("context_for_translation"),
        "experimental_force_accent": data.get("experimental_force_accent"),
        "scenario_id": scenario_id_from_header(request.headers.get(SCENARIO_HEADER)),
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "progress": 0,
    }
    background_tasks.add_task(jobs.simulate_job_processing, job_id, 8)
    logger.info("Video job created: %s, languages: %s", job_id, language_list)
    return _job_to_media_response(job_id, jobs_store[job_id])


@router.get("/v1/videos/{video_id}/", dependencies=[Depends(require_lingopal_key)])
async def lingopal_get_video_status(
    video_id: str,
):
    """Get video job status."""
    if video_id not in jobs_store:
        raise HTTPException(status_code=404, detail="Video Not Found")
    logger.debug("Video status: %s", video_id)
    return _job_to_media_response(video_id, jobs_store[video_id])


@router.get(
    "/v1/videos/{video_id}/download/{file_type}",
    dependencies=[Depends(require_lingopal_key)],
)
async def lingopal_download_video(
    video_id: str,
    file_type: str,
    burn_subtitles_on_source: Optional[bool] = Query(None),
    language: str = Query(default="source"),
):
    """Download video result — returns 302 redirect (as real Lingopal does)."""
    if video_id not in jobs_store:
        raise HTTPException(status_code=404, detail="File Not Found")

    job = jobs_store[video_id]
    if job.get("status") != "completed":
        raise HTTPException(status_code=400, detail="Job not completed")

    default_url = (
        settings.sample_video_url if file_type in ("mp4", "mp3", "wav")
        else settings.sample_vtt_url
    )
    source_url = await resolve_result_url(job, file_type, language, default_url)
    prefix = (
        "dubbed_with_subtitles"
        if burn_subtitles_on_source and file_type == "mp4"
        else "dubbed"
    )

    logger.info(
        "Copying blob from source url %s to new url for download: %s",
        source_url, video_id
    )

    result_url = await blob_manager.copy_blob_with_new_name(
        source_url, prefix, file_type, language=language,
    )
    logger.info("Video download redirect: %s -> %s", video_id, result_url[:80])
    return RedirectResponse(url=result_url, status_code=302)


@router.get("/v1/subtitles/", dependencies=[Depends(require_lingopal_key)])
async def lingopal_get_subtitles_list():
    """List all subtitle/transcription jobs."""
    results = [
        _job_to_media_response(jid, j, default_duration=60.0)
        for jid, j in jobs_store.items()
        if j.get("provider") == "lingopal" and j.get("type") in ("transcription", "translation")
    ]
    logger.info("Listed %d subtitle jobs", len(results))
    return results


@router.post("/v1/subtitles/", dependencies=[Depends(require_lingopal_key)])
async def lingopal_create_subtitle_job(
    request: Request,
    background_tasks: BackgroundTasks,
):
    """Create subtitle/transcription job. Accepts JSON or form data."""
    data = await _parse_body(request)

    source_url = data.get("source_url")
    file = data.get("file")
    if file and hasattr(file, "read"):
        video_source = f"uploaded_file_{file.filename}"
    elif source_url:
        video_source = str(source_url)
    else:
        raise HTTPException(status_code=400, detail="'file' or 'source_url' required")

    languages_raw = data.get("languages")
    if isinstance(languages_raw, list):
        language_list = languages_raw
    elif languages_raw:
        language_list = [lang.strip() for lang in str(languages_raw).split(",")]
    else:
        language_list = ["en-US"]

    job_id = generate_job_id("subtitle_")
    job_name = data.get("name") or f"subtitle_{job_id}"

    jobs_store[job_id] = {
        "id": job_id,
        "name": str(job_name),
        "type": "transcription",
        "provider": "lingopal",
        "source": video_source,
        "languages": language_list,
        "scenario_id": scenario_id_from_header(request.headers.get(SCENARIO_HEADER)),
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "progress": 0,
    }
    background_tasks.add_task(jobs.simulate_job_processing, job_id, 5)
    logger.info("Subtitle job created: %s, languages: %s", job_id, language_list)
    return _job_to_media_response(job_id, jobs_store[job_id], default_duration=60.0)


@router.get("/v1/subtitles/{subtitle_id}/", dependencies=[Depends(require_lingopal_key)])
async def lingopal_get_subtitle_status(
    subtitle_id: str,
):
    """Get subtitle job status."""
    if subtitle_id not in jobs_store:
        raise HTTPException(status_code=404, detail="Video Not Found")
    logger.debug("Subtitle status: %s", subtitle_id)
    return _job_to_media_response(subtitle_id, jobs_store[subtitle_id], default_duration=60.0)


@router.get(
    "/v1/subtitles/{subtitle_id}/download/{file_type}",
    dependencies=[Depends(require_lingopal_key)],
)
async def lingopal_download_subtitle(
    subtitle_id: str,
    file_type: str,
    language: str = Query(default="source"),
):
    """Download subtitle result — returns 302 redirect."""
    if subtitle_id not in jobs_store:
        raise HTTPException(status_code=404, detail="File Not Found")

    job = jobs_store[subtitle_id]
    if job.get("status") != "completed":
        raise HTTPException(status_code=400, detail="Job not completed")

    source_url = await resolve_result_url(job, file_type, language, settings.sample_vtt_url)
    result_url = await blob_manager.copy_blob_with_new_name(
        source_url,
        job.get("type", "subtitle"),
        file_type,
        language=language,
    )
    logger.info("Subtitle download redirect: %s -> %s", subtitle_id, result_url[:80])
    return RedirectResponse(url=result_url, status_code=302)
