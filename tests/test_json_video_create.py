#!/usr/bin/env python
"""
Test script for JSON POST request to /v1/videos/ endpoint
"""
import httpx
import asyncio
import json

import pytest

from auth_helper import api_key, provider_headers

BASE_URL = "http://localhost:8000"

# Talks to a server started separately, so the default `pytest` run skips it.
pytestmark = pytest.mark.live


async def test_json_video_creation():
    """Test creating a video job with JSON body (like the client does)"""
    default_headers = await provider_headers("lingopal", BASE_URL)
    async with httpx.AsyncClient(headers=default_headers) as client:

        print("\n=== Testing JSON Video Creation (Client Format) ===\n")

        # First, get an upload URL and upload a file
        print("1. Getting upload URL...")
        response = await client.get(
            f"{BASE_URL}/v1/uploads/",
            params={"file_ext": "mp4"},
            headers={"X-API-KEY": await api_key(BASE_URL)}
        )

        if response.status_code == 200:
            data = response.json()
            upload_url = data["upload_url"]
            source_url = data["source_url"]
            upload_id = upload_url.split("/")[-1]
            print(f"   ✓ Got upload_url: {upload_url}")
            print(f"   ✓ Got source_url: {source_url}")

            # Upload raw binary data
            print("\n2. Uploading file...")
            raw_content = b"Test video content"
            response = await client.put(
                upload_url,
                content=raw_content,
                headers={"Content-Type": "video/mp4", "X-API-KEY": await api_key(BASE_URL)}
            )
            print(f"   Upload status: {response.status_code}")

            # Now create video job with JSON body (exactly as the client does)
            print("\n3. Creating video job with JSON body...")

            # This matches the exact format from the client
            json_body = {
                "name": "80796f14_source",
                "source_url": f"http://localhost:8000/v1/uploads/{upload_id}/source",
                "languages": "fr-FR",
                "burn_subtitles": False,
                "burn_subtitles_on_source": False,
                "remove_background_audio": False,
                "skip_translate": False,
                "enhance": False,
                "prepend_ai_warning": False
            }

            print(f"   Request body: {json.dumps(json_body, indent=2)}")

            # Send as JSON (not form data)
            response = await client.post(
                f"{BASE_URL}/v1/videos/",
                json=json_body,  # This sends Content-Type: application/json
                headers={"X-API-KEY": await api_key(BASE_URL)}
            )

            print(f"   Response status: {response.status_code}")

            if response.status_code in [200, 201]:
                result = response.json()
                print("   ✓ Video job created successfully!")
                print(f"   Job ID: {result.get('id')}")
                print(f"   Name: {result.get('name')}")
                print(f"   Message: {result.get('message')}")
                languages = [
                    lang['language']['locale']
                    for lang in result.get('languages', [])
                ]
                print(f"   Languages: {languages}")
            else:
                print(f"   ✗ Failed with status {response.status_code}")
                print(f"   Error: {response.text}")

        print("\n=== Test Complete ===\n")


async def test_multiple_formats():
    """Test both JSON and form data formats"""
    default_headers = await provider_headers("lingopal", BASE_URL)
    async with httpx.AsyncClient(headers=default_headers) as client:

        print("\n=== Testing Multiple Request Formats ===\n")

        # Test 1: JSON format
        print("1. Testing JSON format...")
        json_body = {
            "name": "test_json_video",
            "languages": "en-US,fr-FR",
            "source_url": "https://example.com/video.mp4",
            "enhance": True
        }

        response = await client.post(
            f"{BASE_URL}/v1/videos/",
            json=json_body,
            headers={"X-API-KEY": await api_key(BASE_URL)}
        )
        print(f"   JSON request status: {response.status_code}")
        if response.status_code in [200, 201]:
            print("   ✓ JSON format works!")

        # Test 2: Form data format
        print("\n2. Testing form data format...")
        form_data = {
            "name": "test_form_video",
            "languages": "en-US,es-US",
            "source_url": "https://example.com/video2.mp4",
            "enhance": "true"
        }

        response = await client.post(
            f"{BASE_URL}/v1/videos/",
            data=form_data,  # This sends as form data
            headers={"X-API-KEY": await api_key(BASE_URL)}
        )
        print(f"   Form data request status: {response.status_code}")
        if response.status_code in [200, 201]:
            print("   ✓ Form data format works!")

        print("\n=== All formats tested ===\n")


async def main():
    """Main test runner"""
    # Check if server is running
    async with httpx.AsyncClient() as client:
        try:
            response = await client.get(f"{BASE_URL}/health")
            if response.status_code == 200:
                print("✓ Server is running")

                # Run the main test (matching client format)
                await test_json_video_creation()

                # Optionally test multiple formats
                await test_multiple_formats()
            else:
                print("✗ Server returned unexpected status")
        except httpx.ConnectError:
            print("✗ Server is not running. Please start the server first:")
            print("  cd /home/adil/code/azure_function_pro/server && ./start.sh")


if __name__ == "__main__":
    asyncio.run(main())
