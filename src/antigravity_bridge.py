import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
import uuid

from src.bots.coding_grader import (
    _collect_target_files,
    _derive_review_label,
    _detect_languages,
    _number_lines,
    _run_safe_syntax_checks,
)
from src.bots.notebook_packager import _apply_audit_patch, _ensure_filenames, _MAX_REF_COPY_BYTES
from src.bots.practice_exam import _load_sample_exam_excerpts
from src.bots.quick_bot_runner import _sanitize_output_filename
from src.db import ModAgentDB
from src.digest import _format_cross_refs, _format_primary_excerpts, gather_cross_refs
from src.indexer import extract_text_from_file
from src.renderers.pdf_builder import (
    build_exam_pdf,
    build_markdown_pdf,
    build_notebook_doc_pdf,
    build_solutions_pdf,
)
from src.renderers.pptx_builder import build_master_deck
from src.schemas import (
    AntigravityJobRecord,
    AntigravityRenderPayload,
    CliAgentProvider,
    QuickBotConfig,
    RunRequest,
)
from src.security import APP_DATA_DIR, APP_ROOT, JOBS_DIR, PathGuard

_JOB_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_REQUIRED_REVIEW_HEADINGS = [
    "## Summary Verdict",
    "## Errors & Bugs",
    "## Course Guideline & Edge-Case Gaps",
    "## High-Impact Improvements",
    "## Done Well",
]


_CLI_SPECS: dict[str, tuple[str, list[str]]] = {
    "claude": ("claude", ["-p"]),
    "codex": ("codex", ["exec"]),
    "gemini_cli": ("gemini", ["-p"]),
}


def detect_installed_cli_agents() -> dict[str, bool]:
    return {name: shutil.which(binary) is not None for name, (binary, _) in _CLI_SPECS.items()}


def build_cli_commands(trigger_prompt: str) -> dict[str, str]:
    escaped = trigger_prompt.replace('"', '\\"')
    return {
        "claude": f'claude -p "{escaped}"',
        "codex": f'codex exec "{escaped}"',
        "gemini_cli": f'gemini -p "{escaped}"',
        "generic": trigger_prompt,
    }


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_job_id(job_id: str) -> str:
    clean = (job_id or "").strip()
    if not clean or not _JOB_ID_RE.fullmatch(clean):
        raise PermissionError(f"Invalid job ID: {job_id}")
    return clean


def _job_dir(job_id: str, app_guard: PathGuard) -> Path:
    return app_guard.assert_app_data(JOBS_DIR / _validate_job_id(job_id))


def _save_job(job: AntigravityJobRecord, app_guard: PathGuard) -> AntigravityJobRecord:
    updated = job.model_copy(update={"updated_at": _utc_now()})
    jdir = _job_dir(updated.job_id, app_guard)
    app_guard.write_text(jdir / "job.json", updated.model_dump_json(indent=2))
    return updated


def _rel_to_run(path: Path, run_dir: Path) -> str:
    return path.resolve().relative_to(run_dir.resolve()).as_posix()


def _required_payload_keys(req: RunRequest) -> list[str]:
    keys: list[str] = []
    if any(b != "coding_grader" for b in req.plan.bots_to_run) or req.plan.quick_bot_ids:
        keys.append("digest")
    if "master_deck" in req.plan.bots_to_run:
        keys.append("master_deck")
    if "practice_exam" in req.plan.bots_to_run:
        keys.append("practice_exam")
    if "coding_grader" in req.plan.bots_to_run:
        keys.append("coding_review_md")
    if "notebook_packager" in req.plan.bots_to_run:
        keys.extend(["notebook_pack", "audit_patch"])
    if req.plan.quick_bot_ids:
        keys.append("quick_bot_outputs")
    return keys


