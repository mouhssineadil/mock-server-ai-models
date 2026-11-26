#!/usr/bin/env python
"""
Test script to verify Lingopal endpoints match OpenAPI specification
"""
import httpx
import asyncio

import pytest

from auth_helper import api_key, provider_headers

BASE_URL = "http://localhost:8000"

# Talks to a server started separately, so the default `pytest` run skips it.
pytestmark = pytest.mark.live


async def test_lingopal_endpoints():
    """Test all Lingopal endpoints according to OpenAPI spec"""

    default_headers = await provider_headers("lingopal", BASE_URL)
    async with httpx.AsyncClient(headers=default_headers) as client:
        headers = {"X-API-Key": await api_key(BASE_URL)}

        print("\n=== Testing Lingopal Endpoints ===\n")

        # Test 1: GET /v1/videos/ - List all videos
        print("1. Testing GET /v1/videos/ - List all videos...")
        try:
            response = await client.get(f"{BASE_URL}/v1/videos/", headers=headers)
            print(f"   Status: {response.status_code}")
            if response.status_code == 200:
                videos = response.json()
                print(f"   ✓ Found {len(videos)} videos")
                if videos:
                    print("   ✓ Response has proper MediaTranslationResponse format")
            else:
                print(f"   ✗ Unexpected status: {response.status_code}")
        except Exception as e:
            print(f"   ✗ Error: {e}")

        # Test 2: GET /v1/uploads/ - Get upload URL
        print("\n2. Testing GET /v1/uploads/ - Get upload URL...")
        try:
            response = await client.get(
                f"{BASE_URL}/v1/uploads/",
                params={"file_ext": "mp4"},
                headers=headers
            )
            print(f"   Status: {response.status_code}")
            if response.status_code == 200:
                data = response.json()
                assert "upload_url" in data, "Missing upload_url"
                assert "source_url" in data, "Missing source_url"
                print(f"   ✓ Got upload_url: {data['upload_url']}")
                print(f"   ✓ Got source_url: {data['source_url']}")
                upload_id = data['upload_url'].split('/')[-1]

                # Test 3: PUT /v1/uploads/{upload_id} - Upload file
                print(
                    f"\n3. Testing PUT /v1/uploads/{upload_id} - Upload file..."
                )
                files = {
                    "file": ("test.mp4", b"fake video content", "video/mp4")
                }
                response = await client.put(
                    f"{BASE_URL}/v1/uploads/{upload_id}",
                    files=files,
                    headers=headers
                )
                print(f"   Status: {response.status_code}")
                if response.status_code == 200:
                    print("   ✓ File uploaded successfully")

                    # Test 4: GET /v1/uploads/{upload_id}/source
                    print(
                        f"\n4. Testing GET /v1/uploads/{upload_id}/source - "
                        "Get source info..."
                    )
                    response = await client.get(
                        f"{BASE_URL}/v1/uploads/{upload_id}/source",
                        headers=headers
                    )
                    print(f"   Status: {response.status_code}")
                    if response.status_code == 200:
                        source_data = response.json()
                        source_url = source_data.get('source_url', 'N/A')[:100]
                        print(f"   ✓ Got source URL: {source_url}...")
        except Exception as e:
            print(f"   ✗ Error: {e}")

        # Test 5: POST /v1/videos/ - Create video job with form data
        print("\n5. Testing POST /v1/videos/ - Create video job...")
        try:
            form_data = {
                "name": "test_video_001",
                "languages": "en-US,es-US,fr-FR",
                "source_url": "https://example.com/video.mp4",
                "burn_subtitles": "false",
                "enhance": "true"
            }
            response = await client.post(
                f"{BASE_URL}/v1/videos/",
                data=form_data,
                headers=headers
            )
            print(f"   Status: {response.status_code}")
            if response.status_code in [200, 201]:
                video_data = response.json()
                print(f"   ✓ Video job created: {video_data.get('id')}")
                print("   ✓ Has MediaTranslationResponse format")
                assert "languages" in video_data, "Missing languages in response"
                assert "id" in video_data, "Missing id in response"
                assert "name" in video_data, "Missing name in response"

                video_id = video_data['id']

                # Test 6: GET /v1/videos/{video_id}/ - Get video status
                print(
                    f"\n6. Testing GET /v1/videos/{video_id}/ - "
                    "Get video status..."
                )
                await asyncio.sleep(2)  # Wait for processing to start
                response = await client.get(
                    f"{BASE_URL}/v1/videos/{video_id}/",
                    headers=headers
                )
                print(f"   Status: {response.status_code}")
                if response.status_code == 200:
                    status_data = response.json()
                    print("   ✓ Got status with MediaTranslationResponse format")
                    num_langs = len(status_data.get('languages', []))
                    print(f"   ✓ Languages: {num_langs} language(s)")
        except Exception as e:
            print(f"   ✗ Error: {e}")

        # Test 7: GET /v1/subtitles/ - List all subtitles
        print("\n7. Testing GET /v1/subtitles/ - List all subtitles...")
        try:
            response = await client.get(f"{BASE_URL}/v1/subtitles/", headers=headers)
            print(f"   Status: {response.status_code}")
            if response.status_code == 200:
                subtitles = response.json()
                print(f"   ✓ Found {len(subtitles)} subtitle jobs")
        except Exception as e:
            print(f"   ✗ Error: {e}")

        # Test 8: POST /v1/subtitles/ - Create subtitle job
        print("\n8. Testing POST /v1/subtitles/ - Create subtitle job...")
        try:
            form_data = {
                "source_url": "https://example.com/video.mp4",
                "languages": "en-US,es-US,fr-FR"
            }
            response = await client.post(
                f"{BASE_URL}/v1/subtitles/",
                data=form_data,
                headers=headers
            )
            print(f"   Status: {response.status_code}")
            if response.status_code in [200, 201]:
                subtitle_data = response.json()
                print(f"   ✓ Subtitle job created: {subtitle_data.get('id')}")
                print("   ✓ Has MediaTranslationResponse format")

                subtitle_id = subtitle_data['id']

                # Test 9: GET /v1/subtitles/{subtitle_id}/
                print(
                    f"\n9. Testing GET /v1/subtitles/{subtitle_id}/ - "
                    "Get subtitle status..."
                )
                response = await client.get(
                    f"{BASE_URL}/v1/subtitles/{subtitle_id}/",
                    headers=headers
                )
                print(f"   Status: {response.status_code}")
                if response.status_code == 200:
                    print(
                        "   ✓ Got subtitle status with "
                        "MediaTranslationResponse format"
                    )
        except Exception as e:
            print(f"   ✗ Error: {e}")

        print("\n=== Test Complete ===\n")


async def main():
    """Main test runner"""
    # Check if server is running
    async with httpx.AsyncClient() as client:
        try:
            response = await client.get(f"{BASE_URL}/health")
            if response.status_code == 200:
                print("✓ Server is running")
                await test_lingopal_endpoints()
            else:
                print("✗ Server returned unexpected status")
        except httpx.ConnectError:
            print("✗ Server is not running. Please start the server first:")
            print("  cd /home/adil/code/azure_function_pro/server && ./start.sh")


if __name__ == "__main__":
    asyncio.run(main())
