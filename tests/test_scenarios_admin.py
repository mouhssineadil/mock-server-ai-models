"""Tests for the scenario admin API (/admin/scenarios/*)."""
import pytest

from config import settings

VTT = b"WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nHi\n"


async def _put(client, path: str, content: bytes = VTT):
    return await client.put(f"/admin/scenarios/{path}", content=content)


async def test_put_stores_file_and_list_shows_it(client):
    response = await _put(client, "roi-1/files/vtt/fr-FR")

    assert response.status_code == 201
    assert response.json() == {
        "scenario_id": "roi-1",
        "kind": "vtt",
        "lang": "fr-FR",
        "size": len(VTT),
        "url": "memory://mock-scenarios/roi-1/vtt/fr-FR.vtt",
    }
    listed = await client.get("/admin/scenarios/roi-1")
    assert listed.status_code == 200
    files = listed.json()["files"]
    assert [(f["kind"], f["lang"], f["size"]) for f in files] == [("vtt", "fr-FR", len(VTT))]
    assert files[0]["created_at"]


async def test_put_again_replaces_the_file(client, scenario_store):
    await _put(client, "roi-1/files/vtt/source", b"WEBVTT\n\nold")
    await _put(client, "roi-1/files/vtt/source", b"WEBVTT\n\nnew")

    assert await scenario_store.read("roi-1", "vtt", "source") == b"WEBVTT\n\nnew"


async def test_delete_removes_all_files(client):
    await _put(client, "roi-1/files/vtt/source")
    await _put(client, "roi-1/files/mp4/fr-FR", b"\x00\x01")

    deleted = await client.delete("/admin/scenarios/roi-1")

    assert deleted.status_code == 200
    assert deleted.json() == {"scenario_id": "roi-1", "deleted": 2}
    assert (await client.get("/admin/scenarios/roi-1")).status_code == 404


async def test_unknown_scenario_is_404(client):
    assert (await client.get("/admin/scenarios/nope")).status_code == 404
    assert (await client.delete("/admin/scenarios/nope")).status_code == 404


@pytest.mark.parametrize("path", [
    "bad.id/files/vtt/source",          # id with a dot
    f"{'a' * 65}/files/vtt/source",     # id too long
    "roi-1/files/srt/source",           # unsupported kind
    "roi-1/files/vtt/fr.FR",            # lang with a dot
    f"roi-1/files/vtt/{'a' * 17}",      # lang too long
])
async def test_invalid_path_parts_are_422(client, path):
    assert (await _put(client, path)).status_code == 422


async def test_empty_body_is_422(client):
    assert (await _put(client, "roi-1/files/vtt/source", b"")).status_code == 422


async def test_too_large_body_is_413(client, monkeypatch):
    monkeypatch.setattr(settings, "scenario_max_bytes", 4)

    assert (await _put(client, "roi-1/files/vtt/source", b"12345")).status_code == 413


@pytest.mark.usefixtures("broken_scenario_store")
async def test_storage_failure_is_503(client):
    assert (await _put(client, "roi-1/files/vtt/source")).status_code == 503
    assert (await client.get("/admin/scenarios/roi-1")).status_code == 503
    assert (await client.delete("/admin/scenarios/roi-1")).status_code == 503


def test_header_parsing():
    from scenarios import scenario_id_from_header

    assert scenario_id_from_header("roi-1") == "roi-1"
    assert scenario_id_from_header("  roi-1 ") == "roi-1"
    assert scenario_id_from_header(None) is None
    assert scenario_id_from_header("") is None
    assert scenario_id_from_header("a/b") is None
    assert scenario_id_from_header("a" * 65) is None


async def test_too_large_content_length_is_rejected_before_reading(client, monkeypatch, scenario_store):
    monkeypatch.setattr(settings, "scenario_max_bytes", 4)

    response = await client.put(
        "/admin/scenarios/roi-1/files/vtt/source",
        content=b"12345",
        headers={"Content-Length": "5"},
    )

    assert response.status_code == 413
    assert await scenario_store.list_files("roi-1") == []


async def test_put_rejects_on_content_length_without_reading_body(monkeypatch):
    """The 413 comes from Content-Length; the body is never read."""
    import scenarios
    from fastapi import HTTPException

    monkeypatch.setattr(settings, "scenario_max_bytes", 4)

    class Request:
        headers = {"content-length": "999"}

        async def body(self):
            raise AssertionError("body must not be read")

    with pytest.raises(HTTPException) as raised:
        await scenarios.put_scenario_file(
            Request(), scenarios.FileKind.vtt, scenario_id="roi-1", lang="source"
        )

    assert raised.value.status_code == 413
