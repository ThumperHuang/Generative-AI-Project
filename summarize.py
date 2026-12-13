import argparse
import json
import sys
from pathlib import Path

from engine import REQUIRED_SCORE_KEYS, count_non_whitespace_chars

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def classify_source(data: dict) -> str:
    """依 log 頂層 mock 欄位判斷資料來源（真實、mock 或未標記）。"""
    mock_val = data.get("mock")
    if isinstance(mock_val, bool):
        return "mock" if mock_val else "真實"
    return "未標記"


def parse_log_record(log_path: Path) -> dict | None:
    """解析單一實驗紀錄 JSON（essay_*.json 或 baseline_*.json）並整理為統一格式。"""
    try:
        data = json.loads(log_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as err:
        print(f"警告：無法讀取紀錄檔 {log_path.name}（{err}），已略過。")
        return None

    name = log_path.name
    timestamp = str(data.get("timestamp") or log_path.stem)
    source = classify_source(data)

    if name.startswith("baseline_"):
        scores = data.get("scores") or {}
        draft = data.get("draft") or ""
        char_count = data.get("char_count")
        if char_count is None:
            char_count = count_non_whitespace_chars(draft)
        avg_score = data.get("average_score")
        if avg_score is None and scores:
            avg_score = round(sum(scores.values()) / len(scores), 2)
        return {
            "group": "對照",
            "source": source,
            "timestamp": timestamp,
            "rounds_count": 1,
            "average_score": float(avg_score or 0.0),
            "scores": {k: scores.get(k, 0) for k in REQUIRED_SCORE_KEYS},
            "hard_issues_count": len(data.get("hard_issues") or []),
            "char_count": int(char_count),
            "passed": bool(data.get("passed", False)),
            "round_scores": [],
        }

    if name.startswith("essay_"):
        rounds = data.get("rounds") or []
        if not rounds:
            return None
        last_round = rounds[-1]
        scores = last_round.get("scores") or {}
        draft = last_round.get("draft") or ""
        round_scores = [
            {
                "round": r.get("round", idx),
                "average_score": float(r.get("average_score", 0.0)),
                "hard_issues_count": len(r.get("hard_issues") or []),
            }
            for idx, r in enumerate(rounds)
        ]
        return {
            "group": "迴圈",
            "source": source,
            "timestamp": timestamp,
            "rounds_count": len(rounds),
            "average_score": float(last_round.get("average_score", 0.0)),
            "scores": {k: scores.get(k, 0) for k in REQUIRED_SCORE_KEYS},
            "hard_issues_count": len(last_round.get("hard_issues") or []),
            "char_count": count_non_whitespace_chars(draft),
            "passed": bool(data.get("passed", False)),
            "round_scores": round_scores,
        }

    return None


def filter_records(
    records: list[dict],
    include_mock: bool = False,
    include_unknown: bool = False,
) -> tuple[list[dict], int, int]:
    """依來源篩選實驗紀錄，預設僅保留真實（mock=false），並回傳排除筆數。"""
    kept = []
    excluded_mock = 0
    excluded_unknown = 0

    for record in records:
        source = record["source"]
        if source == "mock" and not include_mock:
            excluded_mock += 1
            continue
        if source == "未標記" and not include_unknown:
            excluded_unknown += 1
            continue
        kept.append(record)

    return kept, excluded_mock, excluded_unknown


def compute_group_stats(records: list[dict]) -> dict | None:
    """計算單一實驗分組（迴圈或對照）的各項平均值與通過率。"""
    if not records:
        return None
    count = len(records)
    pass_count = sum(1 for r in records if r["passed"])
    avg_scores = {
        key: round(sum(r["scores"][key] for r in records) / count, 2)
        for key in REQUIRED_SCORE_KEYS
    }
    return {
        "count": count,
        "pass_count": pass_count,
        "pass_rate": round(pass_count / count * 100, 1),
        "avg_rounds": round(sum(r["rounds_count"] for r in records) / count, 2),
        "avg_final_score": round(sum(r["average_score"] for r in records) / count, 2),
        "avg_scores": avg_scores,
        "avg_hard_issues": round(sum(r["hard_issues_count"] for r in records) / count, 2),
        "avg_chars": round(sum(r["char_count"] for r in records) / count, 1),
    }


def build_summary_markdown(
    records: list[dict],
    excluded_mock: int = 0,
    excluded_unknown: int = 0,
) -> str:
    """產生完整實驗比較報告 Markdown 內容，開頭標明被排除的資料筆數。"""
    lines = [
        "# 實驗結果彙整報告",
        "",
        "## 說明",
        "",
        f"- 本報告預設僅統計真實 API 紀錄（`mock: false`）。",
        f"- 已排除 mock 紀錄 {excluded_mock} 筆、未標記舊紀錄 {excluded_unknown} 筆。",
        "",
        "## 1. 每次實驗明細",
        "",
        "| 類型 | 來源 | 時間 | 輪數 | 最終平均分數 | 具體性 | 真誠度 | 結構 | 語氣格式 | 硬規則問題數 | 字數 | 是否通過 |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]

    for r in records:
        pass_label = "通過" if r["passed"] else "未通過"
        s = r["scores"]
        lines.append(
            f"| {r['group']} | {r['source']} | {r['timestamp']} | {r['rounds_count']} | "
            f"{r['average_score']:.2f} | {s['specificity']} | {s['sincerity']} | "
            f"{s['structure']} | {s['tone']} | {r['hard_issues_count']} | "
            f"{r['char_count']} | {pass_label} |"
        )

    lines.extend(["", "## 2. 分組平均比較（迴圈組 vs 對照組）", ""])
    lines.extend(
        [
            "| 分組 | 實驗次數 | 通過次數 | 通過率 | 平均輪數 | 平均最終分數 | 具體性 | 真誠度 | 結構 | 語氣格式 | 平均硬規則問題數 | 平均字數 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )

    loop_records = [r for r in records if r["group"] == "迴圈"]
    base_records = [r for r in records if r["group"] == "對照"]

    for label, group_recs in (("迴圈組", loop_records), ("對照組", base_records)):
        stats = compute_group_stats(group_recs)
        if stats is None:
            lines.append(f"| {label} | 0 | - | - | - | - | - | - | - | - | - | - |")
        else:
            s = stats["avg_scores"]
            lines.append(
                f"| {label} | {stats['count']} | {stats['pass_count']} | {stats['pass_rate']:.1f}% | "
                f"{stats['avg_rounds']:.2f} | {stats['avg_final_score']:.2f} | "
                f"{s['specificity']:.2f} | {s['sincerity']:.2f} | {s['structure']:.2f} | "
                f"{s['tone']:.2f} | {stats['avg_hard_issues']:.2f} | {stats['avg_chars']:.1f} |"
            )

    lines.extend(["", "## 3. 迴圈組每輪分數變化", ""])
    if not loop_records:
        lines.append("目前沒有迴圈組實驗紀錄。")
    else:
        for r in loop_records:
            trajectory = " → ".join(
                f"第 {item['round']} 輪：{item['average_score']:.2f}（硬規則問題 {item['hard_issues_count']} 項）"
                for item in r["round_scores"]
            )
            status = "通過" if r["passed"] else "未通過"
            lines.append(f"- **{r['timestamp']}**（{r['source']}、{status}）：{trajectory}")

    lines.append("")
    return "\n".join(lines)


def print_terminal_summary(records: list[dict]) -> None:
    """在終端機印出精簡的實驗結果對照表與分組平均。"""
    print("=== 實驗結果簡表 ===")
    print(
        f"{'類型':<6} {'來源':<8} {'時間':<17} {'輪數':>4} {'平均分數':>8} {'硬規則':>6} {'字數':>6} {'結果':<6}"
    )
    print("-" * 72)
    for r in records:
        pass_label = "通過" if r["passed"] else "未通過"
        print(
            f"{r['group']:<6} {r['source']:<8} {r['timestamp']:<17} {r['rounds_count']:>4} "
            f"{r['average_score']:>8.2f} {r['hard_issues_count']:>6} "
            f"{r['char_count']:>6} {pass_label:<6}"
        )

    print("\n=== 分組平均 ===")
    for label, group_recs in (
        ("迴圈組", [r for r in records if r["group"] == "迴圈"]),
        ("對照組", [r for r in records if r["group"] == "對照"]),
    ):
        stats = compute_group_stats(group_recs)
        if stats is None:
            print(f"{label}：無資料")
        else:
            print(
                f"{label}：共 {stats['count']} 筆，通過率 {stats['pass_rate']:.1f}%，"
                f"平均輪數 {stats['avg_rounds']:.2f}，平均最終分數 {stats['avg_final_score']:.2f}，"
                f"平均字數 {stats['avg_chars']:.1f}"
            )


def summarize_logs(
    log_dir: Path = Path("logs"),
    output_path: Path = Path("outputs/summary.md"),
    include_mock: bool = False,
    include_unknown: bool = False,
) -> dict | None:
    """讀取 logs 資料夾內的實驗紀錄、依來源篩選並產生 summary.md，無資料時印出中文提示。"""
    if not log_dir.exists():
        print("提示：logs 資料夾目前沒有任何實驗紀錄，無法產生彙整報告。")
        return None

    log_files = sorted(
        list(log_dir.glob("essay_*.json")) + list(log_dir.glob("baseline_*.json")),
        key=lambda p: p.name,
    )
    all_records = []
    for path in log_files:
        parsed = parse_log_record(path)
        if parsed is not None:
            all_records.append(parsed)

    if not all_records:
        print("提示：logs 資料夾中沒有可用的 essay_*.json 或 baseline_*.json 紀錄。")
        return None

    records, excluded_mock, excluded_unknown = filter_records(
        all_records,
        include_mock=include_mock,
        include_unknown=include_unknown,
    )
    print(f"已排除 mock 紀錄 {excluded_mock} 筆、未標記舊紀錄 {excluded_unknown} 筆")

    if not records:
        print("提示：過濾後沒有任何符合條件的實驗紀錄，無法產生彙整報告。")
        return None

    records.sort(key=lambda r: (r["timestamp"], r["group"]))
    markdown = build_summary_markdown(
        records,
        excluded_mock=excluded_mock,
        excluded_unknown=excluded_unknown,
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(markdown, encoding="utf-8")

    print_terminal_summary(records)
    print(f"\n已輸出實驗彙整報告至：{output_path}")
    return {
        "records": records,
        "excluded_mock": excluded_mock,
        "excluded_unknown": excluded_unknown,
        "output_path": str(output_path),
        "markdown": markdown,
    }


def main() -> None:
    """解析命令列參數並執行實驗結果彙整。"""
    parser = argparse.ArgumentParser(description="彙整修稿引擎與對照組實驗結果")
    parser.add_argument("--log-dir", default="logs", help="實驗紀錄資料夾路徑（預設 logs）")
    parser.add_argument(
        "--output", default="outputs/summary.md", help="輸出 Markdown 路徑（預設 outputs/summary.md）"
    )
    parser.add_argument(
        "--include-mock", action="store_true", help="納入 mock 為 true 的模擬紀錄"
    )
    parser.add_argument(
        "--include-unknown", action="store_true", help="納入沒有 mock 欄位的未標記舊紀錄"
    )
    args = parser.parse_args()

    summarize_logs(
        log_dir=Path(args.log_dir),
        output_path=Path(args.output),
        include_mock=args.include_mock,
        include_unknown=args.include_unknown,
    )


if __name__ == "__main__":
    main()
