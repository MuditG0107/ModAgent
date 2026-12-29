from typing import Literal
from pydantic import BaseModel, Field

CoreBotId = Literal["master_deck", "practice_exam", "coding_grader", "notebook_packager"]
ExecutionEngine = Literal["antigravity", "cli_agent", "gemini_api"]
CliAgentProvider = Literal["claude", "codex", "gemini_cli", "generic"]


class IndexedFileInfo(BaseModel):
    rel_path: str
    category: str
    week_num: int | None = None
    language: str | None = None
    title: str
    char_count: int
    ext: str


class IndexSummary(BaseModel):
    mod_path: str
    total_files: int
    reindexed_files: int
    skipped_cached_files: int
    removed_files: int
    weeks_detected: list[int] = Field(default_factory=list)
    categories: dict[str, int] = Field(default_factory=dict)
    languages_detected: list[str] = Field(default_factory=list)
    exam_samples: list[str] = Field(default_factory=list)
    syllabus_files: list[str] = Field(default_factory=list)
    code_files: list[str] = Field(default_factory=list)
    files: list[IndexedFileInfo] = Field(default_factory=list)


class CrossRefSnippet(BaseModel):
    rel_path: str
    category: str
    query: str
    snippet: str


class PlannerDraft(BaseModel):
    bots_to_run: list[CoreBotId] = Field(default_factory=list)
    primary_files: list[str] = Field(default_factory=list)
    cross_ref_queries: list[str] = Field(default_factory=list)
    exam_difficulty: Literal["easy", "medium", "hard"] = "hard"
    custom_exam_additions: list[str] = Field(default_factory=list)
    scope_summary: str = ""


class ExecutionPlan(BaseModel):
    bots_to_run: list[CoreBotId] = Field(default_factory=list)
    quick_bot_ids: list[str] = Field(default_factory=list)
    primary_files: list[str] = Field(default_factory=list)
    cross_ref_queries: list[str] = Field(default_factory=list)
    cross_ref_files: list[str] = Field(default_factory=list)
    exam_difficulty: Literal["easy", "medium", "hard"] = "hard"
    custom_exam_additions: list[str] = Field(default_factory=list)
    target_code_paths: list[str] = Field(default_factory=list)
    scope_summary: str = ""
    estimated_tokens: int = 0


class DigestTopic(BaseModel):
    topic_name: str
    week_range: str = ""
    subtopics: list[str] = Field(default_factory=list)
    definitions: list[str] = Field(default_factory=list)
    formulas_or_patterns: list[str] = Field(default_factory=list)
    pitfalls: list[str] = Field(default_factory=list)
    exam_weight: str = "medium"
    source_files: list[str] = Field(default_factory=list)


class ModuleDigest(BaseModel):
    module_title: str
    primary_language: str = "general"
    scope_overview: str
    exam_logistics: list[str] = Field(default_factory=list)
    excluded_topics: list[str] = Field(default_factory=list)
    coding_guidelines: list[str] = Field(default_factory=list)
    topics: list[DigestTopic] = Field(default_factory=list)
    source_file_map: dict[str, list[str]] = Field(default_factory=dict)
    covered_files: list[str] = Field(default_factory=list)


class SlideTable(BaseModel):
    headers: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)


class SlideSpec(BaseModel):
    slide_type: Literal["title", "divider", "content", "code", "table"] = "content"
    title: str
    subtitle: str = ""
    bullets: list[str] = Field(default_factory=list)
    code_snippet: str = ""
    code_caption: str = ""
    table: SlideTable | None = None
    takeaway: str = ""


class MasterDeckSpec(BaseModel):
    deck_title: str
    deck_subtitle: str
    slides: list[SlideSpec] = Field(default_factory=list)


class ExamQuestion(BaseModel):
    number: str
    marks: int
    prompt: str
    code_block: str = ""
    solution_steps: list[str] = Field(default_factory=list)
    final_answer: str
    marking_points: list[str] = Field(default_factory=list)
    common_mistake: str = ""


class ExamSection(BaseModel):
    section_title: str
    section_instructions: str = ""
    total_marks: int = 0
    questions: list[ExamQuestion] = Field(default_factory=list)


