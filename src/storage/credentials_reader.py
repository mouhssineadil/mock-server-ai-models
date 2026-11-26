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

Credentials file reader for multi-cloud storage authentication.

Supports:
- Azure Blob Storage (SAS tokens)
- AWS S3 (Access Key / Secret)
- Google Cloud Storage (Service Account)

Features:
- Async file reading with caching
- Longest path prefix matching
- Type-safe credential models
- Efficient URL parsing and matching
"""

import json
import logging
import aiofiles
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse


LOGGER = logging.getLogger(__name__)


class CredentialType(str, Enum):
    """Supported credential types."""
    AZURE_SAS_TOKEN = "azureSasToken"
    AWS_S3 = "s3"
    GCP_SERVICE_ACCOUNT = "gcpServiceAccount"


@dataclass(frozen=True, slots=True)
class ParsedUrl:
    """Parsed URL components for efficient comparison."""
    hostname: str
    path: str
    path_segments: tuple  # For prefix matching

    @classmethod
    def from_url(cls, url: str) -> "ParsedUrl":
        """Parse URL into components."""
        parsed = urlparse(url)
        path = parsed.path.rstrip("/")
        segments = tuple(path.split("/")) if path else ()
        return cls(
            hostname=parsed.hostname or "",
            path=path,
            path_segments=segments,
        )


@dataclass(frozen=True, slots=True)
class Credential:
    """
    Immutable credential container.

    Attributes:
        type: Credential type (azureSasToken, s3, gcpServiceAccount)
        url: Base URL this credential applies to
        parsed_url: Pre-parsed URL for efficient matching
        data: Raw credential data (tokens, keys, etc.)
    """
    type: CredentialType
    url: str
    parsed_url: ParsedUrl
    data: Dict[str, Any]

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> Optional["Credential"]:
        """Create Credential from raw dictionary."""
        url = raw.get("url", "")
        cred_type = raw.get("type", "")

        if not url or not cred_type:
            return None

        try:
            credential_type = CredentialType(cred_type)
        except ValueError:
            LOGGER.warning(f"Unknown credential type: {cred_type}")
            return None

        return cls(
            type=credential_type,
            url=url,
            parsed_url=ParsedUrl.from_url(url),
            data=raw,
        )

    @property
    def sas_token(self) -> Optional[str]:
        """Get SAS token for Azure credentials."""
        return self.data.get("sasToken")

    @property
    def access_key_id(self) -> Optional[str]:
        """Get access key ID for S3 credentials."""
        return self.data.get("accessKeyId")

    @property
    def secret_access_key(self) -> Optional[str]:
        """Get secret access key for S3 credentials."""
        return self.data.get("secretAccessKey")

    @property
    def client_email(self) -> Optional[str]:
        """Get client email for GCP credentials."""
        return self.data.get("clientEmail")

    @property
    def private_key(self) -> Optional[str]:
        """Get private key for GCP credentials."""
        return self.data.get("privateKey")


class CredentialMatcher:
    """
    Efficient credential matching using pre-parsed URLs.

    Uses longest path prefix matching to find the most specific credential.
    """

    def __init__(self, credentials: List[Credential]):
        """
        Initialize with list of credentials.

        Args:
            credentials: List of Credential objects
        """
        # Group credentials by hostname for O(1) hostname lookup
        self._by_hostname: Dict[str, List[Credential]] = {}

        for cred in credentials:
            hostname = cred.parsed_url.hostname
            if hostname not in self._by_hostname:
                self._by_hostname[hostname] = []
            self._by_hostname[hostname].append(cred)

        # Sort each hostname's credentials by path length (descending)
        # This allows early termination when we find a match
        for hostname in self._by_hostname:
            self._by_hostname[hostname].sort(
                key=lambda c: len(c.parsed_url.path_segments),
                reverse=True,
            )

    def find_best_match(self, url: str) -> Optional[Credential]:
        """
        Find the best matching credential for a URL.

        Uses longest path prefix matching:
        - First filters by hostname (exact match required)
        - Then finds credential with longest matching path prefix

        Args:
            url: Target URL to find credentials for

        Returns:
            Best matching Credential or None
        """
        target = ParsedUrl.from_url(url)

        # Get credentials for this hostname
        candidates = self._by_hostname.get(target.hostname)
        if not candidates:
            return None

        best_match: Optional[Credential] = None
        best_match_length = -1

        for cred in candidates:
            match_length = self._path_prefix_match_length(
                cred.parsed_url.path_segments,
                target.path_segments,
            )

            # Credential path must be fully matched (it's a prefix of target)
            if match_length == len(cred.parsed_url.path_segments):
                if match_length > best_match_length:
                    best_match = cred
                    best_match_length = match_length

                    # Early termination: if we matched all segments of the longest
                    # credential path, we won't find a better match
                    # (credentials are sorted by path length descending)
                    if match_length == len(cred.parsed_url.path_segments):
                        # Check if there could be a longer match
                        if best_match_length == len(candidates[0].parsed_url.path_segments):
                            break

        return best_match

    @staticmethod
    def _path_prefix_match_length(
        credential_segments: tuple,
        target_segments: tuple,
    ) -> int:
        """
        Calculate how many path segments match as a prefix.

        Returns the number of matching segments from the start.
        """
        match_length = 0
        for cred_seg, target_seg in zip(credential_segments, target_segments):
            if cred_seg == target_seg:
                match_length += 1
            else:
                break
        return match_length


class CredentialsReader:
    """
    Async credentials file reader with caching.

    Usage:
        reader = CredentialsReader("/path/to/credentials.json")
        credential = await reader.get_credential_for_url("https://...")

        # Or as context manager for auto-cleanup
        async with CredentialsReader("/path/to/credentials.json") as reader:
            credential = await reader.get_credential_for_url("https://...")
    """

    def __init__(self, credentials_file: str):
        """
        Initialize reader with credentials file path.

        Args:
            credentials_file: Path to JSON credentials file
        """
        self.credentials_file = Path(credentials_file)
        self._matcher: Optional[CredentialMatcher] = None
        self._loaded = False

    async def __aenter__(self) -> "CredentialsReader":
        await self.load()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        pass

    async def load(self, force_reload: bool = False) -> None:
        """
        Load and parse credentials file.

        Args:
            force_reload: If True, reload even if already loaded
        """
        if self._loaded and not force_reload:
            return

        if not self.credentials_file.exists():
            raise FileNotFoundError(f"Credentials file not found: {self.credentials_file}")

        async with aiofiles.open(self.credentials_file, "r", encoding="utf-8") as f:
            content = await f.read()

        raw_credentials = json.loads(content)

        if not isinstance(raw_credentials, list):
            raise ValueError("Credentials file must contain a JSON array")

        # Parse credentials
        credentials = []
        for raw in raw_credentials:
            if cred := Credential.from_dict(raw):
                credentials.append(cred)
            else:
                LOGGER.warning(f"Skipping invalid credential: {raw.get('url', 'unknown')}")

        self._matcher = CredentialMatcher(credentials)
        self._loaded = True

        LOGGER.info(f"Loaded {len(credentials)} credentials from {self.credentials_file}")

    async def get_credential_for_url(self, url: str) -> Optional[Credential]:
        """
        Find the best matching credential for a URL.

        Args:
            url: Target URL

        Returns:
            Matching Credential or None
        """
        if not self._loaded:
            await self.load()

        return self._matcher.find_best_match(url) if self._matcher else None

    async def get_sas_token(self, url: str) -> Optional[str]:
        """
        Get Azure SAS token for a URL.

        Args:
            url: Azure Blob Storage URL

        Returns:
            SAS token string (with leading '?') or None
        """
        credential = await self.get_credential_for_url(url)

        if credential and credential.type == CredentialType.AZURE_SAS_TOKEN:
            token = credential.sas_token
            # Ensure token starts with '?'
            if token and not token.startswith("?"):
                token = f"?{token}"
            return token

        return None

    async def get_aws_credentials(self, url: str) -> Optional[Dict[str, str]]:
        """
        Get AWS S3 credentials for a URL.

        Args:
            url: S3 URL

        Returns:
            Dict with 'access_key_id' and 'secret_access_key' or None
        """
        credential = await self.get_credential_for_url(url)

        if credential and credential.type == CredentialType.AWS_S3:
            return {
                "access_key_id": credential.access_key_id,
                "secret_access_key": credential.secret_access_key,
            }

        return None

    async def get_gcp_credentials(self, url: str) -> Optional[Dict[str, str]]:
        """
        Get GCP service account credentials for a URL.

        Args:
            url: GCS URL

        Returns:
            Dict with 'client_email' and 'private_key' or None
        """
        credential = await self.get_credential_for_url(url)

        if credential and credential.type == CredentialType.GCP_SERVICE_ACCOUNT:
            return {
                "client_email": credential.client_email,
                "private_key": credential.private_key,
            }

        return None

# Global cache for credentials readers
_readers_cache: Dict[str, CredentialsReader] = {}


async def get_credential_for_url(
    credentials_file: str,
    url: str,
) -> Optional[Credential]:
    """
    Get the best matching credential for a URL.

    Uses a cached reader for efficiency.

    Args:
        credentials_file: Path to credentials JSON file
        url: Target URL

    Returns:
        Matching Credential or None
    """
    if credentials_file not in _readers_cache:
        _readers_cache[credentials_file] = CredentialsReader(credentials_file)

    reader = _readers_cache[credentials_file]
    return await reader.get_credential_for_url(url)


async def get_sas_token(
    credentials_file: str,
    url: str,
) -> Optional[str]:
    """
    Get Azure SAS token for a URL.

    Convenience function that returns just the SAS token.

    Args:
        credentials_file: Path to credentials JSON file
        url: Azure Blob Storage URL

    Returns:
        SAS token string or None
    """
    if credentials_file not in _readers_cache:
        _readers_cache[credentials_file] = CredentialsReader(credentials_file)

    reader = _readers_cache[credentials_file]
    return await reader.get_sas_token(url)


def clear_credentials_cache() -> None:
    """Clear the global credentials reader cache."""
    _readers_cache.clear()
