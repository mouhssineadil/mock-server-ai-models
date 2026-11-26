"""
End-to-end behaviour of scenarios: X-Mock-Scenario on job creation selects the
expected files returned at download time.
"""
import pytest

import jobs
from config import settings

pytestmark = pytest.mark.usefixtures("blob_copies")

SCENARIO = {"X-Mock-Scenario": "roi-1"}
VTT = b"WEBVTT\n\n00:00:00.000 --> 00:00:02.000\nExpected line\n"


async def _lingopal_video(client, headers) -> str:
    response = await client.post("/v1/videos/", headers=headers, json={
        "name": "n", "languages": "fr-FR", "source_url": "https://example.com/v.mp4",
    })
    assert response.status_code == 200
    return response.json()["id"]


async def _lingopal_subtitles(client, headers) -> str:
    response = await client.post("/v1/subtitles/", headers=headers, json={
        "languages": "fr-FR", "source_url": "https://example.com/v.mp4",
    })
    assert response.status_code == 200
    return response.json()["id"]


async def _cambai_dub(client, headers) -> str:
    response = await client.post("/apis/dub", headers=headers, json={
        "video_url": "https://example.com/v.mp4", "target_languages": [76],
    })
    assert response.status_code == 200
    return response.json()["task_id"]


async def _cambai_transcribe(client, headers) -> str:
    response = await client.post("/apis/transcribe", headers=headers, data={
        "language": "1", "media_url": "https://example.com/a.mp4",
    })
    assert response.status_code == 200
    return response.json()["task_id"]


# ---------------------------------------------------------------------------
# Job creation records the scenario
# ---------------------------------------------------------------------------

@pytest.mark.usefixtures("stalled_jobs")
@pytest.mark.parametrize("create, provider", [
    (_lingopal_video, "lingopal"),
    (_lingopal_subtitles, "lingopal"),
    (_cambai_dub, "cambai"),
    (_cambai_transcribe, "cambai"),
])
async def test_create_records_scenario_id(
    client, lingopal_headers, cambai_headers, create, provider
):
    headers = lingopal_headers if provider == "lingopal" else cambai_headers

    with_header = await create(client, {**headers, **SCENARIO})
    without_header = await create(client, headers)

    assert jobs.jobs_store[with_header]["scenario_id"] == "roi-1"
    assert jobs.jobs_store[without_header]["scenario_id"] is None


@pytest.mark.usefixtures("stalled_jobs")
async def test_invalid_header_is_ignored(client, lingopal_headers):
    job_id = await _lingopal_video(client, {**lingopal_headers, "X-Mock-Scenario": "a/b c"})

    assert jobs.jobs_store[job_id]["scenario_id"] is None


# ---------------------------------------------------------------------------
# Lingopal downloads
# ---------------------------------------------------------------------------

async def _download(client, headers, path, **params):
    response = await client.get(path, headers=headers, params=params)
    assert response.status_code == 302
    return response


@pytest.mark.usefixtures("instant_jobs")
async def test_lingopal_subtitles_return_scenario_vtt(
    client, lingopal_headers, scenario_store, blob_copies
):
    await scenario_store.put("roi-1", "vtt", "fr-FR", VTT)
    job_id = await _lingopal_subtitles(client, {**lingopal_headers, **SCENARIO})

    await _download(client, lingopal_headers,
                    f"/v1/subtitles/{job_id}/download/vtt", language="fr-FR")

    assert blob_copies[-1]["source_url"] == "memory://mock-scenarios/roi-1/vtt/fr-FR.vtt"


@pytest.mark.usefixtures("instant_jobs")
async def test_lingopal_video_returns_scenario_mp4(
    client, lingopal_headers, scenario_store, blob_copies
):
    await scenario_store.put("roi-1", "mp4", "fr-FR", b"\x00video")
    job_id = await _lingopal_video(client, {**lingopal_headers, **SCENARIO})

    await _download(client, lingopal_headers,
                    f"/v1/videos/{job_id}/download/mp4", language="fr-FR")

    assert blob_copies[-1]["source_url"] == "memory://mock-scenarios/roi-1/mp4/fr-FR.mp4"


@pytest.mark.usefixtures("instant_jobs")
async def test_lingopal_without_scenario_returns_samples(
    client, lingopal_headers, scenario_store, blob_copies
):
    await scenario_store.put("roi-1", "vtt", "source", VTT)
    subtitles = await _lingopal_subtitles(client, lingopal_headers)
    video = await _lingopal_video(client, lingopal_headers)

    await _download(client, lingopal_headers, f"/v1/subtitles/{subtitles}/download/vtt")
    await _download(client, lingopal_headers, f"/v1/videos/{video}/download/mp4")

    assert [c["source_url"] for c in blob_copies] == [
        settings.sample_vtt_url, settings.sample_video_url,
    ]


