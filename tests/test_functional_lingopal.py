"""
Functional tests for the Lingopal endpoints (/v1/*).

Each test drives a complete client workflow in-process. Blob copies are faked
(``blob_copies``) and the job lifecycle runs without delays (``instant_jobs``)
unless a test needs a job that never finishes (``stalled_jobs``).
"""
import httpx
import pytest

from config import settings

pytestmark = pytest.mark.usefixtures("blob_copies")


async def _create_upload(client: httpx.AsyncClient, headers, **params) -> dict:
    response = await client.get("/v1/uploads/", headers=headers, params=params)
    assert response.status_code == 200
    return response.json()


def _path(url: str) -> str:
    """Path of an absolute URL returned by the server, for the test client."""
    return httpx.URL(url).path


# ---------------------------------------------------------------------------
# Presigned upload flow
# ---------------------------------------------------------------------------

async def test_upload_url_points_back_at_the_server(client, lingopal_headers):
    body = await _create_upload(client, lingopal_headers)

    upload_id = _path(body["upload_url"]).rstrip("/").split("/")[-1]
    assert upload_id.startswith("upload_")
    assert body["upload_url"] == f"http://test/v1/uploads/{upload_id}"
    assert body["source_url"] == f"http://test/v1/uploads/{upload_id}/source"


async def test_upload_url_honours_forwarded_headers(client, lingopal_headers):
    headers = {
        **lingopal_headers,
        "X-Forwarded-Host": "mock.example.com, internal",
        "X-Forwarded-Proto": "https",
    }

    body = await _create_upload(client, headers)

    assert body["upload_url"].startswith("https://mock.example.com/v1/uploads/")


async def test_upload_url_prefers_configured_public_base_url(
    client, lingopal_headers, monkeypatch
):
    monkeypatch.setattr(settings, "public_base_url", "https://public.example.com/")

    body = await _create_upload(client, lingopal_headers)

    assert body["upload_url"].startswith("https://public.example.com/v1/uploads/")


async def test_put_then_head_then_source(client, lingopal_headers):
    upload = await _create_upload(client, lingopal_headers, file_ext="mov")
    upload_path = _path(upload["upload_url"])
    payload = b"\x00\x01fake-video-bytes" * 64

    head_before = await client.head(upload_path)
    assert head_before.status_code == 200
    assert head_before.headers["X-Upload-Status"] == "pending"
    assert head_before.headers["X-File-Uploaded"] == "False"

    # Presigned URL: no API key, matching the documented curl.
    put = await client.put(
        upload_path, content=payload, headers={"Content-Type": "video/quicktime"}
    )
    assert put.status_code == 200
    assert put.json()["size"] == len(payload)
    assert put.json()["filename"].endswith(".mov")

    head_after = await client.head(upload_path)
    assert head_after.headers["X-Upload-Status"] == "completed"
    assert head_after.headers["X-File-Uploaded"] == "True"
    assert head_after.headers["Content-Length"] == str(len(payload))

    source = await client.get(_path(upload["source_url"]))
    assert source.status_code == 200
    assert source.json()["source_url"] == settings.sample_video_url
    assert source.json()["size"] == len(payload)


async def test_source_before_upload_is_rejected(client, lingopal_headers):
    upload = await _create_upload(client, lingopal_headers)

    response = await client.get(_path(upload["source_url"]))

    assert response.status_code == 400
    assert response.json() == {"detail": "File not yet uploaded"}


@pytest.mark.parametrize("method, suffix", [
    ("PUT", ""), ("HEAD", ""), ("GET", "/source"),
])
async def test_unknown_upload_id_returns_404(client, method, suffix):
    response = await client.request(method, f"/v1/uploads/upload_missing{suffix}")

    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Dubbing (videos)
# ---------------------------------------------------------------------------

@pytest.mark.usefixtures("instant_jobs")
async def test_dubbing_workflow_via_presigned_upload(
    client, lingopal_headers, blob_copies
):
    upload = await _create_upload(client, lingopal_headers)
    await client.put(_path(upload["upload_url"]), content=b"video")

    created = await client.post(
        "/v1/videos/",
        headers=lingopal_headers,
        json={
            "name": "match-highlights",
            "languages": "es-US, fr-FR",
            "source_url": upload["source_url"],
        },
    )
    assert created.status_code == 200
    job = created.json()
    assert job["id"].startswith("video_")
    assert job["name"] == "match-highlights"
    assert job["metadata"] is None
    assert [lang["language"] for lang in job["languages"]] == [
        {"locale": "es-US", "language": "es"},
        {"locale": "fr-FR", "language": "fr"},
    ]
    assert {lang["status"] for lang in job["languages"]} == {"Processing"}

    status = await client.get(f"/v1/videos/{job['id']}/", headers=lingopal_headers)
    assert status.status_code == 200
    assert status.json()["metadata"] == {"duration": 120.0}
    assert {lang["status"] for lang in status.json()["languages"]} == {"Completed"}

    download = await client.get(
        f"/v1/videos/{job['id']}/download/mp4",
        headers=lingopal_headers,
        params={"language": "es-US"},
    )
    assert download.status_code == 302
    assert download.headers["location"] == "https://blob.test/dubbed_es-US.mp4"
    assert blob_copies == [{
        "source_url": settings.sample_video_url,
        "prefix": "dubbed",
        "file_extension": "mp4",
        "language": "es-US",
    }]


