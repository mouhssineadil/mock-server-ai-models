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

API key provisioning and per-provider authentication.

Simulates the providers' key schemes (``X-API-Key`` for Lingopal and Camb.AI,
``Ocp-Apim-Subscription-Key`` for Azure Speech): creating a user issues one key
per provider, and a key is only ever valid for the provider that issued it.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import uuid
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Annotated, Dict, List, Optional, Tuple

import aiofiles
from fastapi import APIRouter, HTTPException, Response, Security, status
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, StringConstraints

from config import settings

logger = logging.getLogger(__name__)

STORE_VERSION = 1


class Provider(str, Enum):
    """The providers this server mocks; each issues its own keys."""

    LINGOPAL = "lingopal"
    CAMBAI = "cambai"
    AZURE = "azure"


# Prefixes make it obvious which provider a key belongs to when debugging.
KEY_PREFIXES: Dict[Provider, str] = {
    Provider.LINGOPAL: "lp_",
    Provider.CAMBAI: "cb_",
    Provider.AZURE: "az_",
}

UserName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]


class CreateUserRequest(BaseModel):
    """Body of ``POST /auth/users``."""

    name: UserName


class User(BaseModel):
    """A provisioned user and the keys issued to it."""

    user_id: str
    name: str
    created_at: str
    keys: Dict[str, str]


def _new_key(provider: Provider) -> str:
    return f"{KEY_PREFIXES[provider]}{secrets.token_urlsafe(32)}"


class DuplicateUserError(Exception):
    """Raised when a name is already taken."""


class ApiKeyStore:
    """
    Users and their keys, held in memory and mirrored to a JSON file.

    A reverse index maps each key to its owner and provider, so validating a
    request is a dict lookup rather than a scan.
    """

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._users: Dict[str, User] = {}
        self._index: Dict[str, Tuple[str, Provider]] = {}
        self._write_lock = asyncio.Lock()
        self._load_lock = asyncio.Lock()
        self._loaded = False

    @property
    def path(self) -> Path:
        return self._path

    async def _ensure_loaded(self) -> None:
        """Load the store from disk once, on first use."""
        if self._loaded:
            return
        async with self._load_lock:
            if self._loaded:
                return
            await self._load()
            self._loaded = True

    async def _load(self) -> None:
        if not self._path.exists():
            logger.info("No key store at %s; starting empty", self._path)
            return
        try:
            async with aiofiles.open(self._path, "r", encoding="utf-8") as handle:
                payload = json.loads(await handle.read())
        except (OSError, json.JSONDecodeError):
            logger.exception("Unreadable key store %s; starting empty", self._path)
            return

        backfilled = False
        for raw in payload.get("users", []):
            try:
                user = User(**raw)
            except (TypeError, ValueError):
                logger.warning("Skipping malformed user entry in %s", self._path)
                continue
            # Users created before a provider was added get its key now.
            for provider in Provider:
                if provider.value not in user.keys:
                    user.keys[provider.value] = _new_key(provider)
                    backfilled = True
            self._users[user.user_id] = user
        self._reindex()
        if backfilled:
            await self._persist()
            logger.info("Issued missing provider keys to existing users")
        logger.info("Loaded %d user(s) from %s", len(self._users), self._path)

    def _reindex(self) -> None:
        self._index = {
            key: (user.user_id, Provider(provider))
            for user in self._users.values()
            for provider, key in user.keys.items()
        }

    async def _persist(self) -> None:
        """Write the store atomically, so a crash cannot truncate it."""
        payload = json.dumps(
            {
                "version": STORE_VERSION,
                "users": [user.model_dump() for user in self._users.values()],
            },
            indent=2,
        )
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self._path.with_name(f"{self._path.name}.tmp")
        async with aiofiles.open(tmp_path, "w", encoding="utf-8") as handle:
            await handle.write(payload)
        os.replace(tmp_path, self._path)

    async def create_user(self, name: str) -> User:
        """Provision a user with one freshly generated key per provider."""
        await self._ensure_loaded()
        async with self._write_lock:
            if any(user.name == name for user in self._users.values()):
                raise DuplicateUserError(name)

            user = User(
                user_id=f"usr_{uuid.uuid4().hex[:8]}",
                name=name,
                created_at=datetime.now(timezone.utc).isoformat(),
                keys={provider.value: _new_key(provider) for provider in Provider},
            )
            self._users[user.user_id] = user
            self._reindex()
            await self._persist()
            return user

    async def list_users(self) -> List[User]:
        """Every provisioned user, in creation order."""
        await self._ensure_loaded()
        return list(self._users.values())

    async def get_user(self, user_id: str) -> Optional[User]:
        await self._ensure_loaded()
        return self._users.get(user_id)

    async def resolve(self, api_key: str, provider: Provider) -> Optional[User]:
        """The user owning this key *for this provider*, or None."""
        await self._ensure_loaded()
        owner = self._index.get(api_key)
        if owner is None:
            return None
        user_id, issued_for = owner
        if issued_for is not provider:
            return None
        return self._users.get(user_id)

    async def delete_user(self, user_id: str) -> bool:
        """Revoke a user and all of its keys. False if it did not exist."""
        await self._ensure_loaded()
        async with self._write_lock:
            if self._users.pop(user_id, None) is None:
                return False
            self._reindex()
            await self._persist()
            return True


