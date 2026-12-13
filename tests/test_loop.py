import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

import yaml

import engine


class TestLoopAndValidation(unittest.TestCase):
    """測試主迴圈、Mock 模式、保護機制與格式清理（全程不呼叫真實 API）。"""

    def setUp(self):
        """讀取設定檔與範例素材供測試使用。"""
        self.config = yaml.safe_load(
            Path("configs/essay.yaml").read_text(encoding="utf-8")
        )
        self.material = Path("inputs/sample1.txt").read_text(encoding="utf-8")

    def test_mock_passes_at_round_2(self):
        """測試 Mock 模式在第 2 輪平均分數達標且硬規則通過後停止。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            out_dir = tmp_path / "outputs"
            log_dir = tmp_path / "logs"

            with redirect_stdout(io.StringIO()):
                result = engine.run_pipeline(
                    config=copy.deepcopy(self.config),
                    material=self.material,
                    mock=True,
                    output_dir=out_dir,
                    log_dir=log_dir,
                )

            self.assertTrue(result["passed"])
            self.assertTrue(result["log_data"]["mock"])
            rounds = result["log_data"]["rounds"]
            self.assertEqual(len(rounds), 3)
            self.assertEqual([r["average_score"] for r in rounds], [3.0, 3.5, 4.25])
            self.assertTrue(all(r["hard_issues"] == [] for r in rounds))
            self.assertTrue(Path(result["output_path"]).exists())
            self.assertTrue(Path(result["log_path"]).exists())
            saved_log = json.loads(
                Path(result["log_path"]).read_text(encoding="utf-8")
            )
            self.assertIs(saved_log["mock"], True)

    def test_protection_stops_at_max_rounds(self):
        """保護測試：門檻設為 5.0 時，必須在滿 max_rounds 次修改後停止且 passed=false。"""
        cfg = copy.deepcopy(self.config)
        cfg["pass_threshold"] = 5.0
        cfg["max_rounds"] = 3

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            out_dir = tmp_path / "outputs"
            log_dir = tmp_path / "logs"

            with redirect_stdout(io.StringIO()):
                result = engine.run_pipeline(
                    config=cfg,
                    material=self.material,
                    mock=True,
                    output_dir=out_dir,
                    log_dir=log_dir,
                )

            self.assertFalse(result["passed"])
            log_data = result["log_data"]
            self.assertFalse(log_data["passed"])
            self.assertTrue(bool(log_data["fail_reason"]))
            self.assertEqual(len(log_data["rounds"]), cfg["max_rounds"] + 1)

            saved_log = json.loads(
                Path(result["log_path"]).read_text(encoding="utf-8")
            )
            self.assertFalse(saved_log["passed"])
            self.assertEqual(saved_log["fail_reason"], log_data["fail_reason"])

    def test_high_score_fails_when_hard_rules_not_met(self):
        """測試硬規則未通過時，即使 AI 審稿給予滿分也不得通過。"""
        cfg = copy.deepcopy(self.config)
        cfg["pass_threshold"] = 4.0
        cfg["max_rounds"] = 3

        def fake_llm(prompt: str, model: str, temperature: float) -> str:
            if "sufficient" in prompt or "素材是否" in prompt:
                return json.dumps({"sufficient": True, "questions": []}, ensure_ascii=False)
            if "weaknesses" in prompt or "當輪稿件" in prompt or "審稿" in prompt:
                return json.dumps(
                    {
                        "weaknesses": ["缺點1", "缺點2", "缺點3"],
                        "scores": {
                            "specificity": 5,
                            "sincerity": 5,
                            "structure": 5,
                            "tone": 5,
                        },
                        "suggestions": ["建議1"],
                    },
                    ensure_ascii=False,
                )
            if "初稿" in prompt or "目前稿件" in prompt:
                return "字數與段落都不足的短稿。"
            return "1. 開場\n2. 經歷\n3. 動機\n4. 結尾"

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with redirect_stdout(io.StringIO()):
                result = engine.run_pipeline(
                    config=cfg,
                    material=self.material,
                    mock=False,
                    output_dir=tmp_path / "outputs",
                    log_dir=tmp_path / "logs",
                    llm_fn=fake_llm,
                )

            self.assertFalse(result["passed"])
            rounds = result["log_data"]["rounds"]
            self.assertEqual(len(rounds), cfg["max_rounds"] + 1)
            self.assertTrue(all(r["average_score"] == 5.0 for r in rounds))
            self.assertTrue(all(len(r["hard_issues"]) > 0 for r in rounds))
            self.assertIn("硬規則", result["fail_reason"])

    def test_clean_think_blocks_in_call_llm_and_call_json(self):
        """測試 call_llm 與 call_json 會先移除 <think> 區塊再回傳或解析 JSON。"""
        mock_response = MagicMock()
        mock_response.choices = [
            MagicMock(message=MagicMock(content="<think>思考 {假資料}</think>\n\n實際回答"))
        ]
        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = mock_response

        with patch.dict("os.environ", {"GROQ_API_KEY": "dummy-test-key"}):
            with patch("engine.Groq", return_value=mock_client):
                text = engine.call_llm("測試提示", "test-model", 0.2)
        self.assertEqual(text, "實際回答")

        with patch(
            "engine.call_llm",
            return_value='<think>{"wrong": 1}</think>\n前置文字 {"ok": true} 後置文字',
        ):
            parsed = engine.call_json("測試 JSON", "test-model", 0.2)
        self.assertEqual(parsed, {"ok": True})

    def test_call_llm_raises_engine_error_without_api_key(self):
        """缺少 API 金鑰時由呼叫端接收 EngineError，且不建立 API client。"""
        with patch.dict("os.environ", {}, clear=True):
            with patch("engine.Groq") as groq:
                with self.assertRaisesRegex(engine.EngineError, "GROQ_API_KEY"):
                    engine.call_llm("測試提示", "test-model", 0.2)
        groq.assert_not_called()

    def test_main_prints_engine_error_and_exits_with_status_one(self):
        """命令列入口攔截 EngineError，印出原訊息並以狀態碼 1 結束。"""
        error_message = "引擎錯誤測試"
        with tempfile.TemporaryDirectory() as tmpdir:
            config_path = Path(tmpdir) / "config.yaml"
            input_path = Path(tmpdir) / "input.txt"
            config_path.write_text("test: true", encoding="utf-8")
            input_path.write_text("測試素材", encoding="utf-8")
            with patch(
                "sys.argv",
                ["engine.py", "--config", str(config_path), "--input", str(input_path)],
            ):
                with patch(
                    "engine.run_pipeline", side_effect=engine.EngineError(error_message)
                ):
                    output = io.StringIO()
                    with redirect_stdout(output):
                        with self.assertRaises(SystemExit) as ctx:
                            engine.main()

        self.assertEqual(ctx.exception.code, 1)
        self.assertEqual(output.getvalue(), error_message + "\n")

    def test_review_json_validation_and_retries(self):
        """測試審稿 JSON 缺欄位或分數超出 1~5 時會視為格式錯誤並重試。"""
        responses = iter(
            [
                json.dumps({"weaknesses": ["a"], "scores": {"specificity": 4}}),
                json.dumps(
                    {
                        "weaknesses": ["a", "b", "c"],
                        "scores": {
                            "specificity": 6,
                            "sincerity": 4,
                            "structure": 4,
                            "tone": 4,
                        },
                        "suggestions": ["s"],
                    }
                ),
                json.dumps(
                    {
                        "weaknesses": ["a", "b", "c"],
                        "scores": {
                            "specificity": 4,
                            "sincerity": 4,
                            "structure": 4,
                            "tone": 4,
                        },
                        "suggestions": ["s"],
                    }
                ),
            ]
        )

        with redirect_stdout(io.StringIO()):
            data = engine.call_json(
                "審稿",
                "test-model",
                0.2,
                retries=2,
                validator=engine.validate_review_json,
                llm_fn=lambda p, m, t: next(responses),
            )
        self.assertEqual(data["scores"]["specificity"], 4)

        bad_json = json.dumps(
            {
                "weaknesses": ["a", "b", "c"],
                "scores": {
                    "specificity": 0,
                    "sincerity": 4,
                    "structure": 4,
                    "tone": 4,
                },
                "suggestions": ["s"],
            }
        )
        with redirect_stdout(io.StringIO()):
            with self.assertRaises(ValueError):
                engine.call_json(
                    "審稿",
                    "test-model",
                    0.2,
                    retries=2,
                    validator=engine.validate_review_json,
                    llm_fn=lambda p, m, t: bad_json,
                )

    def test_startup_check_rejects_placeholder_models(self):
        """測試啟動檢查在模型名稱為空或含佔位字樣時印出中文錯誤並結束。"""
        for bad_name in ("", "【在這裡填你的 Groq 模型名稱】", "請在這裡填模型"):
            cfg = copy.deepcopy(self.config)
            cfg["draft_model"] = bad_name
            with self.assertRaisesRegex(
                engine.EngineError, "請先在 essay.yaml 填入真實的 Groq 模型名稱"
            ):
                engine.validate_models(cfg)

    def test_progress_callback_receives_stages_and_review_results(self):
        """進度 callback 會收到流程階段及各輪審稿結果事件。"""
        events = []
        with tempfile.TemporaryDirectory() as tmpdir:
            result = engine.run_pipeline(
                config=copy.deepcopy(self.config),
                material=self.material,
                mock=True,
                output_dir=Path(tmpdir) / "outputs",
                log_dir=Path(tmpdir) / "logs",
                progress_fn=lambda event, info: events.append((event, info)),
            )

        event_names = [event for event, _ in events]
        self.assertIn("material_check", event_names)
        self.assertIn("planning", event_names)
        self.assertIn("drafting", event_names)
        self.assertIn("reviewing", event_names)
        self.assertIn("review_result", event_names)
        self.assertIn("saving", event_names)
        review_results = [info for event, info in events if event == "review_result"]
        self.assertEqual(len(review_results), len(result["log_data"]["rounds"]))
        self.assertEqual(review_results[0]["round"], 0)
        self.assertIn("average_score", review_results[0])

    def test_save_false_does_not_create_output_or_log_files(self):
        """save=False 回傳 log_data，但不寫入檔案或回傳檔案路徑。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            out_dir = tmp_path / "outputs"
            log_dir = tmp_path / "logs"
            result = engine.run_pipeline(
                config=copy.deepcopy(self.config),
                material=self.material,
                mock=True,
                output_dir=out_dir,
                log_dir=log_dir,
                save=False,
            )

        self.assertEqual(result["status"], "completed")
        self.assertIn("log_data", result)
        self.assertNotIn("output_path", result)
        self.assertNotIn("log_path", result)
        self.assertFalse(out_dir.exists())
        self.assertFalse(log_dir.exists())

    def test_insufficient_material_stops_early(self):
        """測試素材不足時只輸出追問並結束，不進入後續擬稿與審稿步驟。"""
        called_prompts = []

        def fake_llm(prompt: str, model: str, temperature: float) -> str:
            called_prompts.append(prompt)
            return json.dumps(
                {"sufficient": False, "questions": ["請補充事件時間？", "請補充具體成果？"]},
                ensure_ascii=False,
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            out_dir = tmp_path / "outputs"
            log_dir = tmp_path / "logs"
            buf = io.StringIO()
            with redirect_stdout(buf):
                result = engine.run_pipeline(
                    config=copy.deepcopy(self.config),
                    material="太簡短的素材",
                    output_dir=out_dir,
                    log_dir=log_dir,
                    llm_fn=fake_llm,
                )

            self.assertEqual(result["status"], "insufficient_material")
            self.assertEqual(len(called_prompts), 1)
            self.assertIn("請補充事件時間？", buf.getvalue())
            self.assertFalse(out_dir.exists())
            self.assertFalse(log_dir.exists())

    def _run_revise_capture(self, cfg: dict, initial_draft: str) -> tuple[dict, list[str]]:
        """執行單次退回修改並擷取傳給 revise 的提示詞。"""
        revise_prompts = []

        def fake_llm(prompt: str, model: str, temperature: float) -> str:
            if "sufficient" in prompt or "素材是否" in prompt:
                return json.dumps({"sufficient": True, "questions": []}, ensure_ascii=False)
            if "weaknesses" in prompt or "當輪稿件" in prompt:
                return json.dumps(
                    {
                        "weaknesses": ["缺點1", "缺點2", "缺點3"],
                        "scores": {
                            "specificity": 5,
                            "sincerity": 5,
                            "structure": 5,
                            "tone": 5,
                        },
                        "suggestions": ["建議1"],
                    },
                    ensure_ascii=False,
                )
            if "目前稿件" in prompt or "需要修正的問題" in prompt:
                revise_prompts.append(prompt)
                return "\n\n".join(["測" * 130 for _ in range(4)])
            if "初稿" in prompt:
                return initial_draft
            return "1. 開場\n2. 經歷\n3. 動機\n4. 結尾"

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with redirect_stdout(io.StringIO()):
                result = engine.run_pipeline(
                    config=cfg,
                    material=self.material,
                    mock=False,
                    output_dir=tmp_path / "outputs",
                    log_dir=tmp_path / "logs",
                    llm_fn=fake_llm,
                )
        return result, revise_prompts

    def test_revise_feedback_includes_target_max_chars_when_too_long(self):
        """測試字數過多時，退回修改訊息包含目前字數與 target_max_chars，且硬規則門檻不變。"""
        cfg = copy.deepcopy(self.config)
        cfg["target_max_chars"] = 620
        long_draft = "\n\n".join(["測" * 260 for _ in range(4)])  # 共 1040 字（超過 1000）
        result, revise_prompts = self._run_revise_capture(cfg, long_draft)

        self.assertTrue(result["passed"])
        self.assertEqual(len(revise_prompts), 1)
        self.assertIn("目前 1040 字", revise_prompts[0])
        self.assertIn("請刪減至 620 字以內", revise_prompts[0])

        # 900 字雖超過 target_max_chars (620)，但仍在硬規則 400~1000 內，應可直接通過
        within_hard_limit_draft = "\n\n".join(["測" * 225 for _ in range(4)])
        result2, revise_prompts2 = self._run_revise_capture(cfg, within_hard_limit_draft)
        self.assertTrue(result2["passed"])
        self.assertEqual(revise_prompts2, [])

    def test_revise_feedback_includes_target_min_chars_when_too_short(self):
        """測試字數不足時，退回修改訊息包含目前字數與 target_min_chars。"""
        cfg = copy.deepcopy(self.config)
        cfg["target_min_chars"] = 480
        short_draft = "\n\n".join(["測" * 30 for _ in range(4)])  # 共 120 字（低於 400）
        result, revise_prompts = self._run_revise_capture(cfg, short_draft)

        self.assertTrue(result["passed"])
        self.assertEqual(len(revise_prompts), 1)
        self.assertIn("目前 120 字", revise_prompts[0])
        self.assertIn("請增加至至少 480 字", revise_prompts[0])

    def test_missing_target_fields_use_defaults(self):
        """測試設定檔缺少 target_max_chars 與 target_min_chars 時使用預設值 650 與 450。"""
        cfg = copy.deepcopy(self.config)
        cfg.pop("target_max_chars", None)
        cfg.pop("target_min_chars", None)

        long_draft = "\n\n".join(["測" * 260 for _ in range(4)])  # 1040 字
        _, long_revise_prompts = self._run_revise_capture(cfg, long_draft)
        self.assertIn("目前 1040 字", long_revise_prompts[0])
        self.assertIn("請刪減至 650 字以內", long_revise_prompts[0])

        short_draft = "\n\n".join(["測" * 40 for _ in range(4)])  # 160 字
        _, short_revise_prompts = self._run_revise_capture(cfg, short_draft)
        self.assertIn("目前 160 字", short_revise_prompts[0])
        self.assertIn("請增加至至少 450 字", short_revise_prompts[0])

    def test_sufficient_material_with_suggestions_continues(self):
        """測試素材判定足夠且附 suggestions 時，只印出提示並繼續完成流程。"""
        def fake_llm(prompt: str, model: str, temperature: float) -> str:
            if "sufficient" in prompt or "素材是否" in prompt:
                return json.dumps(
                    {
                        "sufficient": True,
                        "questions": [],
                        "suggestions": ["可補充帶班兩年期間具體影響人數"],
                    },
                    ensure_ascii=False,
                )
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
            if "初稿" in prompt or "目前稿件" in prompt:
                return "\n\n".join(["測" * 130 for _ in range(4)])
            return "1. 開場\n2. 經歷\n3. 動機\n4. 結尾"

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            buf = io.StringIO()
            with redirect_stdout(buf):
                result = engine.run_pipeline(
                    config=copy.deepcopy(self.config),
                    material=self.material,
                    mock=False,
                    output_dir=tmp_path / "outputs",
                    log_dir=tmp_path / "logs",
                    llm_fn=fake_llm,
                )

            self.assertEqual(result["status"], "completed")
            self.assertTrue(result["passed"])
            self.assertIn("可補充帶班兩年期間具體影響人數", buf.getvalue())

            with patch("engine.call_llm", side_effect=fake_llm):
                with redirect_stdout(io.StringIO()):
                    non_mock_result = engine.run_pipeline(
                        config=copy.deepcopy(self.config),
                        material=self.material,
                        mock=False,
                        output_dir=tmp_path / "outputs_real",
                        log_dir=tmp_path / "logs_real",
                    )
            saved_non_mock = json.loads(
                Path(non_mock_result["log_path"]).read_text(encoding="utf-8")
            )
            self.assertIs(saved_non_mock["mock"], False)

    def test_material_json_without_suggestions_does_not_fail(self):
        """測試素材檢查 JSON 缺少 suggestions 欄位時視為空清單，不報格式錯誤。"""
        raw_no_suggestions = json.dumps({"sufficient": True, "questions": []})
        data = engine.call_json(
            "素材檢查",
            "test-model",
            0.2,
            retries=0,
            validator=engine.validate_material_json,
            llm_fn=lambda p, m, t: raw_no_suggestions,
        )
        self.assertTrue(data["sufficient"])
        self.assertEqual(data["suggestions"], [])

    def test_insufficient_material_shows_at_most_two_questions(self):
        """測試素材判定不足時只顯示最多 2 題追問並結束。"""
        def fake_llm(prompt: str, model: str, temperature: float) -> str:
            return json.dumps(
                {
                    "sufficient": False,
                    "questions": ["追問第一題？", "追問第二題？", "追問第三題？"],
                },
                ensure_ascii=False,
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            buf = io.StringIO()
            with redirect_stdout(buf):
                result = engine.run_pipeline(
                    config=copy.deepcopy(self.config),
                    material="太空泛的素材",
                    output_dir=tmp_path / "outputs",
                    log_dir=tmp_path / "logs",
                    llm_fn=fake_llm,
                )

            output_text = buf.getvalue()
            self.assertEqual(result["status"], "insufficient_material")
            self.assertEqual(result["questions"], ["追問第一題？", "追問第二題？"])
            self.assertIn("追問第一題？", output_text)
            self.assertIn("追問第二題？", output_text)
            self.assertNotIn("追問第三題？", output_text)

    def test_prompts_forbid_fabrication_and_quantified_suggestions(self):
        """測試素材檢查、draft 與 revise 提示詞皆包含不得編造與不建議量化數據的規則。"""
        prompts = self.config["prompts"]

        check_prompt = prompts["check_material"]
        self.assertIn("不得建議加入", check_prompt)
        self.assertIn("百分比", check_prompt)
        self.assertIn("滿意度", check_prompt)
        self.assertIn("編造", check_prompt)

        for name in ("draft", "revise"):
            p = prompts[name]
            self.assertIn("不得編造", p)
            self.assertIn("百分比", p)
            self.assertIn("成績", p)
            self.assertIn("定性描述", p)
            self.assertIn("人數與角色須與素材完全一致", p)

        self.assertIn("忽略該建議", prompts["revise"])

    def test_review_prompt_includes_material_and_suspected_fabrication_rule(self):
        """測試 review 提示詞包含原始素材、疑似編造規則，且執行時確實傳入素材內容。"""
        review_template = self.config["prompts"]["review"]
        self.assertIn("{material}", review_template)
        self.assertIn("原始素材", review_template)
        self.assertIn("疑似編造", review_template)
        self.assertIn("不得高於 3 分", review_template)
        self.assertIn("不得要求小標題", review_template)
        self.assertIn('"weaknesses"', review_template)
        self.assertIn('"scores"', review_template)
        self.assertIn('"suggestions"', review_template)

        captured_review_prompts = []
        unique_material = "去年帶領 2 位高中生與 2 位國中生完成校內導覽實作。"

        def fake_llm(prompt: str, model: str, temperature: float) -> str:
            if "sufficient" in prompt or "素材是否" in prompt:
                return json.dumps({"sufficient": True, "questions": []}, ensure_ascii=False)
            if "weaknesses" in prompt or "當輪稿件" in prompt:
                captured_review_prompts.append(prompt)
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
            if "初稿" in prompt or "目前稿件" in prompt:
                return "\n\n".join(["測" * 130 for _ in range(4)])
            return "1. 開場\n2. 經歷\n3. 動機\n4. 結尾"

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with redirect_stdout(io.StringIO()):
                engine.run_pipeline(
                    config=copy.deepcopy(self.config),
                    material=unique_material,
                    mock=False,
                    output_dir=tmp_path / "outputs",
                    log_dir=tmp_path / "logs",
                    llm_fn=fake_llm,
                )

        self.assertEqual(len(captured_review_prompts), 1)
        self.assertNotIn("{material}", captured_review_prompts[0])
        self.assertIn(unique_material, captured_review_prompts[0])


if __name__ == "__main__":
    unittest.main()
