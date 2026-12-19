import os
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import server


class TestServer(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(server.app)

    def _start_mock_job(self):
        response = self.client.post(
            "/api/run",
            json={
                "config": "essay.yaml",
                "material": "我曾帶領學生完成一項校園專題，並在過程中學習團隊合作。",
                "mock": True,
            },
        )
        self.assertEqual(response.status_code, 200)
        job_id = response.json()["job_id"]
        self.assertRegex(job_id, r"^[0-9a-f]{32}$")
        return job_id

    def _wait_for_job(self, job_id):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            response = self.client.get(f"/api/jobs/{job_id}")
            self.assertEqual(response.status_code, 200)
            job = response.json()
            if job["state"] != "running":
                return job
            time.sleep(0.05)
        self.fail("修稿工作在 10 秒內未結束。")

    def test_config_list_contains_essay_yaml(self):
        response = self.client.get("/api/configs")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), ["essay.yaml"])

    def test_pages_origin_can_preflight_run_request(self):
        response = self.client.options(
            "/api/run",
            headers={
                "Origin": "https://thumperhuang.github.io",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.headers["access-control-Allow-origin"],
            "https://thumperhuang.github.io",
        )

    def test_mock_run_returns_job_id_then_completed_result(self):
        job_id = self._start_mock_job()
        job = self._wait_for_job(job_id)

        self.assertEqual(job["state"], "completed")
        self.assertIsNone(job["error"])
        self.assertEqual(job["result"]["status"], "completed")
        self.assertIsInstance(job["result"]["rounds"], list)
        self.assertTrue(job["result"]["rounds"])
        self.assertTrue(job["result"]["final_draft"])
        self.assertTrue(job["events"])
        self.assertIn("char_count", job["result"]["rounds"][0])

    def test_invalid_config_names_return_bad_request(self):
        for config_name in ("../essay.yaml", "essay.json", "missing.yaml"):
            with self.subTest(config=config_name):
                response = self.client.post(
                    "/api/run",
                    json={"config": config_name, "material": "測試素材", "mock": True},
                )
                self.assertEqual(response.status_code, 400)

    def test_empty_and_overlong_material_return_bad_request(self):
        for material in (" \n\t ", "字" * 5001):
            with self.subTest(length=len(material)):
                response = self.client.post(
                    "/api/run",
                    json={"config": "essay.yaml", "material": material, "mock": True},
                )
                self.assertEqual(response.status_code, 400)

    def test_non_mock_without_api_key_returns_bad_request_before_job_creation(self):
        with patch.dict(os.environ, {}, clear=True):
            response = self.client.post(
                "/api/run",
                json={
                    "config": "essay.yaml",
                    "material": "這是測試素材，不會呼叫真實 API。",
                    "mock": False,
                },
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn("GROQ_API_KEY", response.json()["detail"])

    def test_invalid_or_unknown_job_id_returns_not_found(self):
        for job_id in ("not-a-job-id", "0" * 32):
            with self.subTest(job_id=job_id):
                response = self.client.get(f"/api/jobs/{job_id}")
                self.assertEqual(response.status_code, 404)

    def test_job_store_prunes_oldest_finished_jobs(self):
        with server.JOBS_LOCK:
            previous_jobs = server.JOBS.copy()
            server.JOBS.clear()
            server.JOBS.update(
                [
                    ("1" * 32, {"state": "completed"}),
                    ("2" * 32, {"state": "error"}),
                ]
            )

        try:
            with patch.object(server, "MAX_JOBS", 2):
                server._store_running_job("3" * 32)
                self.assertEqual(list(server.JOBS), ["2" * 32, "3" * 32])
        finally:
            with server.JOBS_LOCK:
                server.JOBS.clear()
                server.JOBS.update(previous_jobs)

    def test_mock_run_does_not_add_output_or_log_files(self):
        output_dir = Path(server.BASE_DIR) / "outputs"
        log_dir = Path(server.BASE_DIR) / "logs"
        outputs_before = {path.name for path in output_dir.iterdir()}
        logs_before = {path.name for path in log_dir.iterdir()}

        job_id = self._start_mock_job()
        job = self._wait_for_job(job_id)

        self.assertEqual(job["state"], "completed")
        self.assertEqual({path.name for path in output_dir.iterdir()}, outputs_before)
        self.assertEqual({path.name for path in log_dir.iterdir()}, logs_before)

    def test_busy_run_returns_too_many_requests(self):
        server.RUN_LOCK.acquire()
        try:
            response = self.client.post(
                "/api/run",
                json={
                    "config": "essay.yaml",
                    "material": "測試素材",
                    "mock": True,
                },
            )
        finally:
            server.RUN_LOCK.release()

        self.assertEqual(response.status_code, 429)

    def test_favicon_returns_no_content(self):
        response = self.client.get("/favicon.ico")

        self.assertEqual(response.status_code, 204)

    def test_pages_ui_has_backend_url_and_selectable_mock_mode(self):
        html = (Path(server.BASE_DIR) / "docs" / "index.html").read_text(
            encoding="utf-8"
        )

        self.assertIn(
            'const API_BASE = "https://generative-ai-project-api.onrender.com";',
            html,
        )
        self.assertIn('id="mock" name="mock" type="checkbox" checked', html)
        self.assertNotIn('id="mock" name="mock" type="checkbox" checked disabled', html)

    def test_unexpected_worker_error_is_generic_and_releases_lock(self):
        with patch(
            "server.engine.run_pipeline",
            side_effect=RuntimeError("GROQ_API_KEY=secret"),
        ):
            job_id = self._start_mock_job()
            job = self._wait_for_job(job_id)

        self.assertEqual(job["state"], "error")
        self.assertEqual(job["error"], "修稿執行失敗，請稍後再試。")
        self.assertNotIn("secret", job["error"])
        self.assertFalse(server.RUN_LOCK.locked())


if __name__ == "__main__":
    unittest.main()
