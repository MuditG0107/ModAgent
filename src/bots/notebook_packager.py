from pathlib import Path

from src.db import ModAgentDB
from src.llm import LLMClient
from src.renderers.pdf_builder import build_notebook_doc_pdf
from src.schemas import (
    AuditPatch,
    CrossRefSnippet,
    ExecutionPlan,
    ModuleDigest,
    NotebookPackSpec,
)
from src.security import PathGuard

_MAX_REF_COPY_BYTES = 15 * 1024 * 1024

_PACK_SYSTEM = (
    "You are ModAgent's Gemini Notebook Prep Packager. Produce three dense, zero-fluff "
    "source documents optimized for NotebookLM ingestion:\n"
    "1. exam_guidelines (filename: '01_Exam_Guidelines_and_Logistics.pdf')\n"
    "2. topic_scope_map (filename: '02_Topic_Scope_and_Focus_Map.pdf')\n"
    "3. key_concepts (filename: '03_Key_Concepts_and_Worked_Patterns.pdf')\n"
    "Every fact must come strictly from ModuleDigest and the cross-reference snippets."
)

_AUDIT_SYSTEM = (
    "You are ModAgent's Completeness Auditor. Compare the generated NotebookLM pack against "
    "every in-scope source file and detected syllabus/exam rule. List any missing critical "
    "rules, excluded topics, formulas, or files. If anything critical is missing, provide a "
    "concise patch_section to append to the appropriate doc_target."
)


def _ensure_filenames(pack: NotebookPackSpec) -> NotebookPackSpec:
    return pack.model_copy(
        update={
            "exam_guidelines": pack.exam_guidelines.model_copy(update={"filename": "01_Exam_Guidelines_and_Logistics.pdf"}),
            "topic_scope_map": pack.topic_scope_map.model_copy(update={"filename": "02_Topic_Scope_and_Focus_Map.pdf"}),
            "key_concepts": pack.key_concepts.model_copy(update={"filename": "03_Key_Concepts_and_Worked_Patterns.pdf"}),
        }
    )


def _apply_audit_patch(pack: NotebookPackSpec, audit: AuditPatch) -> NotebookPackSpec:
    if audit.patch_section is None:
        return pack
    target = audit.doc_target
    doc = getattr(pack, target)
    updated_doc = doc.model_copy(update={"sections": [*doc.sections, audit.patch_section]})
    return pack.model_copy(update={target: updated_doc})


