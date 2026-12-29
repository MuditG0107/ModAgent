import hashlib
import json
from pathlib import Path
import re

import docx
from pptx import Presentation
import pymupdf

from src.db import ModAgentDB
from src.schemas import IndexedFileInfo, IndexSummary
from src.security import PathGuard

SUPPORTED_EXTENSIONS = {
    ".pdf",
    ".pptx",
    ".docx",
    ".ipynb",
    ".md",
    ".txt",
    ".py",
    ".java",
    ".c",
    ".cpp",
    ".js",
    ".ts",
    ".sql",
}

CODE_LANGUAGE_MAP = {
    ".py": "Python",
    ".java": "Java",
    ".c": "C",
    ".cpp": "C++",
    ".js": "JavaScript",
    ".ts": "TypeScript",
    ".sql": "SQL",
    ".ipynb": "Python",
}

SKIP_DIR_NAMES = {
    ".git",
    "__pycache__",
    "node_modules",
    ".venv",
    "venv",
    ".ipynb_checkpoints",
    ".idea",
    ".vscode",
    "NotebookLM_Pack",
}

_WEEK_RE = re.compile(r"(?:week|wk)\s*[-_]?\s*(\d{1,2})\b|\bw(\d{1,2})\b", re.IGNORECASE)
_LANGUAGE_HINT_RE = [
    ("Python", re.compile(r"\b(python|pytest|pandas|numpy|def\s+\w+\(|import\s+\w+)\b", re.IGNORECASE)),
    ("Java", re.compile(r"\b(java|public\s+class|system\.out\.println|javac)\b", re.IGNORECASE)),
    ("C++", re.compile(r"\b(c\+\+|std::|#include\s*<iostream>)\b", re.IGNORECASE)),
    ("C", re.compile(r"\b(#include\s*<stdio\.h>|printf\(|malloc\()\b", re.IGNORECASE)),
    ("TypeScript", re.compile(r"\b(typescript|interface\s+\w+|:\s*string)\b", re.IGNORECASE)),
    ("JavaScript", re.compile(r"\b(javascript|node\.js|console\.log\(|const\s+\w+\s*=)\b", re.IGNORECASE)),
    ("SQL", re.compile(r"\b(select\s+.+\s+from|create\s+table|group\s+by)\b", re.IGNORECASE)),
]


def _extract_pdf(path: Path) -> str:
    parts: list[str] = []
    with pymupdf.open(str(path)) as doc:
        for idx, page in enumerate(doc, start=1):
            text = page.get_text("text").strip()
            if text:
                parts.append(f"[Page {idx}]\n{text}")
    return "\n\n".join(parts)


def _extract_pptx(path: Path) -> str:
    prs = Presentation(str(path))
    parts: list[str] = []
    for idx, slide in enumerate(prs.slides, start=1):
        lines: list[str] = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                txt = shape.text_frame.text.strip()
                if txt:
                    lines.append(txt)
            if shape.has_table:
                for row in shape.table.rows:
                    row_txt = " | ".join(cell.text.strip() for cell in row.cells)
                    if row_txt.strip(" |"):
                        lines.append(row_txt)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                lines.append(f"Notes: {notes}")
        if lines:
            parts.append(f"[Slide {idx}]\n" + "\n".join(lines))
    return "\n\n".join(parts)


def _extract_docx(path: Path) -> str:
    document = docx.Document(str(path))
    lines: list[str] = []
    for para in document.paragraphs:
        txt = para.text.strip()
        if txt:
            lines.append(txt)
    for table in document.tables:
        for row in table.rows:
            row_txt = " | ".join(cell.text.strip().replace("\n", " ") for cell in row.cells)
            if row_txt.strip(" |"):
                lines.append(row_txt)
    return "\n".join(lines)


def _extract_ipynb(path: Path) -> str:
    raw = path.read_text(encoding="utf-8", errors="replace")
    data = json.loads(raw)
    parts: list[str] = []
    for idx, cell in enumerate(data.get("cells", []), start=1):
        cell_type = cell.get("cell_type", "code")
        source = cell.get("source", [])
        text = "".join(source) if isinstance(source, list) else str(source)
        text = text.strip()
        if text:
            parts.append(f"[Cell {idx} - {cell_type}]\n{text}")
    return "\n\n".join(parts)


def extract_text_from_file(path: Path | str, guard: PathGuard) -> str:
    safe_path = guard.assert_read(path)
    ext = safe_path.suffix.lower()
    if ext == ".pdf":
        return _extract_pdf(safe_path)
    if ext == ".pptx":
        return _extract_pptx(safe_path)
    if ext == ".docx":
        return _extract_docx(safe_path)
    if ext == ".ipynb":
        try:
            return _extract_ipynb(safe_path)
        except json.JSONDecodeError:
            return safe_path.read_text(encoding="utf-8", errors="replace")
    return safe_path.read_text(encoding="utf-8", errors="replace")


def compute_file_hash(rel_path: str, file_path: Path) -> str:
    st = file_path.stat()
    raw = f"{rel_path}|{st.st_mtime_ns}|{st.st_size}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def extract_week_num(rel_path: str) -> int | None:
    match = _WEEK_RE.search(rel_path)
    if not match:
        return None
    val = int(match.group(1) or match.group(2))
    return val if 1 <= val <= 16 else None


