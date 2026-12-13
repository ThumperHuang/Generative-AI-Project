import argparse
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import yaml
from groq import Groq, RateLimitError

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

REQUIRED_SCORE_KEYS = ("specificity", "sincerity", "structure", "tone")


class EngineError(Exception):
    """可由呼叫端攔截的引擎設定或執行錯誤。"""


def clean_llm_output(text: str) -> str:
    """移除 LLM 回傳中的 <think>...</think> 思考區塊並清理前後空白。"""
    cleaned = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL)
    return cleaned.strip()


def call_llm(prompt: str, model: str, temperature: float) -> str:
    """呼叫 Groq LLM 取得回覆文字，遇到 429 則重試最多 3 次。"""
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key or not api_key.strip():
        raise EngineError(
            "錯誤：找不到環境變數 GROQ_API_KEY，請先設定 Groq API 金鑰後再執行。"
        )

    client = Groq(api_key=api_key)
    max_retries = 3
    wait_seconds = 5

    for attempt in range(max_retries + 1):
        try:
            response = client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": prompt}],
                temperature=temperature,
            )
            content = response.choices[0].message.content or ""
            return clean_llm_output(content)
        except RateLimitError as err:
            if attempt < max_retries:
                print(
                    f"提示：遇到 Groq API 速率限制（429），等待 {wait_seconds} 秒後進行第 {attempt + 1} 次重試..."
                )
                time.sleep(wait_seconds)
            else:
                raise RuntimeError("Groq API 速率限制（429）重試次數已達上限。") from err


def call_json(
    prompt: str,
    model: str,
    temperature: float,
    retries: int = 2,
    validator=None,
    llm_fn=None,
) -> dict:
    """呼叫 LLM、移除思考區塊後擷取第一個 '{' 到最後一個 '}' 解析為 JSON，失敗時最多重試 retries 次。"""
    invoke = llm_fn or call_llm
    last_error = None

    for attempt in range(retries + 1):
        raw_text = invoke(prompt, model, temperature)
        cleaned_text = clean_llm_output(raw_text)
        start = cleaned_text.find("{")
        end = cleaned_text.rfind("}")

        if start != -1 and end != -1 and end > start:
            json_text = cleaned_text[start : end + 1]
            try:
                data = json.loads(json_text)
                if validator is not None:
                    validator(data)
                return data
            except (json.JSONDecodeError, ValueError) as err:
                last_error = err
        else:
            last_error = ValueError("回覆中找不到有效的 JSON 大括號區塊")

        if attempt < retries:
            print(f"提示：JSON 格式或內容驗證失敗，準備進行第 {attempt + 1} 次重試...")

    raise ValueError(f"LLM 回傳的 JSON 解析失敗（已重試 {retries} 次）：{last_error}")


def validate_material_json(data: dict) -> None:
    """檢查素材檢查回傳的 JSON 是否包含必要欄位，suggestions 缺少時補為空清單。"""
    if not isinstance(data, dict):
        raise ValueError("素材檢查回傳必須為 JSON 物件")
    if "sufficient" not in data or not isinstance(data["sufficient"], bool):
        raise ValueError("缺少布林欄位 sufficient")
    if "questions" not in data or not isinstance(data["questions"], list):
        raise ValueError("缺少清單欄位 questions")
    if "suggestions" not in data or data["suggestions"] is None:
        data["suggestions"] = []
    elif not isinstance(data["suggestions"], list):
        raise ValueError("欄位 suggestions 必須為清單")


def validate_review_json(data: dict) -> None:
    """檢查審稿 JSON 的必要欄位與各項 1 到 5 整數分數。"""
    if not isinstance(data, dict):
        raise ValueError("審稿回傳必須為 JSON 物件")

    for field in ("weaknesses", "suggestions"):
        if field not in data or not isinstance(data[field], list):
            raise ValueError(f"審稿 JSON 缺少清單欄位：{field}")

    scores = data.get("scores")
    if not isinstance(scores, dict):
        raise ValueError("審稿 JSON 缺少 scores 物件")

    for key in REQUIRED_SCORE_KEYS:
        if key not in scores:
            raise ValueError(f"審稿分數缺少欄位：{key}")
        val = scores[key]
        if isinstance(val, bool) or not isinstance(val, int) or not (1 <= val <= 5):
            raise ValueError(f"審稿分數 {key} 必須為 1 到 5 的整數，目前為：{val}")


