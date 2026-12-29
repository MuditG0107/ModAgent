import re

from src.db import ModAgentDB
from src.llm import LLMClient
from src.schemas import CoreBotId, ExecutionPlan, IndexedFileInfo, PlannerDraft

_WEEK_RANGE_RE = re.compile(r"\b(?:week|wk)s?\s*(\d{1,2})\s*(?:-|–|to|through)\s*(\d{1,2})\b", re.IGNORECASE)
_SINGLE_WEEK_RE = re.compile(r"\b(?:week|wk)\s*(\d{1,2})\b", re.IGNORECASE)
_STOPWORDS = {
    "the", "and", "for", "with", "from", "this", "that", "just", "only", "skip",
    "make", "create", "build", "generate", "using", "about", "into", "over", "also",
    "include", "check", "grade", "review", "please", "need", "want", "my", "me",
}

_BOT_OUTPUT_OVERHEAD = {
    "master_deck": 2200,
    "practice_exam": 3200,
    "coding_grader": 1600,
    "notebook_packager": 3600,
}

_PLANNER_SYSTEM = (
    "You are ModAgent's Scope Planner. Given a compact module file tree, user prompt, "
    "and toggled bots, return a strict ExecutionPlan draft. "
    "Respect explicit prompt exclusions (e.g., 'skip practice exam', 'just master deck') "
    "and explicit inclusions (e.g., 'check my lab 3 code'). "
    "Select primary_files matching the requested teaching scope. "
    "Generate 3-6 targeted FTS5 cross_ref_queries (short keywords like 'exam duration', "
    "'midterm syllabus', 'grading rubric', 'coding guidelines') for secondary folders "
    "outside primary_files. Default exam_difficulty to 'hard' unless the user explicitly "
    "requests 'easy' or 'medium'. Put any requested non-sample question formats into "
    "custom_exam_additions."
)


def build_compact_tree(files: list[IndexedFileInfo]) -> str:
    lines: list[str] = []
    for f in files:
        wk = f"W{f.week_num}" if f.week_num is not None else "-"
        lang = f.language or "-"
        title = f.title[:70].replace("\n", " ")
        lines.append(f"{f.rel_path} | {f.category} | {wk} | {lang} | {f.char_count}c | {title}")
    return "\n".join(lines)


def _extract_requested_weeks(prompt: str) -> set[int] | None:
    weeks: set[int] = set()
    for match in _WEEK_RANGE_RE.finditer(prompt):
        lo, hi = int(match.group(1)), int(match.group(2))
        if lo <= hi:
            weeks.update(range(lo, min(hi, 16) + 1))
    if weeks:
        return weeks
    for match in _SINGLE_WEEK_RE.finditer(prompt):
        val = int(match.group(1))
        if 1 <= val <= 16:
            weeks.add(val)
    return weeks or None


def _resolve_bots(
    prompt: str,
    enabled_bots: list[CoreBotId],
    target_code_paths: list[str],
) -> list[CoreBotId]:
    lower = prompt.lower()
    active: list[CoreBotId] = list(dict.fromkeys(enabled_bots))

    if any(p in lower for p in ("just master deck", "only master deck", "only deck", "slides only")):
        active = ["master_deck"]
    elif any(p in lower for p in ("just practice exam", "only practice exam", "only exam", "exam only")):
        active = ["practice_exam"]
    elif any(p in lower for p in ("just notebook", "only notebook", "notebooklm only")):
        active = ["notebook_packager"]
    elif any(p in lower for p in ("just grade", "only grade", "only code review")):
        active = ["coding_grader"]
    else:
        exclusions: list[tuple[CoreBotId, tuple[str, ...]]] = [
            ("master_deck", ("skip deck", "skip master deck", "no deck", "no slides", "without deck")),
            ("practice_exam", ("skip practice exam", "skip exam", "no practice exam", "no exam", "without exam")),
            ("notebook_packager", ("skip notebook", "no notebook", "without notebook")),
            ("coding_grader", ("skip code", "skip grading", "no code review", "skip grader")),
        ]
        for bot_id, phrases in exclusions:
            if any(ph in lower for ph in phrases):
                active = [b for b in active if b != bot_id]

    wants_grader = bool(target_code_paths) or any(
        ph in lower for ph in ("check my", "grade my", "review my", "code review", "lab code", "grade code")
    )
    if wants_grader and "coding_grader" not in active:
        active.append("coding_grader")
    elif not wants_grader and "coding_grader" in active and "coding_grader" not in enabled_bots:
        active.remove("coding_grader")

    return active


def _detect_difficulty(prompt: str) -> str:
    lower = prompt.lower()
    if any(k in lower for k in ("easy", "beginner", "gentle", "warm-up", "warmup")):
        return "easy"
    if any(k in lower for k in ("medium", "moderate", "standard difficulty")):
        return "medium"
    return "hard"


def _extract_custom_additions(prompt: str) -> list[str]:
    additions: list[str] = []
    lower = prompt.lower()
    for cue in ("include ", "add ", "extra ", "also test ", "focus on "):
        idx = lower.find(cue)
        if idx != -1:
            snippet = prompt[idx : idx + 120].split(".")[0].strip()
            if len(snippet) > len(cue) + 3:
                additions.append(snippet)
    return additions[:4]


def _default_primary_files(files: list[IndexedFileInfo], requested_weeks: set[int] | None) -> list[str]:
    teaching = [f for f in files if f.category in {"lecture", "ice", "lab"}]
    if requested_weeks:
        matched = [f.rel_path for f in teaching if f.week_num in requested_weeks]
        if matched:
            return matched
    if teaching:
        return [f.rel_path for f in teaching]
    return [f.rel_path for f in files if f.category not in {"exam_sample"}]


