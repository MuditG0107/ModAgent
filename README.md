# ModAgent

A local-only, multi-agent university module study and grading studio built with **Python**, **FastAPI**, **SQLite FTS5**, **Pydantic v2**, **MCP Apps**, `python-pptx`, and `reportlab`.

Run it from a single folder in **two interfaces** with **three execution engines** — use **Antigravity**, **Claude Code / Codex / Gemini CLI / Cursor**, or the **Gemini API** without ever modifying your original course files.

---

## Core Guarantees

- **Strict Containment (`PathGuard`):** Original files inside the selected module folder are strictly **read-only**. Writes are allowed only to `<Mod_Folder>/<Run_Name>/` and `ModAgent/app_data/`. Active module handles are released as soon as each run finishes.
- **Zero-Token Local Indexing:** All file parsing, hashing (`rel_path + mtime_ns + size`), classification, and chunking run locally in pure Python + SQLite FTS5 (`0` LLM tokens). Unchanged files are never re-parsed.
- **Triple Execution Engine (Zero Accidental Quota Spend):**
  - **Antigravity Agent Mode *(default when no API key is set)*:** Deterministic Scope Planner (`0` tokens) + local job queue (`app_data/jobs/<job_id>/`). Dispatches automatically in 1 click from the Antigravity side pane (`app.sendMessage`) or via **Launch in Antigravity**.
  - **Claude / Codex / Gemini CLI / Cursor Mode (`cli_agent`):** Same deterministic zero-token planning + local job queue, generating copyable prompts **and** ready-to-run terminal commands (`claude -p`, `codex exec`, `gemini -p`) with live `PATH` detection and 1-click launching when installed.
  - **Gemini API Mode *(optional 1-click toggle)*:** Direct execution via `google-genai` (default `gemini-3.5-flash-lite`) with exponential backoff on `429` / `503` / `RESOURCE_EXHAUSTED` — uses `0` coding-agent quota across multiple modules.
- **Cross-Platform Pure Python:** Uses `pathlib.Path`, `pymupdf`, `python-pptx`, `python-docx`, and `reportlab` with cross-platform file manager launching (Windows Explorer, macOS Finder, Linux `xdg-open`).

---

## Architecture

```text
[Central App: ModAgent/ — Standalone Web UI (`python run.py`) OR Antigravity Side-Pane Plugin]
                                    │
   1. Pick Mod Folder (Native OS Picker) + Name Run ("Mid-Term Prac")
      + Enter Prompt (e.g., "Week 6 quiz: Weeks 3-6 + syllabus info, skip exam")
      + Choose Engine: [ Antigravity | Claude / Codex | Gemini API ]
                                    │
                                    ▼
  ┌────────────────────────────────────────────────────────────────────┐
  │  Local Deterministic Indexer (0 LLM tokens)                        │
  │  - Walks mod folder, hashes files (never re-parses unchanged)      │
  │  - Extracts PDF/PPTX/DOCX/IPYNB/MD/code into SQLite FTS5 cache     │
  │  - Auto-tags: Week #, Slides, ICE/Lab, Syllabus, Exam Samples      │
  └─────────────────────────────────┬──────────────────────────────────┘
                                    │ (ONLY file tree + 1-line headers)
                                    ▼
  ┌────────────────────────────────────────────────────────────────────┐
  │  Scope Planner + Approval Gate                                     │
  │  - Antigravity / CLI: deterministic planner (0 tokens / 0 usage)   │
  │  - Gemini API Mode:   compact tree LLM planner (~400 tokens)       │
  │  - Picks exact bots from prompt + UI toggles                       │
  │  - Splits Primary Scope (e.g. Weeks 3-6) vs. FTS5 Cross-Refs       │
  │  - Pulls ONLY matching snippets from syllabus / past papers        │
  │  ► UI PAUSES: Editable files, bots, difficulty & token estimate ◄  │
  └─────────────────────────────────┬──────────────────────────────────┘
                                    │ (After you click Approve)
             ┌──────────────────────┼──────────────────────┐
             ▼                      ▼                      ▼
  ┌─────────────────────┐ ┌─────────────────────┐ ┌─────────────────────┐
  │ Antigravity Mode    │ │ CLI Agent Mode      │ │ Gemini API Mode     │
  │ (0 API key)         │ │ (Claude/Codex/Cursor│ │ (Direct SSE / MCP)  │
  │ - Queues job bundle │ │ - Detects CLI on    │ │ - Builds Digest     │
  │ - Plugin: 1-click   │ │   PATH automatically│ │   ONCE (~65% saved) │
  │   via sendMessage   │ │ - Runs claude/codex/│ │ - Calls google-genai│
  │ - Web: copy trigger │ │   gemini or copies  │ │   with 429/503      │
  │   or Launch in AGY  │ │   prompt for Cursor │ │   backoff           │
  └──────────┬──────────┘ └──────────┬──────────┘ └──────────┬──────────┘
             └───────────────────────┼───────────────────────┘
                                     ▼
  ┌────────────────────────────────────────────────────────────────────┐
  │  Shared Module Digest + 4 Core Bots + Custom Quick Bots            │
  │  - Master Deck Generator      → Master_Deck.pptx                   │
  │  - Practice Exam Generator    → Practice_Exam.pdf + Solutions      │
  │  - Coding Lab Grader          → <Lab>_Code_Review.md               │
  │  - NotebookLM Prep Packager   → NotebookLM_Pack/ (3 PDFs + audit)  │
  │  - Quick Bots (user-defined)  → .md / .pdf / .pptx                 │
  └─────────────────────────────────┬──────────────────────────────────┘
                                    ▼
     PathGuard validates write → <Mod_Folder>/<Run_Name>/ → releases handle
```

