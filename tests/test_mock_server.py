"""
Test suite for mock server endpoints
"""
import asyncio
import httpx

import pytest

from auth_helper import provider_headers

BASE_URL = "http://localhost:8000"

# Talks to a server started separately, so the default `pytest` run skips it.
pytestmark = pytest.mark.live


class MockServerTester:
    def __init__(self):
        self.client = httpx.AsyncClient(timeout=30.0)
        self.results = []
        # Each provider issues its own key, so this suite carries both and
        # picks per request. Populated by setup().
        self.lingopal = {}
        self.cambai = {}

    async def setup(self):
        """Provision API keys for both providers."""
        self.lingopal = await provider_headers("lingopal", BASE_URL)
        self.cambai = await provider_headers("cambai", BASE_URL)

    async def test_health(self):
        """Test health endpoint"""
        try:
            response = await self.client.get(f"{BASE_URL}/health")
            assert response.status_code == 200
            data = response.json()
            assert data["status"] == "healthy"
            self.results.append(("Health Check", "✓ PASSED"))
        except Exception as e:
            self.results.append(("Health Check", f"✗ FAILED: {e}"))

    async def test_lingopal_dubbing_flow(self):
        """Test complete Lingopal dubbing flow"""
        try:
            # 1. Upload file
            files = {"file": ("test_video.mp4", b"mock video content", "video/mp4")}
            response = await self.client.post(
                f"{BASE_URL}/v1/uploads/",
                files=files,
                headers=self.lingopal,
            )
            assert response.status_code == 200
            upload_data = response.json()
            upload_id = upload_data["upload_id"]
            self.results.append(("Lingopal Upload", "✓ PASSED"))

            # 2. Create dubbing job
            job_request = {
                "upload_id": upload_id,
                "target_languages": ["es", "fr", "de"],
                "source_language": "en"
            }
            response = await self.client.post(
                f"{BASE_URL}/v1/videos/",
                json=job_request,
                headers=self.lingopal
            )
            assert response.status_code == 200
            job_data = response.json()
            video_id = job_data["video_id"]
            self.results.append(("Lingopal Create Dubbing Job", "✓ PASSED"))

            # 3. Check status
            response = await self.client.get(
                f"{BASE_URL}/v1/videos/{video_id}/",
                headers=self.lingopal,
            )
            assert response.status_code == 200
            status_data = response.json()
            self.results.append((
                "Lingopal Get Dubbing Status",
                f"✓ PASSED (Status: {status_data['status']})"
            ))

            # 4. Wait for completion
            await asyncio.sleep(11)  # Wait for processing

            # 5. Get result
            response = await self.client.get(
                f"{BASE_URL}/v1/videos/{video_id}/download/mp4?lang=es",
                headers=self.lingopal,
            )
            assert response.status_code == 200
            result_data = response.json()
            assert "url" in result_data
            self.results.append((
                "Lingopal Download Dubbing Result",
                "✓ PASSED"
            ))

        except Exception as e:
            self.results.append(("Lingopal Dubbing Flow", f"✗ FAILED: {e}"))

    async def test_lingopal_subtitle_flow(self):
        """Test complete Lingopal subtitle/transcription flow"""
        try:
            # 1. Upload file
            files = {"file": ("test_video.mp4", b"mock video content", "video/mp4")}
            response = await self.client.post(
                f"{BASE_URL}/v1/uploads/",
                files=files,
                headers=self.lingopal,
            )
            assert response.status_code == 200
            upload_data = response.json()
            upload_id = upload_data["upload_id"]

            # 2. Create subtitle job
            job_request = {
                "upload_id": upload_id,
                "target_languages": ["es", "fr"],
                "source_language": "en",
                "format": "vtt"
            }
            response = await self.client.post(
                f"{BASE_URL}/v1/subtitles/",
                json=job_request,
                headers=self.lingopal
            )
            assert response.status_code == 200
            job_data = response.json()
            subtitle_id = job_data["subtitle_id"]
            self.results.append(("Lingopal Create Subtitle Job", "✓ PASSED"))

            # 3. Wait and get result
            await asyncio.sleep(6)
            response = await self.client.get(
                f"{BASE_URL}/v1/subtitles/{subtitle_id}/download/vtt?lang=es",
                headers=self.lingopal,
            )
            assert response.status_code == 200
            self.results.append(("Lingopal Subtitle Flow", "✓ PASSED"))

        except Exception as e:
            self.results.append(("Lingopal Subtitle Flow", f"✗ FAILED: {e}"))

    async def test_cambai_dubbing_flow(self):
        """Test complete Camb.AI dubbing flow"""
        try:
            # 1. Create dubbing job
            job_request = {
                "source_url": "https://example.com/video.mp4",
                "target_language": "es",
                "source_language": "en",
                "enable_lip_sync": True
            }
            response = await self.client.post(
                f"{BASE_URL}/apis/dub",
                json=job_request,
                headers=self.cambai
            )
            assert response.status_code == 200
            job_data = response.json()
            task_id = job_data["task_id"]
            run_id = job_data["run_id"]
            self.results.append(("Camb.AI Create Dubbing Job", "✓ PASSED"))

            # 2. Check status
            response = await self.client.get(f"{BASE_URL}/apis/dub/{task_id}", headers=self.cambai)
            assert response.status_code == 200
            status_data = response.json()
            self.results.append((
                "Camb.AI Get Dubbing Status",
                f"✓ PASSED (Status: {status_data['status']})"
            ))

            # 3. Wait for completion
            await asyncio.sleep(11)

            # 4. Get dubbing result
            response = await self.client.get(
                f"{BASE_URL}/apis/dub-result/{run_id}",
                headers=self.cambai,
            )
            assert response.status_code == 200
            result_data = response.json()
            assert "video_url" in result_data
            self.results.append(("Camb.AI Get Dubbing Result", "✓ PASSED"))

            # 5. Get transcript
            response = await self.client.get(
                f"{BASE_URL}/apis/transcript/{run_id}/es",
                headers=self.cambai,
            )
            assert response.status_code == 200
            transcript_data = response.json()
            assert "transcript_url" in transcript_data
            self.results.append(("Camb.AI Get Transcript", "✓ PASSED"))

        except Exception as e:
            self.results.append(("Camb.AI Dubbing Flow", f"✗ FAILED: {e}"))

    async def test_cambai_transcription_flow(self):
        """Test complete Camb.AI transcription flow"""
        try:
            # 1. Create transcription job
            job_request = {
                "source_url": "https://example.com/video.mp4",
                "language": "en",
                "enable_timestamps": True
            }
            response = await self.client.post(
                f"{BASE_URL}/apis/transcribe",
                json=job_request,
                headers=self.cambai
            )
            assert response.status_code == 200
            job_data = response.json()
            task_id = job_data["task_id"]
            run_id = job_data["run_id"]
            self.results.append(("Camb.AI Create Transcription Job", "✓ PASSED"))

            # 2. Check status
            response = await self.client.get(
                f"{BASE_URL}/apis/transcribe/{task_id}",
                headers=self.cambai,
            )
            assert response.status_code == 200
            self.results.append(("Camb.AI Get Transcription Status", "✓ PASSED"))

            # 3. Wait for completion
            await asyncio.sleep(6)

            # 4. Get result
            response = await self.client.get(
                f"{BASE_URL}/apis/transcription-result/{run_id}",
                headers=self.cambai,
            )
            assert response.status_code == 200
            result_data = response.json()
            assert "formats" in result_data
            assert "vtt" in result_data["formats"]
            assert "srt" in result_data["formats"]
            self.results.append(("Camb.AI Get Transcription Result", "✓ PASSED"))

        except Exception as e:
            self.results.append(("Camb.AI Transcription Flow", f"✗ FAILED: {e}"))

    async def test_admin_endpoints(self):
        """Test admin endpoints"""
        try:
            # List jobs
            response = await self.client.get(f"{BASE_URL}/admin/jobs")
            assert response.status_code == 200
            self.results.append(("Admin List Jobs", "✓ PASSED"))

            # Clear jobs
            response = await self.client.delete(f"{BASE_URL}/admin/jobs")
            assert response.status_code == 200
            self.results.append(("Admin Clear Jobs", "✓ PASSED"))

        except Exception as e:
            self.results.append(("Admin Endpoints", f"✗ FAILED: {e}"))

    async def run_all_tests(self):
        """Run all tests"""
        print("\n" + "="*60)
        print("MOCK SERVER TEST SUITE")
        print("="*60 + "\n")

        await self.setup()
        await self.test_health()
        await self.test_lingopal_dubbing_flow()
        await self.test_lingopal_subtitle_flow()
        await self.test_cambai_dubbing_flow()
        await self.test_cambai_transcription_flow()
        await self.test_admin_endpoints()

        # Print results
        print("\n" + "-"*60)
        print("TEST RESULTS:")
        print("-"*60)
        for test_name, result in self.results:
            print(f"{test_name}: {result}")

        passed = sum(1 for _, r in self.results if "✓" in r)
        total = len(self.results)
        print("\n" + "="*60)
        print(f"SUMMARY: {passed}/{total} tests passed")
        print("="*60 + "\n")

    async def close(self):
        """Close HTTP client"""
        await self.client.aclose()


async def main():
    """Main test runner"""
    tester = MockServerTester()
    try:
        await tester.run_all_tests()
    finally:
        await tester.close()

if __name__ == "__main__":
    print("Starting Mock Server Tests...")
    print("Make sure the server is running on http://localhost:8000")
    asyncio.run(main())
