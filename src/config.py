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

Configuration management for mock server
"""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings"""

    # Server settings
    host: str = "0.0.0.0"
    port: int = 7071
    reload: bool = False
    log_level: str = "info"

    # Azure Blob Storage settings
    blob_account_name: str = "stmkiouk"
    blob_container: str = "mkbrain-upload-folder"
    # Blob service endpoint. Empty means public Azure for blob_account_name;
    # set to e.g. http://azurite:10000/devstoreaccount1 for Azurite.
    blob_endpoint: str = ""

    # Path to the credentials file used to resolve SAS tokens dynamically
    # from the asset URL (replaces the static, env-provided SAS token).
    credentials_file: str = str(
        Path(__file__).resolve().parent.parent / "data" / "credentials.json"
    )

    # Authentication settings. Keys are issued per user and per provider and
    # persisted to api_keys_file so they survive a restart.
    auth_enabled: bool = True
    api_keys_file: str = str(
        Path(__file__).resolve().parent.parent / "data" / "api_keys.json"
    )
    bootstrap_user_name: str = "default"

    # Sample file URLs
    sample_video_filename: str = "pesi_duration_1_minute.mp4"
    sample_vtt_filename: str = "Portal-2025-06-23-Sport-DarioAcc_320x180_400k.vtt"

    # Largest expected-result file accepted by PUT /admin/scenarios/... (bytes)
    scenario_max_bytes: int = 200 * 1024 * 1024

    # Job processing settings
    default_processing_time: int = 5  # seconds
    dubbing_processing_time: int = 10  # seconds
    transcription_processing_time: int = 5  # seconds
    translation_processing_time: int = 7  # seconds

    # Azure Speech video translation (dubbing) mock. A translation and each
    # iteration stay NotStarted for azure_start_delay, then Running for their
    # processing time, then Succeeded (or Failed, see below).
    azure_start_delay: float = 1.0  # seconds
    azure_translation_processing_time: float = 5.0  # seconds
    azure_iteration_processing_time: float = 5.0  # seconds
    # Comma-separated target locales whose jobs fail, e.g. "fr-FR,de-DE", and
    # the stage that fails: "translation" or "iteration".
    azure_fail_target_locales: str = ""
    azure_fail_stage: str = "translation"
    # Fraction (0..1) of requests rejected with 429, to exercise client backoff.
    azure_throttle_rate: float = 0.0

    # Public base URL used in generated URLs (e.g. presigned upload URLs).
    # In Docker, set to the service name so other containers can reach this server.
    public_base_url: str = ""

    # API settings
    max_upload_size: int = 500 * 1024 * 1024  # 500MB
    request_timeout: int = 30  # seconds

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False
    )

    @property
    def base_url(self) -> str:
        """Get the base URL for generating callback/presigned URLs."""
        if self.public_base_url:
            return self.public_base_url.rstrip("/")
        return f"http://localhost:{self.port}"

    @property
    def blob_account_url(self) -> str:
        """Account-level blob endpoint (no container)."""
        if self.blob_endpoint:
            return self.blob_endpoint.rstrip("/")
        return f"https://{self.blob_account_name}.blob.core.windows.net"

    @property
    def blob_base_url(self) -> str:
        """Get the base URL for blob storage"""
        return f"{self.blob_account_url}/{self.blob_container}"

    @property
    def sample_video_url(self) -> str:
        """Get the sample video URL (unsigned; SAS is resolved dynamically)."""
        return f"{self.blob_base_url}/{self.sample_video_filename}"

    @property
    def sample_vtt_url(self) -> str:
        """Get the sample VTT URL (unsigned; SAS is resolved dynamically)."""
        return f"{self.blob_base_url}/{self.sample_vtt_filename}"


# Singleton instance
settings = Settings()
