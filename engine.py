import json
import os
import re
import sys
import time

from groq import Groq, RateLimitError

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def call_llm(prompt: str, model: str, temperature: float) -> str:
    """呼叫 Groq LLM 取得回覆文字，缺少金鑰時結束程式，遇到 429 則重試最多 3 次。"""
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key or not api_key.strip():
        print("錯誤：找不到環境變數 GROQ_API_KEY，請先設定 Groq API 金鑰後再執行。")
        sys.exit(1)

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
            return response.choices[0].message.content or ""
        except RateLimitError as err:
            if attempt < max_retries:
                print(
                    f"提示：遇到 Groq API 速率限制（429），等待 {wait_seconds} 秒後進行第 {attempt + 1} 次重試..."
                )
                time.sleep(wait_seconds)
            else:
                raise RuntimeError("Groq API 速率限制（429）重試次數已達上限。") from err


def call_json(prompt: str, model: str, temperature: float, retries: int = 2) -> dict:
    """呼叫 LLM 並擷取第一個 '{' 到最後一個 '}' 解析為 JSON，失敗時最多重試 retries 次。"""
    last_error = None
    for attempt in range(retries + 1):
        raw_text = call_llm(prompt, model, temperature)
        start = raw_text.find("{")
        end = raw_text.rfind("}")
        if start != -1 and end != -1 and end > start:
            json_text = raw_text[start : end + 1]
            try:
                return json.loads(json_text)
            except json.JSONDecodeError as err:
                last_error = err
        else:
            last_error = ValueError("回覆中找不到有效的 JSON 大括號區塊")

        if attempt < retries:
            print(f"提示：JSON 解析失敗，準備進行第 {attempt + 1} 次重試...")

    raise ValueError(f"LLM 回傳的 JSON 解析失敗（已重試 {retries} 次）：{last_error}")


def hard_check(draft: str, rules: dict) -> list[str]:
    """檢查稿件是否符合硬規則（字數、段落數、必要關鍵字），回傳問題清單。"""
    text = draft or ""
    issues = []

    char_count = len(re.sub(r"\s+", "", text))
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
