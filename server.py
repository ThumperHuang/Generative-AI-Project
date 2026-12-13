import logging
import threading
from pathlib import Path

import uvicorn
import yaml
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, StrictBool

import engine


BASE_DIR = Path(__file__).resolve().parent
CONFIG_DIR = BASE_DIR / "configs"
INDEX_PATH = BASE_DIR / "web" / "index.html"
RUN_LOCK = threading.Lock()

app = FastAPI()


class RunRequest(BaseModel):
    config: str
    material: str
    mock: StrictBool


def _config_names() -> list[str]:
    config_dir = CONFIG_DIR.resolve()
    return sorted(
        path.name
        for path in CONFIG_DIR.glob("*.yaml")
        if path.is_file() and path.resolve().parent == config_dir
    )


@app.get("/")
def index() -> FileResponse:
    return FileResponse(INDEX_PATH, media_type="text/html; charset=utf-8")


@app.get("/api/configs")
def list_configs() -> list[str]:
    return _config_names()


def _format_result(result: dict, events: list[dict]) -> dict:
    if result["status"] == "insufficient_material":
        return {
            "status": "insufficient_material",
            "questions": result.get("questions", []),
            "events": events,
        }

    log_data = result["log_data"]
    rounds = [
        {
            "scores": item["scores"],
            "average_score": item["average_score"],
            "weaknesses": item["weaknesses"],
            "suggestions": item["suggestions"],
            "hard_issues": item["hard_issues"],
            "char_count": engine.count_non_whitespace_chars(item["draft"]),
        }
        for item in log_data["rounds"]
    ]
    final_draft = log_data["rounds"][-1]["draft"] if log_data["rounds"] else ""
    return {
        "status": result["status"],
        "passed": result["passed"],
        "fail_reason": result["fail_reason"],
        "final_draft": final_draft,
        "rounds": rounds,
        "events": events,
    }


@app.post("/api/run")
def run(request: RunRequest) -> dict:
    config_name = request.config
    if (
        not config_name
        or ".." in config_name
        or "/" in config_name
        or "\\" in config_name
        or not config_name.endswith(".yaml")
        or config_name not in _config_names()
    ):
        raise HTTPException(status_code=400, detail="設定檔名稱不合法或不存在。")

    material = request.material.strip()
    if not material:
        raise HTTPException(status_code=400, detail="素材不可為空。")
    if len(material) > 5000:
        raise HTTPException(status_code=400, detail="素材不可超過 5000 字。")

    if not RUN_LOCK.acquire(blocking=False):
        raise HTTPException(
            status_code=429, detail="目前已有修稿工作進行中，請稍後再試。"
        )

    events = []
    try:
        config_path = CONFIG_DIR / config_name
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))

        def collect_progress(event: str, info: dict) -> None:
            events.append({"event": event, "info": info})

        result = engine.run_pipeline(
            config,
            material,
            mock=request.mock,
            save=False,
            progress_fn=collect_progress,
        )
        return _format_result(result, events)
    except engine.EngineError as err:
        raise HTTPException(status_code=400, detail=str(err)) from err
    except Exception:
        logging.error("Unexpected failure while running the writing pipeline.")
        raise HTTPException(
            status_code=500, detail="伺服器執行失敗，請稍後再試。"
        ) from None
    finally:
        RUN_LOCK.release()


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
