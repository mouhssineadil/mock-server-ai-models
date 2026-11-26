#!/usr/bin/env python
"""
Test script to verify that custom logging messages are displayed
"""
import httpx
import asyncio

import pytest

from auth_helper import api_key, provider_headers

# Note: Server runs on port 7071 as per config.py
BASE_URL = "http://localhost:7071"

# Talks to a server started separately, so the default `pytest` run skips it.
pytestmark = pytest.mark.live


async def test_logging_output():
    """Test that custom log messages are displayed"""
    default_headers = await provider_headers("lingopal", BASE_URL)
    async with httpx.AsyncClient(headers=default_headers) as client:
        headers = {"X-API-Key": await api_key(BASE_URL)}

        print("\n=== Testing Logging Output ===")
        print("Watch the server console for custom log messages\n")

        # Test 1: Upload URL creation
        print("1. Creating upload URL (should log: 'Creating upload URL...')")
        response = await client.get(
            f"{BASE_URL}/v1/uploads/",
            params={"file_ext": "mp4"},
            headers=headers
        )
        if response.status_code == 200:
            data = response.json()
            upload_id = data["upload_url"].split("/")[-1]
            print(f"   ✓ Upload created: {upload_id}")

            # Test 2: File upload
            print("\n2. Uploading file (should log: 'Uploading file...')")
            response = await client.put(
                data["upload_url"],
                content=b"test video content",
                headers={"Content-Type": "video/mp4", "X-API-Key": await api_key(BASE_URL)}
            )
            if response.status_code == 200:
                print("   ✓ File uploaded")

        # Test 3: Create video job
        print("\n3. Creating video job (should log: 'Creating video job...')")
        response = await client.post(
            f"{BASE_URL}/v1/videos/",
            json={
                "name": "test_logging",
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

            # Test 4: Get status (should show DEBUG logs)
            print("\n4. Getting video status (should log: 'Getting status...')")
            response = await client.get(
                f"{BASE_URL}/v1/videos/{video_id}/",
                headers=headers
            )
            if response.status_code == 200:
                print("   ✓ Status retrieved")

        print("\n=== Expected Log Messages ===")
        print("You should see in the server console:")
        print("• INFO - Creating upload URL for file extension: mp4, upload_id: ...")
        print("• INFO - Upload URLs created - upload_url: ..., source_url: ...")
        print("• INFO - Uploading file to upload_id: ...")
        print("• INFO - File uploaded successfully - upload_id: ...")
        print("• INFO - Creating video job: ...")
        print("• DEBUG - Getting status for video_id: ...")
        print("• DEBUG - Video ... status: ..., progress: ...%")
        print("\n=== Test Complete ===")


async def check_log_files():
    """Check if log files are being created"""
    import os

    print("\n=== Checking Log Files ===")

    log_dir = "/home/adil/code/azure_function_pro/server/logs"
    if os.path.exists(log_dir):
        files = os.listdir(log_dir)
        print(f"Log directory exists: {log_dir}")
        print(f"Files found: {files}")

        # Check app.log
        app_log = os.path.join(log_dir, "app.log")
        if os.path.exists(app_log):
            size = os.path.getsize(app_log)
            print(f"✓ app.log exists ({size} bytes)")

            # Show last few lines
            with open(app_log, 'r') as f:
                lines = f.readlines()
                if lines:
                    print("\nLast 5 lines from app.log:")
                    for line in lines[-5:]:
                        print(f"  {line.strip()}")
        else:
            print("✗ app.log not found")
    else:
        print(f"✗ Log directory not found: {log_dir}")


async def main():
    """Main test runner"""
    # Check if server is running
    async with httpx.AsyncClient() as client:
        try:
            response = await client.get(f"{BASE_URL}/health")
            if response.status_code == 200:
                print("✓ Server is running on port 7071")
                await test_logging_output()
                await check_log_files()
            else:
                print("✗ Server returned unexpected status")
        except httpx.ConnectError:
            print("✗ Server is not running on port 7071")
            print("\nPlease start the server with:")
            print("  cd /home/adil/code/azure_function_pro/server")
            print("  ./start.sh")
            print("\nNote: The server runs on port 7071, not 8000")


if __name__ == "__main__":
    asyncio.run(main())
