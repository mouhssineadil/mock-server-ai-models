#!/usr/bin/env python
"""
Test script for Lingopal raw binary upload (matching the OpenAPI spec)
"""
import httpx
import asyncio

import pytest

from auth_helper import api_key, provider_headers

BASE_URL = "http://localhost:8000"

# Talks to a server started separately, so the default `pytest` run skips it.
pytestmark = pytest.mark.live


async def test_raw_upload_flow():
    """Test the upload flow with raw binary data (as per OpenAPI spec)"""
    default_headers = await provider_headers("lingopal", BASE_URL)
    async with httpx.AsyncClient(headers=default_headers) as client:
        headers = {"X-API-Key": await api_key(BASE_URL)}

        print("\n=== Testing Lingopal Raw Binary Upload Flow ===\n")

        # Step 1: GET /v1/uploads/ - Get upload URL
        print("1. Getting upload URL...")
        response = await client.get(
            f"{BASE_URL}/v1/uploads/", params={"file_ext": "mp4"}, headers=headers
        )
        print(f"   Status: {response.status_code}")

        if response.status_code == 200:
            data = response.json()
            upload_url = data["upload_url"]
            source_url = data["source_url"]
            upload_id = upload_url.split("/")[-1]
            print(f"   ✓ Got upload_url: {upload_url}")
            print(f"   ✓ Got source_url: {source_url}")

            # Step 2: PUT /v1/uploads/{upload_id} - Upload raw binary data
            print(f"\n2. Uploading raw binary data to {upload_url}...")

            # Simulate raw video file content
            raw_video_content = b"This is fake video binary content for testing"

            # Upload with raw binary data (not multipart)
            upload_headers = {
                "Content-Type": "video/mp4",
                "X-API-Key": await api_key(BASE_URL)
            }

            response = await client.put(
                upload_url,
                content=raw_video_content,  # Send raw binary data
                headers=upload_headers
            )
            print(f"   Status: {response.status_code}")

            if response.status_code == 200:
                result = response.json()
                print(f"   ✓ Upload successful: {result['message']}")
                print(f"   ✓ Filename: {result['filename']}")
                print(f"   ✓ File size: {result['size']} bytes")

                # Step 3: GET /v1/uploads/{upload_id}/source
                print("\n3. Getting source file info...")
                response = await client.get(
                    f"{BASE_URL}/v1/uploads/{upload_id}/source", headers=headers
                )
                print(f"   Status: {response.status_code}")

                if response.status_code == 200:
                    source_data = response.json()
                    print(f"   ✓ Source URL: {source_data['source_url'][:100]}...")
                    print(f"   ✓ Filename: {source_data['filename']}")
                    print(f"   ✓ Size: {source_data['size']} bytes")

                    # Step 4: Create video job with source_url
                    print("\n4. Creating video job with source_url...")
                    form_data = {
                        "name": "test_raw_upload_video",
                        "languages": "en-US,es-US,fr-FR",
                        "source_url": source_url,
                        "enhance": "true",
                    }
                    response = await client.post(
                        f"{BASE_URL}/v1/videos/", data=form_data, headers=headers
                    )
                    print(f"   Status: {response.status_code}")

                    if response.status_code in [200, 201]:
                        video_data = response.json()
                        print(f"   ✓ Video job created: {video_data['id']}")
                        print(f"   ✓ Name: {video_data['name']}")
                        print(f"   ✓ Message: {video_data['message']}")
                        print(f"   ✓ Languages: {len(video_data['languages'])} languages")

                        # Step 5: Check job status
                        video_id = video_data['id']
                        await asyncio.sleep(2)  # Wait a bit for processing

                        print("\n5. Checking job status...")
                        response = await client.get(
                            f"{BASE_URL}/v1/videos/{video_id}/", headers=headers
                        )
                        if response.status_code == 200:
                            status_data = response.json()
                            print("   ✓ Job status retrieved")
                            print(f"   ✓ Message: {status_data['message']}")
                            num_langs = len(status_data['languages'])
                            print(f"   ✓ Languages processing: {num_langs}")
                    else:
                        print(f"   ✗ Failed to create video job: {response.text}")
                else:
                    print(f"   ✗ Failed to get source: {response.text}")
            else:
                print(f"   ✗ Upload failed: {response.text}")
                content_type = response.headers.get('content-type', '')
                if content_type.startswith('application/json'):
                    print(f"   Response: {response.json()}")
                else:
                    print(f"   Response: {response.text}")
        else:
            print(f"   ✗ Failed to get upload URL: {response.text}")

        print("\n=== Raw Binary Upload Test Complete ===\n")


async def test_with_curl_equivalent():
    """Test using the exact pattern shown in OpenAPI documentation"""
    print("\n=== Curl-Equivalent Test ===\n")
    print(
        "This mimics: curl -X PUT '{upload_url}' "
        "-H 'Content-Type: video/mp4' --data-binary @file.mp4\n"
    )

    default_headers = await provider_headers("lingopal", BASE_URL)
    async with httpx.AsyncClient(headers=default_headers) as client:
        # Get upload URL
        response = await client.get(
            f"{BASE_URL}/v1/uploads/",
            params={"file_ext": "mp4"},
            headers={"X-API-Key": await api_key(BASE_URL)}
        )

        if response.status_code == 200:
            data = response.json()
            upload_url = data["upload_url"]

            # Upload exactly as curl would
            with open("/dev/urandom", "rb") as f:
                # Create a small fake video (1KB)
                fake_video = f.read(1024)

            response = await client.put(
                upload_url,
                content=fake_video,
                headers={"Content-Type": "video/mp4"}
            )

            print(f"Upload status: {response.status_code}")
            if response.status_code == 200:
                print(f"✓ Upload successful: {response.json()}")
            else:
                print(f"✗ Upload failed: {response.text}")


async def main():
    """Main test runner"""
    # Check if server is running
    async with httpx.AsyncClient() as client:
        try:
            response = await client.get(f"{BASE_URL}/health")
            if response.status_code == 200:
                print("✓ Server is running")
                await test_raw_upload_flow()
                # Optionally run curl-equivalent test
                # await test_with_curl_equivalent()
            else:
                print("✗ Server returned unexpected status")
        except httpx.ConnectError:
            print("✗ Server is not running. Please start the server first:")
            print("  cd /home/adil/code/azure_function_pro/server && ./start.sh")


if __name__ == "__main__":
    asyncio.run(main())
