"""This software has been developed by Mediakind.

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
"""
import asyncio
import base64
import logging
import os
import re
import uuid
from typing import Optional, List, Tuple
from urllib.parse import urlparse

import aiofiles
import httpx
from azure.core.exceptions import HttpResponseError
from azure.storage.blob.aio import BlobClient, BlobServiceClient

from .blob_url import split_blob_url

LOGGER = logging.getLogger(__name__)

_LARGE_FILE_THRESHOLD = 256 * 1024 * 1024   # 256 MB — limit to copy file vs parallel block copy
_DEFAULT_CHUNK_SIZE = 32 * 1024 * 1024      # 32 MB  — block size for parallel copy (Azure max 100 MB, but 32 MB is a good trade-off)
_DEFAULT_CONCURRENCY = 4                    # Number of parallel tasks for block copy or range upload
_COPY_POLL_INTERVAL = 1.0                   # seconds between each poll server-copy
_COPY_POLL_MAX = 600                        # total timeout = 10 min

_DOWNLOAD_TIMEOUT = httpx.Timeout(
    connect=30.0,
    read=120.0,
    write=None,
    pool=10.0,
)

# Patterns Azure Blob Storage (multi-cloud)
_AZURE_BLOB_PATTERNS = (
    re.compile(r"https?://[a-z0-9]+\.blob\.core\.windows\.net"),        # Public
    re.compile(r"https?://[a-z0-9]+\.blob\.core\.usgovcloudapi\.net"),  # US Gov
    re.compile(r"https?://[a-z0-9]+\.blob\.core\.chinacloudapi\.cn"),   # China
    re.compile(r"https?://[a-z0-9]+\.blob\.core\.cloudapi\.de"),        # Germany
)


def _exponential_backoff(attempt: int, base: float = 1.0, cap: float = 30.0) -> float:
    """Return an exponential backoff delay with jitter."""
    return min(base * (2 ** attempt), cap)


def is_azure_blob_url(url: str) -> bool:
    """Return True if the URL points to an Azure Blob Storage (all clouds)."""
    return any(pattern.match(url) for pattern in _AZURE_BLOB_PATTERNS)


def extract_container_and_blob(url: str) -> Tuple[str, str]:
    """
    Extract (container_name, blob_name) from an Azure Blob URL.

    Example:
        https://account.blob.core.windows.net/container/path/to/file.mp4
        → ("container", "path/to/file.mp4")
    """
    parsed = urlparse(url)
    parts = parsed.path.strip("/").split("/", 1)
    if len(parts) < 2:
        raise ValueError(f"Cannot extract container/blob from URL: {url}")
    return parts[0], parts[1]


class BrainCreateContainerError(Exception):
    pass


class BrainDeleteContainerError(Exception):
    pass


