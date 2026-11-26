"""
Functional tests for the Camb.AI endpoints (/apis/*).

Same harness as the Lingopal suite: faked blob copies, and either an instant
job lifecycle (``instant_jobs``) or one that never advances (``stalled_jobs``).
"""
import pytest

import jobs
from config import settings

pytestmark = pytest.mark.usefixtures("blob_copies")


async def _create_dub(client, headers, **overrides) -> str:
    body = {"video_url": "https://example.com/v.mp4", "target_languages": [76]}
    body.update(overrides)
    response = await client.post("/apis/dub", headers=headers, json=body)
    assert response.status_code == 200
    return response.json()["task_id"]


async def _run_id(client, headers, status_path: str) -> int:
    response = await client.get(status_path, headers=headers)
    assert response.status_code == 200
    assert response.json()["status"] == "SUCCESS"
    return response.json()["run_id"]


# ---------------------------------------------------------------------------
# Dubbing
# ---------------------------------------------------------------------------

@pytest.mark.usefixtures("instant_jobs")
async def test_dubbing_workflow(client, cambai_headers, blob_copies):
    task_id = await _create_dub(client, cambai_headers, project_name="match")
    assert task_id.startswith("dub_")

    run_id = await _run_id(client, cambai_headers, f"/apis/dub/{task_id}")

    result = await client.get(f"/apis/dub-result/{run_id}", headers=cambai_headers)
    assert result.status_code == 200
    body = result.json()
    assert body["video_url"] == "https://blob.test/cambai_dubbed_76.mp4"
    assert body["audio_url"] == "https://blob.test/cambai_dubbed_76.mp3"
    assert len(body["transcript"]) == 3
    assert body["transcript"][0]["text"] == "Sample dubbed text in language 76"
    assert all(seg["start"] < seg["end"] for seg in body["transcript"])
    assert [c["source_url"] for c in blob_copies] == [settings.sample_video_url] * 2


@pytest.mark.usefixtures("stalled_jobs")
async def test_pending_dub_has_no_run_id(client, cambai_headers):
    task_id = await _create_dub(client, cambai_headers)

    response = await client.get(f"/apis/dub/{task_id}", headers=cambai_headers)

    assert response.json() == {"status": "PENDING"}


@pytest.mark.usefixtures("instant_jobs")
async def test_each_job_gets_a_distinct_run_id(client, cambai_headers):
    first = await _create_dub(client, cambai_headers)
    second = await _create_dub(client, cambai_headers)

    run_ids = {
        await _run_id(client, cambai_headers, f"/apis/dub/{task}")
        for task in (first, second)
    }

    assert len(run_ids) == 2


async def test_dub_requires_video_url(client, cambai_headers):
    response = await client.post(
        "/apis/dub", headers=cambai_headers, json={"target_languages": [76]}
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "video_url"]


async def test_unknown_dub_task_and_run(client, cambai_headers):
    status = await client.get("/apis/dub/dub_missing", headers=cambai_headers)
    result = await client.get("/apis/dub-result/999999", headers=cambai_headers)

    assert status.status_code == 404
    assert result.status_code == 404
    assert result.json() == {"detail": "Run not found"}


@pytest.mark.usefixtures("stalled_jobs")
async def test_dub_result_before_completion_is_rejected(client, cambai_headers):
    await _create_dub(client, cambai_headers)

    run_id = next(iter(jobs.jobs_store.values()))["run_id"]

    response = await client.get(f"/apis/dub-result/{run_id}", headers=cambai_headers)

    assert response.status_code == 400
    assert response.json() == {"detail": "Job not completed"}


# ---------------------------------------------------------------------------
# Translation (dub transcript)
# ---------------------------------------------------------------------------