def hard_check(draft: str, rules: dict) -> list[str]:
    """檢查稿件是否符合硬規則（字數、段落數、必要關鍵字），回傳問題清單。"""
    text = draft or ""
    issues = []

    char_count = count_non_whitespace_chars(text)
    min_chars = rules.get("min_chars")
    max_chars = rules.get("max_chars")

    if min_chars is not None and char_count < min_chars:
        issues.append(f"字數過少：目前 {char_count} 字，最少需要 {min_chars} 字。")
    if max_chars is not None and char_count > max_chars:
        issues.append(f"字數過多：目前 {char_count} 字，最多不可超過 {max_chars} 字。")

    stripped = text.strip()
    paragraphs = (
        [p.strip() for p in re.split(r"\r?\n\s*\r?\n", stripped) if p.strip()]
        if stripped
        else []
    )
    min_paragraphs = rules.get("min_paragraphs")
    if min_paragraphs is not None and len(paragraphs) < min_paragraphs:
        issues.append(f"段落數不足：目前 {len(paragraphs)} 段，最少需要 {min_paragraphs} 段。")

    for keyword in rules.get("required_keywords") or []:
        if keyword and keyword not in text:
            issues.append(f"缺少必要關鍵字：「{keyword}」。")

    return issues


def validate_models(config: dict) -> None:
    """啟動檢查：確認設定檔中的 draft_model 與 review_model 已填入真實模型名稱。"""
    for key in ("draft_model", "review_model"):
        model_name = config.get(key)
        if (
            not isinstance(model_name, str)
            or not model_name.strip()
            or "【" in model_name
            or "在這裡填" in model_name
        ):
            raise EngineError("請先在 essay.yaml 填入真實的 Groq 模型名稱")


