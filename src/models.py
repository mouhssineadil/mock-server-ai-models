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

Request/response models and status enums of the Lingopal and Camb.AI APIs.
"""
from datetime import datetime
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel


# ---------------------------------------------------------------------------
# Lingopal (data/lingopal_OpenApi.json)
# ---------------------------------------------------------------------------

class TranslationStatus(str, Enum):
    """Possible statuses for a translation job."""
    COMPLETED = "Completed"
    PROCESSING = "Processing"


class GetUploadUrlResponse(BaseModel):
    """Response body of a get-upload-url request."""
    upload_url: str
    source_url: str


class LanguageInfo(BaseModel):
    """Information about a language."""
    locale: str
    language: str


class TranslationLanguage(BaseModel):
    """Status of a translation for a specific language."""
    status: TranslationStatus
    language: LanguageInfo


class MediaMetadata(BaseModel):
    """Metadata about a media file."""
    duration: float


class MediaTranslationResponse(BaseModel):
    """Response body for media translation/dubbing status."""
    metadata: Optional[MediaMetadata] = None
    message: str
    id: str
    name: str
    created_on: Optional[datetime] = None
    languages: List[TranslationLanguage]


# ---------------------------------------------------------------------------
# Camb.AI
# ---------------------------------------------------------------------------

class CambAIStatus(str, Enum):
    """Possible statuses for a Camb.AI job."""
    SUCCESS = "SUCCESS"
    PENDING = "PENDING"
    TIMEOUT = "TIMEOUT"
    ERROR = "ERROR"
    PAYMENT_REQUIRED = "PAYMENT_REQUIRED"


class CambAILanguage(BaseModel):
    """One entry of GET /apis/source-languages or /apis/target-languages."""
    id: int
    language: str
    short_name: str


# Ids match the ones clients hard-code for Camb.AI (e.g. AI Connect's
# get_common_language_mappings), so locale -> id lookups agree with them.
CAMBAI_LANGUAGES: tuple[CambAILanguage, ...] = tuple(
    CambAILanguage(id=lang_id, language=name, short_name=short_name)
    for lang_id, name, short_name in (
        (1, "English (United States)", "en-US"),
        (2, "English (United Kingdom)", "en-GB"),
        (4, "Arabic (Saudi Arabia)", "ar-SA"),
        (31, "German (Germany)", "de-DE"),
        (54, "Spanish (Spain)", "es-ES"),
        (55, "Spanish (Mexico)", "es-MX"),
        (76, "French (France)", "fr-FR"),
        (81, "Hindi (India)", "hi-IN"),
        (85, "Italian (Italy)", "it-IT"),
        (88, "Japanese (Japan)", "ja-JP"),
        (92, "Korean (Korea)", "ko-KR"),
        (110, "Portuguese (Brazil)", "pt-BR"),
        (111, "Portuguese (Portugal)", "pt-PT"),
        (115, "Russian (Russia)", "ru-RU"),
        (139, "Chinese (Simplified)", "zh-CN"),
        (140, "Chinese (Traditional)", "zh-TW"),
    )
)


class CambAIDubRequest(BaseModel):
    """Request body for creating a Camb.AI dubbing job."""
    video_url: str
    source_language: int = 1
    target_languages: List[int] = [1]
    project_name: Optional[str] = None
    project_description: Optional[str] = None
    folder_id: Optional[int] = None
    selected_audio_tracks: Optional[List[int]] = None
    add_output_as_an_audio_track: Optional[bool] = None
    chosen_dictionaries: Optional[List[int]] = None
    ai_optimization: bool = True
