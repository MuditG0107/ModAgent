import asyncio
import json
from pathlib import Path
import sys
import tkinter as tk
from tkinter import filedialog
import uuid

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.lowlevel.server import NotificationOptions
from mcp.server.stdio import stdio_server

from src.antigravity_bridge import (
    detect_installed_cli_agents,
    get_job,
    launch_cli_agent,
    list_jobs,
    queue_antigravity_job,
    render_antigravity_job,
)
from src.bots.quick_bot_runner import generate_quick_bot_from_prompt
from src.db import ModAgentDB
from src.indexer import index_module
from src.llm import LLMClient
from src.orchestrator import execute_run
from src.planner import create_execution_plan
from src.schemas import ExecutionPlan, QuickBotConfig, RunRequest
from src.security import APP_DATA_DIR, APP_ROOT, PathGuard, SETTINGS_PATH, open_path_in_file_manager

APP_URI = "ui://modagent/app.html"
APP_HTML_PATH = APP_ROOT / "plugin" / "app" / "modagent_app.html"
APP_ONLY_META = {"ui": {"visibility": ["app"]}}
ENTRYPOINT_META = {
    "ui": {"resourceUri": APP_URI},
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "ModAgent", "hideFloatingComposer": True},
            {"type": "global", "title": "ModAgent"},
        ]
    },
}

db = ModAgentDB()
llm = LLMClient()


_VALID_ENGINES = {"antigravity", "cli_agent", "gemini_api"}
_VALID_CLI_PROVIDERS = {"claude", "codex", "gemini_cli", "generic"}


def _load_settings() -> dict:
    app_guard = PathGuard(app_data_dir=APP_DATA_DIR)
    safe = app_guard.assert_app_data(SETTINGS_PATH)
    default_engine = "gemini_api" if llm.is_configured else "antigravity"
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


def _save_settings(engine: str, cli_provider: str, model: str) -> None:
    app_guard = PathGuard(app_data_dir=APP_DATA_DIR)
    app_guard.write_text(
        app_guard.assert_app_data(SETTINGS_PATH),
        json.dumps({"engine": engine, "cli_provider": cli_provider, "model": model}, indent=2),
    )


def _state_payload() -> dict:
    cfg = _load_settings()
    return {
        "settings": {
            "engine": cfg["engine"],
            "cli_provider": cfg["cli_provider"],
            "model": llm.model,
            "api_key_configured": llm.is_configured,
            "detected_cli_agents": detect_installed_cli_agents(),
        },
        "quick_bots": [b.model_dump() for b in db.list_custom_bots()],
        "recent_jobs": [
            j.model_dump(include={"job_id", "status", "run_name", "mod_path", "created_at"})
            for j in list_jobs(limit=10)
        ],
    }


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


def _ok(text: str, data: dict) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=text)],
        structured_content=data,
    )


def _err(text: str) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=text)],
        is_error=True,
    )


