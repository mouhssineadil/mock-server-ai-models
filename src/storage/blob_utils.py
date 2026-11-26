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

Utilities for Azure Blob Storage operations.

SAS tokens are no longer read from a static environment variable. They are
resolved dynamically from the asset URL using ``credentials_reader`` (backed by
``credentials.json``), and all blob transfers go through the async
``AzureBlobStorageManager`` (server-side copy, no bytes transit the server).
"""
import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

import httpx

from .blob_async import AzureBlobStorageManager
from .blob_url import split_blob_url
from config import settings
from .credentials_reader import CredentialsReader

logger = logging.getLogger(__name__)


def _strip_query(url: str) -> str:
    """Return the URL without its query string (drops any embedded SAS)."""
    return url.split("?", 1)[0]


def _strip_sas_prefix(sas_token: str) -> str:
    """The Azure SDK ``credential=`` wants the SAS without a leading '?'."""
    return sas_token[1:] if sas_token.startswith("?") else sas_token


def _parse_account_container_blob(url: str) -> tuple[str, str, str]:
    """
    Split an Azure blob URL into (account_url, container, blob_path).

    Examples:
        https://acct.blob.core.windows.net/container/path/file.mp4
        -> ("https://acct.blob.core.windows.net", "container", "path/file.mp4")
        http://azurite:10000/devstoreaccount1/container/file.mp4
        -> ("http://azurite:10000/devstoreaccount1", "container", "file.mp4")
    """
    return split_blob_url(url)


class BlobStorageManager:
    """Async manager for blob storage operations with dynamic SAS resolution."""

    def __init__(self):
        self.http_client = httpx.AsyncClient(timeout=60.0)
        self._credentials = CredentialsReader(settings.credentials_file)

    async def resolve_sas_token(self, url: str) -> Optional[str]:
        """
        Resolve the SAS token for an asset URL from the credentials file.

        Returns the token *with* a leading '?' (ready for URL signing), or
        ``None`` if no matching credential exists.
        """
        try:
            token = await self._credentials.get_sas_token(url)
        except FileNotFoundError:
            logger.error("Credentials file not found: %s", settings.credentials_file)
            return None
        if not token:
            logger.warning("No SAS credential matched for URL: %s", _strip_query(url))
        return token

    async def sign_url(self, url: str) -> str:
        """Append the dynamically-resolved SAS token to a (clean) blob URL."""
        base = _strip_query(url)
        token = await self.resolve_sas_token(base)
        return f"{base}{token}" if token else base

    def _build_blob_name(
        self, prefix: str, file_extension: str, language: Optional[str]
    ) -> str:
        """Build a unique blob name: ``{prefix}_{lang}_{timestamp}_{hash}.{ext}``."""
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        unique_hash = uuid.uuid4().hex[:8]
        name_parts = [prefix]
        if language:
            name_parts.append(language)
        name_parts.extend([timestamp, unique_hash])
        return f"{'_'.join(name_parts)}.{file_extension}"

    async def copy_blob_with_new_name(
        self,
        source_url: str,
        prefix: str,
        file_extension: str,
        language: Optional[str] = None,
    ) -> str:
        """
        Server-side copy a blob to a new, uniquely-named blob in the same
        container and return its signed URL.

        SAS tokens for both source (read) and destination (write) are resolved
        dynamically from the asset URL. On any failure, falls back to a signed
        URL pointing at the freshly-named destination so the mock stays usable.
        """
        clean_source = _strip_query(source_url)
        account_url, container, _ = _parse_account_container_blob(clean_source)
        blob_name = self._build_blob_name(prefix, file_extension, language)
        dest_url = f"{account_url}/{container}/{blob_name}"
        container_url = f"{account_url}/{container}"

        logger.info("Copying %s -> %s/%s", clean_source, container, blob_name)

        source_token = await self.resolve_sas_token(clean_source)
        dest_token = await self.resolve_sas_token(container_url)

        if not source_token or not dest_token:
            logger.warning("Missing SAS credentials; returning signed mock URL.")
            return f"{dest_url}{dest_token}" if dest_token else dest_url

        signed_source = f"{clean_source}{source_token}"

        try:
            async with AzureBlobStorageManager.create(
                container_url, _strip_sas_prefix(dest_token)
            ) as manager:
                await manager.copy_file(container, signed_source, blob_name)
                signed_dest = manager.sign_blob_url(dest_url)
            logger.info("Blob copy complete: %s", blob_name)
            return signed_dest
        except Exception as e:
            logger.error("Blob copy failed (%s); returning signed mock URL.", e)
            return f"{dest_url}{dest_token}"

    async def upload_content_to_blob(
        self,
        content: bytes,
        blob_name: str,
        content_type: Optional[str] = None,
    ) -> str:
        """Upload in-memory content to the configured container and return its signed URL."""
        container_url = settings.blob_base_url
        dest_url = f"{container_url}/{blob_name}"
        dest_token = await self.resolve_sas_token(container_url)
        if not dest_token:
            logger.warning("No SAS credential for upload; returning unsigned URL.")
            return dest_url

        try:
            from azure.storage.blob import ContentSettings

            async with AzureBlobStorageManager.create(
                container_url, _strip_sas_prefix(dest_token)
            ) as manager:
                blob_client = manager._client.get_blob_client(
                    container=settings.blob_container, blob=blob_name
                )
                content_settings = (
                    ContentSettings(content_type=content_type) if content_type else None
                )
                await blob_client.upload_blob(
                    content, overwrite=True, content_settings=content_settings
                )
                signed_dest = manager.sign_blob_url(dest_url)
            logger.info("Uploaded content to blob: %s", blob_name)
            return signed_dest
        except Exception as e:
            logger.error("Upload to blob failed: %s", e, exc_info=True)
            raise

    async def download_blob_content(self, blob_url: str) -> bytes:
        """Download blob content over HTTP, signing the URL with a resolved SAS."""
        signed_url = await self.sign_url(blob_url)
        try:
            logger.debug("Downloading blob from: %s...", _strip_query(blob_url)[:100])
            async with self.http_client.stream("GET", signed_url) as response:
                response.raise_for_status()
                chunks = [chunk async for chunk in response.aiter_bytes(chunk_size=8192)]
                content = b"".join(chunks)
                logger.debug("Downloaded %d bytes successfully", len(content))
                return content
        except Exception as e:
            logger.error("Error downloading blob: %s", e)
            raise

    async def close(self):
        """Close connections."""
        await self.http_client.aclose()


# Global instance
blob_manager = BlobStorageManager()


async def get_file_extension_from_url(url: str) -> str:
    """Extract file extension from URL"""
    # Remove query parameters
    path = url.split('?')[0]
    # Get extension
    if '.' in path:
        return path.rsplit('.', 1)[1].lower()
    return 'bin'  # Default extension


async def generate_mock_subtitle_content(
    language: str,
    format: str,
    duration_seconds: int = 60
) -> str:
    """Generate mock subtitle content"""
    if format.lower() == "vtt":
        content = "WEBVTT\n\n"
        for i in range(0, duration_seconds, 5):
            start = f"{i // 60:02d}:{i % 60:02d}.000"
            end = f"{(i + 5) // 60:02d}:{(i + 5) % 60:02d}.000"
            content += f"{i // 5 + 1}\n"
            content += f"{start} --> {end}\n"
            content += f"Sample subtitle text in {language} - Line {i // 5 + 1}\n\n"
    else:  # SRT format
        content = ""
        for i in range(0, duration_seconds, 5):
            start = f"{i // 3600:02d}:{(i % 3600) // 60:02d}:{i % 60:02d},000"
            end = f"{(i + 5) // 3600:02d}:{((i + 5) % 3600) // 60:02d}:{(i + 5) % 60:02d},000"
            content += f"{i // 5 + 1}\n"
            content += f"{start} --> {end}\n"
            content += f"Sample subtitle text in {language} - Line {i // 5 + 1}\n\n"
    return content
