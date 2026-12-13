import copy
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import yaml

import baseline
import summarize


class TestBaselineAndSummarize(unittest.TestCase):
    """測試 baseline.py 與 summarize.py（全程不呼叫真實 API）。"""

    def setUp(self):
        """讀取設定檔與範例素材供測試使用。"""
        self.config = yaml.safe_load(
            Path("configs/essay.yaml").read_text(encoding="utf-8")
        )
        self.material = Path("inputs/sample1.txt").read_text(encoding="utf-8")

    def test_baseline_mock_mode(self):
        """測試 baseline.py 的 Mock 模式會產出 md 與 json，且分數為 3.0。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            out_dir = tmp_path / "outputs"
            log_dir = tmp_path / "logs"

            with redirect_stdout(io.StringIO()):
                result = baseline.run_baseline(
                    config=copy.deepcopy(self.config),
                    material=self.material,
                    mock=True,
                    output_dir=out_dir,
                    log_dir=log_dir,
                )

            self.assertFalse(result["passed"])
            log_data = result["log_data"]
            self.assertEqual(log_data["average_score"], 3.0)
            self.assertEqual(
                set(log_data["scores"].keys()),
                {"specificity", "sincerity", "structure", "tone"},
            )
            self.assertIn("hard_issues", log_data)
            self.assertGreater(log_data["char_count"], 0)
            self.assertTrue(bool(log_data["draft"]))

            out_path = Path(result["output_path"])
            log_path = Path(result["log_path"])
            self.assertTrue(out_path.exists())
            self.assertTrue(log_path.exists())
            self.assertTrue(out_path.name.startswith("baseline_"))
            self.assertTrue(log_path.name.startswith("baseline_"))

            saved_log = json.loads(log_path.read_text(encoding="utf-8"))
            self.assertFalse(saved_log["passed"])
            self.assertEqual(saved_log["average_score"], 3.0)
            self.assertIs(saved_log["mock"], True)

    def test_baseline_single_draft_and_independent_review(self):
        """測試對照組只呼叫一次擬稿與一次獨立審稿（以素材代替大綱）。"""
        calls = []

        def fake_llm(prompt: str, model: str, temperature: float) -> str:
            calls.append((model, temperature, prompt))
            if "weaknesses" in prompt or "當輪稿件" in prompt:
                return json.dumps(
                    {
                        "weaknesses": ["缺點1", "缺點2", "缺點3"],
                        "scores": {
                            "specificity": 4,
                            "sincerity": 4,
                            "structure": 4,
                            "tone": 4,
                        },
                        "suggestions": ["建議1"],
                    },
                    ensure_ascii=False,
                )
            return "\n\n".join(["測" * 130 for _ in range(4)])

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with patch("baseline.call_llm", side_effect=fake_llm):
                with redirect_stdout(io.StringIO()):
                    result = baseline.run_baseline(
                        config=copy.deepcopy(self.config),
                        material=self.material,
                        mock=False,
                        output_dir=tmp_path / "outputs",
                        log_dir=tmp_path / "logs",
                    )

            saved_log = json.loads(
                Path(result["log_path"]).read_text(encoding="utf-8")
            )
            self.assertIs(saved_log["mock"], False)

        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][0], self.config["draft_model"])
        self.assertEqual(calls[0][1], 0.7)
        self.assertEqual(calls[1][0], self.config["review_model"])
        self.assertEqual(calls[1][1], 0.2)
        self.assertIn("無大綱", calls[1][2])
        self.assertTrue(result["passed"])

    def test_summarize_reads_fake_logs(self):
        """測試 summarize.py 讀取假的 essay 與 baseline log 並產生 summary.md。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            log_dir = tmp_path / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            summary_path = tmp_path / "outputs" / "summary.md"

            fake_essay = {
                "task_name": "essay",
                "timestamp": "20261213_210000",
                "mock": False,
                "passed": True,
                "rounds": [
                    {
                        "round": 0,
                        "scores": {"specificity": 3, "sincerity": 3, "structure": 3, "tone": 3},
                        "average_score": 3.0,
                        "hard_issues": ["字數過多"],
                        "draft": "測" * 1050,
                    },
                    {
                        "round": 1,
                        "scores": {"specificity": 4, "sincerity": 4, "structure": 5, "tone": 4},
                        "average_score": 4.25,
                        "hard_issues": [],
                        "draft": "\n\n".join(["測" * 150 for _ in range(4)]),
                    },
                ],
            }
            fake_baseline = {
                "task_name": "baseline",
                "timestamp": "20261213_210100",
                "mock": False,
                "passed": False,
                "average_score": 3.25,
                "scores": {"specificity": 3, "sincerity": 3, "structure": 4, "tone": 3},
                "hard_issues": ["段落數不足"],
                "char_count": 350,
                "draft": "測" * 350,
            }

            (log_dir / "essay_20261213_210000.json").write_text(
                json.dumps(fake_essay, ensure_ascii=False), encoding="utf-8"
            )
            (log_dir / "baseline_20261213_210100.json").write_text(
                json.dumps(fake_baseline, ensure_ascii=False), encoding="utf-8"
            )

            buf = io.StringIO()
            with redirect_stdout(buf):
                result = summarize.summarize_logs(log_dir=log_dir, output_path=summary_path)

            self.assertIsNotNone(result)
            self.assertTrue(summary_path.exists())
            md = summary_path.read_text(encoding="utf-8")
            self.assertIn("20261213_210000", md)
            self.assertIn("20261213_210100", md)
            self.assertIn("來源", md)
            self.assertIn("真實", md)
            self.assertIn("已排除 mock 紀錄 0 筆、未標記舊紀錄 0 筆", md)
            self.assertIn("迴圈組", md)
            self.assertIn("對照組", md)
            self.assertIn("第 0 輪：3.00", md)
            self.assertIn("第 1 輪：4.25", md)
            self.assertIn("實驗結果簡表", buf.getvalue())

    def test_summarize_filtering_flags_and_empty_after_filter(self):
        """測試 summarize 預設排除 mock 與未標記紀錄、CLI 參數納入，以及過濾後為空不崩潰。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            log_dir = tmp_path / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            summary_path = tmp_path / "outputs" / "summary.md"

            real_essay = {
                "timestamp": "20261213_210001",
                "mock": False,
                "passed": True,
                "rounds": [
                    {
                        "round": 0,
                        "scores": {"specificity": 4, "sincerity": 4, "structure": 4, "tone": 4},
                        "average_score": 4.0,
                        "hard_issues": [],
                        "draft": "\n\n".join(["實" * 130 for _ in range(4)]),
                    }
                ],
            }
            mock_essay = {
                "timestamp": "20261213_210002",
                "mock": True,
                "passed": True,
                "rounds": [
                    {
                        "round": 0,
                        "scores": {"specificity": 4, "sincerity": 4, "structure": 4, "tone": 5},
                        "average_score": 4.25,
                        "hard_issues": [],
                        "draft": "\n\n".join(["模" * 130 for _ in range(4)]),
                    }
                ],
            }
            unknown_baseline = {
                "timestamp": "20261213_210003",
                "passed": False,
                "average_score": 3.0,
                "scores": {"specificity": 3, "sincerity": 3, "structure": 3, "tone": 3},
                "hard_issues": ["字數過少"],
                "char_count": 200,
                "draft": "舊" * 200,
            }

            (log_dir / "essay_20261213_210001.json").write_text(
                json.dumps(real_essay, ensure_ascii=False), encoding="utf-8"
            )
            (log_dir / "essay_20261213_210002.json").write_text(
                json.dumps(mock_essay, ensure_ascii=False), encoding="utf-8"
            )
            (log_dir / "baseline_20261213_210003.json").write_text(
                json.dumps(unknown_baseline, ensure_ascii=False), encoding="utf-8"
            )

            # 1. 預設只納入真實紀錄
            buf_default = io.StringIO()
            with redirect_stdout(buf_default):
                res_default = summarize.summarize_logs(
                    log_dir=log_dir, output_path=summary_path
                )
            self.assertEqual(len(res_default["records"]), 1)
            self.assertEqual(res_default["records"][0]["timestamp"], "20261213_210001")
            self.assertIn("已排除 mock 紀錄 1 筆、未標記舊紀錄 1 筆", buf_default.getvalue())
            md_default = summary_path.read_text(encoding="utf-8")
            self.assertIn("已排除 mock 紀錄 1 筆、未標記舊紀錄 1 筆", md_default)
            self.assertIn("20261213_210001", md_default)
            self.assertNotIn("20261213_210002", md_default)
            self.assertNotIn("20261213_210003", md_default)

            # 2. --include-mock 納入 mock 紀錄
            buf_mock = io.StringIO()
            with patch.object(
                sys,
                "argv",
                [
                    "summarize.py",
                    "--log-dir",
                    str(log_dir),
                    "--output",
                    str(summary_path),
                    "--include-mock",
                ],
            ):
                with redirect_stdout(buf_mock):
                    summarize.main()
            md_mock = summary_path.read_text(encoding="utf-8")
            self.assertIn("已排除 mock 紀錄 0 筆、未標記舊紀錄 1 筆", buf_mock.getvalue())
            self.assertIn("20261213_210002", md_mock)
            self.assertNotIn("20261213_210003", md_mock)

            # 3. --include-unknown 納入未標記舊紀錄
            buf_unknown = io.StringIO()
            with patch.object(
                sys,
                "argv",
                [
                    "summarize.py",
                    "--log-dir",
                    str(log_dir),
                    "--output",
                    str(summary_path),
                    "--include-unknown",
                ],
            ):
                with redirect_stdout(buf_unknown):
                    summarize.main()
            md_unknown = summary_path.read_text(encoding="utf-8")
            self.assertIn("已排除 mock 紀錄 1 筆、未標記舊紀錄 0 筆", buf_unknown.getvalue())
            self.assertIn("20261213_210003", md_unknown)
            self.assertNotIn("20261213_210002", md_unknown)

            # 4. 過濾後為空時不崩潰
            only_mock_dir = tmp_path / "only_mock_logs"
            only_mock_dir.mkdir(parents=True, exist_ok=True)
            (only_mock_dir / "essay_20261213_210002.json").write_text(
                json.dumps(mock_essay, ensure_ascii=False), encoding="utf-8"
            )
            empty_out = tmp_path / "outputs" / "empty_summary.md"
            buf_empty_filter = io.StringIO()
            with redirect_stdout(buf_empty_filter):
                res_filtered_empty = summarize.summarize_logs(
                    log_dir=only_mock_dir, output_path=empty_out
                )
            self.assertIsNone(res_filtered_empty)
            self.assertIn("已排除 mock 紀錄 1 筆、未標記舊紀錄 0 筆", buf_empty_filter.getvalue())
            self.assertIn("過濾後沒有任何符合條件的實驗紀錄", buf_empty_filter.getvalue())
            self.assertFalse(empty_out.exists())

    def test_summarize_empty_and_missing_logs_no_crash(self):
        """測試 logs 為空或不存在時，summarize.py 只印中文提示而不崩潰。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            empty_log_dir = tmp_path / "empty_logs"
            empty_log_dir.mkdir(parents=True, exist_ok=True)
            summary_path = tmp_path / "outputs" / "summary.md"

            buf_empty = io.StringIO()
            with redirect_stdout(buf_empty):
                res_empty = summarize.summarize_logs(
                    log_dir=empty_log_dir, output_path=summary_path
                )
            self.assertIsNone(res_empty)
            self.assertIn("沒有可用", buf_empty.getvalue())
            self.assertFalse(summary_path.exists())

            missing_log_dir = tmp_path / "missing_logs"
            buf_missing = io.StringIO()
            with redirect_stdout(buf_missing):
                res_missing = summarize.summarize_logs(
                    log_dir=missing_log_dir, output_path=summary_path
                )
            self.assertIsNone(res_missing)
            self.assertIn("沒有任何實驗紀錄", buf_missing.getvalue())
            self.assertFalse(summary_path.exists())


if __name__ == "__main__":
    unittest.main()
