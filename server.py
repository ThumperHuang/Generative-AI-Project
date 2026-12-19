import copy
import logging
import os
import re
import threading
import uuid
from collections import OrderedDict
from pathlib import Path

import uvicorn
import yaml
from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, StrictBool

import engine


BASE_DIR = Path(__file__).resolve().parent
CONFIG_DIR = BASE_DIR / "configs"
INDEX_PATH = BASE_DIR / "web" / "index.html"
RUN_LOCK = threading.Lock()
JOBS_LOCK = threading.Lock()
JOBS: OrderedDict[str, dict] = OrderedDict()
MAX_JOBS = 20

app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://thumperhuang.github.io",
        "http://127.0.0.1:8000",
        "http://localhost:8000",
    ],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
)


class RunRequest(BaseModel):
    config: str
    material: str
    mock: StrictBool


@app.exception_handler(RequestValidationError)
async def handle_invalid_request(_request, _error) -> JSONResponse:
    return JSONResponse(
        status_code=400,
        content={"detail": "請提供有效的設定檔名稱、素材文字與 Mock 布林值。"},
    )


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


@app.get("/favicon.ico", status_code=204)
def favicon() -> Response:
    return Response(status_code=204)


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


def _append_event(job_id: str, event: str, info: dict) -> None:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is not None:
            job["events"].append({"event": event, "info": info})


def _set_job_error(job_id: str, message: str) -> None:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is not None:
            job["state"] = "error"
            job["error"] = message


def _run_job(job_id: str, config: dict, material: str, mock: bool) -> None:
    try:
        result = engine.run_pipeline(
            config,
            material,
            mock=mock,
            save=False,
            progress_fn=lambda event, info: _append_event(job_id, event, info),
        )
        with JOBS_LOCK:
            job = JOBS.get(job_id)
            if job is not None:
                formatted_result = _format_result(result, job["events"])
                job["result"] = formatted_result
                job["state"] = "completed"
    except engine.EngineError as err:
        _set_job_error(job_id, str(err))
    except Exception:
        logging.error("Unexpected failure while running the writing pipeline.")
        _set_job_error(job_id, "修稿執行失敗，請稍後再試。")
    finally:
        RUN_LOCK.release()


def _store_running_job(job_id: str) -> None:
    with JOBS_LOCK:
        while len(JOBS) >= MAX_JOBS:
            oldest_finished = next(
                (key for key, job in JOBS.items() if job["state"] != "running"),
                None,
            )
            if oldest_finished is None:
                raise HTTPException(
                    status_code=429, detail="目前已有修稿工作進行中，請稍後再試。"
                )
            del JOBS[oldest_finished]
        JOBS[job_id] = {
            "state": "running",
            "events": [],
            "result": None,
            "error": None,
        }


@app.post("/api/run")
def run(request: RunRequest) -> dict[str, str]:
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

    try:
        config_path = CONFIG_DIR / config_name
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        engine.validate_models(config)
    except engine.EngineError as err:
        raise HTTPException(status_code=400, detail=str(err)) from err
    except Exception:
        logging.error("Unable to load the selected configuration.")
        raise HTTPException(
            status_code=500, detail="無法載入設定檔，請稍後再試。"
        ) from None

    if not request.mock:
        api_key = os.environ.get("GROQ_API_KEY")
        if not api_key or not api_key.strip():
            raise HTTPException(
                status_code=400,
                detail=(
                    "錯誤：找不到環境變數 GROQ_API_KEY，"
                    "請先設定 Groq API 金鑰後再執行。"
                ),
            )

    if not RUN_LOCK.acquire(blocking=False):
        raise HTTPException(
            status_code=429, detail="目前已有修稿工作進行中，請稍後再試。"
        )

    try:
        job_id = uuid.uuid4().hex
        _store_running_job(job_id)
        worker = threading.Thread(
            target=_run_job,
            args=(job_id, config, material, request.mock),
            daemon=True,
        )
        worker.start()
    except HTTPException:
        RUN_LOCK.release()
        raise
    except Exception:
        with JOBS_LOCK:
            JOBS.pop(job_id, None)
        RUN_LOCK.release()
        logging.error("Unable to start the writing pipeline.")
        raise HTTPException(
            status_code=500, detail="無法啟動修稿工作，請稍後再試。"
        ) from None
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    if re.fullmatch(r"[0-9a-fA-F]{32}", job_id) is None:
        raise HTTPException(status_code=404, detail="找不到此修稿工作。")
    job_id = job_id.lower()

    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="找不到此修稿工作。")
        return copy.deepcopy(job)


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
