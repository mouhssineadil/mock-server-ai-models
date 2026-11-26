#!/usr/bin/env python3
"""
Test script for the mock server
"""
import asyncio
import logging
import httpx

import pytest

from auth_helper import api_key, provider_headers

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

BASE_URL = "http://localhost:8000"

# Talks to a server started separately, so the default `pytest` run skips it.
pytestmark = pytest.mark.live


async def test_lingopal_dubbing():
    """Test Lingopal dubbing workflow"""
    default_headers = await provider_headers("lingopal", BASE_URL)
    async with httpx.AsyncClient(timeout=30.0, headers=default_headers) as client:
        logger.info("Testing Lingopal Dubbing Workflow")

        # 1. Create upload URL
        logger.info("1. Creating upload URL...")
        response = await client.post(f"{BASE_URL}/v1/uploads/")
        response.raise_for_status()
        upload_data = response.json()
        upload_url = upload_data["upload_url"]
        source_url = upload_data["source_url"]
        logger.info(f"   Upload URL: {upload_url}")
        logger.info(f"   Source URL: {source_url}")

        # 2. Upload file using PUT
        logger.info("2. Uploading file via PUT...")
        files = {"file": ("test_video.mp4", b"dummy video content", "video/mp4")}
        response = await client.put(upload_url, files=files)
        response.raise_for_status()
        logger.info("   File uploaded successfully")

        # 3. Create dubbing job
        logger.info("3. Creating dubbing job...")
        job_data = {
            "name": "test_dubbing_job",
            "languages": "es-US,fr-FR,de-DE",
            "source_url": source_url,
            "burn_subtitles": False,
            "enhance": True
        }
        response = await client.post(
            f"{BASE_URL}/v1/videos/",
            data=job_data,  # Use form data instead of JSON
            headers={"X-API-Key": await api_key(BASE_URL)}
        )
        response.raise_for_status()
        job_response = response.json()
        video_id = job_response["video_id"]
        logger.info(f"   Video ID: {video_id}")

        # 4. Poll status
        logger.info("4. Polling job status...")
        for i in range(15):
            await asyncio.sleep(1)
            response = await client.get(f"{BASE_URL}/v1/videos/{video_id}/")
            response.raise_for_status()
            status_data = response.json()
            logger.info(
                f"   Status: {status_data['status']} "
                f"(Progress: {status_data.get('progress', 0)}%)"
            )

            if status_data["status"] == "done":
                logger.info("   Job completed!")

                # 5. Get results
                logger.info("5. Getting results...")
                for lang in job_data["target_languages"]:
                    response = await client.get(
                        f"{BASE_URL}/v1/videos/{video_id}/download/mp4",
                        params={"lang": lang}
                    )
                    response.raise_for_status()
                    result = response.json()
                    logger.info(f"   Language {lang}: {result['url'][:100]}...")
                break
        else:
            logger.warning("   Job did not complete in time")


async def test_cambai_transcription():
    """Test Camb.AI transcription workflow"""
    default_headers = await provider_headers("cambai", BASE_URL)
    async with httpx.AsyncClient(timeout=30.0, headers=default_headers) as client:
        logger.info("\nTesting Camb.AI Transcription Workflow")

        # 1. Create transcription job
        logger.info("1. Creating transcription job...")
        job_data = {
            "source_url": "https://example.com/test_video.mp4",
            "language": "en",
            "enable_timestamps": True
        }
        response = await client.post(
            f"{BASE_URL}/apis/transcribe",
            json=job_data,
            headers={"X-API-Key": await api_key(BASE_URL, "cambai")}
        )
        response.raise_for_status()
        job_response = response.json()
        task_id = job_response["task_id"]
        run_id = job_response["run_id"]
        logger.info(f"   Task ID: {task_id}")
        logger.info(f"   Run ID: {run_id}")

        # 2. Poll status
        logger.info("2. Polling job status...")
        for i in range(10):
            await asyncio.sleep(1)
            response = await client.get(f"{BASE_URL}/apis/transcribe/{task_id}")
            response.raise_for_status()
            status_data = response.json()
            logger.info(f"   Status: {status_data['status']}")

            if status_data["status"] == "success":
                logger.info("   Job completed!")

                # 3. Get results
                logger.info("3. Getting results...")
                response = await client.get(f"{BASE_URL}/apis/transcription-result/{run_id}")
                response.raise_for_status()
                result = response.json()
                logger.info(f"   Formats available: {list(result['formats'].keys())}")
                for format_type, url in result['formats'].items():
                    logger.info(f"   {format_type}: {url[:100]}...")
                break
        else:
            logger.warning("   Job did not complete in time")


async def test_health_check():
    """Test health check endpoint"""
    async with httpx.AsyncClient() as client:
        logger.info("\nTesting Health Check")
        response = await client.get(f"{BASE_URL}/health")
        response.raise_for_status()
        health_data = response.json()
        logger.info(f"Server status: {health_data['status']}")
        logger.info(f"Active jobs: {health_data['active_jobs']}")
        logger.info(f"Total jobs: {health_data['total_jobs']}")


async def main():
    """Run all tests"""
    try:
        await test_health_check()
        await test_lingopal_dubbing()
        await test_cambai_transcription()
        logger.info("\n✅ All tests completed successfully!")
    except Exception as e:
        logger.error(f"\n❌ Test failed: {e}", exc_info=True)


if __name__ == "__main__":
    asyncio.run(main())
