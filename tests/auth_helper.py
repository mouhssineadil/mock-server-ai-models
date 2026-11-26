"""
API key provisioning for the live-server test scripts.

These scripts talk to a server started separately (see `make test`), so they
mint a user through the open POST /auth/users endpoint and send the issued key
on provider requests. Keys are cached per base URL for the life of the process.
"""
import uuid
from typing import Dict

import httpx

DEFAULT_BASE_URL = "http://localhost:8000"

_cache: Dict[str, Dict[str, str]] = {}


async def issued_keys(base_url: str = DEFAULT_BASE_URL) -> Dict[str, str]:
    """Provision a user on the running server; returns its keys by provider."""
    if base_url not in _cache:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                f"{base_url}/auth/users",
                json={"name": f"test-{uuid.uuid4().hex[:8]}"},
            )
            response.raise_for_status()
            _cache[base_url] = response.json()["keys"]
    return _cache[base_url]


async def api_key(base_url: str = DEFAULT_BASE_URL, provider: str = "lingopal") -> str:
    """The key issued for one provider."""
    return (await issued_keys(base_url))[provider]


async def provider_headers(
    provider: str = "lingopal", base_url: str = DEFAULT_BASE_URL
) -> Dict[str, str]:
    """The X-API-Key header carrying this provider's key."""
    return {"X-API-Key": await api_key(base_url, provider)}