@pytest.mark.usefixtures("instant_jobs")
async def test_dubbing_with_direct_file_upload(client, lingopal_headers):
    created = await client.post(
        "/v1/videos/",
        headers=lingopal_headers,
        data={"name": "direct", "languages": "de-DE", "burn_subtitles": "true"},
        files={"file": ("clip.mp4", b"video-bytes", "video/mp4")},
    )

    assert created.status_code == 200
    jobs = (await client.get("/admin/jobs")).json()["jobs"]
    assert jobs[0]["source"] == "uploaded_file_clip.mp4"
    assert jobs[0]["burn_subtitles"] is True
    assert jobs[0]["languages"] == ["de-DE"]


@pytest.mark.usefixtures("instant_jobs")
async def test_dubbing_stores_optional_parameters(client, lingopal_headers):
    await client.post(
        "/v1/videos/",
        headers=lingopal_headers,
        json={
            "name": "options",
            "languages": "it-IT",
            "source_url": "https://example.com/v.mp4",
            "remove_background_audio": True,
            "subtitles_file_urls": "https://a/1.vtt, https://a/2.vtt",
            "context_for_translation": "football",
            "experimental_force_accent": "neutral",
        },
    )

    job = (await client.get("/admin/jobs")).json()["jobs"][0]
    assert job["remove_background_audio"] is True
    assert job["subtitles_file_urls"] == ["https://a/1.vtt", "https://a/2.vtt"]
    assert job["context_for_translation"] == "football"
    assert job["experimental_force_accent"] == "neutral"


@pytest.mark.usefixtures("instant_jobs")
@pytest.mark.parametrize("file_type, burn, expected_source, expected_prefix", [
    ("mp4", True, "video", "dubbed_with_subtitles"),
    ("mp3", True, "video", "dubbed"),
    ("wav", None, "video", "dubbed"),
    ("vtt", None, "vtt", "dubbed"),
    ("srt", None, "vtt", "dubbed"),
])
async def test_download_picks_source_and_prefix_by_file_type(
    client, lingopal_headers, blob_copies, file_type, burn, expected_source,
    expected_prefix,
):
    created = await client.post(
        "/v1/videos/",
        headers=lingopal_headers,
        json={"name": "n", "languages": "en-US", "source_url": "https://e/v.mp4"},
    )
    params = {"burn_subtitles_on_source": burn} if burn is not None else {}

    response = await client.get(
        f"/v1/videos/{created.json()['id']}/download/{file_type}",
        headers=lingopal_headers,
        params=params,
    )

    assert response.status_code == 302
    sources = {"video": settings.sample_video_url, "vtt": settings.sample_vtt_url}
    assert blob_copies[0]["source_url"] == sources[expected_source]
    assert blob_copies[0]["prefix"] == expected_prefix
    assert blob_copies[0]["language"] == "source"


@pytest.mark.usefixtures("stalled_jobs")
async def test_download_before_completion_is_rejected(
    client, lingopal_headers, blob_copies
):
    created = await client.post(
        "/v1/videos/",
        headers=lingopal_headers,
        json={"name": "n", "languages": "en-US", "source_url": "https://e/v.mp4"},
    )

    response = await client.get(
        f"/v1/videos/{created.json()['id']}/download/mp4", headers=lingopal_headers
    )

    assert response.status_code == 400
    assert response.json() == {"detail": "Job not completed"}
    assert blob_copies == []


@pytest.mark.usefixtures("stalled_jobs")
@pytest.mark.parametrize("body, status, detail", [
    ({"languages": "en-US", "source_url": "u"}, 422, "'name' and 'languages' are required"),
    ({"name": "n", "source_url": "u"}, 422, "'name' and 'languages' are required"),
    ({"name": "n", "languages": "en-US"}, 400, "'file' or 'source_url' required"),
])
async def test_create_video_validation(client, lingopal_headers, body, status, detail):
    response = await client.post("/v1/videos/", headers=lingopal_headers, json=body)

    assert response.status_code == status
    assert response.json() == {"detail": detail}
    assert (await client.get("/admin/jobs")).json()["count"] == 0


