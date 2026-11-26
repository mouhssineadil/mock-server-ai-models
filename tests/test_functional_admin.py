"""
Functional tests for the job lifecycle, health and admin endpoints.
"""
from types import SimpleNamespace

import pytest

import jobs


async def _create_video(client, headers) -> str:
    response = await client.post(
        "/v1/videos/",
        headers=headers,
        json={"name": "n", "languages": "en-US", "source_url": "u"},
    )
    return response.json()["id"]


# ---------------------------------------------------------------------------
# Job lifecycle simulation
# ---------------------------------------------------------------------------

async def test_job_lifecycle_goes_through_every_state(monkeypatch):
    """pending -> processing 25% -> 50% -> completed 100%, one step per sleep."""
    job_id = "video_lifecycle"
    jobs.jobs_store[job_id] = {"status": "pending", "progress": 0}
    snapshots = []

    async def record_sleep(_seconds):
        job = jobs.jobs_store[job_id]
        snapshots.append((job["status"], job["progress"]))

    monkeypatch.setattr(jobs, "asyncio", SimpleNamespace(sleep=record_sleep))

    await jobs.simulate_job_processing(job_id, 4)

    assert snapshots == [("pending", 0), ("processing", 25), ("processing", 50)]
    final = jobs.jobs_store[job_id]
    assert (final["status"], final["progress"]) == ("completed", 100)
    assert "completed_at" in final


async def test_lifecycle_survives_a_job_deleted_mid_run(monkeypatch):
    job_id = "video_deleted"
    jobs.jobs_store[job_id] = {"status": "pending", "progress": 0}

    async def delete_then_sleep(_seconds):
        jobs.jobs_store.pop(job_id, None)

    monkeypatch.setattr(jobs, "asyncio", SimpleNamespace(sleep=delete_then_sleep))

    await jobs.simulate_job_processing(job_id, 4)

    assert job_id not in jobs.jobs_store


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------

@pytest.mark.usefixtures("stalled_jobs")
async def test_health_counts_active_and_total_jobs(client, lingopal_headers):
    first = await _create_video(client, lingopal_headers)
    await _create_video(client, lingopal_headers)
    jobs.jobs_store[first]["status"] = "processing"

    body = (await client.get("/health")).json()

    assert body["status"] == "healthy"
    assert body["active_jobs"] == 1
    assert body["total_jobs"] == 2


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------

@pytest.mark.usefixtures("stalled_jobs")
async def test_admin_lists_jobs_from_both_providers(
    client, lingopal_headers, cambai_headers
):
    await _create_video(client, lingopal_headers)
    await client.post("/apis/dub", headers=cambai_headers, json={"video_url": "u"})

    body = (await client.get("/admin/jobs")).json()

    assert body["count"] == 2
    assert {j["provider"] for j in body["jobs"]} == {"lingopal", "cambai"}


@pytest.mark.usefixtures("stalled_jobs")
async def test_admin_delete_job(client, lingopal_headers):
    video_id = await _create_video(client, lingopal_headers)

    deleted = await client.delete(f"/admin/jobs/{video_id}")
    again = await client.delete(f"/admin/jobs/{video_id}")

    assert deleted.status_code == 200
    assert again.status_code == 404
    status = await client.get(f"/v1/videos/{video_id}/", headers=lingopal_headers)
    assert status.status_code == 404


@pytest.mark.usefixtures("stalled_jobs")
async def test_admin_clear_removes_jobs_and_uploads(client, lingopal_headers):
    await _create_video(client, lingopal_headers)
    upload = (await client.get("/v1/uploads/", headers=lingopal_headers)).json()

    cleared = await client.delete("/admin/jobs")

    assert cleared.json() == {"message": "Cleared 1 jobs"}
    assert (await client.get("/admin/jobs")).json()["count"] == 0
    head = await client.head(upload["upload_url"].removeprefix("http://test"))
    assert head.status_code == 404