def _default_cross_ref_queries(prompt: str, files: list[IndexedFileInfo]) -> list[str]:
    queries = ["exam format duration excluded", "syllabus grading rubric guidelines", "allowed cheat sheet rules"]
    if any(f.category == "exam_sample" for f in files):
        queries.append("section marks question")
    tokens = [w.lower() for w in re.findall(r"[A-Za-z]{4,}", prompt) if w.lower() not in _STOPWORDS]
    if tokens:
        queries.append(" ".join(dict.fromkeys(tokens[:5])))
    return queries[:6]


def estimate_tokens(
    files: list[IndexedFileInfo],
    primary_files: list[str],
    cross_ref_char_count: int,
    bots_to_run: list[CoreBotId],
    quick_bot_count: int,
    tree_chars: int,
) -> int:
    by_path = {f.rel_path: f.char_count for f in files}
    raw_primary_chars = min(sum(by_path.get(p, 0) for p in primary_files), 60000)
    planner_tokens = max(tree_chars // 4, 250)
    digest_tokens = (raw_primary_chars + min(cross_ref_char_count, 16000)) // 4 + 1400
    if bots_to_run == ["coding_grader"] and quick_bot_count == 0:
        digest_tokens = min(cross_ref_char_count, 8000) // 4
    bots_tokens = sum(_BOT_OUTPUT_OVERHEAD.get(b, 1500) for b in bots_to_run) + quick_bot_count * 1500
    return int(planner_tokens + digest_tokens + bots_tokens)


def plan_deterministic(
    files: list[IndexedFileInfo],
    prompt: str,
    enabled_bots: list[CoreBotId],
    target_code_paths: list[str],
) -> PlannerDraft:
    requested_weeks = _extract_requested_weeks(prompt)
    bots = _resolve_bots(prompt, enabled_bots, target_code_paths)
    primary = _default_primary_files(files, requested_weeks)
    queries = _default_cross_ref_queries(prompt, files)
    difficulty = _detect_difficulty(prompt)
    additions = _extract_custom_additions(prompt)
    wk_label = (
        f"Weeks {min(requested_weeks)}-{max(requested_weeks)}"
        if requested_weeks
        else "All detected teaching weeks"
    )
    summary = f"{wk_label} · {len(primary)} primary files · {difficulty} exam difficulty"
    return PlannerDraft(
        bots_to_run=bots,
        primary_files=primary,
        cross_ref_queries=queries,
        exam_difficulty=difficulty,
        custom_exam_additions=additions,
        scope_summary=summary,
    )


def create_execution_plan(
    db: ModAgentDB,
    llm: LLMClient,
    mod_path: str,
    prompt: str,
    enabled_bots: list[CoreBotId],
    target_code_paths: list[str] | None = None,
    enabled_quick_bots: list[str] | None = None,
    force_deterministic: bool = False,
) -> ExecutionPlan:
    files = db.list_indexed_files(mod_path)
    valid_paths = {f.rel_path for f in files}
    code_targets = list(target_code_paths or [])
    quick_ids = list(enabled_quick_bots or [])
    tree_text = build_compact_tree(files)

    if not force_deterministic and llm.is_configured and files:
        user_msg = (
            f"User Prompt: {prompt or 'Prepare full study pack.'}\n"
            f"Toggled Core Bots: {', '.join(enabled_bots) or 'none'}\n"
            f"Target Code Paths: {', '.join(code_targets) or 'none'}\n"
            f"Indexed Module Tree:\n{tree_text}"
        )
        draft = llm.generate_structured(user_msg, PlannerDraft, system_instruction=_PLANNER_SYSTEM, temperature=0.1)
    else:
        draft = plan_deterministic(files, prompt, enabled_bots, code_targets)

    requested_weeks = _extract_requested_weeks(prompt)
    primary = [p for p in draft.primary_files if p in valid_paths]
    if not primary:
        primary = _default_primary_files(files, requested_weeks)

    bots = list(dict.fromkeys(draft.bots_to_run))
    resolved_bots = _resolve_bots(prompt, enabled_bots, code_targets)
    if not bots and resolved_bots:
        bots = resolved_bots
    if code_targets and "coding_grader" not in bots:
        bots.append("coding_grader")
    if "coding_grader" in bots and "coding_grader" not in resolved_bots and not code_targets:
        bots.remove("coding_grader")

    queries = list(dict.fromkeys([q.strip() for q in draft.cross_ref_queries if q.strip()]))
    if not queries:
        queries = _default_cross_ref_queries(prompt, files)

    primary_set = set(primary)
    cross_ref_files: list[str] = []
    cross_ref_chars = 0
    seen_cross: set[str] = set()
    for q in queries:
        for hit in db.search_fts(mod_path, q, exclude_paths=primary_set, limit=6):
            if hit.rel_path not in seen_cross:
                seen_cross.add(hit.rel_path)
                cross_ref_files.append(hit.rel_path)
            cross_ref_chars += len(hit.snippet)

    tokens = estimate_tokens(
        files=files,
        primary_files=primary,
        cross_ref_char_count=cross_ref_chars,
        bots_to_run=bots,
        quick_bot_count=len(quick_ids),
        tree_chars=len(tree_text),
    )

    return ExecutionPlan(
        bots_to_run=bots,
        quick_bot_ids=quick_ids,
        primary_files=primary,
        cross_ref_queries=queries,
        cross_ref_files=cross_ref_files,
        exam_difficulty=draft.exam_difficulty,
        custom_exam_additions=draft.custom_exam_additions,
        target_code_paths=code_targets,
        scope_summary=draft.scope_summary or f"{len(primary)} primary files, {len(cross_ref_files)} cross-referenced",
        estimated_tokens=tokens,
    )
