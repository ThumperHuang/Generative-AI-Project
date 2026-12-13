import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import yaml

from engine import (
    call_json,
    call_llm,
    count_non_whitespace_chars,
    format_prompt,
    hard_check,
    save_results,
    validate_models,
    validate_review_json,
)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def create_mock_baseline_llm():
    """建立對照組專用的 Mock LLM 函式，不呼叫外部 API，固定回傳模擬初稿與 3.0 分審稿結果。"""
    mock_draft = (
        "在大學期間參與社團與課程專題的過程中，我學會了如何面對團隊合作中的溝通挑戰。"
        "每當遇到進度落後或意見分歧時，我會先傾聽大家想法，再把工作拆成較小的步驟逐一推進。\n\n"
        "舉例來說，過去在協助學弟妹準備課程實作與活動籌備時，我曾花時間整理常見問題並主動追蹤進度，"
        "讓原本容易混亂的流程變得比較有條理。透過反覆練習與調整，我也累積了不少實務經驗。\n\n"
        "這些經歷讓我更了解自己的興趣所在，也希望未來有機會進入貴系或貴團隊繼續深造，"
        "把過往累積的熱忱與基礎能力應用在更具挑戰性的學習任務中。\n\n"
        "總而言之，我期許自己能保持積極學習的態度，踏實完成每一項目標，為團隊帶來正向貢獻。"
    )

    mock_review = {
        "weaknesses": [
            "缺乏具體時間與量化成果（引用原文：「曾花時間整理常見問題並主動追蹤進度」），內容偏概括。",
            "未交代明確事件衝突與解決細節（引用原文：「讓原本容易混亂的流程變得比較有條理」），說服力不足。",
            "結尾較為制式（引用原文：「保持積極學習的態度，踏實完成每一項目標」），缺少個人特色與具體研究連結。",
        ],
        "scores": {"specificity": 3, "sincerity": 3, "structure": 3, "tone": 3},
        "suggestions": ["補充具體時間點與數據成果", "具體說明申請對象與未來學習計畫"],
    }

    def mock_call(prompt: str, model: str, temperature: float) -> str:
        """依提示詞判斷為獨立審稿或單次直寫，回傳對應模擬內容。"""
        if "weaknesses" in prompt or "當輪稿件" in prompt:
            return json.dumps(mock_review, ensure_ascii=False)
        return mock_draft

    return mock_call


def run_baseline(
    config: dict,
    material: str,
    mock: bool = False,
    output_dir: Path = Path("outputs"),
    log_dir: Path = Path("logs"),
    llm_fn=None,
) -> dict:
    """執行對照組單次直接擬稿，並進行硬規則檢查與獨立 AI 審稿後輸出結果。"""
    validate_models(config)

    active_llm = llm_fn or (create_mock_baseline_llm() if mock else call_llm)
    draft_model = config["draft_model"]
    review_model = config["review_model"]
    pass_threshold = float(config["pass_threshold"])
    hard_rules = config["hard_rules"]
    prompts = config["prompts"]

    print("[1/3] 正在執行對照組單次直接擬稿（不規劃、不修改）...")
    simple_prompt = (
        "請一律使用繁體中文，根據以下素材直接寫一篇文章。\n"
        "請只輸出文章正文。\n\n"
        f"素材：\n{material}"
    )
    draft = active_llm(simple_prompt, model=draft_model, temperature=0.7)

    print("[2/3] 正在進行硬規則檢查與獨立 AI 審稿...")
    hard_issues = hard_check(draft, hard_rules)
    char_count = count_non_whitespace_chars(draft)

    outline_placeholder = f"（無大綱，以下為原始素材）\n{material}"
    review_prompt = format_prompt(
        prompts["review"], outline=outline_placeholder, material=material, draft=draft
    )
    review_data = call_json(
        review_prompt,
        model=review_model,
        temperature=0.2,
        validator=validate_review_json,
        llm_fn=active_llm,
    )

    scores = review_data["scores"]
    avg_score = round(sum(scores.values()) / len(scores), 2)
    passed = avg_score >= pass_threshold and not hard_issues

    fail_reason = ""
    if not passed:
        reasons = []
        if avg_score < pass_threshold:
            reasons.append(f"平均分數 {avg_score} 未達門檻 {pass_threshold}")
        if hard_issues:
            reasons.append(f"硬規則有 {len(hard_issues)} 項未通過")
        fail_reason = f"對照組未通過：{' 且 '.join(reasons)}。"

    print(
        f"對照組結果：字數 {char_count} 字，平均分數 {avg_score}（門檻 {pass_threshold}），"
        f"硬規則問題 {len(hard_issues)} 項，是否通過：{'通過' if passed else '未通過'}。"
    )

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_data = {
        "task_name": "baseline",
        "source_task": config["task_name"],
        "timestamp": timestamp,
        "mock": bool(mock),
        "draft_model": draft_model,
        "review_model": review_model,
        "pass_threshold": pass_threshold,
        "passed": passed,
        "fail_reason": fail_reason,
        "average_score": avg_score,
        "scores": scores,
        "weaknesses": review_data["weaknesses"],
        "suggestions": review_data["suggestions"],
        "hard_issues": hard_issues,
        "char_count": char_count,
        "draft": draft,
    }

    output_path, log_path = save_results(
        task_name="baseline",
        final_draft=draft,
        log_data=log_data,
        output_dir=output_dir,
        log_dir=log_dir,
    )
    print(f"[3/3] 已輸出對照組稿件至：{output_path}")
    print(f"[3/3] 已輸出對照組紀錄至：{log_path}")

    return {
        "status": "completed",
        "passed": passed,
        "fail_reason": fail_reason,
        "output_path": str(output_path),
        "log_path": str(log_path),
        "log_data": log_data,
    }


def main() -> None:
    """解析命令列參數並啟動對照組流程。"""
    parser = argparse.ArgumentParser(description="修稿小助手對照組（單次直寫）")
    parser.add_argument("--config", required=True, help="YAML 設定檔路徑")
    parser.add_argument("--input", required=True, help="使用者素材文字檔路徑")
    parser.add_argument("--mock", action="store_true", help="啟用 Mock 模式（不呼叫 API）")
    args = parser.parse_args()

    config = yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
    material = Path(args.input).read_text(encoding="utf-8")

    run_baseline(config=config, material=material, mock=args.mock)


if __name__ == "__main__":
    main()