class PracticeExamSpec(BaseModel):
    exam_title: str
    subtitle: str
    difficulty: Literal["easy", "medium", "hard"] = "hard"
    duration_minutes: int = 90
    total_marks: int = 100
    instructions: list[str] = Field(default_factory=list)
    sections: list[ExamSection] = Field(default_factory=list)


class NotebookSection(BaseModel):
    heading: str
    bullets: list[str] = Field(default_factory=list)
    paragraphs: list[str] = Field(default_factory=list)
    code_block: str = ""
    callout: str = ""


class NotebookDocSpec(BaseModel):
    filename: str
    title: str
    subtitle: str
    sections: list[NotebookSection] = Field(default_factory=list)


class NotebookPackSpec(BaseModel):
    exam_guidelines: NotebookDocSpec
    topic_scope_map: NotebookDocSpec
    key_concepts: NotebookDocSpec


class AuditPatch(BaseModel):
    missing_items: list[str] = Field(default_factory=list)
    doc_target: Literal["exam_guidelines", "topic_scope_map", "key_concepts"] = "exam_guidelines"
    patch_section: NotebookSection | None = None
    verified_rules: list[str] = Field(default_factory=list)
    coverage_notes: list[str] = Field(default_factory=list)


class QuickBotConfig(BaseModel):
    bot_id: str
    name: str
    description: str
    scope: str = "global"
    system_instructions: str
    needs_user_file: bool = False
    output_format: Literal["md", "pdf", "pptx"] = "md"
    output_filename: str


class IndexRequest(BaseModel):
    mod_path: str


class PlanRequest(BaseModel):
    mod_path: str
    prompt: str = ""
    enabled_bots: list[CoreBotId] = Field(default_factory=lambda: ["master_deck", "practice_exam", "notebook_packager"])
    target_code_paths: list[str] = Field(default_factory=list)
    quick_bot_ids: list[str] = Field(default_factory=list)


class RunRequest(BaseModel):
    mod_path: str
    run_name: str
    prompt: str = ""
    plan: ExecutionPlan
    quick_bot_user_files: dict[str, str] = Field(default_factory=dict)


class OpenFolderRequest(BaseModel):
    mod_path: str
    run_name: str
    subfolder: str = ""


class ReadOutputRequest(BaseModel):
    mod_path: str
    run_name: str
    rel_path: str


class PickFileRequest(BaseModel):
    initial_dir: str = ""
    mode: Literal["file", "folder"] = "file"
    title: str = "Select file"


class QuickBotCreateRequest(BaseModel):
    name: str
    description: str
    scope: str = "global"
    system_instructions: str
    needs_user_file: bool = False
    output_format: Literal["md", "pdf", "pptx"] = "md"
    output_filename: str


class QuickBotGenerateRequest(BaseModel):
    description: str
    scope: str = "global"


class SettingsUpdateRequest(BaseModel):
    engine: ExecutionEngine | None = None
    cli_provider: CliAgentProvider | None = None
    model: str | None = None
    api_key: str | None = None


class LaunchCliRequest(BaseModel):
    provider: CliAgentProvider


class QuickBotOutputPayload(BaseModel):
    bot_id: str
    markdown: str = ""
    deck_spec: MasterDeckSpec | None = None


class AntigravityRenderPayload(BaseModel):
    digest: ModuleDigest | None = None
    master_deck: MasterDeckSpec | None = None
    practice_exam: PracticeExamSpec | None = None
    coding_review_md: str | None = None
    notebook_pack: NotebookPackSpec | None = None
    audit_patch: AuditPatch | None = None
    quick_bot_outputs: list[QuickBotOutputPayload] = Field(default_factory=list)


class AntigravityJobRecord(BaseModel):
    job_id: str
    status: Literal["queued", "running", "completed", "failed"] = "queued"
    mod_path: str
    run_name: str
    prompt: str = ""
    plan: ExecutionPlan
    quick_bots: list[QuickBotConfig] = Field(default_factory=list)
    quick_bot_user_files: dict[str, str] = Field(default_factory=dict)
    review_label: str = "Code_Review"
    context_file: str
    schema_file: str
    payload_file: str
    trigger_prompt: str
    cli_commands: dict[str, str] = Field(default_factory=dict)
    outputs: list[str] = Field(default_factory=list)
    markdown_previews: dict[str, str] = Field(default_factory=dict)
    audit: dict | None = None
    error: str = ""
    created_at: str
    updated_at: str
