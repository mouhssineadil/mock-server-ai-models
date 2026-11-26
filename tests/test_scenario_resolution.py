"""Unit tests for scenario result resolution."""
import pytest

import scenarios

JOB = {"scenario_id": "s"}
VTT = b"WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nHi\n"


async def test_job_without_scenario_gets_default(scenario_store):
    await scenario_store.put("s", "vtt", "fr", VTT)

    assert await scenarios.resolve_result_url({}, "vtt", "fr", "default") == "default"


async def test_exact_language_wins_over_source(scenario_store):
    await scenario_store.put("s", "vtt", "fr", VTT)
    await scenario_store.put("s", "vtt", "source", VTT)

    url = await scenarios.resolve_result_url(JOB, "vtt", "fr", "default")

    assert url == "memory://mock-scenarios/s/vtt/fr.vtt"


async def test_falls_back_to_source_language(scenario_store):
    await scenario_store.put("s", "vtt", "source", VTT)

    url = await scenarios.resolve_result_url(JOB, "vtt", "de", "default")

    assert url == "memory://mock-scenarios/s/vtt/source.vtt"


async def test_missing_file_gets_default():
    assert await scenarios.resolve_result_url(JOB, "mp4", "fr", "default") == "default"


@pytest.mark.usefixtures("broken_scenario_store")
async def test_storage_error_falls_back_to_default():
    assert await scenarios.resolve_result_url(JOB, "vtt", "fr", "default") == "default"
    assert await scenarios.resolve_segments(JOB, "fr") is None


@pytest.mark.parametrize("lang", ["../x", "a/b", "x" * 17])
async def test_unsafe_language_is_treated_as_source(scenario_store, lang):
    await scenario_store.put("s", "vtt", "source", VTT)

    url = await scenarios.resolve_result_url(JOB, "vtt", lang, "default")

    assert url == "memory://mock-scenarios/s/vtt/source.vtt"


async def test_resolve_segments_reads_scenario_vtt(scenario_store):
    await scenario_store.put("s", "vtt", "source", VTT)

    assert await scenarios.resolve_segments(JOB, "fr") == [
        {"start": 0, "end": 1000, "text": "Hi", "speaker": "Speaker 1"},
    ]


async def test_resolve_segments_with_no_cues_returns_none(scenario_store):
    await scenario_store.put("s", "vtt", "source", b"WEBVTT\n")

    assert await scenarios.resolve_segments(JOB, "fr") is None


async def test_resolve_segments_without_scenario_returns_none():
    assert await scenarios.resolve_segments({}, "fr") is None


async def test_segments_fall_back_to_source_when_exact_vtt_has_no_cues(scenario_store):
    await scenario_store.put("s", "vtt", "fr", b"WEBVTT\n")
    await scenario_store.put("s", "vtt", "source", VTT)

    assert await scenarios.resolve_segments(JOB, "fr") == [
        {"start": 0, "end": 1000, "text": "Hi", "speaker": "Speaker 1"},
    ]


@pytest.mark.parametrize("kind", ["..", "srt", "a/b"])
async def test_unknown_kind_gets_default(scenario_store, kind):
    # Even if such a file existed, an unsupported kind is never looked up.
    await scenario_store.put("s", kind, "source", VTT)

    assert await scenarios.resolve_result_url(JOB, kind, "source", "default") == "default"
