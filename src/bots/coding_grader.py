from pathlib import Path
import py_compile
import re
import shutil
import subprocess
import tempfile

from src.db import ModAgentDB
from src.indexer import CODE_LANGUAGE_MAP
from src.llm import LLMClient
from src.security import PathGuard

_GRADER_SYSTEM = (
    "You are ModAgent's Coding Lab Grader. Produce a crisp, high-signal Markdown code review "
    "with ZERO fluff. Output EXACTLY these five top-level sections and nothing else:\n"
    "## Summary Verdict\n"
    "(2 lines max)\n\n"
    "## Errors & Bugs\n"
    "(exact file/line/function + concrete fix)\n\n"
    "## Course Guideline & Edge-Case Gaps\n"
    "(check against provided lab instructions, rubrics, and coding guidelines)\n\n"
    "## High-Impact Improvements\n"
    "(ranked, concrete code improvements)\n\n"
    "## Done Well\n"
    "(specific strengths observed)"
)

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_-]+")


def _collect_target_files(target_paths: list[str], mod_path: str, guard: PathGuard) -> list[Path]:
    found: list[Path] = []
    seen: set[Path] = set()
    root = guard.mod_dir
    for raw in target_paths:
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = root / candidate
        safe = guard.assert_read(candidate)
        if safe.is_file() and safe not in seen:
            found.append(safe)
            seen.add(safe)
        elif safe.is_dir():
            for child in sorted(safe.rglob("*")):
                if child.is_file() and child.suffix.lower() in CODE_LANGUAGE_MAP and child not in seen:
                    found.append(guard.assert_read(child))
                    seen.add(child)
    if not found:
        for child in sorted(root.rglob("*")):
            if child.is_file() and child.suffix.lower() in {".py", ".java", ".c", ".cpp", ".js", ".ts"}:
                if any(k in child.as_posix().lower() for k in ("lab", "ice", "homework", "assignment")):
                    found.append(guard.assert_read(child))
                    if len(found) >= 5:
                        break
    return found


def _detect_languages(files: list[Path], db: ModAgentDB, mod_path: str) -> list[str]:
    langs = {CODE_LANGUAGE_MAP[f.suffix.lower()] for f in files if f.suffix.lower() in CODE_LANGUAGE_MAP}
    if not langs:
        for info in db.list_indexed_files(mod_path):
            if info.language:
                langs.add(info.language)
    return sorted(langs) or ["General"]


def _run_safe_syntax_checks(files: list[Path]) -> list[str]:
    reports: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        for path in files:
            ext = path.suffix.lower()
            if ext == ".py":
                try:
                    py_compile.compile(str(path), cfile=str(tmp_dir / f"{path.stem}.pyc"), doraise=True)
                    reports.append(f"- `{path.name}`: py_compile PASSED (no syntax errors)")
                except py_compile.PyCompileError as err:
                    reports.append(f"- `{path.name}`: py_compile FAILED — {err.msg}")
            elif ext == ".java" and shutil.which("javac"):
                try:
                    proc = subprocess.run(
                        ["javac", "-Xlint", "-d", str(tmp_dir), str(path)],
                        capture_output=True,
                        text=True,
                        timeout=15,
                        check=False,
                    )
                    if proc.returncode == 0:
                        msg = proc.stderr.strip() or "clean compile"
                        reports.append(f"- `{path.name}`: javac -Xlint PASSED ({msg[:240]})")
                    else:
                        reports.append(f"- `{path.name}`: javac -Xlint FAILED — {proc.stderr.strip()[:300]}")
                except (FileNotFoundError, subprocess.TimeoutExpired) as err:
                    reports.append(f"- `{path.name}`: javac check skipped ({err})")
            elif ext == ".js" and shutil.which("node"):
                try:
                    proc = subprocess.run(
                        ["node", "--check", str(path)],
                        capture_output=True,
                        text=True,
                        timeout=10,
                        check=False,
                    )
                    if proc.returncode == 0:
                        reports.append(f"- `{path.name}`: node --check PASSED")
                    else:
                        reports.append(f"- `{path.name}`: node --check FAILED — {proc.stderr.strip()[:300]}")
                except (FileNotFoundError, subprocess.TimeoutExpired) as err:
                    reports.append(f"- `{path.name}`: node check skipped ({err})")
            else:
                reports.append(f"- `{path.name}`: static compiler unavailable for `{ext}`; LLM inspection only")
    return reports


