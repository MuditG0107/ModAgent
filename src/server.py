import asyncio
import json
import os
from pathlib import Path
import tkinter as tk
from tkinter import filedialog
import uuid

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse

from src.antigravity_bridge import (
    detect_installed_cli_agents,
    get_job,
    launch_cli_agent,
    launch_in_antigravity,
    list_jobs,
    queue_antigravity_job,
)
from src.bots.quick_bot_runner import generate_quick_bot_from_prompt
from src.db import ModAgentDB
from src.indexer import index_module
from src.llm import LLMClient
from src.orchestrator import execute_run
from src.planner import create_execution_plan
from src.schemas import (
    CliAgentProvider,
    ExecutionEngine,
    IndexRequest,
    LaunchCliRequest,
    OpenFolderRequest,
    PickFileRequest,
    PlanRequest,
    QuickBotConfig,
    QuickBotCreateRequest,
    QuickBotGenerateRequest,
    ReadOutputRequest,
    RunRequest,
    SettingsUpdateRequest,
)
from src.security import APP_DATA_DIR, APP_ROOT, PathGuard, SETTINGS_PATH, open_path_in_file_manager

app = FastAPI(title="ModAgent", version="1.1.0")
db = ModAgentDB()
llm = LLMClient()
WEB_INDEX = APP_ROOT / "web" / "index.html"


_VALID_ENGINES = {"antigravity", "cli_agent", "gemini_api"}
_VALID_CLI_PROVIDERS = {"claude", "codex", "gemini_cli", "generic"}


def _load_ui_settings() -> dict:
    app_guard = PathGuard(app_data_dir=APP_DATA_DIR)
    safe = app_guard.assert_app_data(SETTINGS_PATH)
    default_engine: ExecutionEngine = "gemini_api" if llm.is_configured else "antigravity"
    if not safe.exists():
        return {"engine": default_engine, "cli_provider": "claude", "model": llm.model}
    try:
        data = json.loads(safe.read_text(encoding="utf-8"))
    except ValueError:
        return {"engine": default_engine, "cli_provider": "claude", "model": llm.model}
    engine = data.get("engine") if data.get("engine") in _VALID_ENGINES else default_engine
    cli_provider = data.get("cli_provider") if data.get("cli_provider") in _VALID_CLI_PROVIDERS else "claude"
    model = str(data.get("model") or llm.model).strip() or llm.model
    llm.update_config(model=model)
    return {"engine": engine, "cli_provider": cli_provider, "model": model}


def _save_ui_settings(engine: ExecutionEngine, cli_provider: CliAgentProvider, model: str) -> None:
    app_guard = PathGuard(app_data_dir=APP_DATA_DIR)
    app_guard.write_text(
        app_guard.assert_app_data(SETTINGS_PATH),
        json.dumps({"engine": engine, "cli_provider": cli_provider, "model": model}, indent=2),
    )


def _antigravity_ls_available() -> bool:
    return bool(os.getenv("ANTIGRAVITY_LS_ADDRESS", "").strip() and os.getenv("ANTIGRAVITY_CSRF_TOKEN", "").strip())


_ui_settings = _load_ui_settings()


def _native_pick_folder(title: str = "Select Module Folder") -> str:
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        selected = filedialog.askdirectory(title=title)
    finally:
        root.destroy()
    return str(Path(selected).resolve()) if selected else ""


def _native_pick_file(initial_dir: str, mode: str, title: str) -> str:
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    start = initial_dir if initial_dir and Path(initial_dir).exists() else str(Path.home())
    try:
        if mode == "folder":
            selected = filedialog.askdirectory(initialdir=start, title=title)
        else:
            selected = filedialog.askopenfilename(initialdir=start, title=title)
    finally:
        root.destroy()
    return str(Path(selected).resolve()) if selected else ""


@app.get("/")
def serve_ui():
    return FileResponse(str(WEB_INDEX))


@app.get("/api/settings")
def get_settings():
    return {
        "engine": _ui_settings["engine"],
        "cli_provider": _ui_settings["cli_provider"],
        "model": llm.model,
        "api_key_configured": llm.is_configured,
        "antigravity_ls_available": _antigravity_ls_available(),
        "detected_cli_agents": detect_installed_cli_agents(),
        "recent_runs": db.list_run_history(limit=10),
        "recent_jobs": [j.model_dump(include={"job_id", "status", "run_name", "mod_path", "created_at"}) for j in list_jobs(limit=10)],
    }


@app.post("/api/settings")
def update_settings(req: SettingsUpdateRequest):
    if req.engine in _VALID_ENGINES:
        _ui_settings["engine"] = req.engine
    if req.cli_provider in _VALID_CLI_PROVIDERS:
        _ui_settings["cli_provider"] = req.cli_provider
    llm.update_config(model=req.model, api_key=req.api_key)
    _ui_settings["model"] = llm.model
    _save_ui_settings(_ui_settings["engine"], _ui_settings["cli_provider"], _ui_settings["model"])
    return {
        "engine": _ui_settings["engine"],
        "cli_provider": _ui_settings["cli_provider"],
        "model": llm.model,
        "api_key_configured": llm.is_configured,
        "antigravity_ls_available": _antigravity_ls_available(),
        "detected_cli_agents": detect_installed_cli_agents(),
    }


@app.post("/api/pick-folder")
async def pick_folder():
    path = await asyncio.to_thread(_native_pick_folder)
    return {"path": path}


