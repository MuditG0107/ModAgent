from src.db import ModAgentDB
from src.llm import LLMClient
from src.schemas import CrossRefSnippet, ExecutionPlan, ModuleDigest

_DIGEST_SYSTEM = (
    "You are ModAgent's Digest Distiller. Produce ONE dense, accurate, zero-fluff "
    "ModuleDigest JSON from the provided primary course excerpts and cross-reference "
    "FTS5 snippets. Capture exact definitions, formulas, code patterns, common pitfalls, "
    "exam logistics (duration, format, allowed materials), explicitly excluded topics, "
    "and coding/style guidelines. Cite exact relative filenames in source_files and source_file_map."
)

MAX_PRIMARY_CHARS = 60000
MAX_CROSSREF_CHARS = 14000


def gather_cross_refs(
    db: ModAgentDB,
    mod_path: str,
    plan: ExecutionPlan,
) -> list[CrossRefSnippet]:
    primary_set = set(plan.primary_files)
    snippets: list[CrossRefSnippet] = []
    seen: set[tuple[str, str]] = set()
    used_chars = 0
    for query in plan.cross_ref_queries:
        for hit in db.search_fts(mod_path, query, exclude_paths=primary_set, limit=6):
            key = (hit.rel_path, hit.snippet[:80])
            if key in seen:
                continue
            if used_chars + len(hit.snippet) > MAX_CROSSREF_CHARS:
                return snippets
            seen.add(key)
            snippets.append(hit)
            used_chars += len(hit.snippet)
    return snippets


def _format_primary_excerpts(db: ModAgentDB, mod_path: str, primary_files: list[str]) -> str:
    if not primary_files:
        return ""
    grouped = db.get_chunks_for_files(mod_path, primary_files)
    per_file_budget = max(MAX_PRIMARY_CHARS // max(len(primary_files), 1), 1800)
    sections: list[str] = []
    total_chars = 0
    for rel_path in primary_files:
        chunks = grouped.get(rel_path, [])
        joined = "\n".join(chunks)[:per_file_budget]
        if not joined:
            continue
        if total_chars + len(joined) > MAX_PRIMARY_CHARS:
            joined = joined[: max(MAX_PRIMARY_CHARS - total_chars, 0)]
        if not joined:
            break
        sections.append(f"=== FILE: {rel_path} ===\n{joined}")
        total_chars += len(joined)
    return "\n\n".join(sections)


def _format_cross_refs(snippets: list[CrossRefSnippet]) -> str:
    if not snippets:
        return "None."
    return "\n".join(
        f"[{s.category}] {s.rel_path} (query: {s.query}): {s.snippet}"
        for s in snippets
    )


def build_module_digest(
    db: ModAgentDB,
    llm: LLMClient,
    mod_path: str,
    plan: ExecutionPlan,
) -> tuple[ModuleDigest, list[CrossRefSnippet]]:
    snippets = gather_cross_refs(db, mod_path, plan)
    primary_block = _format_primary_excerpts(db, mod_path, plan.primary_files)
    cross_block = _format_cross_refs(snippets)

    prompt = (
        f"Scope Summary: {plan.scope_summary}\n"
        f"Exam Difficulty Target: {plan.exam_difficulty}\n"
        f"Custom Exam Additions: {', '.join(plan.custom_exam_additions) or 'none'}\n\n"
        f"PRIMARY FILES ({len(plan.primary_files)}):\n{primary_block}\n\n"
        f"CROSS-REFERENCE SNIPPETS ({len(snippets)}):\n{cross_block}"
    )

    digest = llm.generate_structured(prompt, ModuleDigest, system_instruction=_DIGEST_SYSTEM, temperature=0.15)
    covered = list(dict.fromkeys([*plan.primary_files, *(s.rel_path for s in snippets), *digest.covered_files]))
    digest = digest.model_copy(update={"covered_files": covered})
    return digest, snippets