@pytest.mark.usefixtures("instant_jobs")
@pytest.mark.parametrize("format_type, media_type, first_line", [
    ("vtt", "text/vtt", "WEBVTT"),
    ("srt", "application/x-subrip", "1"),
    ("txt", "text/plain", "Sample transcript in fr"),
    ("docx", "text/plain", "Sample transcript in fr"),
])
async def test_raw_transcript_formats(
    client, cambai_headers, format_type, media_type, first_line
):
    task_id = await _create_dub(client, cambai_headers)
    run_id = await _run_id(client, cambai_headers, f"/apis/dub/{task_id}")

    response = await client.get(
        f"/apis/transcript/{run_id}/fr",
        headers=cambai_headers,
        params={"format_type": format_type},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith(media_type)
    assert response.text.splitlines()[0] == first_line


@pytest.mark.usefixtures("instant_jobs")
async def test_file_transcript_returns_a_copied_blob_url(
    client, cambai_headers, blob_copies
):
    task_id = await _create_dub(client, cambai_headers)
    run_id = await _run_id(client, cambai_headers, f"/apis/dub/{task_id}")

    response = await client.get(
        f"/apis/transcript/{run_id}/es",
        headers=cambai_headers,
        params={"format_type": "srt", "data_type": "file"},
    )

    assert response.status_code == 200
    assert response.json() == "https://blob.test/transcript_es.srt"
    assert blob_copies[0]["source_url"] == settings.sample_vtt_url


@pytest.mark.usefixtures("stalled_jobs")
async def test_transcript_before_completion_is_rejected(client, cambai_headers):
    await _create_dub(client, cambai_headers)

    run_id = next(iter(jobs.jobs_store.values()))["run_id"]

    response = await client.get(f"/apis/transcript/{run_id}/en", headers=cambai_headers)

    assert response.status_code == 400


async def test_transcript_for_unknown_run(client, cambai_headers):
    response = await client.get("/apis/transcript/999999/en", headers=cambai_headers)

    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Transcription
# ---------------------------------------------------------------------------

@pytest.mark.usefixtures("instant_jobs")
async def test_transcription_workflow_from_url(client, cambai_headers):
    created = await client.post(
        "/apis/transcribe",
        headers=cambai_headers,
        data={"language": "1", "media_url": "https://example.com/a.mp4"},
    )
    assert created.status_code == 200
    task_id = created.json()["task_id"]
    assert task_id.startswith("transcribe_")

    run_id = await _run_id(client, cambai_headers, f"/apis/transcribe/{task_id}")

    result = await client.get(
        f"/apis/transcription-result/{run_id}", headers=cambai_headers
    )
    assert result.status_code == 200
    body = result.json()
    assert list(body) == ["transcript"]
    segments = body["transcript"]
    assert [s["speaker"] for s in segments] == ["Speaker 1", "Speaker 1", "Speaker 2"]
    assert all("words" not in s for s in segments)


@pytest.mark.usefixtures("instant_jobs")
async def test_transcription_with_word_level_timestamps(client, cambai_headers):
    created = await client.post(
        "/apis/transcribe",
        headers=cambai_headers,
        data={"language": "1"},
        files={"media_file": ("a.mp4", b"bytes", "video/mp4")},
    )
    run_id = await _run_id(
        client, cambai_headers, f"/apis/transcribe/{created.json()['task_id']}"
    )

    result = await client.get(
        f"/apis/transcription-result/{run_id}",
        headers=cambai_headers,
        params={"word_level_timestamps": "true"},
    )

    for segment in result.json()["transcript"]:
        words = segment["words"]
        assert " ".join(w["text"] for w in words) == segment["text"]
        assert words[0]["start"] == segment["start"]
        assert all(w["start"] < w["end"] <= segment["end"] for w in words)


@pytest.mark.usefixtures("stalled_jobs")
@pytest.mark.parametrize("data, files", [
    ({"language": "1", "audio_url": "https://example.com/a.mp3"}, None),
    ({"language": "1"}, {"file": ("a.mp3", b"bytes", "audio/mpeg")}),
])
async def test_transcription_accepts_deprecated_source_fields(
    client, cambai_headers, data, files
):
    response = await client.post(
        "/apis/transcribe", headers=cambai_headers, data=data, files=files
    )

    assert response.status_code == 200


async def test_transcription_requires_a_source(client, cambai_headers):
    response = await client.post(
        "/apis/transcribe", headers=cambai_headers, data={"language": "1"}
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["msg"] == "media_file or media_url is required"


async def test_transcription_requires_a_language(client, cambai_headers):
    response = await client.post(
        "/apis/transcribe",
        headers=cambai_headers,
        data={"media_url": "https://example.com/a.mp4"},
    )

    assert response.status_code == 422


@pytest.mark.usefixtures("stalled_jobs")
async def test_transcription_result_before_completion_is_rejected(
    client, cambai_headers
):
    created = await client.post(
        "/apis/transcribe",
        headers=cambai_headers,
        data={"language": "1", "media_url": "u"},
    )
    task_id = created.json()["task_id"]

    status = await client.get(f"/apis/transcribe/{task_id}", headers=cambai_headers)
    result = await client.get(
        f"/apis/transcription-result/{jobs.jobs_store[task_id]['run_id']}",
        headers=cambai_headers,
    )

    assert status.json() == {"status": "PENDING"}
    assert result.status_code == 400


async def test_unknown_transcription_task_and_run(client, cambai_headers):
    status = await client.get("/apis/transcribe/missing", headers=cambai_headers)
    result = await client.get(
        "/apis/transcription-result/999999", headers=cambai_headers
    )

    assert status.status_code == 404
    assert result.status_code == 404


# ---------------------------------------------------------------------------
# Languages (AI Connect maps locales to these ids before creating a job)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("path", ["/apis/source-languages", "/apis/target-languages"])
async def test_language_lists(client, cambai_headers, path):
    response = await client.get(path, headers=cambai_headers)
    assert response.status_code == 200
    languages = response.json()
    assert all(set(lang) == {"id", "language", "short_name"} for lang in languages)
    by_short_name = {lang["short_name"]: lang["id"] for lang in languages}
    assert by_short_name["en-US"] == 1
    assert by_short_name["fr-FR"] == 76
    assert len(by_short_name) == len(languages)


@pytest.mark.parametrize("path", ["/apis/source-languages", "/apis/target-languages"])
async def test_language_lists_require_a_key(client, path):
    response = await client.get(path)
    assert response.status_code == 422


@pytest.mark.usefixtures("instant_jobs")
async def test_target_language_ids_are_accepted_by_dub(client, cambai_headers):
    targets = await client.get("/apis/target-languages", headers=cambai_headers)
    ids = {lang["short_name"]: lang["id"] for lang in targets.json()}
    task_id = await _create_dub(
        client, cambai_headers, source_language=ids["en-US"], target_languages=[ids["fr-FR"]]
    )
    await _run_id(client, cambai_headers, f"/apis/dub/{task_id}")
