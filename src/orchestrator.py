import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
import time

from google.genai import errors

from src.bots.coding_grader import run_coding_grader
from src.bots.master_deck import run_master_deck
from src.bots.notebook_packager import run_notebook_packager
from src.bots.practice_exam import run_practice_exam
from src.bots.quick_bot_runner import run_quick_bot
from src.db import ModAgentDB
from src.digest import build_module_digest
from src.llm import LLMClient
from src.schemas import CrossRefSnippet, ModuleDigest, RunRequest
from src.security import PathGuard


def _rel_to_run(path: Path, run_dir: Path) -> str:
    return path.resolve().relative_to(run_dir.resolve()).as_posix()


async def execute_run(
    db: ModAgentDB,
    llm: LLMClient,
    req: RunRequest,
) -> AsyncIterator[dict]:
    guard = PathGuard(mod_dir=req.mod_path, run_name=req.run_name)
    outputs: list[str] = []
    markdown_previews: dict[str, str] = {}
    audit_payload: dict | None = None
    bots_executed: list[str] = []
    master_deck_path: Path | None = None
    run_start = time.perf_counter()

    try:
        run_dir = guard.ensure_run_dir()
        plan = req.plan
        needs_digest = any(b != "coding_grader" for b in plan.bots_to_run) or bool(plan.quick_bot_ids)

        digest: ModuleDigest | None = None
        cross_refs: list[CrossRefSnippet] = []

        if needs_digest:
            yield {
                "stage": "digest",
                "bot": "digest",
                "status": "running",
                "message": f"Distilling shared ModuleDigest from {len(plan.primary_files)} primary & {len(plan.cross_ref_files)} cross-ref files...",
            }
            t0 = time.perf_counter()
            digest, cross_refs = await asyncio.to_thread(build_module_digest, db, llm, req.mod_path, plan)
            elapsed = int((time.perf_counter() - t0) * 1000)
            yield {
                "stage": "digest",
                "bot": "digest",
                "status": "done",
                "elapsed_ms": elapsed,
                "message": f"Digest ready: {len(digest.topics)} topics, {len(digest.covered_files)} files covered.",
            }

        for bot_id in plan.bots_to_run:
            t0 = time.perf_counter()
            if bot_id == "master_deck":
                yield {"stage": "bot", "bot": bot_id, "status": "running", "message": "Generating Master_Deck.pptx..."}
                deck_path = await asyncio.to_thread(run_master_deck, digest, llm, guard)
                master_deck_path = deck_path
                rel = _rel_to_run(deck_path, run_dir)
                outputs.append(rel)
                bots_executed.append(bot_id)
                yield {
                    "stage": "bot",
                    "bot": bot_id,
                    "status": "done",
                    "elapsed_ms": int((time.perf_counter() - t0) * 1000),
                    "outputs": [rel],
                    "message": f"Created {rel}",
                }
            elif bot_id == "practice_exam":
                yield {"stage": "bot", "bot": bot_id, "status": "running", "message": f"Authoring {plan.exam_difficulty} practice exam & worked solutions..."}
                exam_path, sol_path = await asyncio.to_thread(run_practice_exam, digest, plan, db, req.mod_path, llm, guard)
                rels = [_rel_to_run(exam_path, run_dir), _rel_to_run(sol_path, run_dir)]
                outputs.extend(rels)
                bots_executed.append(bot_id)
                yield {
                    "stage": "bot",
                    "bot": bot_id,
                    "status": "done",
                    "elapsed_ms": int((time.perf_counter() - t0) * 1000),
                    "outputs": rels,
                    "message": "Created Practice_Exam.pdf & Practice_Exam_Solutions.pdf",
                }
            elif bot_id == "coding_grader":
                yield {"stage": "bot", "bot": bot_id, "status": "running", "message": "Running syntax checks & reviewing code against rubrics..."}
                review_path, review_md = await asyncio.to_thread(run_coding_grader, plan.target_code_paths, db, req.mod_path, llm, guard)
                rel = _rel_to_run(review_path, run_dir)
                outputs.append(rel)
                markdown_previews[rel] = review_md
                bots_executed.append(bot_id)
                yield {
                    "stage": "bot",
                    "bot": bot_id,
                    "status": "done",
                    "elapsed_ms": int((time.perf_counter() - t0) * 1000),
                    "outputs": [rel],
                    "markdown_previews": {rel: review_md},
                    "message": f"Created {rel}",
                }
            elif bot_id == "notebook_packager":
                yield {"stage": "bot", "bot": bot_id, "status": "running", "message": "Building NotebookLM PDFs & running Completeness Audit..."}
                checklist_path, written_paths, audit_summary = await asyncio.to_thread(
                    run_notebook_packager,
                    digest,
                    plan,
                    cross_refs,
                    db,
                    req.mod_path,
                    llm,
                    guard,
                    master_deck_path,
                )
                rels = [_rel_to_run(p, run_dir) for p in written_paths]
                checklist_rel = _rel_to_run(checklist_path, run_dir)
                outputs.extend(rels)
                markdown_previews[checklist_rel] = audit_summary["checklist_markdown"]
                audit_payload = {
                    "missing_items": audit_summary["missing_items"],
                    "patched_doc": audit_summary["patched_doc"],
                    "verified_rules": audit_summary["verified_rules"],
                    "copied_references": audit_summary["copied_references"],
                    "skipped_references": audit_summary["skipped_references"],
                }
                bots_executed.append(bot_id)
                yield {
                    "stage": "bot",
                    "bot": bot_id,
                    "status": "done",
                    "elapsed_ms": int((time.perf_counter() - t0) * 1000),
                    "outputs": rels,
                    "audit": audit_payload,
                    "markdown_previews": {checklist_rel: audit_summary["checklist_markdown"]},
                    "message": f"Packaged 3 NotebookLM PDFs + audit ({len(audit_summary['missing_items'])} patched).",
                }

        for q_id in plan.quick_bot_ids:
            bot_cfg = db.get_custom_bot(q_id)
            if bot_cfg is None:
                continue
            t0 = time.perf_counter()
            yield {"stage": "quick_bot", "bot": q_id, "status": "running", "message": f"Running Quick Bot: {bot_cfg.name}..."}
            user_file = req.quick_bot_user_files.get(q_id) or None
            out_path, preview_md = await asyncio.to_thread(run_quick_bot, bot_cfg, digest, user_file, llm, guard)
            rel = _rel_to_run(out_path, run_dir)
            outputs.append(rel)
            bots_executed.append(f"quick:{q_id}")
            evt: dict = {
                "stage": "quick_bot",
                "bot": q_id,
                "status": "done",
                "elapsed_ms": int((time.perf_counter() - t0) * 1000),
                "outputs": [rel],
                "message": f"Created {rel}",
            }
            if preview_md and rel.endswith(".md"):
                markdown_previews[rel] = preview_md
                evt["markdown_previews"] = {rel: preview_md}
            yield evt

        deduped_outputs = list(dict.fromkeys(outputs))
        db.save_run_history(
            mod_path=req.mod_path,
            run_name=req.run_name,
            prompt=req.prompt,
            bots_run=bots_executed,
            estimated_tokens=plan.estimated_tokens,
            outputs=deduped_outputs,
        )
        yield {
            "stage": "complete",
            "bot": "orchestrator",
            "status": "done",
            "elapsed_ms": int((time.perf_counter() - run_start) * 1000),
            "outputs": deduped_outputs,
            "audit": audit_payload,
            "markdown_previews": markdown_previews,
            "run_dir": str(run_dir),
            "message": f"Completed {len(bots_executed)} bots into {req.run_name}.",
        }
    except (PermissionError, FileNotFoundError, RuntimeError, ValueError, errors.APIError) as err:
        yield {
            "stage": "error",
            "bot": "orchestrator",
            "status": "error",
            "message": str(err),
        }
    finally:
        guard.release()
