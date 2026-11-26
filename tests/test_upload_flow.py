#!/usr/bin/env python
"""
Test script specifically for the Lingopal upload flow
"""
import httpx
import asyncio

import pytest

from auth_helper import api_key, provider_headers

BASE_URL = "http://localhost:8000"

# Talks to a server started separately, so the default `pytest` run skips it.
pytestmark = pytest.mark.live


async def test_upload_flow():
    """Test the complete upload flow"""
    default_headers = await provider_headers("lingopal", BASE_URL)
    async with httpx.AsyncClient(headers=default_headers) as client:
        headers = {"X-API-Key": await api_key(BASE_URL)}

        print("\n=== Testing Lingopal Upload Flow ===\n")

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

            # Step 2: HEAD /v1/uploads/{upload_id} - Check upload status
            print("\n2. Checking upload status (before upload)...")
            response = await client.head(f"{BASE_URL}/v1/uploads/{upload_id}")
            print(f"   Status: {response.status_code}")
            if response.status_code == 200:
                print(
                    f"   Upload Status: {response.headers.get('X-Upload-Status', 'N/A')}"
                )
                print(
                    f"   File Uploaded: {response.headers.get('X-File-Uploaded', 'N/A')}"
                )

            # Step 3: PUT /v1/uploads/{upload_id} - Upload file (raw binary)
            print(f"\n3. Uploading file to {upload_url} (raw binary)...")

            # Send raw binary data as per OpenAPI spec
            raw_content = b"fake video content for testing"
            upload_headers = {
                "Content-Type": "video/mp4",
                "X-API-Key": await api_key(BASE_URL)
            }
            response = await client.put(
                upload_url, content=raw_content, headers=upload_headers
            )
            print(f"   Status: {response.status_code}")

            if response.status_code == 200:
                result = response.json()
                print(f"   ✓ Upload successful: {result['message']}")
                print(f"   File size: {result['size']} bytes")

                # Step 4: HEAD /v1/uploads/{upload_id}
                print("\n4. Checking upload status (after upload)...")
                response = await client.head(f"{BASE_URL}/v1/uploads/{upload_id}")
                print(f"   Status: {response.status_code}")
                if response.status_code == 200:
                    print(
                        f"   Upload Status: {response.headers.get('X-Upload-Status', 'N/A')}"
                    )
                    print(
                        f"   File Uploaded: {response.headers.get('X-File-Uploaded', 'N/A')}"
                    )
                    print(
                        f"   Content-Length: {response.headers.get('Content-Length', 'N/A')}"
                    )

                # Step 5: GET /v1/uploads/{upload_id}/source
                print("\n5. Getting source file info...")
                response = await client.get(
                    f"{BASE_URL}/v1/uploads/{upload_id}/source", headers=headers
                )
                print(f"   Status: {response.status_code}")

                if response.status_code == 200:
                    source_data = response.json()
                    print(f"   ✓ Source URL: {source_data['source_url'][:100]}...")
                    print(f"   ✓ Filename: {source_data['filename']}")
                    print(f"   ✓ Size: {source_data['size']} bytes")

                # Step 6: Create video job with source_url
                print("\n6. Creating video job with source_url...")
                form_data = {
                    "name": "test_upload_video",
                    "languages": "en-US,es-US",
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
                    print(f"   ✓ Message: {video_data['message']}")
                else:
                    print(f"   ✗ Failed to create video job: {response.text}")
            else:
                print(f"   ✗ Upload failed: {response.text}")
        else:
            print(f"   ✗ Failed to get upload URL: {response.text}")

        print("\n=== Upload Flow Test Complete ===\n")


async def main():
    """Main test runner"""
    # Check if server is running
    async with httpx.AsyncClient() as client:
        try:
            response = await client.get(f"{BASE_URL}/health")
            if response.status_code == 200:
                print("✓ Server is running")
                await test_upload_flow()
            else:
                print("✗ Server returned unexpected status")
        except httpx.ConnectError:
            print("✗ Server is not running. Please start the server first:")
            print("  cd /home/adil/code/azure_function_pro/server && ./start.sh")


if __name__ == "__main__":
    asyncio.run(main())
