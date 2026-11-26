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

Azure Speech video translation (dubbing) mock.

Mirrors the ``/videotranslation`` REST API used by mk-brain: create a
translation, wait for it, create an iteration, wait for it, read the result
URLs. Job state is derived from elapsed time on each read, so no background
task is needed per job.

Contract notes (Azure video translation docs):
- PUT responses report ``NotStarted`` and carry ``Operation-Location``.
- GET or DELETE of an unknown translation returns ``204 No Content``.
- Errors are ``{"error": {"code": ..., "message": ...}}``.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Literal, Optional, TypeVar

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from starlette.exceptions import HTTPException as StarletteHTTPException

from auth import require_azure_key
from config import settings
from request_utils import get_base_url
from storage.blob_utils import blob_manager

logger = logging.getLogger(__name__)

ModelT = TypeVar("ModelT", bound=BaseModel)

PATH_PREFIX = "/videotranslation"
SUPPORTED_API_VERSIONS = ("2024-05-20-preview", "2025-05-20", "2026-03-01")
# Translations created with 2026-03-01+ expire 31 days after their last action.
EXPIRING_API_VERSION = "2026-03-01"
RETENTION = timedelta(days=31)

# 3-64 chars of letters, digits, '.', '_' or '-', starting and ending alphanumeric.
OPERATION_ID_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{1,62})[A-Za-z0-9]$")
LOCALE_RE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8}){1,3}$")

ERROR_CODES = {
    400: "BadRequest",
    401: "401",
    404: "NotFound",
    429: "429",
}


class TranslationInput(BaseModel):
    """``input`` of a create-translation request."""

    model_config = ConfigDict(extra="allow")

    sourceLocale: Optional[str] = None
    targetLocale: str
    voiceKind: Literal["PlatformVoice", "PersonalVoice"]
    audioFileUrl: Optional[str] = None
    videoFileUrl: Optional[str] = None
    speakerCount: Optional[int] = Field(None, ge=1)
    subtitleMaxCharCountPerSegment: Optional[int] = Field(None, ge=1)
    exportSubtitleInVideo: Optional[bool] = None
    enableLipSync: Optional[bool] = None
    autoCreateFirstIteration: Optional[bool] = None
    firstIterationInput: Optional[Dict[str, Any]] = None

    @model_validator(mode="after")
    def _check(self) -> "TranslationInput":
        if bool(self.audioFileUrl) == bool(self.videoFileUrl):
            raise ValueError("Exactly one of videoFileUrl or audioFileUrl must be provided.")
        for name in ("sourceLocale", "targetLocale"):
            locale = getattr(self, name)
            if locale is not None and not LOCALE_RE.match(locale):
                raise ValueError(f"{name} '{locale}' is not a valid locale.")
        return self


class TranslationRequest(BaseModel):
    """Request body of a create-translation request."""
    model_config = ConfigDict(extra="ignore")

    displayName: Optional[str] = None
    description: Optional[str] = None
    input: TranslationInput


class IterationRequest(BaseModel):
    """Request body of a create-iteration request."""
    model_config = ConfigDict(extra="ignore")

    description: Optional[str] = None
    input: Dict[str, Any] = Field(default_factory=dict)
    advancedInput: Optional[Dict[str, Any]] = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass
class Lifecycle:
    """NotStarted -> Running -> Succeeded/Failed, as a function of time."""

    created: datetime
    duration: float
    fails: bool = False

    def _started(self) -> datetime:
        return self.created + timedelta(seconds=settings.azure_start_delay)

    def _finished(self) -> datetime:
        return self._started() + timedelta(seconds=self.duration)

    def status(self, now: datetime) -> str:
        """Return the current status of this lifecycle."""
        if now < self._started():
            return "NotStarted"
        if now < self._finished():
            return "Running"
        return "Failed" if self.fails else "Succeeded"

    def last_action(self, now: datetime) -> datetime:
        """Return the last time this lifecycle changed status."""
        for boundary in (self._finished(), self._started()):
            if now >= boundary:
                return boundary
        return self.created


