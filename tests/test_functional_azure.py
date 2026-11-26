"""
Functional tests for the Azure Speech video translation mock (/videotranslation).

The main workflow replays the exact requests mk-brain's AzureVideoTranslator
sends, including the explicit nulls its pydantic models serialise.
"""
from datetime import datetime, timedelta, timezone

import httpx
import pytest

import azure_dubbing
from config import settings

pytestmark = pytest.mark.usefixtures("blob_copies")

API = "api-version=2025-05-20"
AUDIO_URL = "https://stmkiouk.blob.core.windows.net/chunks/chunk_0.wav?sv=sas"


def translation_url(translation_id: str) -> str:
    return f"/videotranslation/translations/{translation_id}?{API}"


def iteration_url(translation_id: str, iteration_id: str) -> str:
    return (
        f"/videotranslation/translations/{translation_id}"
        f"/iterations/{iteration_id}?{API}"
    )


def mkbrain_translation_body(target: str = "fr-FR", **input_overrides) -> dict:
    """What AzureModels.Translation(...).model_dump_json() produces."""
    body = {
        "id": None,
        "displayName": f"Translation en-US to {target}",
        "description": f"Video translation from en-US to {target}",
        "input": {
            "audioFileUrl": AUDIO_URL,
            "videoFileUrl": None,
            "sourceLocale": "en-US",
            "targetLocale": target,
            "voiceKind": "PlatformVoice",
            "enableLipSync": None,
            "exportSubtitleInVideo": None,
            "speakerCount": None,
            "subtitleMaxCharCountPerSegment": None,
        },
        "createdDateTime": None,
        "lastActionDateTime": None,
        "status": None,
        "translationFailureReason": None,
        "latestIteration": None,
        "latestSucceededIteration": None,
    }
    body["input"].update(input_overrides)
    return body


def mkbrain_iteration_body(**input_overrides) -> dict:
    """What AzureModels.Iteration(...).model_dump_json() produces."""
    body = {
        "description": "Iteration for translation",
        "status": None,
        "result": None,
        "createdDateTime": None,
        "lastActionDateTime": None,
        "failureReason": None,
        "input": {
            "enableEmotionalPlatformVoice": None,
            "enableOcrCorrectionFromSubtitle": None,
            "enableVideoSpeedAdjustment": None,
            "exportSubtitleInVideo": False,
            "exportTargetLocaleAdvancedSubtitleFile": None,
            "speakerCount": None,
            "subtitleFontSize": None,
            "subtitleMaxCharCountPerSegment": 50,
            "subtitleOutlineColor": None,
            "subtitlePrimaryColor": None,
            "ttsCustomLexiconFileIdInAudioContentCreation": None,
            "ttsCustomLexiconFileUrl": None,
            "webvttFile": None,
        },
        "advancedInput": {"profileName": "HighFidelityPersonalVoice"},
    }
    body["input"].update(input_overrides)
    return body


async def create_translation(client, headers, translation_id="trans-1", op="optrans1",
                             body=None) -> httpx.Response:
    return await client.put(
        translation_url(translation_id),
        headers={**headers, "Operation-Id": op},
        json=body or mkbrain_translation_body(),
    )


async def create_iteration(client, headers, translation_id="trans-1",
                           iteration_id="iter-1", op="opiter1", body=None):
    return await client.put(
        iteration_url(translation_id, iteration_id),
        headers={**headers, "Operation-Id": op},
        json=body or mkbrain_iteration_body(),
    )


def assert_error(response: httpx.Response, status: int, code: str, contains: str = ""):
    assert response.status_code == status, response.text
    error = response.json()["error"]
    assert error["code"] == code
    assert contains in error["message"]


@pytest.fixture
def clock(monkeypatch):
    """A controllable clock for the time-driven lifecycle."""
    class Clock:
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)

        def advance(self, seconds: float):
            self.now += timedelta(seconds=seconds)

    c = Clock()
    monkeypatch.setattr(azure_dubbing, "_now", lambda: c.now)
    return c


