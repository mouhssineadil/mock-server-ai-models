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

Storage for per-test expected results ("scenarios").

Files live in blob storage under ``mock-scenarios/{id}/{kind}/{lang}.{kind}`` so
every replica sees them. ``MemoryScenarioStore`` is the drop-in used by tests.
"""
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Dict, List, Optional, Protocol

from azure.storage.blob.aio import ContainerClient

from config import settings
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


# Lookups happen inside provider download requests; the Function gives those
# 30s, so fail fast and fall back to the sample instead of retrying for minutes.
_CLIENT_OPTIONS = {"retry_total": 0, "connection_timeout": 5, "read_timeout": 60}


class BlobScenarioStore:
    """Scenario files in the configured blob container (shared by all replicas)."""

    @asynccontextmanager
    async def _container(self):
        container_url = settings.blob_base_url
        token = await blob_manager.resolve_sas_token(container_url)
        if not token:
            raise ScenarioStorageError(f"No SAS credential for {container_url}")
        try:
            async with ContainerClient.from_container_url(
                container_url, credential=token.lstrip("?"), **_CLIENT_OPTIONS
            ) as container:
                yield container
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
