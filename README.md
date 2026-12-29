# ModAgent

A local-only, multi-agent university module study and grading studio built with **Python**, **FastAPI**, **SQLite FTS5**, **Pydantic v2**, **MCP Apps**, `python-pptx`, and `reportlab`.

Use it in **two ways** from the same repo:
- **Standalone Browser Studio:** Run `python run.py` (`http://127.0.0.1:8765`, Vue 3 + Tailwind CSS).
- **Native Antigravity MCP App Plugin:** Run `python install_plugin.py` to open ModAgent directly inside Antigravity's **side pane** or **sidebar** with true 1-click job dispatch (`app.sendMessage`).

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
      + Choose Engine: [ Antigravity | Claude / Codex / Gemini CLI / Cursor | Gemini API ]
                                │
                                ▼
  ┌──────────────────────────────────────────────────────────────────┐
  │  Local Deterministic Indexer (0 LLM tokens)                      │
  │  - Walks mod folder, hashes files (never re-parses unchanged)    │
  │  - Extracts PDF/PPTX/DOCX/IPYNB/MD/code into SQLite FTS5 cache   │
  │  - Auto-tags: Week #, Slides, ICE/Lab, Syllabus, Exam Samples    │
  └─────────────────────────────┬────────────────────────────────────┘
                                │ (ONLY file tree + 1-line headers)
                                ▼
  ┌──────────────────────────────────────────────────────────────────┐
  │  Scope Planner + Approval Gate                                   │
  │  - Antigravity / CLI: deterministic planner (0 tokens / 0 usage) │
  │  - Gemini API Mode:  compact tree LLM planner (~400 tokens)      │
  │  - Picks exact bots from prompt + UI toggles                     │
  │  - Splits Primary Scope (e.g. Weeks 3-6) vs. FTS5 Cross-Refs     │
  │  - Pulls ONLY matching snippets from syllabus / past papers      │
  │  ► UI PAUSES: Editable files, bots, difficulty & token estimate◄ │
  └─────────────────────────────┬────────────────────────────────────┘
                                │ (After you click Approve)
                ┌───────────────┴───────────────┐
                ▼                               ▼
  ┌──────────────────────┐ ┌──────────────────────┐ ┌──────────────────────┐
  │ Antigravity Mode     │ │ CLI Agent Mode       │ │ Gemini API Mode      │
  │ (0 API key)          │ │ (Claude/Codex/Cursor)│ │ (Direct SSE / MCP)   │
  │ - Queues job bundle  │ │ - Detects CLI on PATH│ │ - Builds Digest ONCE │
  │ - Plugin: 1-click    │ │ - Runs claude/codex/ │ │   (~65% token saved) │
  │   via sendMessage    │ │   gemini or copies   │ │ - Calls google-genai │
  │ - Bridge renders     │ │   prompt for Cursor  │ │   with 429 backoff   │
  └──────────┬───────────┘ └──────────┬───────────┘ └──────────┬───────────┘
             └────────────────────────┼────────────────────────┘
                                ▼
  ┌──────────────────────────────────────────────────────────────────┐
  │  Shared Module Digest + 4 Core Bots + Custom Quick Bots          │
  │  - Master Deck Generator      → Master_Deck.pptx                 │
  │  - Practice Exam Generator    → Practice_Exam.pdf + Solutions    │
  │  - Coding Lab Grader          → <Lab>_Code_Review.md             │
  │  - NotebookLM Prep Packager   → NotebookLM_Pack/ (3 PDFs + audit)│
  │  - Quick Bots (user-defined)  → .md / .pdf / .pptx               │
  └─────────────────────────────┬────────────────────────────────────┘
                                ▼
    PathGuard validates write → <Mod_Folder>/<Run_Name>/ → releases handle
```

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
│   ├── settings.json               # Persisted engine toggle & model name (never stores keys)
│   ├── custom_bots/                # JSON definitions for user-created Quick Bots
│   └── jobs/                       # Queued Antigravity job bundles & agent payloads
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
│   ├── antigravity_bridge.py       # Queue, inspect, launch & CLI renderer for Antigravity Mode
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
- For **Gemini API Mode**, copy `.env.example` to `.env` and set `GEMINI_API_KEY` (or enter it inside **Settings**).
- For **Claude Code / Codex CLI / Gemini CLI / Cursor**, switch the toggle to **Claude / Codex**. ModAgent detects installed CLIs on `PATH`, shows a 1-click **Run via &lt;CLI&gt;** button (or copyable terminal command / prompt), and polls automatically until rendering finishes.
- For **Antigravity Mode**, queue a job and paste the 1-line trigger prompt — or start `python run.py` from an Antigravity terminal to unlock **Launch in Antigravity**.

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

### 2. The 4 Core Bots + Quick Bots
- **Master Deck (`Master_Deck.pptx`):** 16:9 dark-navy/slate slides with monospace code blocks, comparison tables, key-takeaway callouts, slide numbers, and automatic overflow splitting.
- **Practice Exam (`Practice_Exam.pdf` & `Practice_Exam_Solutions.pdf`):** Mirrors detected sample paper structure and mark allocation; defaults to `hard` difficulty and outputs separate question and worked-solution PDFs.
- **Coding Lab Grader (`<Lab>_Code_Review.md`):** Safe read-only syntax validation (`py_compile`, `javac -Xlint`, `node --check`) in a temp directory + FTS5 rubric lookup → strict 5-section review.
- **NotebookLM Prep Packager (`NotebookLM_Pack/`):** Produces `01_Exam_Guidelines_and_Logistics.pdf`, `02_Topic_Scope_and_Focus_Map.pdf`, and `03_Key_Concepts_and_Worked_Patterns.pdf`, executes a Completeness Audit pass, writes `coverage_checklist.md`, and copies `Master_Deck.pptx` + small exam sample PDFs (`<= 15 MB`) into `reference_files/`.
- **Quick Bots:** Create reusable custom bots manually or from a 1-sentence description; definitions persist in `app_data/custom_bots/<bot_id>.json` and output `.md`, `.pdf`, or `.pptx`.

### 3. Security Boundaries (`PathGuard`)
- `assert_read`: strictly inside the selected `mod_dir`.
- `assert_write_output`: strictly inside `mod_dir / run_name`.
- `assert_app_data`: strictly inside `ModAgent/app_data/`.
- `assert_write`: explicitly blocks writes to original files inside `mod_dir` even if a module folder resides under `app_data/`.
- `release()`: clears `mod_dir` and `run_dir` in a `finally` block after every run.

---

## Antigravity Bridge CLI Reference

```powershell
python -m src.antigravity_bridge list
python -m src.antigravity_bridge inspect <job_id>
python -m src.antigravity_bridge render <job_id> [--payload path\to\agent_payload.json]
python -m src.antigravity_bridge fail <job_id> "<error message>"
```
