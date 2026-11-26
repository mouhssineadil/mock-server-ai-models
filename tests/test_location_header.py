#!/usr/bin/env python
"""
Test script to verify that 302 redirect includes Location header
"""
import httpx
import asyncio

import pytest

from auth_helper import api_key, provider_headers

BASE_URL = "http://localhost:8000"

# Talks to a server started separately, so the default `pytest` run skips it.
pytestmark = pytest.mark.live


async def test_location_header():
    """Test that 302 redirect response includes Location header"""
    default_headers = await provider_headers("lingopal", BASE_URL)
    async with httpx.AsyncClient(follow_redirects=False, headers=default_headers) as client:
        headers = {"X-API-Key": await api_key(BASE_URL)}

        print("\n=== Testing Location Header in 302 Redirect ===\n")

        # Create a test video job
        print("1. Creating test video job...")
        response = await client.post(
            f"{BASE_URL}/v1/videos/",
            json={
                "name": "test_location_header",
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

            # Mark as completed for testing
            import sys
            sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent.parent))
            from src.jobs import jobs_store
            if video_id in jobs_store:
                jobs_store[video_id]["status"] = "completed"

            # Test video download endpoint
            print("\n2. Testing GET /v1/videos/{video_id}/download/mp4")
            download_url = f"{BASE_URL}/v1/videos/{video_id}/download/mp4"
            response = await client.get(
                download_url,
                params={
                    "language": "fr-FR",
                    "burn_subtitles_on_source": "false"
                },
                headers=headers
            )

            print(f"\n   Response Status: {response.status_code}")
            print("   Response Headers:")
            for key, value in response.headers.items():
                if key.lower() in ['location', 'content-type', 'content-length']:
                    print(f"     {key}: {value}")

            if response.status_code == 302:
                location = response.headers.get("location")
                if location:
                    print("\n   ✓ SUCCESS: Location header present!")
                    print(f"   ✓ Location URL: {location[:150]}...")

                    # Verify it's a blob storage URL
                    if "blob.core.windows.net" in location:
                        print("   ✓ Location points to blob storage")

                    # Check for file naming pattern
                    if "dubbed_fr_" in location:
                        print("   ✓ File name includes language (fr)")
                else:
                    print("   ✗ ERROR: No Location header found!")
            else:
                print(f"   ✗ ERROR: Expected 302, got {response.status_code}")

        # Test subtitle download too
        print("\n3. Testing subtitle download endpoint...")
        response = await client.post(
            f"{BASE_URL}/v1/subtitles/",
            json={
                "source_url": "https://example.com/video.mp4",
                "languages": "es-US"
            },
            headers=headers
        )

        if response.status_code in [200, 201]:
            subtitle_data = response.json()
            subtitle_id = subtitle_data["id"]

            # Mark as completed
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

            print(f"\n   Subtitle Response Status: {response.status_code}")
            if response.status_code == 302:
                location = response.headers.get("location")
                if location:
                    print(f"   ✓ Location header: {location[:100]}...")
                else:
                    print("   ✗ No Location header!")

        print("\n=== Test Complete ===\n")


async def demonstrate_client_behavior():
    """Show how clients should handle the Location header"""
    print("\n=== How Clients Should Handle 302 with Location Header ===\n")

    print("1. Python httpx (follow_redirects=False):")
    print("""
    response = await client.get(download_url, follow_redirects=False)
    if response.status_code == 302:
        actual_download_url = response.headers['location']
        # Now download from actual_download_url
    """)

    print("\n2. Python httpx (follow_redirects=True):")
    print("""
    # Automatically follows the redirect
    response = await client.get(download_url, follow_redirects=True)
    # response.content contains the actual file data
    """)

    print("\n3. Curl:")
    print("""
    # See the Location header:
    curl -I "http://localhost:8000/v1/videos/VIDEO_ID/download/mp4"

    # Follow the redirect automatically:
    curl -L "http://localhost:8000/v1/videos/VIDEO_ID/download/mp4" -o video.mp4
    """)

    print("\n4. Raw HTTP:")
    print("""
    GET /v1/videos/VIDEO_ID/download/mp4 HTTP/1.1
    Host: localhost:8000
    X-API-Key: test-api-key

    Response:
    HTTP/1.1 302 Found
    Location: https://storage.blob.core.windows.net/container/dubbed_fr_2024_abc123.mp4?sas_token
    """)


async def main():
    """Main test runner"""
    async with httpx.AsyncClient() as client:
        try:
            response = await client.get(f"{BASE_URL}/health")
            if response.status_code == 200:
                print("✓ Server is running")
                await test_location_header()
                await demonstrate_client_behavior()
            else:
                print("✗ Server returned unexpected status")
        except httpx.ConnectError:
            print("✗ Server is not running. Please start the server first:")
            print("  cd /home/adil/code/azure_function_pro/server && ./start.sh")


if __name__ == "__main__":
    asyncio.run(main())