@dataclass
class IterationRecord:
    """Record of a translation iteration, including its lifecycle and result."""
    id: str
    description: Optional[str]
    input: Dict[str, Any]
    advanced_input: Optional[Dict[str, Any]]
    lifecycle: Lifecycle
    result: Optional[asyncio.Future] = None


@dataclass
class TranslationRecord:
    """Record of a translation, including its lifecycle and iterations."""
    id: str
    display_name: Optional[str]
    description: Optional[str]
    input: TranslationInput
    api_version: str
    lifecycle: Lifecycle
    operation_id: str
    iterations: Dict[str, IterationRecord] = field(default_factory=dict)


translations_store: Dict[str, TranslationRecord] = {}
operations_store: Dict[str, tuple[str, Optional[str]]] = {}


def clear_store() -> int:
    """Drop every translation and operation; returns how many translations."""
    count = len(translations_store)
    translations_store.clear()
    operations_store.clear()
    return count


def _fail_locales() -> set[str]:
    return {
        locale.strip().lower()
        for locale in settings.azure_fail_target_locales.split(",")
        if locale.strip()
    }


def _will_fail(target_locale: str, stage: str) -> bool:
    return (
        settings.azure_fail_stage == stage
        and target_locale.lower() in _fail_locales()
    )


async def _build_result(translation: TranslationRecord) -> Dict[str, Optional[str]]:
    """Result URLs of a succeeded iteration.

    The translated media echoes the input file, so a client that splits media
    into chunks gets back audio of exactly the length it sent. Subtitles are
    renamed copies of the sample VTT.
    """
    target = translation.input.targetLocale
    source = translation.input.sourceLocale or "auto"
    source_vtt, target_vtt, metadata_vtt = await asyncio.gather(
        blob_manager.copy_blob_with_new_name(
            settings.sample_vtt_url, "azure_source_subtitle", "vtt", language=source,
        ),
        blob_manager.copy_blob_with_new_name(
            settings.sample_vtt_url, "azure_target_subtitle", "vtt", language=target,
        ),
        blob_manager.copy_blob_with_new_name(
            settings.sample_vtt_url, "azure_metadata", "vtt", language=target,
        ),
    )
    return {
        "translatedAudioFileUrl": translation.input.audioFileUrl,
        "translatedVideoFileUrl": translation.input.videoFileUrl,
        "sourceLocaleSubtitleWebvttFileUrl": source_vtt,
        "targetLocaleSubtitleWebvttFileUrl": target_vtt,
        "metadataJsonWebvttFileUrl": metadata_vtt,
    }


async def _iteration_body(
    translation: TranslationRecord,
    iteration: IterationRecord,
    now: datetime,
    *,
    status: Optional[str] = None,
) -> Dict[str, Any]:
    """Return the body of a GET iteration response."""
    status = status or iteration.lifecycle.status(now)
    body: Dict[str, Any] = {
        "input": iteration.input,
        "status": status,
        "lastActionDateTime": _iso(iteration.lifecycle.last_action(now)),
        "id": iteration.id,
        "createdDateTime": _iso(iteration.lifecycle.created),
    }
    if iteration.description:
        body["description"] = iteration.description
    if status == "Succeeded":
        if iteration.result is None:
            iteration.result = asyncio.ensure_future(_build_result(translation))
        body["result"] = {
            k: v for k, v in (await iteration.result).items() if v is not None
        }
    elif status == "Failed":
        body["failureReason"] = (
            f"Mock failure: iteration to {translation.input.targetLocale} "
            "is configured to fail (AZURE_FAIL_TARGET_LOCALES)."
        )
    return body