---

## User Options Guide

### 1. Interface Options

| Interface | Launch Command | Best For |
| :--- | :--- | :--- |
| **Standalone Browser Studio** | `python run.py` (`http://127.0.0.1:8765`) | Anyone — full Vue 3 + Tailwind CSS studio with Light/Dark toggle, live SSE progress timeline, Markdown reader, and all 3 execution engines. |
| **Native Antigravity MCP App Plugin** | `python install_plugin.py` | Antigravity users — opens directly inside the side pane (`+` menu) or left sidebar with native theme matching and 1-click job dispatch via `app.sendMessage`. |

### 2. Execution Engine Options (3-Way Header Toggle)

Switch anytime from the segmented pill in the top header or inside **Settings** (persisted to `app_data/settings.json`):

| Engine | API Key Required? | Planning Cost | How Jobs Run | Best For |
| :--- | :--- | :--- | :--- | :--- |
| **`Antigravity`** | No | `0` tokens / `0` usage | Queues `app_data/jobs/<job_id>/` locally. Auto-dispatches in 1 click inside the Antigravity side pane, unlocks **Launch in Antigravity** when `run.py` runs from an Antigravity terminal, or gives a 1-line copyable prompt. | Working directly inside Antigravity with zero API key setup. |
| **`Claude / Codex`** (`cli_agent`) | No (uses your CLI/editor login) | `0` tokens / `0` usage | Queues the exact same job bundle locally, generates a universal prompt **and** provider-specific CLI commands, and runs installed CLIs in 1 click while polling status every 2 seconds. | Students & devs using Claude Code, Codex CLI, Gemini CLI, or Cursor. |
| **`Gemini API`** | Yes (`GEMINI_API_KEY`) | ~400 tokens (compact tree) | Calls `google-genai` directly (`gemini-3.5-flash-lite` by default) with live SSE streaming in the browser (or single-call MCP execution in the plugin) and exponential backoff on `429` / `503`. | Standalone users without a coding agent, or batching multiple modules while saving coding-agent quota. |

### 3. CLI Agent Presets (`Claude / Codex` Mode)

ModAgent automatically checks your system `PATH` for supported CLI binaries (`shutil.which`). Detected CLIs show a live **green dot** and unlock a 1-click **`Run via <Provider>`** button:

| Provider Pill | Generated Command | Launch Behavior |
| :--- | :--- | :--- |
| **Claude Code** | `claude -p "<trigger prompt>"` | 1-click run when `claude` is on `PATH`, or copy command/prompt. |
| **Codex CLI** | `codex exec "<trigger prompt>"` | 1-click run when `codex` is on `PATH`, or copy command/prompt. |
| **Gemini CLI** | `gemini -p "<trigger prompt>"` | 1-click run when `gemini` is on `PATH`, or copy command/prompt. |
| **Cursor / Other** | Universal agent prompt (no CLI wrapper) | Copy the 1-line prompt into Cursor, Windsurf, Copilot, or any local coding agent. |

### 4. Smart Prompt & Pre-Flight Approval Controls

Every run pauses at the **Pre-Flight Plan** before spending generation tokens or triggering an agent:

- **Week ranges:** `"Weeks 1-6 mid-term prep"` or `"Week 4"` limits primary files to matching week tags.
- **Explicit exclusions:** `"skip practice exam"`, `"no deck"`, `"skip notebook"`, or `"skip grader"` turns off individual bots.
- **Single-bot shortcuts:** `"just master deck"`, `"only exam"`, `"only notebook"`, or `"only grade"`.
- **Difficulty override:** Defaults to **`hard`**; say `"medium"` / `"moderate"` or `"easy"` / `"warm-up"` in your prompt — or click the segmented **`Hard` / `Medium` / `Easy`** pills in Pre-Flight.
- **Custom exam additions:** Cues like `"include trace tables"`, `"add short-answer proofs"`, or `"focus on recursion edge cases"` are passed into Practice Exam generation.
- **Manual file controls:** Check/uncheck any indexed file in **Primary Files** (with quick **`All`** / **`Clear`** buttons), inspect secondary files pulled by **FTS5 Cross-Ref**, and review the deterministic **estimated token count** before clicking Approve.