def _build_coding_section(
    db: ModAgentDB,
    req: RunRequest,
    guard: PathGuard,
) -> tuple[str, str]:
    files = _collect_target_files(req.plan.target_code_paths, req.mod_path, guard)
    if not files:
        return "Code_Review", "No target code files detected."
    languages = _detect_languages(files, db, req.mod_path)
    syntax_reports = _run_safe_syntax_checks(files)
    target_rel_set = {f.relative_to(guard.mod_dir).as_posix() for f in files}
    query_terms = " ".join([f.parent.name for f in files[:2]] + [f.stem for f in files[:2]] + ["rubric guideline edge case"])
    rubric_hits = db.search_fts(
        req.mod_path,
        query_terms,
        exclude_paths=target_rel_set,
        categories={"lab", "ice", "syllabus"},
        limit=8,
    )
    if not rubric_hits:
        rubric_hits = db.search_fts(req.mod_path, "coding style guideline edge case rubric", exclude_paths=target_rel_set, limit=6)
    rubric_block = "\n".join(f"[{h.category}] {h.rel_path}: {h.snippet}" for h in rubric_hits) or "None found."
    code_blocks: list[str] = []
    for path in files:
        rel = path.relative_to(guard.mod_dir).as_posix()
        numbered = _number_lines(guard.read_text(path))
        code_blocks.append(f"=== FILE: {rel} ===\n{numbered[:12000]}")
    review_label = _derive_review_label(files, guard.mod_dir)
    text = (
        f"Review Label: {review_label}.md\n"
        f"Detected Languages: {', '.join(languages)}\n\n"
        f"Read-Only Syntax Validation:\n" + "\n".join(syntax_reports) + "\n\n"
        f"Relevant Lab Instructions / Rubrics / Guidelines:\n{rubric_block}\n\n"
        f"Target Code:\n" + "\n\n".join(code_blocks)
    )
    return review_label, text


def queue_antigravity_job(db: ModAgentDB, req: RunRequest) -> AntigravityJobRecord:
    mod_guard = PathGuard(mod_dir=req.mod_path, run_name=req.run_name)
    app_guard = PathGuard(app_data_dir=APP_DATA_DIR)
    try:
        job_id = f"job_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        jdir = _job_dir(job_id, app_guard)
        jdir.mkdir(parents=True, exist_ok=True)

        quick_bots: list[QuickBotConfig] = []
        for q_id in req.plan.quick_bot_ids:
            cfg = db.get_custom_bot(q_id)
            if cfg is not None:
                quick_bots.append(cfg)

        cross_refs = gather_cross_refs(db, req.mod_path, req.plan)
        primary_block = _format_primary_excerpts(db, req.mod_path, req.plan.primary_files)
        cross_block = _format_cross_refs(cross_refs)

        sections = [
            f"# ModAgent Job Context: {job_id}",
            "",
            "## Run Metadata",
            f"- Module Path: `{mod_guard.mod_dir}`",
            f"- Run Folder Name: `{req.run_name}`",
            f"- User Prompt: {req.prompt or '(none)'}",
            f"- Core Bots: {', '.join(req.plan.bots_to_run) or 'none'}",
            f"- Quick Bots: {', '.join(b.bot_id for b in quick_bots) or 'none'}",
            f"- Exam Difficulty: `{req.plan.exam_difficulty}`",
            f"- Custom Exam Additions: {', '.join(req.plan.custom_exam_additions) or 'none'}",
            f"- Scope Summary: {req.plan.scope_summary}",
            "",
            f"## Primary Files ({len(req.plan.primary_files)})",
            primary_block or "None selected.",
            "",
            f"## FTS5 Cross-Reference Snippets ({len(cross_refs)})",
            cross_block,
        ]

        if "practice_exam" in req.plan.bots_to_run:
            sections.extend([
                "",
                "## Sample Exam Style References",
                _load_sample_exam_excerpts(db, req.mod_path),
            ])

        review_label = "Code_Review"
        if "coding_grader" in req.plan.bots_to_run:
            review_label, coding_block = _build_coding_section(db, req, mod_guard)
            sections.extend([
                "",
                "## Coding Lab Grader Input",
                coding_block,
                "",
                "Required Markdown headings for `coding_review_md`:",
                "\n".join(f"- `{h}`" for h in _REQUIRED_REVIEW_HEADINGS),
            ])

        if quick_bots:
            sections.extend(["", "## Quick Bots"])
            for bot in quick_bots:
                sections.append(f"### `{bot.bot_id}` — {bot.name} ({bot.output_format} -> {bot.output_filename})")
                sections.append(f"- Description: {bot.description}")
                sections.append(f"- System Instructions: {bot.system_instructions}")
                raw_file = req.quick_bot_user_files.get(bot.bot_id)
                if raw_file:
                    candidate = Path(raw_file)
                    if not candidate.is_absolute():
                        candidate = mod_guard.mod_dir / candidate
                    safe_file = mod_guard.assert_read(candidate)
                    extracted = extract_text_from_file(safe_file, mod_guard)
                    sections.append(f"- Input File (`{safe_file.name}`):\n{extracted[:20000]}")

        context_path = jdir / "context_bundle.md"
        schema_path = jdir / "schema_guide.json"
        payload_path = jdir / "agent_payload.json"

        schema_guide = {
            "job_id": job_id,
            "required_keys": _required_payload_keys(req),
            "output_payload_path": str(payload_path),
            "notes": {
                "coding_review_md": "Must include exactly the 5 required ## headings.",
                "notebook_pack": "Use filenames 01_Exam_Guidelines_and_Logistics.pdf, 02_Topic_Scope_and_Focus_Map.pdf, 03_Key_Concepts_and_Worked_Patterns.pdf.",
                "audit_patch": "Compare notebook_pack against all primary + cross-ref files and syllabus rules.",
                "quick_bot_outputs": "Provide one entry per quick bot with matching bot_id.",
            },
            "json_schema": AntigravityRenderPayload.model_json_schema(),
        }

        app_guard.write_text(context_path, "\n".join(sections) + "\n")
        app_guard.write_text(schema_path, json.dumps(schema_guide, indent=2))

        now = _utc_now()
        trigger = (
            f"Execute ModAgent job {job_id} using src/antigravity_bridge.py "
            f"(inspect context_bundle.md and schema_guide.json, write agent_payload.json, "
            f"then run python -m src.antigravity_bridge render {job_id})."
        )
        job = AntigravityJobRecord(
            job_id=job_id,
            status="queued",
            mod_path=str(mod_guard.mod_dir),
            run_name=req.run_name,
            prompt=req.prompt,
            plan=req.plan,
            quick_bots=quick_bots,
            quick_bot_user_files=req.quick_bot_user_files,
            review_label=review_label,
            context_file=str(context_path),
            schema_file=str(schema_path),
            payload_file=str(payload_path),
            trigger_prompt=trigger,
            cli_commands=build_cli_commands(trigger),
            created_at=now,
            updated_at=now,
        )
        return _save_job(job, app_guard)
    finally:
        mod_guard.release()