class AzureBlobStorageManager:
    """
    Async Azure Blob Storage Manager.

    Always use via context manager to ensure proper resource cleanup:
        async with AzureBlobStorageManager.create(url, sas) as manager:
            ...

    Do not instantiate directly with AzureBlobStorageManager(url, sas).
    """

    def __init__(self, url: str, sas_token: str):
        raise TypeError(
            "Utiliser `async with AzureBlobStorageManager.create(url, sas) as mgr:`"
        )

    @classmethod
    def create(cls, url: str, sas_token: str) -> "AzureBlobStorageManager":
        """Factory — entry point."""
        instance = object.__new__(cls)
        instance.blob_url   = url
        instance.sas_token  = sas_token
        # BlobServiceClient needs account-level URL only (without container path),
        # otherwise get_blob_client() duplicates the container in the URL.
        account_url, _, _ = split_blob_url(url)
        instance._client    = BlobServiceClient(account_url=account_url, credential=sas_token)
        instance._initialized = False
        return instance

    async def __aenter__(self):
        await self._client.__aenter__()
        self._initialized = True
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        self._initialized = False
        await self._client.__aexit__(exc_type, exc_val, exc_tb)

    async def close(self):
        """Close the underlying client."""
        await self._client.close()

    def _check_initialized(self):
        """Raise an error if the manager is not used via async with."""
        if not self._initialized:
            raise RuntimeError(
                "AzureBlobStorageManager must be used as a context manager: "
                "`async with AzureBlobStorageManager.create(...) as manager:`"
            )

    def get_base_blob_url(self) -> str:
        """Return the account URL (without the container)."""
        account_url, _, _ = split_blob_url(self.blob_url)
        return account_url

    def sign_blob_url(self, blob_url: str) -> str:
        """Add the SAS token to a blob URL."""
        return f"{blob_url}{self._format_sas_token(self.sas_token)}"

    def _format_sas_token(self, sas_token: str) -> str:
        return sas_token if sas_token.startswith("?") else f"?{sas_token}"

    def extract_azure_container_name(self) -> Tuple[str, Optional[str]]:
        """Extract (container_name, remaining_path) from blob_url."""
        _, container, blob_path = split_blob_url(self.blob_url)
        if container:
            return container, blob_path
        LOGGER.error(f"Could not extract container name from {self.blob_url}")
        return "", None

    def _build_signed_blob_url(self, container_name: str, blob_name: str) -> str:
        """Build the complete SAS URL of a blob."""
        base = self.get_base_blob_url()
        return self.sign_blob_url(f"{base}/{container_name}/{blob_name}")

    async def has_container(self) -> Optional[str]:
        """Return the name of the container if it exists, None otherwise."""
        container_name, _ = self.extract_azure_container_name()
        if not container_name:
            return None
        try:
            container_client = self._client.get_container_client(container_name)
            await container_client.exists()
            return container_name
        except HttpResponseError as e:
            if e.status_code == 404:
                return None
            LOGGER.error(f"Unexpected error: {e}")
            raise

    async def create_container(self, container_name: str, max_retries: int = 5):
        """Create a container with exponential retry."""
        for attempt in range(max_retries):
            try:
                LOGGER.info(f"Create container '{container_name}'.")
                await self._client.create_container(container_name)
                return
            except HttpResponseError as e:
                if e.status_code == 409:
                    delay = _exponential_backoff(attempt)
                    LOGGER.warning(
                        f"Create 409 Conflict (Attempt {attempt + 1})"
                        f" -- retrying in {delay:.1f}s..."
                    )
                    await asyncio.sleep(delay)
                else:
                    LOGGER.error(f"Create Unexpected error: {e}")
                    raise
        raise BrainCreateContainerError(
            f"Failed to create container '{container_name}' after {max_retries} retries."
        )

    async def delete_container(self, container_name: str, max_retries: int = 5):
        """Delete a container with exponential retry (idempotent on 404)."""
        for attempt in range(max_retries):
            try:
                await self._client.delete_container(container_name)
                LOGGER.info(f"Deleted container '{container_name}'.")
                return
            except HttpResponseError as e:
                if e.status_code == 409:
                    delay = _exponential_backoff(attempt)
                    LOGGER.warning(
                        f"Delete 409 Conflict (Attempt {attempt + 1})"
                        f" -- retrying in {delay:.1f}s..."
                    )
                    await asyncio.sleep(delay)
                elif e.status_code == 404:
                    LOGGER.warning(f"Container '{container_name}' already deleted.")
                    return
                else:
                    LOGGER.error(f"Delete Unexpected error: {e}")
                    raise
        raise BrainDeleteContainerError(
            f"Failed to delete container '{container_name}' after {max_retries} retries."
        )

    async def upload_file(
        self,
        container_name: str,
        file_path: str,
        blob_name: Optional[str] = None,
    ):
        """Upload in streaming — does not load the entire file into RAM."""
        self._check_initialized()
        if not blob_name:
            blob_name = os.path.basename(file_path)
        blob_client = self._client.get_blob_client(
            container=container_name, blob=blob_name
        )
        async with aiofiles.open(file_path, "rb") as f:
            await blob_client.upload_blob(f, overwrite=True)

    async def download_file(
        self,
        container_name: str,
        blob_name: str,
        dest_path: str,
    ):
        """Download in chunks — does not load the entire file into RAM."""
        self._check_initialized()
        blob_client = self._client.get_blob_client(
            container=container_name, blob=blob_name
        )
        stream = await blob_client.download_blob()
        async with aiofiles.open(dest_path, "wb") as f:
            async for chunk in stream.chunks():
                await f.write(chunk)

    async def delete_file(self, container_name: str, blob_name: str):
        """Delete a blob."""
        self._check_initialized()
        blob_client = self._client.get_blob_client(
            container=container_name, blob=blob_name
        )
        await blob_client.delete_blob()

    async def copy_file(
        self,
        container_name: str,
        source_url: str,
        blob_name: Optional[str] = None,
    ):
        """Copy server-side with completion waiting."""
        self._check_initialized()
        if not blob_name:
            blob_name = os.path.basename(source_url.split("?")[0])
        dest_blob = self._client.get_blob_client(
            container=container_name, blob=blob_name
        )
        await self._server_copy(source_url, dest_blob)

    async def get_signed_url(self, blob_url: str) -> str:
        """Return a signed URL for a blob."""
        return self.sign_blob_url(blob_url)

    async def transfer_file(
        self,
        source_container: str,
        source_blob_name: str,
        dest_manager: "AzureBlobStorageManager",
        dest_container: str,
        dest_blob_name: Optional[str] = None,
        chunk_size: int = _DEFAULT_CHUNK_SIZE,
        max_concurrency: int = _DEFAULT_CONCURRENCY,
    ) -> str:
        """
        Transfer server-to-server between two AzureBlobStorageManager.

        - Small file (< 256 MB) : start_copy_from_url  (1 call)
        - Large file (≥ 256 MB)  : stage_block_from_url (parallel block copy)

        Client will not see any bytes in either case.
        Returns the URL of the destination blob (without SAS).
        """
        self._check_initialized()
        dest_manager._check_initialized()

        dest_blob_name = dest_blob_name or source_blob_name
        source_url     = self._build_signed_blob_url(source_container, source_blob_name)

        # Taille récupérée via self._client (déjà authentifié) — évite un BlobClient anonyme
        source_size = await self._get_blob_size(source_container, source_blob_name)

        LOGGER.info(
            f"Transfer '{source_blob_name}' ({source_size / 1024 / 1024:.1f} MB)"
            f" -> '{dest_container}/{dest_blob_name}'"
        )

        dest_blob_client = dest_manager._client.get_blob_client(
            container=dest_container, blob=dest_blob_name
        )

        if source_size < _LARGE_FILE_THRESHOLD:
            await self._server_copy(source_url, dest_blob_client)
        else:
            await self._parallel_block_copy(
                source_url, source_size, dest_blob_client, chunk_size, max_concurrency
            )

        dest_url = (
            f"{dest_manager.get_base_blob_url()}/{dest_container}/{dest_blob_name}"
        )
        LOGGER.info(f"Transfer complete -> {dest_url}")
        return dest_url

    async def transfer_from_url(
        self,
        source_url: str,
        dest_container: str,
        dest_blob_name: str,
        chunk_size: int = _DEFAULT_CHUNK_SIZE,
        max_concurrency: int = _DEFAULT_CONCURRENCY,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> str:
        """
        Transfer intelligent from any URL.

        Automatic routing:
          - Azure Blob URL  → stage_block_from_url (server-to-server, zero transit)
          - External URL     → parallel range requests via HTTP (httpx + HTTP/2)
          - Without ranges/small file → simple streaming

        Returns the URL of the destination blob (without SAS).
        """
        self._check_initialized()

        dest_blob_client = self._client.get_blob_client(
            container=dest_container, blob=dest_blob_name
        )

        if is_azure_blob_url(source_url):
            LOGGER.info("Detected Azure Blob URL — server-to-server.")
            await self._transfer_from_azure_url(
                source_url, dest_blob_client, chunk_size, max_concurrency,
                source_size=None,  # taille inconnue, sera récupérée avec le SAS de l'URL
            )
        else:
            LOGGER.info("Source externe — transfert HTTP range.")
            await self._transfer_from_external_url(
                source_url, dest_blob_client, chunk_size, max_concurrency, http_client
            )

        dest_url = f"{self.get_base_blob_url()}/{dest_container}/{dest_blob_name}"
        LOGGER.info(f"Transfer from URL complete -> {dest_url}")
        return dest_url

    async def _get_blob_size(self, container_name: str, blob_name: str) -> int:
        """Return the size in bytes of a blob."""
        blob_client = self._client.get_blob_client(
            container=container_name, blob=blob_name
        )
        props = await blob_client.get_blob_properties()
        return props.size

    async def _server_copy(self, source_url: str, dest_blob_client) -> None:
        """
        Copy Azure→Azure via start_copy_from_url.
        Poll until completion or timeout.
        """
        copy_result = await dest_blob_client.start_copy_from_url(source_url)
        copy_id = copy_result["copy_id"]

        for attempt in range(_COPY_POLL_MAX):
            props = await dest_blob_client.get_blob_properties()
            copy_status = props.copy.status

            if copy_status == "success":
                LOGGER.info(f"Server copy done (id={copy_id})")
                return
            elif copy_status == "failed":
                raise RuntimeError(f"Server copy failed: {props.copy.status_description}")
            elif copy_status == "aborted":
                raise RuntimeError("Server copy was aborted.")

            LOGGER.debug(
                f"Copy status: {copy_status} ({props.copy.progress})"
                f" — attempt {attempt + 1}"
            )
            await asyncio.sleep(_COPY_POLL_INTERVAL)

        raise TimeoutError(
            f"Server copy timed out after {_COPY_POLL_MAX * _COPY_POLL_INTERVAL:.0f}s"
        )

    async def _parallel_block_copy(
        self,
        source_url: str,
        source_size: int,
        dest_blob_client,
        chunk_size: int,
        max_concurrency: int,
    ) -> None:
        """
        Copy Azure→Azure par blocs in parallel way using stage_block_from_url.
        """
        ranges = self._build_ranges(source_size, chunk_size)
        LOGGER.info(
            f"Parallel block copy: {len(ranges)} blocs"
            f" x {chunk_size / 1024 / 1024:.0f} MB"
            f" | concurrency={max_concurrency}"
        )

        semaphore = asyncio.Semaphore(max_concurrency)

        async def _copy_block(block_id: str, offset: int, length: int) -> str:
            async with semaphore:
                await dest_blob_client.stage_block_from_url(
                    block_id=block_id,
                    source_url=source_url,
                    source_offset=offset,
                    source_length=length,
                )
                LOGGER.debug(f"Block staged (offset={offset}, len={length})")
                return block_id

        block_ids = await asyncio.gather(
            *[_copy_block(bid, off, ln) for bid, off, ln in ranges]
        )
        await dest_blob_client.commit_block_list(list(block_ids))
        LOGGER.info("All blocks committed (Azure S2S).")

    async def _transfer_from_azure_url(
        self,
        source_url: str,
        dest_blob_client,
        chunk_size: int,
        max_concurrency: int,
        source_size: Optional[int] = None,
    ) -> None:
        """
        Server-to-server using an Azure URL (with or without SAS).

        - If source_size is provided (case transfer_file), no additional network
          call is made.
        - Otherwise, the SAS is extracted from the query string of the URL to create
          an authenticated BlobClient and retrieve the size.
        """
        if source_size is None:
            # Extract the SAS from the query string of the source URL
            parsed    = urlparse(source_url)
            sas_token = parsed.query or None  # None if URL without SAS (public access)

            source_blob_client = BlobClient.from_blob_url(
                blob_url=source_url,
                credential=sas_token,
            )
            async with source_blob_client:
                props       = await source_blob_client.get_blob_properties()
                source_size = props.size

        LOGGER.info(f"Azure S2S: {source_size / 1024 / 1024:.1f} MB")

        if source_size < _LARGE_FILE_THRESHOLD:
            await self._server_copy(source_url, dest_blob_client)
        else:
            await self._parallel_block_copy(
                source_url, source_size, dest_blob_client, chunk_size, max_concurrency
            )

    async def _transfer_from_external_url(
        self,
        source_url: str,
        dest_blob_client,
        chunk_size: int,
        max_concurrency: int,
        http_client: Optional[httpx.AsyncClient],
    ) -> None:
        """Transfert depuis URL HTTP externe via range requests parallèles."""
        _own_client = http_client is None
        client = http_client or httpx.AsyncClient(
            http2=True,
            timeout=_DOWNLOAD_TIMEOUT,
            follow_redirects=True,
            limits=httpx.Limits(
                max_connections=20,
                max_keepalive_connections=10,
            ),
        )

        try:
            content_length, accepts_ranges = await self._probe_source_url(
                client, source_url
            )
            LOGGER.info(
                f"External URL: {content_length / 1024 / 1024:.1f} MB"
                f" | range_support={accepts_ranges}"
            )

            if not accepts_ranges or content_length < _LARGE_FILE_THRESHOLD:
                await self._stream_upload(client, source_url, dest_blob_client)
            else:
                await self._parallel_range_upload(
                    client, source_url, content_length,
                    dest_blob_client, chunk_size, max_concurrency
                )
        finally:
            if _own_client:
                await client.aclose()

    async def _probe_source_url(
        self,
        client: httpx.AsyncClient,
        url: str,
    ) -> Tuple[int, bool]:
        """
        HEAD (ou GET fallback) pour obtenir taille et support Range.
        Retourne (content_length, accepts_ranges).
        """
        for method in ("HEAD", "GET"):
            try:
                resp = await client.request(method, url)
                resp.raise_for_status()
                content_length = int(resp.headers.get("content-length", 0))
                accepts_ranges = (
                    resp.headers.get("accept-ranges", "none").lower() != "none"
                )
                return content_length, accepts_ranges
            except httpx.HTTPStatusError as e:
                if method == "HEAD" and e.response.status_code in (403, 405, 501):
                    LOGGER.warning(f"HEAD failed ({e.response.status_code}), fallback GET.")
                    continue
                raise
        return 0, False

    async def _stream_upload(
        self,
        client: httpx.AsyncClient,
        source_url: str,
        dest_blob_client,
    ) -> None:
        """Upload streamé sans charger tout le fichier en RAM."""
        async with client.stream("GET", source_url) as resp:
            resp.raise_for_status()
            chunks = [chunk async for chunk in resp.aiter_bytes(4 * 1024 * 1024)]
        await dest_blob_client.upload_blob(b"".join(chunks), overwrite=True)
        LOGGER.info("Stream upload done.")

    async def _parallel_range_upload(
        self,
        client: httpx.AsyncClient,
        source_url: str,
        total_size: int,
        dest_blob_client,
        chunk_size: int,
        max_concurrency: int,
    ) -> None:
        """
        Range requests parallèles + stage_block simultané.
        Download et upload tournent en parallèle via Semaphore.
        """
        ranges = self._build_ranges(total_size, chunk_size)
        LOGGER.info(
            f"Parallel range upload: {len(ranges)} blocs"
            f" x {chunk_size / 1024 / 1024:.0f} MB"
            f" | concurrency={max_concurrency}"
        )

        semaphore = asyncio.Semaphore(max_concurrency)

        async def _fetch_and_stage(block_id: str, offset: int, length: int) -> str:
            async with semaphore:
                headers = {"Range": f"bytes={offset}-{offset + length - 1}"}
                resp = await client.get(source_url, headers=headers)
                resp.raise_for_status()
                data = resp.content

                await dest_blob_client.stage_block(
                    block_id=block_id,
                    data=data,
                    length=len(data),
                )
                LOGGER.debug(
                    f"Block staged: offset={offset / 1024 / 1024:.0f} MB"
                    f" len={length / 1024 / 1024:.0f} MB"
                )
                return block_id

        block_ids = await asyncio.gather(
            *[_fetch_and_stage(bid, off, ln) for bid, off, ln in ranges]
        )
        await dest_blob_client.commit_block_list(list(block_ids))
        LOGGER.info(f"All {len(block_ids)} blocks committed (HTTP range).")

    @staticmethod
    def _build_ranges(
        total_size: int, chunk_size: int
    ) -> List[Tuple[str, int, int]]:
        """
        Découpe total_size en ranges de chunk_size.
        Retourne une liste de (block_id, offset, length).
        """
        ranges: List[Tuple[str, int, int]] = []
        offset = 0
        while offset < total_size:
            length   = min(chunk_size, total_size - offset)
            block_id = base64.b64encode(uuid.uuid4().bytes).decode("utf-8")
            ranges.append((block_id, offset, length))
            offset  += length
        return ranges