### 5. Bot Dock, Grade My Code & Quick Bot Options

- **4 Core Bots (individually toggleable):**
  - **Master Deck (`PPTX`):** Produces `Master_Deck.pptx` — 16:9 dark-navy/slate slides, monospace code blocks, comparison tables, takeaway callouts, slide numbers, and automatic overflow splitting.
  - **Practice Exam (`2× PDF`):** Produces `Practice_Exam.pdf` and `Practice_Exam_Solutions.pdf` mirroring detected sample papers (`Mid-term Samples`, `Trial Lab Test`, `Past Papers`), with marking points and common mistake warnings.
  - **NotebookLM Pack (`3× PDF` + Audit):** Produces `NotebookLM_Pack/` containing `01_Exam_Guidelines_and_Logistics.pdf`, `02_Topic_Scope_and_Focus_Map.pdf`, `03_Key_Concepts_and_Worked_Patterns.pdf`, a Completeness Audit pass, `coverage_checklist.md`, and `reference_files/` (copies `Master_Deck.pptx` + small exam sample PDFs `<= 15 MB`).
  - **Coding Grader (`MD`):** Triggered via the spotlight **Grade My Code** card (`File` or `Folder` native picker) or explicit prompt cues (`"check my lab 3 code"`). Runs read-only syntax validation (`py_compile`, `javac -Xlint`, `node --check`) in a temp directory, fetches matching rubrics via FTS5, and writes `<Lab>_Code_Review.md` with 5 fixed sections: `Summary Verdict`, `Errors & Bugs`, `Course Guideline & Edge-Case Gaps`, `High-Impact Improvements`, and `Done Well`.
- **Quick Bots (Custom Reusable Bots):**
  - Create via **From Prompt** (1-sentence description auto-generates config) or **Manual Config**.
  - **Scope:** Pin to the current module folder or set as **`global`** across all modules.
  - **Input file toggle:** Optional `needs_user_file` flag (e.g., picking an essay `.docx`/`.pdf`/`.md` to grade).
  - **Output format:** `.md`, `.pdf`, or `.pptx` with a custom filename.
  - Stored persistently in `app_data/custom_bots/<bot_id>.json` and kept separate from the 4 core bots.

### 6. Settings, Models, Theme & Privacy

- **Environment variables (`.env`):** Copy `.env.example` to `.env` to configure `GEMINI_API_KEY` and `GEMINI_MODEL` (defaults to `gemini-3.5-flash-lite`).
- **UI Settings (`app_data/settings.json`):** Stores only `engine`, `cli_provider`, and `model` — **API keys are never written to `settings.json`**. Keys entered in the UI Settings modal stay in memory for the current session only.
- **Theme:** Click **`Light` / `Dark`** in the standalone web UI header; the Antigravity MCP App automatically inherits Antigravity's active theme variables.
- **Output Inspection:** Completed `.md` artifacts open directly in the built-in Markdown previewer; **Open Output Folder** opens `<Mod_Folder>/<Run_Name>/` via your OS file manager after passing `PathGuard`.

---

## Project Structure