def get_job(job_id: str) -> AntigravityJobRecord:
    app_guard = PathGuard(app_data_dir=APP_DATA_DIR)
    job_file = _job_dir(job_id, app_guard) / "job.json"
    if not job_file.exists():
        raise FileNotFoundError(f"Job not found: {job_id}")
    return AntigravityJobRecord.model_validate_json(job_file.read_text(encoding="utf-8"))


def list_jobs(limit: int = 20) -> list[AntigravityJobRecord]:
    app_guard = PathGuard(app_data_dir=APP_DATA_DIR)
    root = app_guard.assert_app_data(JOBS_DIR)
    if not root.exists():
        return []
    records: list[AntigravityJobRecord] = []
    for entry in root.iterdir():
        if not entry.is_dir():
            continue
        job_file = entry / "job.json"
        if job_file.exists():
            safe = app_guard.assert_app_data(job_file)
            records.append(AntigravityJobRecord.model_validate_json(safe.read_text(encoding="utf-8")))
    records.sort(key=lambda r: r.created_at, reverse=True)
    return records[:limit]


def mark_job_failed(job_id: str, message: str) -> AntigravityJobRecord:
    app_guard = PathGuard(app_data_dir=APP_DATA_DIR)
    job = get_job(job_id)
    return _save_job(job.model_copy(update={"status": "failed", "error": message}), app_guard)


