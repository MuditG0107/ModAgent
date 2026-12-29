from pathlib import Path

from src.llm import LLMClient
from src.renderers.pptx_builder import build_master_deck
from src.schemas import MasterDeckSpec, ModuleDigest
from src.security import PathGuard

_MASTER_DECK_SYSTEM = (
    "You are ModAgent's Master Deck Designer. Build a crisp, exam-focused slide deck spec "
    "from the shared ModuleDigest. Use slide_type='divider' to separate major topic blocks, "
    "'content' for structured bullets (max 5 concise bullets per slide, strong hierarchy), "
    "'code' for short readable syntax/code patterns with caption, and 'table' for comparisons "
    "or complexity/rule summaries. Always include sharp takeaway lines where helpful."
)


def run_master_deck(
    digest: ModuleDigest,
    llm: LLMClient,
    guard: PathGuard,
) -> Path:
    prompt = (
        f"Create a polished Master Study Deck strictly from this ModuleDigest JSON:\n"
        f"{digest.model_dump_json(indent=2)}\n\n"
        "Include an agenda/scope overview slide (highlighting exam logistics and excluded topics), "
        "divider slides for each major topic, worked code/formula pattern slides, at least one comparison table slide, "
        "and a final exam-traps recap slide."
    )
    spec = llm.generate_structured(prompt, MasterDeckSpec, system_instruction=_MASTER_DECK_SYSTEM, temperature=0.25)
    output_path = guard.assert_write_output(guard.run_dir / "Master_Deck.pptx")
    return build_master_deck(spec, output_path, guard)
