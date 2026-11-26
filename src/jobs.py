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

In-memory job state shared by the Lingopal and Camb.AI routers, and the
simulated job lifecycle.
"""
import asyncio
import itertools
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional

jobs_store: Dict[str, Dict[str, Any]] = {}
uploads_store: Dict[str, Dict[str, Any]] = {}

# Camb.AI run ids are integers, unique across dubbing and transcription jobs.
_run_ids = itertools.count(1001)


def generate_job_id(prefix: str = "") -> str:
    """Generate a unique job ID with an optional prefix."""
    return f"{prefix}{uuid.uuid4().hex[:12]}"


def next_run_id() -> int:
    """Next Camb.AI run id."""
    return next(_run_ids)


def find_job_by_run_id(run_id: int) -> Optional[Dict[str, Any]]:
    """Linear scan for a job by run_id (Camb.AI pattern)."""
    for job in jobs_store.values():
        if job.get("run_id") == run_id:
            return job
    return None


async def simulate_job_processing(
    job_id: str, duration_seconds: int = 5
):
    """Simulate job processing with state transitions."""
    half = duration_seconds // 2

    await asyncio.sleep(1)
    if job_id in jobs_store:
        jobs_store[job_id]["status"] = "processing"
        jobs_store[job_id]["progress"] = 25

    await asyncio.sleep(half)
    if job_id in jobs_store:
        jobs_store[job_id]["progress"] = 50

    await asyncio.sleep(half)
    if job_id in jobs_store:
        jobs_store[job_id]["status"] = "completed"
        jobs_store[job_id]["progress"] = 100
        jobs_store[job_id]["completed_at"] = datetime.now(timezone.utc).isoformat()