async def _translation_body(
    translation: TranslationRecord, now: datetime, *, status: Optional[str] = None
) -> Dict[str, Any]:
    """Return the body of a GET translation response."""
    status = status or translation.lifecycle.status(now)
    last_action = translation.lifecycle.last_action(now)
    body: Dict[str, Any] = {
        "input": translation.input.model_dump(exclude_none=True),
        "status": status,
        "lastActionDateTime": _iso(last_action),
        "id": translation.id,
        "createdDateTime": _iso(translation.lifecycle.created),
    }
    if translation.display_name:
        body["displayName"] = translation.display_name
    if translation.description:
        body["description"] = translation.description
    if translation.api_version >= EXPIRING_API_VERSION:
        body["expiresDateTime"] = _iso(last_action + RETENTION)
    if status == "Failed":
        body["translationFailureReason"] = (
            f"Mock failure: translation to {translation.input.targetLocale} "
            "is configured to fail (AZURE_FAIL_TARGET_LOCALES)."
        )
    if translation.iterations:
        iterations = list(translation.iterations.values())
        body["latestIteration"] = await _iteration_body(translation, iterations[-1], now)
        succeeded = [i for i in iterations if i.lifecycle.status(now) == "Succeeded"]
        if succeeded:
            body["latestSucceededIteration"] = await _iteration_body(
                translation, succeeded[-1], now
            )
    return body


def _operation_headers(request: Request, operation_id: str, api_version: str) -> Dict[str, str]:
    return {
        "Operation-Id": operation_id,
        "Operation-Location": (
            f"{get_base_url(request)}{PATH_PREFIX}/operations/"
            f"{operation_id}?api-version={api_version}"
        ),
    }


def _bad_request(message: str) -> HTTPException:
    return HTTPException(status_code=400, detail=message)


async def _throttle() -> None:
    """Reject a share of requests with 429, as a busy Speech resource does."""
    if settings.azure_throttle_rate and random.random() < settings.azure_throttle_rate:
        raise HTTPException(
            status_code=429,
            detail="Rate limit is exceeded. Try again in 1 seconds.",
            headers={"Retry-After": "1"},
        )


def _api_version(api_version: Optional[str] = Query(None, alias="api-version")) -> str:
    if not api_version:
        raise _bad_request("The api-version query parameter is required.")
    if api_version not in SUPPORTED_API_VERSIONS:
        raise _bad_request(
            f"Unsupported api-version '{api_version}'. Supported versions: "
            f"{', '.join(SUPPORTED_API_VERSIONS)}."
        )
    return api_version


def _operation_id(operation_id: Optional[str]) -> str:
    if not operation_id:
        raise _bad_request("The Operation-Id header is required.")
    if not OPERATION_ID_RE.match(operation_id):
        raise _bad_request(
            f"Operation-Id '{operation_id}' is invalid: use 3-64 letters, digits, "
            "'.', '_' or '-', starting and ending with a letter or digit."
        )
    return operation_id


async def _parse(request: Request, model: type[ModelT]) -> ModelT:
    """Parse a request body as JSON and validate it against a Pydantic model."""
    try:
        payload = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise _bad_request("The request body is not valid JSON.") from exc
    try:
        return model.model_validate(payload)
    except ValidationError as exc:
        error = exc.errors()[0]
        location = ".".join(str(part) for part in error["loc"])
        message = error["msg"].removeprefix("Value error, ")
        raise _bad_request(
            f"{location}: {message}" if location else message
        ) from exc


def _check_operation_unused(operation_id: str, target: tuple[str, Optional[str]]) -> None:
    owner = operations_store.get(operation_id)
    if owner is not None and owner != target:
        raise _bad_request(f"Operation-Id '{operation_id}' is already in use.")


async def azure_http_exception_handler(request: Request, exc: StarletteHTTPException):
    """Render errors on the Azure routes as ``{"error": {"code", "message"}}``."""
    if not request.url.path.startswith(PATH_PREFIX):
        return await http_exception_handler(request, exc)
    if isinstance(exc.detail, dict):
        error = exc.detail
    else:
        error = {
            "code": ERROR_CODES.get(exc.status_code, str(exc.status_code)),
            "message": str(exc.detail),
        }
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": error},
        headers=getattr(exc, "headers", None),
    )


router = APIRouter(
    prefix=PATH_PREFIX,
    tags=["azure-video-translation"],
    dependencies=[Depends(require_azure_key), Depends(_throttle)],
)