key_store = ApiKeyStore(settings.api_keys_file)
_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)
_azure_key_header = APIKeyHeader(
    name="Ocp-Apim-Subscription-Key",
    scheme_name="AzureSubscriptionKey",
    auto_error=False,
)

# Azure API Management's own wording for a rejected subscription key.
AZURE_MISSING_KEY_MESSAGE = (
    "Access denied due to missing subscription key. Make sure to include "
    "subscription key when making requests to an API."
)
AZURE_INVALID_KEY_MESSAGE = (
    "Access denied due to invalid subscription key or wrong API endpoint. Make "
    "sure to provide a valid key for an active subscription and use a correct "
    "regional API endpoint for your resource."
)


def _rejection(provider: Provider, *, missing: bool) -> HTTPException:
    """Build the rejection each provider actually returns."""
    if provider is Provider.AZURE:
        # Rendered as {"error": {...}} by the Azure router's error handler.
        return HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "401",
                "message": AZURE_MISSING_KEY_MESSAGE if missing else AZURE_INVALID_KEY_MESSAGE,
            },
        )
    if provider is Provider.CAMBAI:
        # data/cambai.txt: "For all requests error is just 422".
        return HTTPException(
            # Literal: the constant's name differs across Starlette versions.
            status_code=422,
            detail=[
                {
                    "loc": ["header", "x-api-key"],
                    "msg": "field required" if missing else "invalid api key",
                    "type": "value_error.missing" if missing else "value_error.invalid",
                }
            ],
        )
    # Lingopal is a FastAPI service using an APIKeyHeader scheme.
    if missing:
        return HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Not authenticated"
        )
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API key"
    )


def _require_key(provider: Provider, header: APIKeyHeader = _api_key_header):
    """Build a dependency that admits only keys issued for ``provider``."""

    async def dependency(
        api_key: Optional[str] = Security(header),
    ) -> Optional[User]:
        if not settings.auth_enabled:
            return None
        if not api_key:
            logger.warning("Rejected %s request with no API key", provider.value)
            raise _rejection(provider, missing=True)
        user = await key_store.resolve(api_key, provider)
        if user is None:
            logger.warning(
                "Rejected %s request with invalid API key", provider.value
            )
            raise _rejection(provider, missing=False)
        logger.debug("Authenticated %s request as '%s'", provider.value, user.name)
        return user

    return dependency


require_lingopal_key = _require_key(Provider.LINGOPAL)
require_cambai_key = _require_key(Provider.CAMBAI)
require_azure_key = _require_key(Provider.AZURE, _azure_key_header)


async def bootstrap_default_user() -> Optional[User]:
    """
    Issue a starter user on first boot, so a fresh server is usable at once.

    Returns None when the store already holds users.
    """
    if await key_store.list_users():
        return None

    user = await key_store.create_user(settings.bootstrap_user_name)
    logger.warning(
        "Issued bootstrap API keys for '%s' (%s) - lingopal=%s cambai=%s azure=%s",
        user.name,
        user.user_id,
        user.keys[Provider.LINGOPAL.value],
        user.keys[Provider.CAMBAI.value],
        user.keys[Provider.AZURE.value],
    )
    return user


router = APIRouter(prefix="/auth", tags=["authentication"])


@router.post("/users", status_code=status.HTTP_201_CREATED, response_model=User)
async def create_user(payload: CreateUserRequest) -> User:
    """Provision a user and issue one API key per provider."""
    try:
        user = await key_store.create_user(payload.name)
    except DuplicateUserError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"User '{payload.name}' already exists",
        )
    logger.info("Issued API keys to user '%s' (%s)", user.name, user.user_id)
    return user


@router.get("/users", response_model=List[User])
async def list_users() -> List[User]:
    """List every provisioned user and its keys."""
    users = await key_store.list_users()
    logger.debug("Listed %d user(s)", len(users))
    return users


@router.get("/users/{user_id}", response_model=User)
async def get_user(user_id: str) -> User:
    """Retrieve a user's keys."""
    user = await key_store.get_user(user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User '{user_id}' not found",
        )
    return user


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(user_id: str) -> Response:
    """Revoke a user and all of its keys."""
    if not await key_store.delete_user(user_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User '{user_id}' not found",
        )
    logger.info("Revoked API keys for user %s", user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
