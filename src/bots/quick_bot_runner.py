from pathlib import Path
import re

from src.indexer import extract_text_from_file
from src.llm import LLMClient
from src.renderers.pdf_builder import build_markdown_pdf
from src.renderers.pptx_builder import build_master_deck
from src.schemas import MasterDeckSpec, ModuleDigest, QuickBotConfig
from src.security import PathGuard

_SAFE_FILE_RE = re.compile(r"[^A-Za-z0-9._-]+")

_BUILDER_SYSTEM = (
    "You design reusable ModAgent Quick Bots from a single-sentence request. "
    "Return a strict QuickBotConfig with a concise snake_case bot_id, clear name, "
    "high-precision system_instructions, accurate needs_user_file boolean (true if the user "
    "submits an essay/code/doc to evaluate), output_format ('md', 'pdf', or 'pptx'), "
    "and clean output_filename matching that extension."
)


def _sanitize_output_filename(name: str, fmt: str) -> str:
    base = Path(name or "quick_bot_output").stem
    clean = _SAFE_FILE_RE.sub("_", base).strip("_") or "quick_bot_output"
    return f"{clean}.{fmt}"


def generate_quick_bot_from_prompt(
    description: str,
    scope: str,
    llm: LLMClient,
) -> QuickBotConfig:
    if llm.is_configured:
        prompt = (
            f"Requested Quick Bot: {description}\n"
            f"Scope: {scope}\n"
            "Generate a crisp, reusable QuickBotConfig JSON."
        )
        cfg = llm.generate_structured(prompt, QuickBotConfig, system_instruction=_BUILDER_SYSTEM, temperature=0.2)
    else:
        slug = _SAFE_FILE_RE.sub("_", description.lower()).strip("_")[:28] or "custom_bot"
        needs_file = any(k in description.lower() for k in ("essay", "grade", "review", "check my", "submission", "draft"))
        fmt = "pdf" if "pdf" in description.lower() else ("pptx" if "slide" in description.lower() or "deck" in description.lower() else "md")
        cfg = QuickBotConfig(
            bot_id=slug,
            name=description[:48].strip().title(),
            description=description.strip(),
            scope=scope,
            system_instructions=f"Act as a specialist assistant fulfilling this task rigorously: {description.strip()}",
            needs_user_file=needs_file,
            output_format=fmt,
            output_filename=f"{slug}_output.{fmt}",
        )
    safe_name = _sanitize_output_filename(cfg.output_filename, cfg.output_format)
    return cfg.model_copy(update={"scope": scope, "output_filename": safe_name})


def run_quick_bot(
    bot: QuickBotConfig,
    digest: ModuleDigest | None,
    user_file: str | None,
    llm: LLMClient,
    guard: PathGuard,
) -> tuple[Path, str | None]:
    context_parts: list[str] = []
    if digest is not None:
        context_parts.append(f"MODULE DIGEST:\n{digest.model_dump_json(indent=2)}")
    if user_file:
        candidate = Path(user_file)
        if not candidate.is_absolute():
            candidate = guard.mod_dir / candidate
        safe_user_file = guard.assert_read(candidate)
        extracted = extract_text_from_file(safe_user_file, guard)
        context_parts.append(f"USER FILE ({safe_user_file.name}):\n{extracted[:20000]}")
    context_block = "\n\n".join(context_parts) or "No additional module context provided."

    filename = _sanitize_output_filename(bot.output_filename, bot.output_format)
    out_path = guard.assert_write_output(guard.run_dir / filename)

    if bot.output_format == "pptx":
        spec = llm.generate_structured(
            f"Task: {bot.description}\n\n{context_block}",
            MasterDeckSpec,
            system_instruction=bot.system_instructions,
            temperature=0.25,
        )
        build_master_deck(spec, out_path, guard)
        return out_path, None

    markdown = llm.generate_text(
        f"Task: {bot.description}\n\n{context_block}",
        system_instruction=bot.system_instructions,
        temperature=0.2,
    ).strip()

    if bot.output_format == "pdf":
        build_markdown_pdf(bot.name, markdown, out_path, guard)
        return out_path, markdown

    guard.write_text(out_path, markdown + "\n")
    return out_path, markdown
