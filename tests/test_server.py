import os
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import server


class TestServer(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(server.app)

    def test_config_list_contains_essay_yaml(self):
        response = self.client.get("/api/configs")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), ["essay.yaml"])

    def test_mock_run_returns_completed_rounds(self):
        response = self.client.post(
            "/api/run",
            json={
                "config": "essay.yaml",
                "material": "我曾帶領學生完成一項校園專題，並在過程中學習團隊合作。",
                "mock": True,
            },
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["status"], "completed")
        self.assertIsInstance(data["rounds"], list)
        self.assertTrue(data["rounds"])
        self.assertTrue(data["final_draft"])
        self.assertTrue(data["events"])
        self.assertIn("char_count", data["rounds"][0])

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

    def test_non_mock_without_api_key_returns_bad_request(self):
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

    def test_mock_run_does_not_add_output_or_log_files(self):
        output_dir = Path(server.BASE_DIR) / "outputs"
        log_dir = Path(server.BASE_DIR) / "logs"
        outputs_before = {path.name for path in output_dir.iterdir()}
        logs_before = {path.name for path in log_dir.iterdir()}

        response = self.client.post(
            "/api/run",
            json={
                "config": "essay.yaml",
                "material": "測試素材，完整描述一次課堂專題合作與反思。",
                "mock": True,
            },
        )

        self.assertEqual(response.status_code, 200)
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


if __name__ == "__main__":
    unittest.main()