@router.put("/translations/{translation_id}")
async def create_translation(
    translation_id: str,
    request: Request,
    api_version: str = Depends(_api_version),
    operation_id: Optional[str] = Header(None, alias="Operation-Id"),
):
    """Create a translation (and optionally its first iteration)."""
    operation_id = _operation_id(operation_id)
    body = await _parse(request, TranslationRequest)
    now = _now()

    existing = translations_store.get(translation_id)
    if existing is not None:
        if existing.input != body.input:
            raise _bad_request(
                f"Translation '{translation_id}' already exists with different settings."
            )
        logger.info("Azure translation %s already exists; returning it", translation_id)
        return JSONResponse(
            content=await _translation_body(existing, now),
            headers=_operation_headers(request, existing.operation_id, api_version),
        )
    _check_operation_unused(operation_id, (translation_id, None))

    target = body.input.targetLocale
    translation = TranslationRecord(
        id=translation_id,
        display_name=body.displayName,
        description=body.description,
        input=body.input,
        api_version=api_version,
        lifecycle=Lifecycle(
            created=now,
            duration=settings.azure_translation_processing_time,
            fails=_will_fail(target, "translation"),
        ),
        operation_id=operation_id,
    )
    # With autoCreateFirstIteration the operation tracks that first iteration.
    operation_target: tuple[str, Optional[str]] = (translation_id, None)
    if body.input.autoCreateFirstIteration:
        # The first iteration runs alongside the translation and ends after it.
        iteration_id = f"{translation_id}-iteration-1"
        operation_target = (translation_id, iteration_id)
        translation.iterations[iteration_id] = IterationRecord(
            id=iteration_id,
            description=None,
            input=body.input.firstIterationInput or {},
            advanced_input=None,
            lifecycle=Lifecycle(
                created=now,
                duration=(
                    settings.azure_translation_processing_time
                    + settings.azure_iteration_processing_time
                ),
                fails=(
                    translation.lifecycle.fails or _will_fail(target, "iteration")
                ),
            ),
        )
    translations_store[translation_id] = translation
    operations_store[operation_id] = operation_target
    logger.info(
        "Azure translation created: %s (%s -> %s, %s)",
        translation_id, body.input.sourceLocale or "auto", target, body.input.voiceKind,
    )
    return JSONResponse(
        status_code=201,
        content=await _translation_body(translation, now, status="NotStarted"),
        headers=_operation_headers(request, operation_id, api_version),
    )


@router.get("/translations")
async def list_translations(
    request: Request,
    api_version: str = Depends(_api_version),
    skip: int = Query(0, ge=0),
    top: int = Query(100, ge=1, le=100),
):
    """List translations, newest last, in pages of ``top``."""
    now = _now()
    page = list(translations_store.values())[skip:skip + top]
    body: Dict[str, Any] = {
        "value": [await _translation_body(t, now) for t in page],
    }
    if skip + top < len(translations_store):
        body["nextLink"] = (
            f"{get_base_url(request)}{PATH_PREFIX}/translations"
            f"?api-version={api_version}&skip={skip + top}&top={top}"
        )
    return body


@router.get("/translations/{translation_id}")
async def get_translation(translation_id: str, _: str = Depends(_api_version)):
    """Get a translation; 204 when it does not exist."""
    translation = translations_store.get(translation_id)
    if translation is None:
        logger.warning("Azure translation not found: %s", translation_id)
        return Response(status_code=204)
    logger.debug("Azure translation status: %s", translation_id)
    return await _translation_body(translation, _now())


@router.delete("/translations/{translation_id}", status_code=204)
async def delete_translation(translation_id: str, _: str = Depends(_api_version)):
    """Delete a translation and its iterations; 204 whether or not it existed."""
    translation = translations_store.pop(translation_id, None)
    if translation is not None:
        for operation_id, (owner, _iteration) in list(operations_store.items()):
            if owner == translation_id:
                del operations_store[operation_id]
        logger.info("Azure translation deleted: %s", translation_id)
    return Response(status_code=204)