@pytest.mark.usefixtures("instant_jobs", "broken_scenario_store")
async def test_lingopal_storage_error_returns_sample(client, lingopal_headers, blob_copies):
    job_id = await _lingopal_subtitles(client, {**lingopal_headers, **SCENARIO})

    await _download(client, lingopal_headers, f"/v1/subtitles/{job_id}/download/vtt")

    assert blob_copies[-1]["source_url"] == settings.sample_vtt_url


# ---------------------------------------------------------------------------
# Camb.AI results
# ---------------------------------------------------------------------------

EXPECTED_SEGMENTS = [
    {"start": 0, "end": 2000, "text": "Expected line", "speaker": "Speaker 1"},
]


async def _camb_run_id(client, headers, path) -> int:
    response = await client.get(path, headers=headers)
    assert response.json()["status"] == "SUCCESS"
    return response.json()["run_id"]


@pytest.mark.usefixtures("instant_jobs")
async def test_cambai_dub_result_uses_scenario(
    client, cambai_headers, scenario_store, blob_copies
):
    await scenario_store.put("roi-1", "mp4", "76", b"\x00video")
    await scenario_store.put("roi-1", "mp3", "76", b"\x00audio")
    await scenario_store.put("roi-1", "vtt", "76", VTT)
    task_id = await _cambai_dub(client, {**cambai_headers, **SCENARIO})
    run_id = await _camb_run_id(client, cambai_headers, f"/apis/dub/{task_id}")

    result = await client.get(f"/apis/dub-result/{run_id}", headers=cambai_headers)

    assert [c["source_url"] for c in blob_copies] == [
        "memory://mock-scenarios/roi-1/mp4/76.mp4",
        "memory://mock-scenarios/roi-1/mp3/76.mp3",
    ]
    assert result.json()["transcript"] == EXPECTED_SEGMENTS


@pytest.mark.usefixtures("instant_jobs")
async def test_cambai_transcription_result_uses_scenario_vtt(
    client, cambai_headers, scenario_store
):
    await scenario_store.put("roi-1", "vtt", "source", VTT)
    task_id = await _cambai_transcribe(client, {**cambai_headers, **SCENARIO})
    run_id = await _camb_run_id(client, cambai_headers, f"/apis/transcribe/{task_id}")

    plain = await client.get(f"/apis/transcription-result/{run_id}", headers=cambai_headers)
    words = await client.get(
        f"/apis/transcription-result/{run_id}",
        headers=cambai_headers,
        params={"word_level_timestamps": "true"},
    )

    assert plain.json() == {"transcript": EXPECTED_SEGMENTS}
    assert [w["text"] for w in words.json()["transcript"][0]["words"]] == ["Expected", "line"]


@pytest.mark.usefixtures("instant_jobs")
async def test_cambai_transcript_file_uses_scenario(
    client, cambai_headers, scenario_store, blob_copies
):
    await scenario_store.put("roi-1", "vtt", "fr", VTT)
    task_id = await _cambai_dub(client, {**cambai_headers, **SCENARIO})
    run_id = await _camb_run_id(client, cambai_headers, f"/apis/dub/{task_id}")

    response = await client.get(
        f"/apis/transcript/{run_id}/fr",
        headers=cambai_headers,
        params={"format_type": "vtt", "data_type": "file"},
    )

    assert response.status_code == 200
    assert blob_copies[-1]["source_url"] == "memory://mock-scenarios/roi-1/vtt/fr.vtt"


@pytest.mark.usefixtures("instant_jobs")
async def test_cambai_without_scenario_keeps_defaults(client, cambai_headers, blob_copies):
    task_id = await _cambai_dub(client, cambai_headers)
    run_id = await _camb_run_id(client, cambai_headers, f"/apis/dub/{task_id}")

    result = await client.get(f"/apis/dub-result/{run_id}", headers=cambai_headers)

    assert [c["source_url"] for c in blob_copies] == [settings.sample_video_url] * 2
    assert result.json()["transcript"][0]["text"] == "Sample dubbed text in language 76"


@pytest.mark.usefixtures("instant_jobs")
async def test_cambai_transcription_result_prefers_job_language(
    client, cambai_headers, scenario_store
):
    await scenario_store.put("roi-1", "vtt", "1", VTT)
    await scenario_store.put(
        "roi-1", "vtt", "source", b"WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nWrong\n"
    )
    task_id = await _cambai_transcribe(client, {**cambai_headers, **SCENARIO})
    run_id = await _camb_run_id(client, cambai_headers, f"/apis/transcribe/{task_id}")

    result = await client.get(f"/apis/transcription-result/{run_id}", headers=cambai_headers)

    assert result.json() == {"transcript": EXPECTED_SEGMENTS}