def run_notebook_packager(
    digest: ModuleDigest,
    plan: ExecutionPlan,
    cross_refs: list[CrossRefSnippet],
    db: ModAgentDB,
    mod_path: str,
    llm: LLMClient,
    guard: PathGuard,
    master_deck_path: Path | None = None,
) -> tuple[Path, list[Path], dict]:
    pack_dir = guard.assert_write_output(guard.run_dir / "NotebookLM_Pack")
    ref_dir = guard.assert_write_output(pack_dir / "reference_files")
    pack_dir.mkdir(parents=True, exist_ok=True)
    ref_dir.mkdir(parents=True, exist_ok=True)

    cross_block = "\n".join(f"[{s.category}] {s.rel_path}: {s.snippet}" for s in cross_refs) or "None."
    gen_prompt = (
        f"MODULE DIGEST:\n{digest.model_dump_json(indent=2)}\n\n"
        f"CROSS-REF SNIPPETS:\n{cross_block}\n\n"
        f"In-scope primary files: {', '.join(plan.primary_files)}\n"
        f"Cross-referenced files: {', '.join(plan.cross_ref_files)}"
    )
    pack = llm.generate_structured(gen_prompt, NotebookPackSpec, system_instruction=_PACK_SYSTEM, temperature=0.2)
    pack = _ensure_filenames(pack)

    expected_files = list(dict.fromkeys([*plan.primary_files, *plan.cross_ref_files]))
    audit_prompt = (
        f"EXPECTED IN-SCOPE FILES:\n" + "\n".join(f"- {f}" for f in expected_files) + "\n\n"
        f"DETECTED EXAM LOGISTICS:\n" + "\n".join(f"- {r}" for r in digest.exam_logistics) + "\n\n"
        f"EXCLUDED TOPICS:\n" + "\n".join(f"- {t}" for t in digest.excluded_topics) + "\n\n"
        f"GENERATED PACK:\n{pack.model_dump_json(indent=2)}"
    )
    audit = llm.generate_structured(audit_prompt, AuditPatch, system_instruction=_AUDIT_SYSTEM, temperature=0.1)
    pack = _apply_audit_patch(pack, audit)

    written: list[Path] = []
    for doc in (pack.exam_guidelines, pack.topic_scope_map, pack.key_concepts):
        pdf_path = guard.assert_write_output(pack_dir / doc.filename)
        build_notebook_doc_pdf(doc, pdf_path, guard)
        written.append(pdf_path)

    copied_refs: list[str] = []
    skipped_refs: list[str] = []
    if master_deck_path is not None and master_deck_path.exists():
        dst = guard.assert_write_output(ref_dir / master_deck_path.name)
        guard.copy_to_output(master_deck_path, dst)
        copied_refs.append(master_deck_path.name)
        written.append(dst)

    for info in db.list_indexed_files(mod_path):
        if info.category != "exam_sample" or info.ext != ".pdf":
            continue
        src = guard.assert_read(guard.mod_dir / info.rel_path)
        if not src.exists():
            continue
        if src.stat().st_size <= _MAX_REF_COPY_BYTES:
            dst = guard.assert_write_output(ref_dir / src.name)
            guard.copy_to_output(src, dst)
            copied_refs.append(info.rel_path)
            written.append(dst)
        else:
            skipped_refs.append(f"{info.rel_path} (exceeds 15 MB copy limit)")

    checklist_lines = [
        "# NotebookLM Pack Coverage Checklist",
        "",
        "## Generated Core PDFs",
        "- `01_Exam_Guidelines_and_Logistics.pdf`",
        "- `02_Topic_Scope_and_Focus_Map.pdf`",
        "- `03_Key_Concepts_and_Worked_Patterns.pdf`",
        "",
        "## Completeness Audit",
        f"- **Missing items detected & patched:** {len(audit.missing_items)}",
    ]
    for item in audit.missing_items:
        checklist_lines.append(f"  - Patched into `{audit.doc_target}`: {item}")
    if audit.verified_rules:
        checklist_lines.append("- **Verified exam/syllabus rules:**")
        for rule in audit.verified_rules:
            checklist_lines.append(f"  - [x] {rule}")
    checklist_lines.extend(["", "## In-Scope Files Checked"])
    covered_set = set(digest.covered_files)
    for f in expected_files:
        mark = "x" if f in covered_set else " "
        checklist_lines.append(f"- [{mark}] `{f}`")
    checklist_lines.extend(["", "## Drag-and-Drop Reference Files"])
    for ref in copied_refs:
        checklist_lines.append(f"- Copied to `reference_files/`: `{ref}`")
    for skip in skipped_refs:
        checklist_lines.append(f"- Not copied: `{skip}`")
    if not copied_refs and not skipped_refs:
        checklist_lines.append("- None attached.")
    if audit.coverage_notes:
        checklist_lines.extend(["", "## Auditor Notes"])
        for note in audit.coverage_notes:
            checklist_lines.append(f"- {note}")

    checklist_text = "\n".join(checklist_lines) + "\n"
    checklist_path = guard.assert_write_output(pack_dir / "coverage_checklist.md")
    guard.write_text(checklist_path, checklist_text)
    written.append(checklist_path)

    audit_summary = {
        "missing_items": audit.missing_items,
        "patched_doc": audit.doc_target if audit.patch_section else None,
        "verified_rules": audit.verified_rules,
        "copied_references": copied_refs,
        "skipped_references": skipped_refs,
        "checklist_markdown": checklist_text,
    }
    return checklist_path, written, audit_summary