async def test_unknown_video_returns_404(client, lingopal_headers):
    status = await client.get("/v1/videos/video_missing/", headers=lingopal_headers)
    download = await client.get(
        "/v1/videos/video_missing/download/mp4", headers=lingopal_headers
    )

    assert status.status_code == 404
    assert status.json() == {"detail": "Video Not Found"}
    assert download.status_code == 404
    assert download.json() == {"detail": "File Not Found"}


@pytest.mark.usefixtures("stalled_jobs")
async def test_video_list_only_contains_lingopal_dubbing_jobs(
    client, lingopal_headers, cambai_headers
):
    video = await client.post(
        "/v1/videos/",
        headers=lingopal_headers,
        json={"name": "v", "languages": "en-US", "source_url": "u"},
    )
    await client.post(
        "/v1/subtitles/", headers=lingopal_headers, json={"source_url": "u"}
    )
    await client.post(
        "/apis/dub", headers=cambai_headers, json={"video_url": "u"}
    )

    listed = await client.get("/v1/videos/", headers=lingopal_headers)

    assert [v["id"] for v in listed.json()] == [video.json()["id"]]


# ---------------------------------------------------------------------------
# Transcription / translation (subtitles)
# ---------------------------------------------------------------------------

@pytest.mark.usefixtures("instant_jobs")
async def test_subtitle_workflow(client, lingopal_headers, blob_copies):
    upload = await _create_upload(client, lingopal_headers)
    await client.put(_path(upload["upload_url"]), content=b"video")

    created = await client.post(
        "/v1/subtitles/",
        headers=lingopal_headers,
        json={"source_url": upload["source_url"], "languages": ["en-US", "es-ES"]},
    )
    assert created.status_code == 200
    job_id = created.json()["id"]
    assert job_id.startswith("subtitle_")
    assert created.json()["name"] == f"subtitle_{job_id}"

    status = await client.get(f"/v1/subtitles/{job_id}/", headers=lingopal_headers)
    assert status.json()["metadata"] == {"duration": 60.0}
    assert [lang["language"]["locale"] for lang in status.json()["languages"]] == [
        "en-US", "es-ES",
    ]

    download = await client.get(
        f"/v1/subtitles/{job_id}/download/srt",
        headers=lingopal_headers,
        params={"language": "es-ES"},
    )
    assert download.status_code == 302
    assert download.headers["location"] == "https://blob.test/transcription_es-ES.srt"
    assert blob_copies[0]["source_url"] == settings.sample_vtt_url


@pytest.mark.usefixtures("stalled_jobs")
async def test_subtitle_job_defaults_to_english(client, lingopal_headers):
    created = await client.post(
        "/v1/subtitles/", headers=lingopal_headers, data={"source_url": "u"}
    )

    assert created.status_code == 200
    assert [lang["language"]["locale"] for lang in created.json()["languages"]] == [
        "en-US"
    ]


@pytest.mark.usefixtures("stalled_jobs")
async def test_subtitle_requires_a_source(client, lingopal_headers):
    response = await client.post(
        "/v1/subtitles/", headers=lingopal_headers, json={"languages": "en-US"}
    )

    assert response.status_code == 400
    assert response.json() == {"detail": "'file' or 'source_url' required"}


@pytest.mark.usefixtures("stalled_jobs")
async def test_subtitle_download_before_completion_is_rejected(
    client, lingopal_headers
):
    created = await client.post(
        "/v1/subtitles/", headers=lingopal_headers, json={"source_url": "u"}
    )

    response = await client.get(
        f"/v1/subtitles/{created.json()['id']}/download/vtt", headers=lingopal_headers
    )

    assert response.status_code == 400


async def test_unknown_subtitle_returns_404(client, lingopal_headers):
    status = await client.get("/v1/subtitles/missing/", headers=lingopal_headers)
    download = await client.get(
        "/v1/subtitles/missing/download/vtt", headers=lingopal_headers
    )

    assert status.status_code == 404
    assert download.status_code == 404


@pytest.mark.usefixtures("stalled_jobs")
async def test_subtitle_list_excludes_dubbing_jobs(client, lingopal_headers):
    await client.post(
        "/v1/videos/",
        headers=lingopal_headers,
        json={"name": "v", "languages": "en-US", "source_url": "u"},
    )
    subtitle = await client.post(
        "/v1/subtitles/", headers=lingopal_headers, json={"source_url": "u"}
    )

    listed = await client.get("/v1/subtitles/", headers=lingopal_headers)

    assert [s["id"] for s in listed.json()] == [subtitle.json()["id"]]