# ---------------------------------------------------------------------------
# mk-brain workflow
# ---------------------------------------------------------------------------

@pytest.mark.usefixtures("instant_azure")
async def test_mkbrain_dubbing_workflow(client, azure_headers, blob_copies):
    created = await create_translation(client, azure_headers)
    assert created.status_code == 201
    assert created.json()["status"] == "NotStarted"
    assert created.json()["id"] == "trans-1"
    assert created.json()["input"]["audioFileUrl"] == AUDIO_URL
    assert created.headers["Operation-Id"] == "optrans1"
    assert created.headers["Operation-Location"] == (
        f"http://test/videotranslation/operations/optrans1?{API}"
    )
    assert "expiresDateTime" not in created.json()

    translation = await client.get(translation_url("trans-1"), headers=azure_headers)
    assert translation.json()["status"] == "Succeeded"

    iteration = await create_iteration(client, azure_headers)
    assert iteration.status_code == 201
    assert iteration.json()["status"] == "NotStarted"
    assert iteration.json()["input"] == {
        "exportSubtitleInVideo": False,
        "subtitleMaxCharCountPerSegment": 50,
    }

    done = await client.get(iteration_url("trans-1", "iter-1"), headers=azure_headers)
    assert done.json()["status"] == "Succeeded"
    result = done.json()["result"]
    # Echoing the chunk keeps its duration, which mk-brain's merge relies on.
    assert result["translatedAudioFileUrl"] == AUDIO_URL
    assert "translatedVideoFileUrl" not in result
    assert result["targetLocaleSubtitleWebvttFileUrl"] == (
        "https://blob.test/azure_target_subtitle_fr-FR.vtt"
    )
    assert result["sourceLocaleSubtitleWebvttFileUrl"] == (
        "https://blob.test/azure_source_subtitle_en-US.vtt"
    )
    assert {c["source_url"] for c in blob_copies} == {settings.sample_vtt_url}

    operation = await client.get(
        f"/videotranslation/operations/opiter1?{API}", headers=azure_headers
    )
    assert operation.json() == {"id": "opiter1", "status": "Succeeded"}

    deleted = await client.delete(translation_url("trans-1"), headers=azure_headers)
    assert deleted.status_code == 204
    gone = await client.get(translation_url("trans-1"), headers=azure_headers)
    assert gone.status_code == 204
    assert gone.content == b""


@pytest.mark.usefixtures("instant_azure")
async def test_result_urls_are_built_once_per_iteration(
    client, azure_headers, blob_copies
):
    await create_translation(client, azure_headers)
    await client.get(translation_url("trans-1"), headers=azure_headers)
    await create_iteration(client, azure_headers)

    first = await client.get(iteration_url("trans-1", "iter-1"), headers=azure_headers)
    second = await client.get(iteration_url("trans-1", "iter-1"), headers=azure_headers)

    assert first.json()["result"] == second.json()["result"]
    assert len(blob_copies) == 3


@pytest.mark.usefixtures("instant_azure")
async def test_video_input_echoes_the_video(client, azure_headers):
    body = mkbrain_translation_body(
        audioFileUrl=None, videoFileUrl="https://example.com/v.mp4"
    )
    await create_translation(client, azure_headers, body=body)
    await create_iteration(client, azure_headers)

    result = (
        await client.get(iteration_url("trans-1", "iter-1"), headers=azure_headers)
    ).json()["result"]

    assert result["translatedVideoFileUrl"] == "https://example.com/v.mp4"
    assert "translatedAudioFileUrl" not in result


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------