def create_mock_llm():
    """建立獨立的 Mock LLM 呼叫函式，不呼叫外部 API，依輪次模擬審稿分數 3.0、3.5、4.2（4.25）與後續輪次。"""
    state = {"review_round": 0}

    mock_essay = (
        "大三下學期接下智慧校園導覽專題隊長時，團隊在整合室內定位資料與使用者介面時遇到嚴重卡關。"
        "當時距離校內期中發表只剩兩週，原本負責前端的地圖元件頻繁閃退，導致測試進度停滯不前。\n\n"
        "面對這個瓶頸，我先花三個晚上逐一重現錯誤紀錄，將問題拆解為座標轉換延遲與非同步狀態衝突兩部分。"
        "接著我主動約組員在實驗室進行兩小時的程式碼配對重構，把資料快取邏輯獨立出來並補齊單元測試，"
        "成功讓定位畫面在實機測試時穩定維持每秒三十幀的流暢度，順利完成期中展示。\n\n"
        "這次從混亂中拆解問題並帶領團隊排除障礙的經驗，讓我深刻體會到理論知識必須結合嚴謹的工程實踐，"
        "才能真正解決使用者面臨的痛點。也因此我希望能進入貴所人機互動與系統設計實驗室深造，"
        "將過去累積的除錯能力與跨組溝通經驗，延伸到更具挑戰性的真實場域系統開發。\n\n"
        "回顧這段歷程，我學到的不只是技術上的突破，更是在壓力下冷靜分析、與夥伴共同承擔責任的態度。"
        "未來若有機會加入貴所團隊，我期待能以踏實的實作精神投入研究，持續把每一個構想打磨成可靠且有溫度的作品。"
    )

    mock_reviews = [
        {
            "weaknesses": [
                "開頭背景交代過於簡略（引用原文：「當時距離校內期中發表只剩兩週」），建議補充團隊人數與分工情況。",
                "技術細節可再具體（引用原文：「將問題拆解為座標轉換延遲與非同步狀態衝突兩部分」），可說明採用的驗證指標。",
                "動機連結略顯平淡（引用原文：「希望能進入貴所人機互動與系統設計實驗室深造」），建議呼應具體研究方向。",
            ],
            "scores": {"specificity": 3, "sincerity": 3, "structure": 3, "tone": 3},
            "suggestions": ["補充團隊規模與具體數據對比", "強化申請動機與實驗室研究主題的連結"],
        },
        {
            "weaknesses": [
                "解決方案篇幅仍可加強（引用原文：「把資料快取邏輯獨立出來並補齊單元測試」），建議說明測試覆蓋情況。",
                "轉折語氣略為急促（引用原文：「也因此我希望能進入貴所」），可增加反思過渡句。",
                "結尾對未來規劃著墨較少（引用原文：「持續把每一個構想打磨成可靠且有溫度的作品」），建議補充具體目標。",
            ],
            "scores": {"specificity": 3, "sincerity": 4, "structure": 3, "tone": 4},
            "suggestions": ["增加測試前後效能數據比較", "讓結尾與開場形成更明確的呼應"],
        },
        {
            "weaknesses": [
                "第三段句型偏長（引用原文：「將過去累積的除錯能力與跨組溝通經驗，延伸到更具挑戰性的真實場域系統開發」），可適度斷句。",
                "個別段落仍有精簡空間（引用原文：「成功讓定位畫面在實機測試時穩定維持每秒三十幀的流暢度」），可微調節奏。",
                "結尾用語略為保守（引用原文：「未來若有機會加入貴所團隊」），可展現更積極的投入企圖。",
            ],
            "scores": {"specificity": 4, "sincerity": 4, "structure": 4, "tone": 5},
            "suggestions": ["微調長句斷句以提升閱讀流暢度"],
        },
        {
            "weaknesses": [
                "部分描述仍偏概述（引用原文：「理論知識必須結合嚴謹的工程實踐」），可舉具體課程例子。",
                "對研究方法之期待可再細化（引用原文：「投入研究，持續把每一個構想打磨」），建議提及預計修習領域。",
                "開場懸疑感稍弱（引用原文：「遇到嚴重卡關」），可改寫為更生動的場景描寫。",
            ],
            "scores": {"specificity": 4, "sincerity": 4, "structure": 5, "tone": 5},
            "suggestions": ["加入具體研究方法或課程名稱以提升針對性"],
        },
    ]

    def mock_call(prompt: str, model: str, temperature: float) -> str:
        """依提示詞特徵回傳對應階段的模擬回應。"""
        if "sufficient" in prompt or "素材是否" in prompt:
            return json.dumps({"sufficient": True, "questions": []}, ensure_ascii=False)
        if "目前稿件" in prompt or "需要修正的問題" in prompt:
            return mock_essay
        if "weaknesses" in prompt or "當輪稿件" in prompt:
            idx = min(state["review_round"], len(mock_reviews) - 1)
            state["review_round"] += 1
            return json.dumps(mock_reviews[idx], ensure_ascii=False)
        if "初稿" in prompt:
            return mock_essay
        return (
            "1. 開場：大三下學期接任專題隊長，面對期中發表前兩週前端閃退危機。\n"
            "2. 經歷：花三晚拆解定位座標延遲與非同步衝突，與組員配對重構並建立測試。\n"
            "3. 動機：體會工程實踐的重要性，申請人機互動與系統設計實驗室。\n"
            "4. 結尾：總結冷靜分析與團隊協作態度，展望未來研究投入。"
        )

    return mock_call


def format_prompt(template: str, **kwargs) -> str:
    """安全替換提示詞中的指定變數，避免 JSON 範例大括號造成 format 例外。"""
    result = template
    for key, value in kwargs.items():
        result = result.replace(f"{{{key}}}", str(value))
    return result


def count_non_whitespace_chars(text: str) -> int:
    """計算去除所有空白字元後的字數。"""
    return len(re.sub(r"\s+", "", text or ""))


