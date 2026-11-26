"""split_blob_url and the blob settings, for Azure and Azurite URLs."""
import pytest

from storage.blob_url import split_blob_url


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "https://acct.blob.core.windows.net/media/path/file.mp4",
            ("https://acct.blob.core.windows.net", "media", "path/file.mp4"),
        ),
        (
            "https://acct.blob.core.windows.net/media/file.mp4?sv=1&sig=x",
            ("https://acct.blob.core.windows.net", "media", "file.mp4"),
        ),
        (
            "https://acct.blob.core.windows.net/media/",
            ("https://acct.blob.core.windows.net", "media", ""),
        ),
        (
            "https://acct.blob.core.windows.net",
            ("https://acct.blob.core.windows.net", "", ""),
        ),
        (
            "http://azurite:10000/devstoreaccount1/e2e-media/sample.mp4",
            ("http://azurite:10000/devstoreaccount1", "e2e-media", "sample.mp4"),
        ),
        (
            "http://azurite:10000/devstoreaccount1/e2e-temp/dir/chunk_0.wav?sv=1",
            ("http://azurite:10000/devstoreaccount1", "e2e-temp", "dir/chunk_0.wav"),
        ),
        (
            "http://azurite:10000/devstoreaccount1/e2e-temp/",
            ("http://azurite:10000/devstoreaccount1", "e2e-temp", ""),
        ),
        (
            "http://azurite:10000/devstoreaccount1",
            ("http://azurite:10000/devstoreaccount1", "", ""),
        ),
    ],
)
def test_split_blob_url(url, expected):
    assert split_blob_url(url) == expected


def test_blob_base_url_defaults_to_public_azure(monkeypatch):
    from config import Settings

    monkeypatch.delenv("BLOB_ENDPOINT", raising=False)
    s = Settings(blob_account_name="acct", blob_container="media")
    assert s.blob_account_url == "https://acct.blob.core.windows.net"
    assert s.blob_base_url == "https://acct.blob.core.windows.net/media"
    assert s.sample_video_url.startswith("https://acct.blob.core.windows.net/media/")


def test_blob_base_url_uses_endpoint_override():
    from config import Settings

    s = Settings(
        blob_endpoint="http://azurite:10000/devstoreaccount1/",
        blob_container="e2e-media",
        sample_video_filename="sample.mp4",
    )
    assert s.blob_base_url == "http://azurite:10000/devstoreaccount1/e2e-media"
    assert s.sample_video_url == "http://azurite:10000/devstoreaccount1/e2e-media/sample.mp4"


def test_manager_targets_account_url_for_azurite():
    from storage.blob_async import AzureBlobStorageManager

    manager = AzureBlobStorageManager.create(
        "http://azurite:10000/devstoreaccount1/e2e-media", "sv=1&sig=x"
    )
    assert manager.get_base_blob_url() == "http://azurite:10000/devstoreaccount1"
    assert manager.extract_azure_container_name() == ("e2e-media", "")
    assert manager._client.url.startswith("http://azurite:10000/devstoreaccount1")


def test_manager_unchanged_for_public_azure():
    from storage.blob_async import AzureBlobStorageManager

    manager = AzureBlobStorageManager.create(
        "https://acct.blob.core.windows.net/media", "sv=1&sig=x"
    )
    assert manager.get_base_blob_url() == "https://acct.blob.core.windows.net"
    assert manager.extract_azure_container_name() == ("media", "")