def classify_category(rel_path: str, ext: str) -> str:
    lower = rel_path.lower()
    if any(k in lower for k in ("mid-term sample", "midterm sample", "sample exam", "sample_midterm", "past paper", "past_paper", "trial lab", "trial test", "mock exam", "practice exam", "sample paper")):
        return "exam_sample"
    if any(k in lower for k in ("course detail", "course_detail", "syllabus", "outline", "announcement", "guideline", "rubric", "logistics", "schedule", "grading")):
        return "syllabus"
    if any(k in lower for k in ("/ice", "ice/", "in-class", "in_class", "ice_", "ice ")):
        return "ice"
    if any(k in lower for k in ("lab ", "lab_", "lab/", "labs/", "homework", "assignment", "exercise", "tutorial")):
        return "lab"
    if ext in {".pptx", ".pdf", ".docx"} and any(k in lower for k in ("week", "wk", "lecture", "slide", "chapter", "topic")):
        return "lecture"
    if ext in CODE_LANGUAGE_MAP:
        return "code"
    if ext == ".pptx":
        return "lecture"
    return "other"


def detect_language(ext: str, title: str, text: str) -> str | None:
    if ext in CODE_LANGUAGE_MAP:
        return CODE_LANGUAGE_MAP[ext]
    sample = f"{title}\n{text[:1500]}"
    for lang, pattern in _LANGUAGE_HINT_RE:
        if pattern.search(sample):
            return lang
    return None


def extract_title(path: Path, text: str) -> str:
    for line in text.splitlines():
        clean = re.sub(r"^\[(?:Page|Slide|Cell)\s+[^\]]+\]\s*", "", line).strip(" #*-\t")
        if len(clean) >= 4:
            return clean[:90]
    return path.stem.replace("_", " ").replace("-", " ")[:90]


def chunk_text(text: str, chunk_size: int = 1200, overlap: int = 150) -> list[str]:
    clean = text.strip()
    if not clean:
        return []
    if len(clean) <= chunk_size:
        return [clean]
    chunks: list[str] = []
    start = 0
    total = len(clean)
    while start < total:
        end = min(start + chunk_size, total)
        if end < total:
            split_at = clean.rfind("\n", start + chunk_size // 2, end)
            if split_at == -1:
                split_at = clean.rfind(" ", start + chunk_size // 2, end)
            if split_at > start:
                end = split_at
        piece = clean[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= total:
            break
        start = max(end - overlap, start + 1)
    return chunks


def _should_skip_file(rel: Path, known_run_names: set[str]) -> bool:
    if rel.parts and rel.parts[0] in known_run_names:
        return True
    for part in rel.parts[:-1]:
        if part in SKIP_DIR_NAMES or part.startswith("."):
            return True
    return rel.suffix.lower() not in SUPPORTED_EXTENSIONS


def index_module(mod_dir: Path | str, db: ModAgentDB) -> IndexSummary:
    guard = PathGuard(mod_dir=mod_dir)
    try:
        root = guard.mod_dir
        mod_path = str(root)
        known_runs = db.get_known_run_names(mod_path)
        existing_hashes = db.get_indexed_map(mod_path)
        active_rel_paths: set[str] = set()
        reindexed = 0
        skipped = 0

        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(root)
            if _should_skip_file(rel, known_runs):
                continue
            rel_posix = rel.as_posix()
            active_rel_paths.add(rel_posix)
            file_hash = compute_file_hash(rel_posix, path)
            if existing_hashes.get(rel_posix) == file_hash:
                skipped += 1
                continue
            safe_path = guard.assert_read(path)
            ext = safe_path.suffix.lower()
            try:
                text = extract_text_from_file(safe_path, guard)
            except (pymupdf.FileDataError, ValueError, OSError, KeyError):
                text = ""
            title = extract_title(safe_path, text)
            category = classify_category(rel_posix, ext)
            week_num = extract_week_num(rel_posix)
            language = detect_language(ext, title, text)
            info = IndexedFileInfo(
                rel_path=rel_posix,
                category=category,
                week_num=week_num,
                language=language,
                title=title,
                char_count=len(text),
                ext=ext,
            )
            chunks = chunk_text(text)
            db.upsert_file_and_chunks(mod_path, info, file_hash, chunks)
            reindexed += 1

        removed = db.prune_deleted_files(mod_path, active_rel_paths)
        all_files = db.list_indexed_files(mod_path)
        weeks = sorted({f.week_num for f in all_files if f.week_num is not None})
        categories: dict[str, int] = {}
        lang_counts: dict[str, int] = {}
        for f in all_files:
            categories[f.category] = categories.get(f.category, 0) + 1
            if f.language:
                lang_counts[f.language] = lang_counts.get(f.language, 0) + 1
        languages = [k for k, _ in sorted(lang_counts.items(), key=lambda kv: (-kv[1], kv[0]))]
        return IndexSummary(
            mod_path=mod_path,
            total_files=len(all_files),
            reindexed_files=reindexed,
            skipped_cached_files=skipped,
            removed_files=removed,
            weeks_detected=weeks,
            categories=categories,
            languages_detected=languages,
            exam_samples=[f.rel_path for f in all_files if f.category == "exam_sample"],
            syllabus_files=[f.rel_path for f in all_files if f.category == "syllabus"],
            code_files=[f.rel_path for f in all_files if f.ext in CODE_LANGUAGE_MAP],
            files=all_files,
        )
    finally:
        guard.release()