```text
ModAgent/
├── run.py                          # Launches Uvicorn on 127.0.0.1:8765 & opens browser
├── install_plugin.py               # Installs ModAgent MCP App plugin into ~/.gemini/config/plugins/
├── requirements.txt                # Pure-Python dependencies (including mcp>=2.0.0)
├── .env.example                    # Optional Gemini API key & default model config
├── .gitignore                      # Keeps local DB, cache, jobs, keys & node_modules out of Git
├── README.md
├── app_data/                       # Local app state (strictly managed by PathGuard)
│   ├── modagent.db                 # SQLite + FTS5 index cache, run history, custom bots
│   ├── settings.json               # Persisted engine, cli_provider & model (never stores keys)
│   ├── custom_bots/                # JSON definitions for user-created Quick Bots
│   └── jobs/                       # Queued Antigravity / CLI job bundles & agent payloads
├── plugin/                         # Distributable Antigravity MCP App plugin bundle
│   ├── plugin.json                 # Manifest (name, logo, suggested prompts)
│   ├── mcp_config.json             # Portable template (rewritten with absolute paths on install)
│   ├── assets/logo.svg             # Square high-contrast emblem
│   ├── skills/modagent-runner/     # Skill guiding Antigravity to execute queued jobs cleanly
│   └── app/modagent_app.html       # Self-contained bundled MCP App UI (built by plugin_ui/)
├── plugin_ui/                      # Source & esbuild bundler for the MCP App iframe UI
│   ├── package.json
│   ├── build.mjs
│   └── src/{main.js,styles.css}
├── src/
│   ├── security.py                 # PathGuard containment, run-name validation, cross-platform opener
│   ├── schemas.py                  # Pydantic v2 models for plans, digests, outputs, jobs & API
│   ├── db.py                       # SQLite FTS5 wrapper & custom bot disk sync
│   ├── indexer.py                  # Multi-format deterministic extractor & metadata classifier
│   ├── llm.py                      # google-genai client with exponential backoff on 429/503
│   ├── planner.py                  # Scope Planner (deterministic & LLM modes) + token estimator
│   ├── digest.py                   # Builds one shared ModuleDigest from primary + FTS5 chunks
│   ├── orchestrator.py             # Async SSE pipeline runner for Gemini API Mode
│   ├── antigravity_bridge.py       # Queue, inspect, launch (AGY/CLI) & renderer bridge
│   ├── mcp_server.py               # MCP stdio server exposing open_modagent + app-only + runner tools
│   ├── server.py                   # FastAPI backend, native tkinter pickers & API endpoints
│   ├── bots/
│   │   ├── master_deck.py          # Generates MasterDeckSpec -> Master_Deck.pptx
│   │   ├── practice_exam.py        # Mirrors sample papers -> Exam & Solutions PDFs
│   │   ├── coding_grader.py        # Read-only syntax checks + rubric review -> .md
│   │   ├── notebook_packager.py    # 3 NotebookLM PDFs + Completeness Audit + references
│   │   └── quick_bot_runner.py     # Prompt-generated/manual custom bot runner
│   └── renderers/
│       ├── pptx_builder.py         # 16:9 styled PPTX renderer with automatic slide splitting
│       └── pdf_builder.py          # Print-ready reportlab PDF renderer with XML escaping
└── web/
    └── index.html                  # Modern single-page Vue 3 + Tailwind CSS studio UI
```

---

## Quick Start

### Option A: Standalone Browser Studio (Works for Everyone)
```powershell
cd ModAgent
pip install -r requirements.txt
python run.py
```
- Opens `http://127.0.0.1:8765` automatically.
- Pick your preferred engine (**Antigravity**, **Claude / Codex**, or **Gemini API**) in the header.
- For **Gemini API Mode**, copy `.env.example` to `.env` and set `GEMINI_API_KEY` (or enter it in **Settings**).

### Option B: Native Antigravity MCP App Plugin (1-Click Side Pane)
```powershell
cd ModAgent
pip install -r requirements.txt
npm --prefix plugin_ui install
node plugin_ui/build.mjs
python install_plugin.py
```
- Open **ModAgent** from Antigravity's side pane **`+`** menu (for 1-click chat dispatch) or from the left sidebar.
- Browsing, indexing, and Pre-Flight planning run via `visibility: ["app"]` MCP tools (`0` LLM tokens).
- Clicking **Approve & Run in Antigravity** automatically dispatches the queued job into the active chat via `app.sendMessage`.

---

## How It Works

### 1. Local Deterministic Indexing & FTS5 Cross-Referencing
`indexer.py` extracts text from `.pdf`, `.pptx`, `.docx`, `.ipynb`, `.md`, `.txt`, and source code (`.py`, `.java`, `.c`, `.cpp`, `.js`, `.ts`, `.sql`). Files are hashed by `rel_path + mtime_ns + size` so unchanged files are skipped on future runs, and deterministically tagged by week (`Week 1`–`Week 16`), category (`lecture`, `ice`, `lab`, `syllabus`, `exam_sample`, `code`), and programming language.

### 2. Security Boundaries (`PathGuard`)
- `assert_read`: strictly inside the selected `mod_dir`.
- `assert_write_output`: strictly inside `mod_dir / run_name`.
- `assert_app_data`: strictly inside `ModAgent/app_data/`.
- `assert_write`: explicitly blocks writes to original files inside `mod_dir` even if a module folder resides under `app_data/`.
- `validate_run_name`: blocks empty strings, `.`, `..`, trailing dots, and reserved/path characters.
- `release()`: clears `mod_dir` and `run_dir` in a `finally` block after every run.

---

## Agent Bridge CLI Reference

Used by Antigravity, Claude Code, Codex CLI, Gemini CLI, Cursor, or any script executing a queued job:

```powershell
python -m src.antigravity_bridge list
python -m src.antigravity_bridge inspect <job_id>
python -m src.antigravity_bridge render <job_id> [--payload path\to\agent_payload.json]
python -m src.antigravity_bridge fail <job_id> "<error message>"
```