def _tool_definitions() -> list[types.Tool]:
    return [
        types.Tool(
            name="open_modagent",
            title="ModAgent",
            description="Open the ModAgent study and grading studio UI.",
            input_schema={"type": "object", "properties": {}},
            meta=ENTRYPOINT_META,
        ),
        types.Tool(
            name="inspect_modagent_job",
            title="Inspect ModAgent Job",
            description="Read a queued ModAgent job record including context_file, schema_file, and payload_file paths.",
            input_schema={
                "type": "object",
                "properties": {"job_id": {"type": "string"}},
                "required": ["job_id"],
            },
        ),
        types.Tool(
            name="render_modagent_job",
            title="Render ModAgent Job",
            description="Validate an agent_payload JSON string and render all approved ModAgent outputs via PathGuard.",
            input_schema={
                "type": "object",
                "properties": {
                    "job_id": {"type": "string"},
                    "payload_json": {"type": "string"},
                },
                "required": ["job_id", "payload_json"],
            },
        ),
        types.Tool(name="app_get_state", input_schema={"type": "object", "properties": {}}, meta=APP_ONLY_META),
        types.Tool(
            name="app_update_settings",
            input_schema={
                "type": "object",
                "properties": {
                    "engine": {"type": "string"},
                    "cli_provider": {"type": "string"},
                    "model": {"type": "string"},
                    "api_key": {"type": "string"},
                },
            },
            meta=APP_ONLY_META,
        ),
        types.Tool(name="app_pick_folder", input_schema={"type": "object", "properties": {}}, meta=APP_ONLY_META),
        types.Tool(
            name="app_pick_file",
            input_schema={
                "type": "object",
                "properties": {
                    "initial_dir": {"type": "string"},
                    "mode": {"type": "string"},
                    "title": {"type": "string"},
                },
            },
            meta=APP_ONLY_META,
        ),
        types.Tool(
            name="app_index_module",
            input_schema={"type": "object", "properties": {"mod_path": {"type": "string"}}, "required": ["mod_path"]},
            meta=APP_ONLY_META,
        ),
        types.Tool(
            name="app_build_plan",
            input_schema={
                "type": "object",
                "properties": {
                    "mod_path": {"type": "string"},
                    "prompt": {"type": "string"},
                    "enabled_bots": {"type": "array", "items": {"type": "string"}},
                    "target_code_paths": {"type": "array", "items": {"type": "string"}},
                    "quick_bot_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["mod_path"],
            },
            meta=APP_ONLY_META,
        ),
        types.Tool(
            name="app_queue_antigravity_job",
            input_schema={
                "type": "object",
                "properties": {
                    "mod_path": {"type": "string"},
                    "run_name": {"type": "string"},
                    "prompt": {"type": "string"},
                    "plan": {"type": "object"},
                    "quick_bot_user_files": {"type": "object"},
                },
                "required": ["mod_path", "run_name", "plan"],
            },
            meta=APP_ONLY_META,
        ),
        types.Tool(
            name="app_run_gemini_api",
            input_schema={
                "type": "object",
                "properties": {
                    "mod_path": {"type": "string"},
                    "run_name": {"type": "string"},
                    "prompt": {"type": "string"},
                    "plan": {"type": "object"},
                    "quick_bot_user_files": {"type": "object"},
                },
                "required": ["mod_path", "run_name", "plan"],
            },
            meta=APP_ONLY_META,
        ),
        types.Tool(
            name="app_get_job_status",
            input_schema={"type": "object", "properties": {"job_id": {"type": "string"}}, "required": ["job_id"]},
            meta=APP_ONLY_META,
        ),
        types.Tool(
            name="app_launch_cli_agent",
            input_schema={
                "type": "object",
                "properties": {"job_id": {"type": "string"}, "provider": {"type": "string"}},
                "required": ["job_id", "provider"],
            },
            meta=APP_ONLY_META,
        ),
        types.Tool(
            name="app_read_output",
            input_schema={
                "type": "object",
                "properties": {
                    "mod_path": {"type": "string"},
                    "run_name": {"type": "string"},
                    "rel_path": {"type": "string"},
                },
                "required": ["mod_path", "run_name", "rel_path"],
            },
            meta=APP_ONLY_META,
        ),
        types.Tool(
            name="app_open_output_folder",
            input_schema={
                "type": "object",
                "properties": {"mod_path": {"type": "string"}, "run_name": {"type": "string"}},
                "required": ["mod_path", "run_name"],
            },
            meta=APP_ONLY_META,
        ),
        types.Tool(
            name="app_list_quick_bots",
            input_schema={"type": "object", "properties": {"mod_path": {"type": "string"}}},
            meta=APP_ONLY_META,
        ),
        types.Tool(
            name="app_create_quick_bot",
            input_schema={
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "scope": {"type": "string"},
                    "system_instructions": {"type": "string"},
                    "needs_user_file": {"type": "boolean"},
                    "output_format": {"type": "string"},
                    "output_filename": {"type": "string"},
                },
                "required": ["name", "description", "system_instructions"],
            },
            meta=APP_ONLY_META,
        ),
        types.Tool(
            name="app_generate_quick_bot",
            input_schema={
                "type": "object",
                "properties": {"description": {"type": "string"}, "scope": {"type": "string"}},
                "required": ["description"],
            },
            meta=APP_ONLY_META,
        ),
        types.Tool(
            name="app_delete_quick_bot",
            input_schema={"type": "object", "properties": {"bot_id": {"type": "string"}}, "required": ["bot_id"]},
            meta=APP_ONLY_META,
        ),
    ]


async def handle_list_tools(_ctx, _params) -> types.ListToolsResult:
    return types.ListToolsResult(tools=_tool_definitions())