async def test_status_moves_through_each_state(client, azure_headers, clock, monkeypatch):
    monkeypatch.setattr(settings, "azure_start_delay", 1.0)
    monkeypatch.setattr(settings, "azure_translation_processing_time", 5.0)
    await create_translation(client, azure_headers)

    async def status() -> str:
        return (
            await client.get(translation_url("trans-1"), headers=azure_headers)
        ).json()["status"]

    assert await status() == "NotStarted"
    clock.advance(1)
    assert await status() == "Running"
    clock.advance(4.9)
    assert await status() == "Running"
    clock.advance(0.1)
    assert await status() == "Succeeded"


async def test_auto_created_first_iteration(client, azure_headers, clock, monkeypatch):
    monkeypatch.setattr(settings, "azure_start_delay", 0.0)
    monkeypatch.setattr(settings, "azure_translation_processing_time", 2.0)
    monkeypatch.setattr(settings, "azure_iteration_processing_time", 3.0)
    body = mkbrain_translation_body(
        autoCreateFirstIteration=True, firstIterationInput={"subtitleFontSize": 10}
    )
    await create_translation(client, azure_headers, body=body)
    operation_url = f"/videotranslation/operations/optrans1?{API}"

    clock.advance(2)
    translation = (await client.get(translation_url("trans-1"), headers=azure_headers)).json()
    assert translation["status"] == "Succeeded"
    assert translation["latestIteration"]["status"] == "Running"
    assert translation["latestIteration"]["input"] == {"subtitleFontSize": 10}
    assert "latestSucceededIteration" not in translation
    # The operation tracks the auto-created iteration, not just the translation.
    assert (await client.get(operation_url, headers=azure_headers)).json()["status"] == "Running"

    clock.advance(3)
    translation = (await client.get(translation_url("trans-1"), headers=azure_headers)).json()
    assert translation["latestSucceededIteration"]["result"]["translatedAudioFileUrl"] == AUDIO_URL
    assert (await client.get(operation_url, headers=azure_headers)).json()["status"] == "Succeeded"


@pytest.mark.usefixtures("instant_azure")
async def test_newest_api_version_reports_expiry(client, azure_headers):
    response = await client.put(
        "/videotranslation/translations/trans-1?api-version=2026-03-01",
        headers={**azure_headers, "Operation-Id": "op1"},
        json=mkbrain_translation_body(),
    )

    created = datetime.fromisoformat(response.json()["createdDateTime"])
    expires = datetime.fromisoformat(response.json()["expiresDateTime"])
    assert expires - created == timedelta(days=31)


# ---------------------------------------------------------------------------
# Simulated failures and throttling
# ---------------------------------------------------------------------------

@pytest.mark.usefixtures("instant_azure")
async def test_translation_fails_for_configured_locale(client, azure_headers, monkeypatch):
    monkeypatch.setattr(settings, "azure_fail_target_locales", "de-DE, fr-FR")

    await create_translation(client, azure_headers)
    translation = (await client.get(translation_url("trans-1"), headers=azure_headers)).json()

    assert translation["status"] == "Failed"
    assert "fr-FR" in translation["translationFailureReason"]
    iteration = await create_iteration(client, azure_headers)
    assert_error(iteration, 400, "BadRequest", "is Failed")


@pytest.mark.usefixtures("instant_azure")
async def test_other_locales_are_unaffected(client, azure_headers, monkeypatch):
    monkeypatch.setattr(settings, "azure_fail_target_locales", "de-DE")

    await create_translation(client, azure_headers)
    translation = (await client.get(translation_url("trans-1"), headers=azure_headers)).json()

    assert translation["status"] == "Succeeded"


@pytest.mark.usefixtures("instant_azure")
async def test_iteration_fails_for_configured_locale(client, azure_headers, monkeypatch):
    monkeypatch.setattr(settings, "azure_fail_target_locales", "fr-FR")
    monkeypatch.setattr(settings, "azure_fail_stage", "iteration")

    await create_translation(client, azure_headers)
    await create_iteration(client, azure_headers)
    iteration = (
        await client.get(iteration_url("trans-1", "iter-1"), headers=azure_headers)
    ).json()

    assert iteration["status"] == "Failed"
    assert "fr-FR" in iteration["failureReason"]
    assert "result" not in iteration