def build_feedback_text(
    hard_issues: list[str],
    review_data: dict,
    draft: str = "",
    target_min_chars: int = 450,
    target_max_chars: int = 650,
) -> str:
    """組合硬規則問題、字數目標提示、審稿缺點與修改建議，作為退回修改的依據。"""
    sections = []
    if hard_issues:
        hard_lines = [f"- {item}" for item in hard_issues]
        char_count = count_non_whitespace_chars(draft)
        if any("字數過多" in item for item in hard_issues):
            hard_lines.append(
                f"- 字數調整目標：目前 {char_count} 字，請刪減至 {target_max_chars} 字以內。"
            )
        if any("字數過少" in item for item in hard_issues):
            hard_lines.append(
                f"- 字數調整目標：目前 {char_count} 字，請增加至至少 {target_min_chars} 字。"
            )
        sections.append("【硬規則問題】\n" + "\n".join(hard_lines))
    else:
        sections.append("【硬規則問題】\n- 無")

    weaknesses = review_data.get("weaknesses", [])
    sections.append("【審稿缺點】\n" + "\n".join(f"- {item}" for item in weaknesses))

    suggestions = review_data.get("suggestions", [])
    sections.append("【修改建議】\n" + "\n".join(f"- {item}" for item in suggestions))
    return "\n\n".join(sections)