@app.post("/api/pick-file")
async def pick_file(req: PickFileRequest):
    path = await asyncio.to_thread(_native_pick_file, req.initial_dir, req.mode, req.title)
    return {"path": path}


@app.post("/api/index")
async def run_index(req: IndexRequest):
    try:
        summary = await asyncio.to_thread(index_module, req.mod_path, db)
    except PermissionError as err:
        raise HTTPException(status_code=403, detail=str(err)) from err
    return summary


@app.post("/api/plan")
async def build_plan(req: PlanRequest):
    try:
        guard = PathGuard(mod_dir=req.mod_path)
        guard.release()
        plan = await asyncio.to_thread(
            create_execution_plan,
            db,
            llm,
            req.mod_path,
            req.prompt,
            req.enabled_bots,
            req.target_code_paths,
            req.quick_bot_ids,
            _ui_settings["engine"] != "gemini_api",
        )
    except PermissionError as err:
        raise HTTPException(status_code=403, detail=str(err)) from err
    except RuntimeError as err:
        raise HTTPException(status_code=400, detail=str(err)) from err
    return plan


@app.post("/api/run")
async def run_pipeline(req: RunRequest):
    try:
        guard = PathGuard(mod_dir=req.mod_path, run_name=req.run_name)
        guard.release()
    except PermissionError as err:
        raise HTTPException(status_code=403, detail=str(err)) from err

    async def event_stream():
        async for evt in execute_run(db, llm, req):
            yield f"data: {json.dumps(evt)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/jobs/queue")
async def queue_job(req: RunRequest):
    try:
        job = await asyncio.to_thread(queue_antigravity_job, db, req)
    except PermissionError as err:
        raise HTTPException(status_code=403, detail=str(err)) from err
    except FileNotFoundError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err
    return job


@app.get("/api/jobs")
def get_jobs():
    return {"jobs": [j.model_dump() for j in list_jobs()]}


@app.get("/api/jobs/{job_id}")
def get_job_status(job_id: str):
    try:
        return get_job(job_id)
    except PermissionError as err:
        raise HTTPException(status_code=403, detail=str(err)) from err
    except FileNotFoundError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err


@app.post("/api/jobs/{job_id}/launch-antigravity")
async def launch_job(job_id: str):
    try:
        job = get_job(job_id)
        result = await asyncio.to_thread(launch_in_antigravity, job)
    except PermissionError as err:
        raise HTTPException(status_code=403, detail=str(err)) from err
    except FileNotFoundError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err
    except RuntimeError as err:
        raise HTTPException(status_code=400, detail=str(err)) from err
    return result


@app.post("/api/jobs/{job_id}/launch-cli")
async def launch_cli_job(job_id: str, req: LaunchCliRequest):
    try:
        job = get_job(job_id)
        result = await asyncio.to_thread(launch_cli_agent, job, req.provider)
    except PermissionError as err:
        raise HTTPException(status_code=403, detail=str(err)) from err
    except FileNotFoundError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err
    except RuntimeError as err:
        raise HTTPException(status_code=400, detail=str(err)) from err
    return result


@app.get("/api/quick-bots")
def list_quick_bots(mod_path: str | None = None):
    return {"bots": [b.model_dump() for b in db.list_custom_bots(mod_path)]}


@app.post("/api/quick-bots")
def create_quick_bot(req: QuickBotCreateRequest):
    bot_id = f"{req.name.lower().replace(' ', '_')}_{uuid.uuid4().hex[:6]}"
    cfg = QuickBotConfig(
        bot_id=bot_id,
        name=req.name.strip(),
        description=req.description.strip(),
        scope=req.scope.strip() or "global",
        system_instructions=req.system_instructions.strip(),
        needs_user_file=req.needs_user_file,
        output_format=req.output_format,
        output_filename=req.output_filename.strip() or f"{bot_id}.{req.output_format}",
    )
    saved = db.upsert_custom_bot(cfg)
    return saved


@app.delete("/api/quick-bots/{bot_id}")
def remove_quick_bot(bot_id: str):
    deleted = db.delete_custom_bot(bot_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Quick Bot not found.")
    return {"deleted": True, "bot_id": bot_id}


@app.post("/api/quick-bots/generate-from-prompt")
async def generate_quick_bot(req: QuickBotGenerateRequest):
    cfg = await asyncio.to_thread(generate_quick_bot_from_prompt, req.description, req.scope, llm)
    return cfg


@app.post("/api/open-output-folder")
def open_output_folder(req: OpenFolderRequest):
    guard = PathGuard(mod_dir=req.mod_path, run_name=req.run_name)
    try:
        target = guard.run_dir / req.subfolder if req.subfolder else guard.run_dir
        safe_dir = guard.assert_open_output_folder(target)
        open_path_in_file_manager(safe_dir)
        return {"opened": str(safe_dir)}
    except PermissionError as err:
        raise HTTPException(status_code=403, detail=str(err)) from err
    finally:
        guard.release()


@app.post("/api/read-output")
def read_output_file(req: ReadOutputRequest):
    guard = PathGuard(mod_dir=req.mod_path, run_name=req.run_name)
    try:
        target = guard.assert_write_output(guard.run_dir / req.rel_path)
        if not target.exists() or not target.is_file():
            raise HTTPException(status_code=404, detail="Output file not found.")
        return {"rel_path": req.rel_path, "content": target.read_text(encoding="utf-8", errors="replace")}
    except PermissionError as err:
        raise HTTPException(status_code=403, detail=str(err)) from err
    finally:
        guard.release()