def render_antigravity_job(
    job_id: str,
    db: ModAgentDB,
    payload_path: Path | None = None,
) -> AntigravityJobRecord:
    app_guard = PathGuard(app_data_dir=APP_DATA_DIR)
    job = _save_job(get_job(job_id).model_copy(update={"status": "running", "error": ""}), app_guard)
    mod_guard = PathGuard(mod_dir=job.mod_path, run_name=job.run_name)
    outputs: list[str] = []
    markdown_previews: dict[str, str] = {}
    audit_payload: dict | None = None
    bots_executed: list[str] = []
    master_deck_path: Path | None = None

    try:
        src_payload = app_guard.assert_app_data(payload_path if payload_path is not None else Path(job.payload_file))
        if not src_payload.exists():
            raise FileNotFoundError(f"Agent payload file not found: {src_payload}")
        payload = AntigravityRenderPayload.model_validate_json(src_payload.read_text(encoding="utf-8"))
        run_dir = mod_guard.ensure_run_dir()

        if "master_deck" in job.plan.bots_to_run:
            if payload.master_deck is None:
                raise ValueError("Payload is missing required key 'master_deck'.")
            out = mod_guard.assert_write_output(run_dir / "Master_Deck.pptx")
            build_master_deck(payload.master_deck, out, mod_guard)
            master_deck_path = out
            outputs.append(_rel_to_run(out, run_dir))
            bots_executed.append("master_deck")

        if "practice_exam" in job.plan.bots_to_run:
            if payload.practice_exam is None:
                raise ValueError("Payload is missing required key 'practice_exam'.")
            exam_out = mod_guard.assert_write_output(run_dir / "Practice_Exam.pdf")
            sol_out = mod_guard.assert_write_output(run_dir / "Practice_Exam_Solutions.pdf")
            build_exam_pdf(payload.practice_exam, exam_out, mod_guard)
            build_solutions_pdf(payload.practice_exam, sol_out, mod_guard)
            outputs.extend([_rel_to_run(exam_out, run_dir), _rel_to_run(sol_out, run_dir)])
            bots_executed.append("practice_exam")

        if "coding_grader" in job.plan.bots_to_run:
            if not payload.coding_review_md or not payload.coding_review_md.strip():
                raise ValueError("Payload is missing required key 'coding_review_md'.")
            markdown = payload.coding_review_md.strip()
            for heading in _REQUIRED_REVIEW_HEADINGS:
                if heading not in markdown:
                    markdown += f"\n\n{heading}\n- None noted.\n"
            review_out = mod_guard.assert_write_output(run_dir / f"{job.review_label}.md")
            mod_guard.write_text(review_out, markdown + "\n")
            rel = _rel_to_run(review_out, run_dir)
            outputs.append(rel)
            markdown_previews[rel] = markdown
            bots_executed.append("coding_grader")

        if "notebook_packager" in job.plan.bots_to_run:
            if payload.notebook_pack is None:
                raise ValueError("Payload is missing required key 'notebook_pack'.")
            pack_dir = mod_guard.assert_write_output(run_dir / "NotebookLM_Pack")
            ref_dir = mod_guard.assert_write_output(pack_dir / "reference_files")
            pack_dir.mkdir(parents=True, exist_ok=True)
            ref_dir.mkdir(parents=True, exist_ok=True)

            pack = _ensure_filenames(payload.notebook_pack)
            audit = payload.audit_patch
            if audit is not None:
                pack = _apply_audit_patch(pack, audit)

            for doc in (pack.exam_guidelines, pack.topic_scope_map, pack.key_concepts):
                pdf_path = mod_guard.assert_write_output(pack_dir / doc.filename)
                build_notebook_doc_pdf(doc, pdf_path, mod_guard)
                outputs.append(_rel_to_run(pdf_path, run_dir))

            copied_refs: list[str] = []
            skipped_refs: list[str] = []
            if master_deck_path is not None and master_deck_path.exists():
                dst = mod_guard.assert_write_output(ref_dir / master_deck_path.name)
                mod_guard.copy_to_output(master_deck_path, dst)
                copied_refs.append(master_deck_path.name)
                outputs.append(_rel_to_run(dst, run_dir))

            for info in db.list_indexed_files(job.mod_path):
                if info.category != "exam_sample" or info.ext != ".pdf":
                    continue
                src = mod_guard.assert_read(mod_guard.mod_dir / info.rel_path)
                if not src.exists():
                    continue
                if src.stat().st_size <= _MAX_REF_COPY_BYTES:
                    dst = mod_guard.assert_write_output(ref_dir / src.name)
                    mod_guard.copy_to_output(src, dst)
                    copied_refs.append(info.rel_path)
                    outputs.append(_rel_to_run(dst, run_dir))
                else:
                    skipped_refs.append(f"{info.rel_path} (exceeds 15 MB copy limit)")

            expected_files = list(dict.fromkeys([*job.plan.primary_files, *job.plan.cross_ref_files]))
            covered = set(payload.digest.covered_files) if payload.digest else set(expected_files)
            missing_items = audit.missing_items if audit else []
            verified_rules = audit.verified_rules if audit else []
            coverage_notes = audit.coverage_notes if audit else []
            checklist_lines = [
                "# NotebookLM Pack Coverage Checklist",
                "",
                "## Generated Core PDFs",
                "- `01_Exam_Guidelines_and_Logistics.pdf`",
                "- `02_Topic_Scope_and_Focus_Map.pdf`",
                "- `03_Key_Concepts_and_Worked_Patterns.pdf`",
                "",
                "## Completeness Audit",
                f"- **Missing items detected & patched:** {len(missing_items)}",
            ]
            for item in missing_items:
                checklist_lines.append(f"  - Patched into `{audit.doc_target}`: {item}")
            if verified_rules:
                checklist_lines.append("- **Verified exam/syllabus rules:**")
                for rule in verified_rules:
                    checklist_lines.append(f"  - [x] {rule}")
            checklist_lines.extend(["", "## In-Scope Files Checked"])
            for f in expected_files:
                mark = "x" if f in covered else " "
                checklist_lines.append(f"- [{mark}] `{f}`")
            checklist_lines.extend(["", "## Drag-and-Drop Reference Files"])
            for ref in copied_refs:
                checklist_lines.append(f"- Copied to `reference_files/`: `{ref}`")
            for skip in skipped_refs:
                checklist_lines.append(f"- Not copied: `{skip}`")
            if not copied_refs and not skipped_refs:
                checklist_lines.append("- None attached.")
            if coverage_notes:
                checklist_lines.extend(["", "## Auditor Notes"])
                for note in coverage_notes:
                    checklist_lines.append(f"- {note}")

            checklist_text = "\n".join(checklist_lines) + "\n"
            checklist_path = mod_guard.assert_write_output(pack_dir / "coverage_checklist.md")
            mod_guard.write_text(checklist_path, checklist_text)
            checklist_rel = _rel_to_run(checklist_path, run_dir)
            outputs.append(checklist_rel)
            markdown_previews[checklist_rel] = checklist_text
            audit_payload = {
                "missing_items": missing_items,
                "patched_doc": audit.doc_target if (audit and audit.patch_section) else None,
                "verified_rules": verified_rules,
                "copied_references": copied_refs,
                "skipped_references": skipped_refs,
            }
            bots_executed.append("notebook_packager")

        qb_map = {item.bot_id: item for item in payload.quick_bot_outputs}
        for bot in job.quick_bots:
            item = qb_map.get(bot.bot_id)
            if item is None:
                raise ValueError(f"Payload is missing quick_bot_outputs entry for '{bot.bot_id}'.")
            filename = _sanitize_output_filename(bot.output_filename, bot.output_format)
            out_path = mod_guard.assert_write_output(run_dir / filename)
            if bot.output_format == "pptx":
                if item.deck_spec is None:
                    raise ValueError(f"Quick Bot '{bot.bot_id}' requires 'deck_spec'.")
                build_master_deck(item.deck_spec, out_path, mod_guard)
                rel = _rel_to_run(out_path, run_dir)
            elif bot.output_format == "pdf":
                build_markdown_pdf(bot.name, item.markdown, out_path, mod_guard)
                rel = _rel_to_run(out_path, run_dir)
            else:
                mod_guard.write_text(out_path, item.markdown.strip() + "\n")
                rel = _rel_to_run(out_path, run_dir)
                markdown_previews[rel] = item.markdown.strip()
            outputs.append(rel)
            bots_executed.append(f"quick:{bot.bot_id}")

        deduped = list(dict.fromkeys(outputs))
        db.save_run_history(
            mod_path=job.mod_path,
            run_name=job.run_name,
            prompt=job.prompt,
            bots_run=bots_executed,
            estimated_tokens=job.plan.estimated_tokens,
            outputs=deduped,
        )
        return _save_job(
            job.model_copy(
                update={
                    "status": "completed",
                    "outputs": deduped,
                    "markdown_previews": markdown_previews,
                    "audit": audit_payload,
                    "error": "",
                }
            ),
            app_guard,
        )
    except (PermissionError, FileNotFoundError, ValueError, RuntimeError) as err:
        _save_job(job.model_copy(update={"status": "failed", "error": str(err)}), app_guard)
        raise
    finally:
        mod_guard.release()