async def handle_list_resources(_ctx, _params) -> types.ListResourcesResult:
    resource = types.Resource(
        uri=APP_URI,
        name="ModAgent Studio",
        description="Local study and grading studio UI.",
        mime_type="text/html;profile=mcp-app",
        meta={"ui": {"prefersBorder": False}},
    )
    return types.ListResourcesResult(resources=[resource])


async def handle_read_resource(_ctx, params: types.ReadResourceRequestParams) -> types.ReadResourceResult:
    if str(params.uri) != APP_URI:
        raise ValueError(f"Unknown resource URI: {params.uri}")
    html = APP_HTML_PATH.read_text(encoding="utf-8") if APP_HTML_PATH.exists() else "<html><body>ModAgent UI not built. Run node plugin_ui/build.mjs</body></html>"
    return types.ReadResourceResult(
        contents=[types.TextResourceContents(uri=APP_URI, mime_type="text/html;profile=mcp-app", text=html)]
    )


async def handle_call_tool(_ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
    name = params.name
    args = dict(params.arguments or {})
    try:
        if name == "open_modagent":
            state = _state_payload()
            return _ok(
                f"ModAgent Studio ready (engine: {state['settings']['engine']}, model: {state['settings']['model']}).",
                state,
            )
        if name == "inspect_modagent_job":
            job = get_job(str(args["job_id"]))
            return _ok(job.model_dump_json(indent=2), job.model_dump())
        if name == "render_modagent_job":
            job_id = str(args["job_id"])
            job = get_job(job_id)
            app_guard = PathGuard(app_data_dir=APP_DATA_DIR)
            payload_path = app_guard.assert_app_data(Path(job.payload_file))
            app_guard.write_text(payload_path, str(args["payload_json"]))
            result = await asyncio.to_thread(render_antigravity_job, job_id, db, payload_path)
            return _ok(
                json.dumps({"job_id": result.job_id, "status": result.status, "outputs": result.outputs}, indent=2),
                result.model_dump(),
            )
        if name == "app_get_state":
            state = _state_payload()
            return _ok("ok", state)
        if name == "app_update_settings":
            cfg = _load_settings()
            engine = args.get("engine") if args.get("engine") in _VALID_ENGINES else cfg["engine"]
            cli_provider = args.get("cli_provider") if args.get("cli_provider") in _VALID_CLI_PROVIDERS else cfg["cli_provider"]
            llm.update_config(model=args.get("model"), api_key=args.get("api_key"))
            _save_settings(engine, cli_provider, llm.model)
            data = {
                "engine": engine,
                "cli_provider": cli_provider,
                "model": llm.model,
                "api_key_configured": llm.is_configured,
                "detected_cli_agents": detect_installed_cli_agents(),
            }
            return _ok("Settings updated.", data)
        if name == "app_pick_folder":
            path = await asyncio.to_thread(_native_pick_folder)
            return _ok(path or "cancelled", {"path": path})
        if name == "app_pick_file":
            path = await asyncio.to_thread(
                _native_pick_file,
                str(args.get("initial_dir") or ""),
                str(args.get("mode") or "file"),
                str(args.get("title") or "Select file"),
            )
            return _ok(path or "cancelled", {"path": path})
        if name == "app_index_module":
            summary = await asyncio.to_thread(index_module, str(args["mod_path"]), db)
            return _ok(f"Indexed {summary.total_files} files.", summary.model_dump())
        if name == "app_build_plan":
            cfg = _load_settings()
            mod_path = str(args["mod_path"])
            guard = PathGuard(mod_dir=mod_path)
            guard.release()
            plan = await asyncio.to_thread(
                create_execution_plan,
                db,
                llm,
                mod_path,
                str(args.get("prompt") or ""),
                list(args.get("enabled_bots") or ["master_deck", "practice_exam", "notebook_packager"]),
                list(args.get("target_code_paths") or []),
                list(args.get("quick_bot_ids") or []),
                cfg["engine"] != "gemini_api",
            )
            return _ok(plan.scope_summary, plan.model_dump())
        if name == "app_queue_antigravity_job":
            req = RunRequest(
                mod_path=str(args["mod_path"]),
                run_name=str(args["run_name"]),
                prompt=str(args.get("prompt") or ""),
                plan=ExecutionPlan.model_validate(args["plan"]),
                quick_bot_user_files=dict(args.get("quick_bot_user_files") or {}),
            )
            job = await asyncio.to_thread(queue_antigravity_job, db, req)
            return _ok(f"Queued {job.job_id}", job.model_dump())
        if name == "app_run_gemini_api":
            req = RunRequest(
                mod_path=str(args["mod_path"]),
                run_name=str(args["run_name"]),
                prompt=str(args.get("prompt") or ""),
                plan=ExecutionPlan.model_validate(args["plan"]),
                quick_bot_user_files=dict(args.get("quick_bot_user_files") or {}),
            )
            events = [evt async for evt in execute_run(db, llm, req)]
            final = events[-1] if events else {"stage": "error", "message": "No events emitted."}
            return _ok(str(final.get("message") or "Done"), {"events": events, "final": final})
        if name == "app_get_job_status":
            job = get_job(str(args["job_id"]))
            return _ok(job.status, job.model_dump())
        if name == "app_launch_cli_agent":
            job = get_job(str(args["job_id"]))
            result = await asyncio.to_thread(launch_cli_agent, job, str(args["provider"]))
            return _ok(f"Launched {result['provider']}", result)
        if name == "app_read_output":
            guard = PathGuard(mod_dir=str(args["mod_path"]), run_name=str(args["run_name"]))
            try:
                target = guard.assert_write_output(guard.run_dir / str(args["rel_path"]))
                if not target.exists() or not target.is_file():
                    return _err("Output file not found.")
                content = target.read_text(encoding="utf-8", errors="replace")
                return _ok("ok", {"rel_path": str(args["rel_path"]), "content": content})
            finally:
                guard.release()
        if name == "app_open_output_folder":
            guard = PathGuard(mod_dir=str(args["mod_path"]), run_name=str(args["run_name"]))
            try:
                safe_dir = guard.assert_open_output_folder(guard.run_dir)
                open_path_in_file_manager(safe_dir)
                return _ok(str(safe_dir), {"opened": str(safe_dir)})
            finally:
                guard.release()
        if name == "app_list_quick_bots":
            mod_path = args.get("mod_path") or None
            bots = [b.model_dump() for b in db.list_custom_bots(mod_path)]
            return _ok(f"{len(bots)} quick bots", {"bots": bots})
        if name == "app_create_quick_bot":
            fmt = str(args.get("output_format") or "md")
            bot_name = str(args["name"]).strip()
            bot_id = f"{bot_name.lower().replace(' ', '_')}_{uuid.uuid4().hex[:6]}"
            cfg = QuickBotConfig(
                bot_id=bot_id,
                name=bot_name,
                description=str(args["description"]).strip(),
                scope=str(args.get("scope") or "global").strip() or "global",
                system_instructions=str(args["system_instructions"]).strip(),
                needs_user_file=bool(args.get("needs_user_file")),
                output_format=fmt if fmt in {"md", "pdf", "pptx"} else "md",
                output_filename=str(args.get("output_filename") or f"{bot_id}.{fmt}").strip(),
            )
            saved = db.upsert_custom_bot(cfg)
            return _ok(f"Saved {saved.name}", saved.model_dump())
        if name == "app_generate_quick_bot":
            cfg = await asyncio.to_thread(
                generate_quick_bot_from_prompt,
                str(args["description"]),
                str(args.get("scope") or "global"),
                llm,
            )
            return _ok(cfg.name, cfg.model_dump())
        if name == "app_delete_quick_bot":
            deleted = db.delete_custom_bot(str(args["bot_id"]))
            return _ok("Deleted" if deleted else "Not found", {"deleted": deleted})
        return _err(f"Unknown tool: {name}")
    except (PermissionError, FileNotFoundError, ValueError, RuntimeError) as err:
        return _err(str(err))


server = Server(
    "modagent",
    version="1.2.0",
    on_list_tools=handle_list_tools,
    on_call_tool=handle_call_tool,
    on_list_resources=handle_list_resources,
    on_read_resource=handle_read_resource,
)


async def _main() -> None:
    async with stdio_server() as (read_stream, write_stream):
        init_opts = server.create_initialization_options(
            notification_options=NotificationOptions()
        )
        await server.run(read_stream, write_stream, init_opts)


if __name__ == "__main__":
    asyncio.run(_main())