async def test_throttling_returns_429_with_retry_after(client, azure_headers, monkeypatch):
    monkeypatch.setattr(settings, "azure_throttle_rate", 1.0)

    response = await create_translation(client, azure_headers)

    assert_error(response, 429, "429", "Rate limit is exceeded")
    assert response.headers["Retry-After"] == "1"
    assert azure_dubbing.translations_store == {}


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("url, headers, body, message", [
    ("/videotranslation/translations/t", {"Operation-Id": "op1"}, None,
     "api-version query parameter is required"),
    ("/videotranslation/translations/t?api-version=2020-01-01", {"Operation-Id": "op1"},
     None, "Unsupported api-version"),
    (translation_url("t"), {}, None, "Operation-Id header is required"),
    (translation_url("t"), {"Operation-Id": "-bad-"}, None, "is invalid"),
    (translation_url("t"), {"Operation-Id": "op1"},
     mkbrain_translation_body(videoFileUrl="https://e/v.mp4"),
     "Exactly one of videoFileUrl or audioFileUrl"),
    (translation_url("t"), {"Operation-Id": "op1"},
     mkbrain_translation_body(audioFileUrl=None),
     "Exactly one of videoFileUrl or audioFileUrl"),
    (translation_url("t"), {"Operation-Id": "op1"},
     mkbrain_translation_body(voiceKind="RobotVoice"), "input.voiceKind"),
    (translation_url("t"), {"Operation-Id": "op1"},
     mkbrain_translation_body(target="french"), "targetLocale 'french'"),
    (translation_url("t"), {"Operation-Id": "op1"}, {"displayName": "no input"},
     "input: Field required"),
])
async def test_create_translation_validation(client, azure_headers, url, headers, body,
                                             message):
    response = await client.put(
        url, headers={**azure_headers, **headers}, json=body or mkbrain_translation_body()
    )

    assert_error(response, 400, "BadRequest", message)
    assert azure_dubbing.translations_store == {}


async def test_invalid_json_body(client, azure_headers):
    response = await client.put(
        translation_url("t"),
        headers={**azure_headers, "Operation-Id": "op1", "Content-Type": "application/json"},
        content=b"{not json",
    )

    assert_error(response, 400, "BadRequest", "not valid JSON")


@pytest.mark.usefixtures("instant_azure")
async def test_same_translation_id_is_idempotent(client, azure_headers):
    await create_translation(client, azure_headers)

    again = await create_translation(client, azure_headers, op="optrans2")

    assert again.status_code == 200
    assert again.headers["Operation-Id"] == "optrans1"


async def test_same_translation_id_with_other_settings_is_rejected(client, azure_headers):
    await create_translation(client, azure_headers)

    response = await create_translation(
        client, azure_headers, op="optrans2", body=mkbrain_translation_body(target="de-DE")
    )

    assert_error(response, 400, "BadRequest", "already exists with different settings")


async def test_operation_id_cannot_be_reused(client, azure_headers):
    await create_translation(client, azure_headers, "trans-1", op="shared")

    response = await create_translation(client, azure_headers, "trans-2", op="shared")

    assert_error(response, 400, "BadRequest", "already in use")


async def test_iteration_before_translation_succeeds_is_rejected(
    client, azure_headers, clock
):
    await create_translation(client, azure_headers)

    response = await create_iteration(client, azure_headers)

    assert_error(response, 400, "BadRequest", "is NotStarted")


async def test_iteration_on_unknown_translation_is_404(client, azure_headers):
    response = await create_iteration(client, azure_headers, translation_id="missing")

    assert_error(response, 404, "NotFound", "missing")