@router.put("/translations/{translation_id}/iterations/{iteration_id}")
async def create_iteration(
    translation_id: str,
    iteration_id: str,
    request: Request,
    api_version: str = Depends(_api_version),
    operation_id: Optional[str] = Header(None, alias="Operation-Id"),
):
    """Create an iteration on a succeeded translation."""
    operation_id = _operation_id(operation_id)
    body = await _parse(request, IterationRequest)
    now = _now()

    translation = translations_store.get(translation_id)
    if translation is None:
        raise HTTPException(
            status_code=404, detail=f"Translation '{translation_id}' not found."
        )

    existing = translation.iterations.get(iteration_id)
    if existing is not None:
        logger.info("Azure iteration %s already exists; returning it", iteration_id)
        return await _iteration_body(translation, existing, now)

    translation_status = translation.lifecycle.status(now)
    if translation_status != "Succeeded":
        raise _bad_request(
            f"Translation '{translation_id}' is {translation_status}; an iteration "
            "can only be created once the translation has succeeded."
        )
    running = [
        i.id for i in translation.iterations.values()
        if i.lifecycle.status(now) in ("NotStarted", "Running")
    ]
    if running:
        raise _bad_request(
            f"Iteration '{running[0]}' is still running for translation '{translation_id}'."
        )
    input_ = {k: v for k, v in body.input.items() if v is not None}
    if translation.iterations and not (input_.get("webvttFile") or {}).get("url"):
        raise _bad_request(
            "input.webvttFile.url is required starting from the second iteration."
        )
    _check_operation_unused(operation_id, (translation_id, iteration_id))

    iteration = IterationRecord(
        id=iteration_id,
        description=body.description,
        input=input_,
        advanced_input=body.advancedInput,
        lifecycle=Lifecycle(
            created=now,
            duration=settings.azure_iteration_processing_time,
            fails=_will_fail(translation.input.targetLocale, "iteration"),
        ),
    )
    translation.iterations[iteration_id] = iteration
    operations_store[operation_id] = (translation_id, iteration_id)
    logger.info("Azure iteration created: %s on %s", iteration_id, translation_id)
    return JSONResponse(
        status_code=201,
        content=await _iteration_body(translation, iteration, now, status="NotStarted"),
        headers=_operation_headers(request, operation_id, api_version),
    )


@router.get("/translations/{translation_id}/iterations")
async def list_iterations(translation_id: str, _: str = Depends(_api_version)):
    """List a translation's iterations."""
    translation = translations_store.get(translation_id)
    if translation is None:
        return Response(status_code=204)
    now = _now()
    return {
        "value": [
            await _iteration_body(translation, i, now)
            for i in translation.iterations.values()
        ]
    }


@router.get("/translations/{translation_id}/iterations/{iteration_id}")
async def get_iteration(
    translation_id: str, iteration_id: str, _: str = Depends(_api_version)
):
    """Get an iteration, with result URLs once it has succeeded."""
    translation = translations_store.get(translation_id)
    iteration = translation.iterations.get(iteration_id) if translation else None
    if translation is None or iteration is None:
        logger.warning("Azure iteration not found: %s/%s", translation_id, iteration_id)
        return Response(status_code=204)
    logger.debug("Azure iteration status: %s/%s", translation_id, iteration_id)
    return await _iteration_body(translation, iteration, _now())


@router.get("/operations/{operation_id}")
async def get_operation(operation_id: str, _: str = Depends(_api_version)):
    """Status of the translation or iteration an operation created."""
    target = operations_store.get(operation_id)
    if target is None:
        raise HTTPException(
            status_code=404, detail=f"Operation '{operation_id}' not found."
        )
    translation_id, iteration_id = target
    translation = translations_store[translation_id]
    lifecycle = (
        translation.iterations[iteration_id].lifecycle
        if iteration_id else translation.lifecycle
    )
    return {"id": operation_id, "status": lifecycle.status(_now())}