def launch_in_antigravity(job: AntigravityJobRecord) -> dict:
    addr = os.getenv("ANTIGRAVITY_LS_ADDRESS", "").strip()
    token = os.getenv("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if not addr or not token:
        raise RuntimeError("Antigravity local server environment variables are unavailable in this process.")
    body: dict = {
        "title": f"ModAgent: {job.run_name}",
        "tags": ["modagent"],
        "prompt": [{"text": job.trigger_prompt}],
    }
    project_id = os.getenv("ANTIGRAVITY_PROJECT_ID", "").strip()
    if project_id:
        body["projectId"] = project_id
    req = urllib.request.Request(
        f"http://{addr}/product.v1.ConversationService/CreateConversation",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": token,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ValueError) as err:
        raise RuntimeError(f"Failed to launch Antigravity conversation: {err}") from err


def launch_cli_agent(job: AntigravityJobRecord, provider: CliAgentProvider) -> dict:
    if provider not in _CLI_SPECS:
        raise RuntimeError("Selected provider is copy-paste only. Copy the trigger prompt into your editor agent.")
    binary, prefix = _CLI_SPECS[provider]
    resolved_bin = shutil.which(binary)
    if resolved_bin is None:
        raise RuntimeError(f"CLI binary '{binary}' was not found on PATH. Install it or copy the command manually.")

    app_guard = PathGuard(app_data_dir=APP_DATA_DIR)
    _save_job(job.model_copy(update={"status": "running", "error": ""}), app_guard)
    cmd = [resolved_bin, *prefix, job.trigger_prompt]

    def _runner() -> None:
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(APP_ROOT),
                capture_output=True,
                text=True,
                timeout=600,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as err:
            mark_job_failed(job.job_id, f"{provider} execution failed: {err}")
            return
        latest = get_job(job.job_id)
        if latest.status == "completed":
            return
        detail = (proc.stderr or proc.stdout or "").strip()[:300]
        msg = f"{provider} exited with code {proc.returncode} without completing render."
        if detail:
            msg = f"{msg} {detail}"
        mark_job_failed(job.job_id, msg)

    worker = threading.Thread(target=_runner, daemon=True)
    worker.start()
    return {"launched": True, "provider": provider, "job_id": job.job_id}


def _cli_main() -> None:
    parser = argparse.ArgumentParser(prog="python -m src.antigravity_bridge")
    sub = parser.add_subparsers(dest="command", required=True)

    list_p = sub.add_parser("list")
    list_p.add_argument("--limit", type=int, default=20)

    inspect_p = sub.add_parser("inspect")
    inspect_p.add_argument("job_id")

    render_p = sub.add_parser("render")
    render_p.add_argument("job_id")
    render_p.add_argument("--payload", type=str, default="")

    fail_p = sub.add_parser("fail")
    fail_p.add_argument("job_id")
    fail_p.add_argument("message")

    args = parser.parse_args()
    if args.command == "list":
        jobs = list_jobs(limit=args.limit)
        print(json.dumps([j.model_dump(include={"job_id", "status", "run_name", "mod_path", "created_at"}) for j in jobs], indent=2))
    elif args.command == "inspect":
        job = get_job(args.job_id)
        print(job.model_dump_json(indent=2))
    elif args.command == "render":
        db = ModAgentDB()
        payload = Path(args.payload) if args.payload else None
        result = render_antigravity_job(args.job_id, db, payload_path=payload)
        print(json.dumps({"job_id": result.job_id, "status": result.status, "outputs": result.outputs}, indent=2))
    elif args.command == "fail":
        result = mark_job_failed(args.job_id, args.message)
        print(json.dumps({"job_id": result.job_id, "status": result.status, "error": result.error}, indent=2))


if __name__ == "__main__":
    _cli_main()