async def test_second_iteration_needs_a_webvtt_file(
    client, azure_headers, clock, monkeypatch
):
    monkeypatch.setattr(settings, "azure_start_delay", 0.0)
    monkeypatch.setattr(settings, "azure_translation_processing_time", 0.0)
    monkeypatch.setattr(settings, "azure_iteration_processing_time", 5.0)
    await create_translation(client, azure_headers)
    await create_iteration(client, azure_headers)

    while_running = await create_iteration(client, azure_headers, iteration_id="iter-2",
                                           op="opiter2")
    assert_error(while_running, 400, "BadRequest", "still running")

    clock.advance(5)
    without_vtt = await create_iteration(client, azure_headers, iteration_id="iter-2",
                                         op="opiter2")
    assert_error(without_vtt, 400, "BadRequest", "webvttFile.url is required")

    with_vtt = await create_iteration(
        client, azure_headers, iteration_id="iter-2", op="opiter2",
        body=mkbrain_iteration_body(webvttFile={"url": "https://e/edited.vtt"}),
    )
    assert with_vtt.status_code == 201

    listed = await client.get(
        f"/videotranslation/translations/trans-1/iterations?{API}", headers=azure_headers
    )
    assert [i["id"] for i in listed.json()["value"]] == ["iter-1", "iter-2"]


# ---------------------------------------------------------------------------
# Reads of unknown resources, listing
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("method, path", [
    ("GET", "/videotranslation/translations/missing"),
    ("DELETE", "/videotranslation/translations/missing"),
    ("GET", "/videotranslation/translations/missing/iterations"),
    ("GET", "/videotranslation/translations/missing/iterations/iter-1"),
])
async def test_unknown_translation_returns_204(client, azure_headers, method, path):
    response = await client.request(method, f"{path}?{API}", headers=azure_headers)

    assert response.status_code == 204


async def test_unknown_operation_returns_404(client, azure_headers):
    response = await client.get(
        f"/videotranslation/operations/missing?{API}", headers=azure_headers
    )

    assert_error(response, 404, "NotFound", "missing")


async def test_list_translations_pages_with_next_link(client, azure_headers):
    for n in range(3):
        await create_translation(client, azure_headers, f"trans-{n}", op=f"op{n}")

    first = await client.get(
        f"/videotranslation/translations?{API}&top=2", headers=azure_headers
    )
    assert [t["id"] for t in first.json()["value"]] == ["trans-0", "trans-1"]

    second = await client.get(_path(first.json()["nextLink"]), headers=azure_headers)
    assert [t["id"] for t in second.json()["value"]] == ["trans-2"]
    assert "nextLink" not in second.json()


def _path(url: str) -> str:
    parsed = httpx.URL(url)
    return f"{parsed.path}?{parsed.query.decode()}"


async def test_admin_clear_removes_azure_translations(client, azure_headers):
    await create_translation(client, azure_headers)

    await client.delete("/admin/jobs")

    assert azure_dubbing.translations_store == {}
    assert azure_dubbing.operations_store == {}


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------

async def test_missing_subscription_key_is_401(client):
    response = await client.get(f"/videotranslation/translations?{API}")

    assert_error(response, 401, "401", "missing subscription key")


async def test_invalid_subscription_key_is_401(client):
    response = await client.get(
        f"/videotranslation/translations?{API}",
        headers={"Ocp-Apim-Subscription-Key": "az_nope"},
    )

    assert_error(response, 401, "401", "invalid subscription key")


async def test_keys_of_other_providers_are_rejected(client, keys):
    for other in ("lingopal", "cambai"):
        response = await client.get(
            f"/videotranslation/translations?{API}",
            headers={"Ocp-Apim-Subscription-Key": keys[other]},
        )
        assert response.status_code == 401, other


async def test_azure_key_is_rejected_by_lingopal(client, keys):
    response = await client.get("/v1/videos/", headers={"X-API-Key": keys["azure"]})

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid API key"}