def _derive_review_label(files: list[Path], mod_dir: Path) -> str:
    if not files:
        return "Code_Review"
    first = files[0]
    rel_parts = first.relative_to(mod_dir).parts
    if len(rel_parts) >= 2:
        folder = rel_parts[-2]
        if any(k in folder.lower() for k in ("lab", "ice", "hw", "assignment")):
            clean = _SAFE_NAME_RE.sub("", folder.title().replace(" ", ""))
            if clean:
                return f"{clean}_Code_Review"
    clean_stem = _SAFE_NAME_RE.sub("_", first.stem).strip("_")
    return f"{clean_stem or 'Lab'}_Code_Review"


def _number_lines(code: str) -> str:
    return "\n".join(f"L{idx:03d}: {line}" for idx, line in enumerate(code.splitlines(), start=1))


def run_coding_grader(
    target_paths: list[str],
    db: ModAgentDB,
    mod_path: str,
    llm: LLMClient,
    guard: PathGuard,
) -> tuple[Path, str]:
    files = _collect_target_files(target_paths, mod_path, guard)
    if not files:
        raise FileNotFoundError("No code files found to grade. Select a target code file or folder.")

    languages = _detect_languages(files, db, mod_path)
    syntax_reports = _run_safe_syntax_checks(files)

    target_rel_set = {f.relative_to(guard.mod_dir).as_posix() for f in files}
    query_terms = " ".join([f.parent.name for f in files[:2]] + [f.stem for f in files[:2]] + ["rubric guideline edge case"])
    rubric_hits = db.search_fts(
        mod_path,
        query_terms,
        exclude_paths=target_rel_set,
        categories={"lab", "ice", "syllabus"},
        limit=8,
    )
    if not rubric_hits:
        rubric_hits = db.search_fts(mod_path, "coding style guideline edge case rubric", exclude_paths=target_rel_set, limit=6)

    rubric_block = "\n".join(
        f"[{h.category}] {h.rel_path}: {h.snippet}" for h in rubric_hits
    ) or "No matching rubric/guideline snippets found."

    code_sections: list[str] = []
    for path in files:
        rel = path.relative_to(guard.mod_dir).as_posix()
        numbered = _number_lines(guard.read_text(path))
        code_sections.append(f"=== FILE: {rel} ===\n{numbered[:12000]}")

    prompt = (
        f"Detected Language(s): {', '.join(languages)}\n\n"
        f"READ-ONLY SYNTAX VALIDATION:\n" + "\n".join(syntax_reports) + "\n\n"
        f"RELEVANT LAB INSTRUCTIONS / RUBRICS / GUIDELINES:\n{rubric_block}\n\n"
        f"TARGET CODE:\n" + "\n\n".join(code_sections)
    )
    markdown = llm.generate_text(prompt, system_instruction=_GRADER_SYSTEM, temperature=0.15).strip()
    required = [
        "## Summary Verdict",
        "## Errors & Bugs",
        "## Course Guideline & Edge-Case Gaps",
        "## High-Impact Improvements",
        "## Done Well",
    ]
    for heading in required:
        if heading not in markdown:
            markdown += f"\n\n{heading}\n- None noted.\n"

    review_name = _derive_review_label(files, guard.mod_dir)
    out_path = guard.assert_write_output(guard.run_dir / f"{review_name}.md")
    guard.write_text(out_path, markdown + "\n")
    return out_path, markdown
