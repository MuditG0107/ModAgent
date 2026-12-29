from pathlib import Path

from src.db import ModAgentDB
from src.llm import LLMClient
from src.renderers.pdf_builder import build_exam_pdf, build_solutions_pdf
from src.schemas import ExecutionPlan, ModuleDigest, PracticeExamSpec
from src.security import PathGuard

_EXAM_SYSTEM = (
    "You are ModAgent's Practice Exam Author. Generate a rigorous, print-ready university exam "
    "mirroring the style, mark allocation, and structure of any provided sample exam excerpts while "
    "staying strictly inside the tested topics from ModuleDigest (never test explicitly excluded topics). "
    "Default to HARD exam difficulty unless overridden. Provide complete worked solutions, explicit "
    "marking points, and common mistake warnings for every question."
)


def _load_sample_exam_excerpts(db: ModAgentDB, mod_path: str, max_chars: int = 8000) -> str:
    samples = [f.rel_path for f in db.list_indexed_files(mod_path) if f.category == "exam_sample"]
    if not samples:
        return "No sample exam files detected."
    grouped = db.get_chunks_for_files(mod_path, samples)
    blocks: list[str] = []
    used = 0
    for path in samples:
        txt = "\n".join(grouped.get(path, []))[:3000]
        if not txt:
            continue
        if used + len(txt) > max_chars:
            break
        blocks.append(f"=== SAMPLE EXAM: {path} ===\n{txt}")
        used += len(txt)
    return "\n\n".join(blocks) or "No extractable sample exam text."


def run_practice_exam(
    digest: ModuleDigest,
    plan: ExecutionPlan,
    db: ModAgentDB,
    mod_path: str,
    llm: LLMClient,
    guard: PathGuard,
) -> tuple[Path, Path]:
    sample_text = _load_sample_exam_excerpts(db, mod_path)
    additions = "\n".join(f"- {a}" for a in plan.custom_exam_additions) or "None specified."
    prompt = (
        f"Requested Difficulty: {plan.exam_difficulty.upper()}\n"
        f"Custom Exam Additions requested by student:\n{additions}\n\n"
        f"MODULE DIGEST:\n{digest.model_dump_json(indent=2)}\n\n"
        f"SAMPLE EXAM STYLE REFERENCES:\n{sample_text}\n\n"
        "Mirror the section layout and mark style of the sample papers where available, "
        "and ensure total_marks matches the sum of all section questions."
    )
    spec = llm.generate_structured(prompt, PracticeExamSpec, system_instruction=_EXAM_SYSTEM, temperature=0.3)
    exam_path = guard.assert_write_output(guard.run_dir / "Practice_Exam.pdf")
    sol_path = guard.assert_write_output(guard.run_dir / "Practice_Exam_Solutions.pdf")
    build_exam_pdf(spec, exam_path, guard)
    build_solutions_pdf(spec, sol_path, guard)
    return exam_path, sol_path
