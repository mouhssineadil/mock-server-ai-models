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

Health check and admin endpoints (open, no API key).
"""
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException

import azure_dubbing
from jobs import jobs_store, uploads_store

logger = logging.getLogger(__name__)

router = APIRouter(tags=["admin"])


@router.get("/health")
async def health_check():
    active = sum(1 for j in jobs_store.values() if j.get("status") == "processing")
    return {
        "status": "healthy",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "active_jobs": active,
        "total_jobs": len(jobs_store),
    }


@router.get("/admin/jobs")
async def list_all_jobs():
    return {"jobs": list(jobs_store.values()), "count": len(jobs_store)}


@router.delete("/admin/jobs/{job_id}")
async def delete_job(job_id: str):
    if job_id in jobs_store:
        del jobs_store[job_id]
        logger.warning("Job deleted: %s", job_id)
        return {"message": f"Job {job_id} deleted"}
    raise HTTPException(status_code=404, detail="Job not found")


@router.delete("/admin/jobs")
async def clear_all_jobs():
    count = len(jobs_store)
    jobs_store.clear()
    uploads_store.clear()
    azure_count = azure_dubbing.clear_store()
    logger.warning(
        "Cleared %d jobs, %d Azure translations and all uploads", count, azure_count
    )
    return {"message": f"Cleared {count} jobs"}