def save_results(
    task_name: str,
    final_draft: str,
    log_data: dict,
    output_dir: Path = Path("outputs"),
    log_dir: Path = Path("logs"),
) -> tuple[Path, Path]:
    """將最終稿件與完整每輪審稿紀錄寫入 outputs 與 logs 資料夾。"""
    output_dir.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)

    timestamp = log_data["timestamp"]
    output_path = output_dir / f"{task_name}_{timestamp}.md"
    log_path = log_dir / f"{task_name}_{timestamp}.json"

    output_path.write_text(final_draft, encoding="utf-8")
    log_path.write_text(
        json.dumps(log_data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return output_path, log_path


def run_pipeline(
    config: dict,
    material: str,
    mock: bool = False,
    output_dir: Path = Path("outputs"),
    log_dir: Path = Path("logs"),
    llm_fn=None,
    progress_fn=None,
    save: bool = True,
) -> dict:
    """執行完整「素材檢查 → 規劃 → 擬稿 → 硬規則檢查 → AI 審稿 → 判斷 → 退回修改 → 輸出」流程。"""
    validate_models(config)

    def report(event: str, info: dict, message: str) -> None:
        if progress_fn is not None:
            progress_fn(event, info)
        else:
            print(message)

    active_llm = llm_fn or (create_mock_llm() if mock else call_llm)
    task_name = config["task_name"]
    draft_model = config["draft_model"]
    review_model = config["review_model"]
    pass_threshold = float(config["pass_threshold"])
    max_rounds = int(config["max_rounds"])
    hard_rules = config["hard_rules"]
    prompts = config["prompts"]
    raw_target_max = config.get("target_max_chars")
    target_max_chars = 650 if raw_target_max is None else int(raw_target_max)
    raw_target_min = config.get("target_min_chars")
    target_min_chars = 450 if raw_target_min is None else int(raw_target_min)

    report("material_check", {"stage": 1}, "[1/5] 正在檢查素材具體性...")
    material_check = call_json(
        format_prompt(prompts["check_material"], material=material),
        model=review_model,
        temperature=0.2,
        validator=validate_material_json,
        llm_fn=active_llm,
    )
    if not material_check["sufficient"]:
        questions = material_check["questions"][:2]
        report(
            "insufficient_material",
            {"questions": questions},
            "素材尚不夠具體，請先補充以下問題後再重新執行：\n"
            + "\n".join(f"{idx}. {q}" for idx, q in enumerate(questions, start=1)),
        )
        return {"status": "insufficient_material", "questions": questions}

    material_suggestions = material_check.get("suggestions") or []
    if material_suggestions:
        report(
            "material_suggestions",
            {"suggestions": material_suggestions},
            "素材已足夠，以下補充建議供參考（不影響繼續執行）：\n"
            + "\n".join(
                f"{idx}. {suggestion}"
                for idx, suggestion in enumerate(material_suggestions, start=1)
            ),
        )

    report("planning", {"stage": 2}, "[2/5] 正在規劃文章大綱...")
    outline = active_llm(
        format_prompt(prompts["plan"], material=material),
        model=draft_model,
        temperature=0.7,
    )

    report("drafting", {"stage": 3, "round": 0}, "[3/5] 正在撰寫第 0 輪初稿...")
    draft = active_llm(
        format_prompt(prompts["draft"], outline=outline, material=material),
        model=draft_model,
        temperature=0.7,
    )

    rounds_log = []
    passed = False
    fail_reason = ""

    for round_idx in range(max_rounds + 1):
        report(
            "reviewing",
            {"stage": 4, "round": round_idx},
            f"[4/5] 正在進行第 {round_idx} 輪硬規則檢查與獨立 AI 審稿...",
        )
        hard_issues = hard_check(draft, hard_rules)

        review_prompt = format_prompt(
            prompts["review"], outline=outline, material=material, draft=draft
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

        rounds_log.append(
            {
                "round": round_idx,
                "scores": scores,
                "average_score": avg_score,
                "weaknesses": review_data["weaknesses"],
                "suggestions": review_data["suggestions"],
                "hard_issues": hard_issues,
                "draft": draft,
            }
        )

        report(
            "review_result",
            {
                "round": round_idx,
                "average_score": avg_score,
                "pass_threshold": pass_threshold,
                "hard_issues": hard_issues,
            },
            f"第 {round_idx} 輪結果：平均分數 {avg_score}（門檻 {pass_threshold}），硬規則問題 {len(hard_issues)} 項。",
        )

        if avg_score >= pass_threshold and not hard_issues:
            passed = True
            report(
                "round_passed",
                {"round": round_idx},
                f"第 {round_idx} 輪已通過所有標準，結束修改迴圈。",
            )
            break

        if round_idx < max_rounds:
            report(
                "revision",
                {"round": round_idx, "next_round": round_idx + 1},
                f"未通過標準，正在進行第 {round_idx + 1} 次退回修改...",
            )
            feedback = build_feedback_text(
                hard_issues,
                review_data,
                draft=draft,
                target_min_chars=target_min_chars,
                target_max_chars=target_max_chars,
            )
            draft = active_llm(
                format_prompt(
                    prompts["revise"], outline=outline, draft=draft, feedback=feedback
                ),
                model=draft_model,
                temperature=0.7,
            )
        else:
            reasons = []
            if avg_score < pass_threshold:
                reasons.append(f"平均分數 {avg_score} 未達門檻 {pass_threshold}")
            if hard_issues:
                reasons.append(f"硬規則仍有 {len(hard_issues)} 項未通過")
            fail_reason = f"已達最大修改次數（{max_rounds} 次），仍未通過：{' 且 '.join(reasons)}。"
            report("pipeline_failed", {"fail_reason": fail_reason}, fail_reason)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_data = {
        "task_name": task_name,
        "timestamp": timestamp,
        "mock": bool(mock),
        "draft_model": draft_model,
        "review_model": review_model,
        "pass_threshold": pass_threshold,
        "max_rounds": max_rounds,
        "passed": passed,
        "fail_reason": fail_reason,
        "outline": outline,
        "rounds": rounds_log,
    }

    result = {
        "status": "completed",
        "passed": passed,
        "fail_reason": fail_reason,
        "log_data": log_data,
    }
    if save:
        output_path, log_path = save_results(
            task_name=task_name,
            final_draft=draft,
            log_data=log_data,
            output_dir=output_dir,
            log_dir=log_dir,
        )
        report(
            "saving",
            {
                "stage": 5,
                "output_path": str(output_path),
                "log_path": str(log_path),
            },
            f"[5/5] 已輸出最終稿件至：{output_path}\n"
            f"[5/5] 已輸出審稿紀錄至：{log_path}",
        )
        result["output_path"] = str(output_path)
        result["log_path"] = str(log_path)
    else:
        report("completed", {"stage": 5, "saved": False}, "[5/5] 流程完成，未儲存檔案。")

    return result


def main() -> None:
    """解析命令列參數並啟動修稿引擎。"""
    parser = argparse.ArgumentParser(description="修稿小助手通用迴圈引擎")
    parser.add_argument("--config", required=True, help="YAML 設定檔路徑")
    parser.add_argument("--input", required=True, help="使用者素材文字檔路徑")
    parser.add_argument("--mock", action="store_true", help="啟用 Mock 模式（不呼叫 API）")
    args = parser.parse_args()

    config_path = Path(args.config)
    input_path = Path(args.input)

    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    material = input_path.read_text(encoding="utf-8")

    try:
        run_pipeline(config=config, material=material, mock=args.mock)
    except EngineError as err:
        print(err)
        sys.exit(1)


if __name__ == "__main__":
    main()
