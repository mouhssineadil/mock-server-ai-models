#!/usr/bin/env python
"""
Test script to verify 302 redirect responses for Lingopal download endpoints
"""
import httpx
import asyncio

import pytest

from auth_helper import api_key, provider_headers

BASE_URL = "http://localhost:8000"

# Talks to a server started separately, so the default `pytest` run skips it.
pytestmark = pytest.mark.live


async def test_video_download_redirect():
    """Test that video download returns 302 redirect"""
    default_headers = await provider_headers("lingopal", BASE_URL)
    async with httpx.AsyncClient(follow_redirects=False, headers=default_headers) as client:
        headers = {"X-API-Key": await api_key(BASE_URL)}

        print("\n=== Testing Lingopal 302 Redirect Responses ===\n")

        # First create a video job
        print("1. Creating test video job...")
        response = await client.post(
            f"{BASE_URL}/v1/videos/",
            json={
                "name": "test_redirect_video",
                "languages": "en-US,fr-FR",
                "source_url": "https://example.com/video.mp4",
                "enhance": True
            },
            headers=headers
        )

        if response.status_code in [200, 201]:
            video_data = response.json()
            video_id = video_data["id"]
            print(f"   ✓ Video job created: {video_id}")

            # Simulate job completion
            print("\n2. Simulating job completion...")
            # In real scenario, wait for job to complete
            # For testing, we'll manually update the job status
            import sys
            sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent.parent))
            from src.jobs import jobs_store
            if video_id in jobs_store:
                jobs_store[video_id]["status"] = "completed"
                print("   ✓ Job marked as completed")

            # Test video download with 302 redirect
            print("\n3. Testing video download (expecting 302 redirect)...")
            download_url = f"{BASE_URL}/v1/videos/{video_id}/download/mp4"
            response = await client.get(
                download_url,
                params={
                    "language": "fr-FR",
                    "burn_subtitles_on_source": "true"
                },
                headers=headers
            )

            print(f"   Status Code: {response.status_code}")

            if response.status_code == 302:
                print("   ✓ Got 302 redirect as expected!")
                location = response.headers.get("location")
                print(f"   Redirect Location: {location[:100]}...")

                # Test that client can follow redirect if configured
                print("\n4. Testing with redirect following enabled...")
                async with httpx.AsyncClient(follow_redirects=True) as redirect_client:
                    response = await redirect_client.get(
                        download_url,
                        params={
                            "language": "fr-FR",
                            "burn_subtitles_on_source": "true"
                        },
                        headers=headers
                    )
                    print(f"   Final Status Code: {response.status_code}")
                    print(f"   Final URL: {response.url}")
            else:
                print(f"   ✗ Expected 302, got {response.status_code}")
                print(f"   Response: {response.text if response.status_code != 200 else 'OK'}")


async def test_subtitle_download_redirect():
    """Test that subtitle download returns 302 redirect"""
    default_headers = await provider_headers("lingopal", BASE_URL)
    async with httpx.AsyncClient(follow_redirects=False, headers=default_headers) as client:
        headers = {"X-API-Key": await api_key(BASE_URL)}

        print("\n5. Testing subtitle download redirect...")

        # Create a subtitle job
        response = await client.post(
            f"{BASE_URL}/v1/subtitles/",
            json={
                "source_url": "https://example.com/video.mp4",
                "languages": "en-US,es-US"
            },
            headers=headers
        )

        if response.status_code in [200, 201]:
            subtitle_data = response.json()
            subtitle_id = subtitle_data["id"]
            print(f"   ✓ Subtitle job created: {subtitle_id}")

            # Mark as completed for testing
            import sys
            sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent.parent))
            from src.jobs import jobs_store
            if subtitle_id in jobs_store:
                jobs_store[subtitle_id]["status"] = "completed"

            # Test subtitle download
            download_url = f"{BASE_URL}/v1/subtitles/{subtitle_id}/download/vtt"
            response = await client.get(
                download_url,
                params={"language": "es-US"},
                headers=headers
            )

            print(f"   Status Code: {response.status_code}")

            if response.status_code == 302:
                print("   ✓ Got 302 redirect for subtitle download!")
                location = response.headers.get("location")
                print(f"   Redirect Location: {location[:100]}...")
            else:
                print(f"   ✗ Expected 302, got {response.status_code}")


async def test_with_curl():
    """Show curl commands to test 302 redirects"""
    print("\n=== Curl Commands to Test 302 Redirects ===\n")

    print("Test video download (will show 302 redirect):")
    print(
        'curl -I -X GET '
        '"http://localhost:8000/v1/videos/VIDEO_ID/download/mp4?language=fr-FR" \\'
    )
    print('  -H "X-API-Key: test-api-key"\n')

    print("Follow redirect automatically:")
    print(
        'curl -L -X GET '
        '"http://localhost:8000/v1/videos/VIDEO_ID/download/mp4?language=fr-FR" \\'
    )
    print('  -H "X-API-Key: test-api-key"\n')

    print("Test subtitle download (will show 302 redirect):")
    print(
        'curl -I -X GET '
        '"http://localhost:8000/v1/subtitles/SUBTITLE_ID/download/vtt?language=es-US" \\'
    )
    print('  -H "X-API-Key: test-api-key"\n')


async def main():
    """Main test runner"""
    # Check if server is running
    async with httpx.AsyncClient() as client:
        try:
            response = await client.get(f"{BASE_URL}/health")
            if response.status_code == 200:
                print("✓ Server is running")

                await test_video_download_redirect()
                await test_subtitle_download_redirect()
                await test_with_curl()

                print("\n=== 302 Redirect Tests Complete ===\n")
            else:
                print("✗ Server returned unexpected status")
        except httpx.ConnectError:
            print("✗ Server is not running. Please start the server first:")
            print("  cd /home/adil/code/azure_function_pro/server && ./start.sh")


if __name__ == "__main__":
    asyncio.run(main())
