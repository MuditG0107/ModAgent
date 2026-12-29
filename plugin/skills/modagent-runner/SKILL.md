---
name: modagent-runner
description: Execute queued ModAgent study and grading jobs in two clean steps using ModAgent MCP tools or the local antigravity_bridge CLI.
---

# ModAgent Job Runner

When the user asks to execute a queued ModAgent job (`job_...`):

1. **Inspect the job & context:**
   - Call `inspect_modagent_job(job_id)` (or run `python -m src.antigravity_bridge inspect <job_id>`).
   - Read the `context_file` (`context_bundle.md`) and `schema_file` (`schema_guide.json`) returned by the job record.
2. **Generate the structured payload:**
   - Build a single JSON object conforming strictly to `schema_guide.json` and covering every key listed in `required_keys`.
   - For `coding_review_md`, include all five exact headings: `## Summary Verdict`, `## Errors & Bugs`, `## Course Guideline & Edge-Case Gaps`, `## High-Impact Improvements`, and `## Done Well`.
   - For `notebook_pack`, keep filenames `01_Exam_Guidelines_and_Logistics.pdf`, `02_Topic_Scope_and_Focus_Map.pdf`, and `03_Key_Concepts_and_Worked_Patterns.pdf`, and populate `audit_patch` after verifying every primary and cross-referenced file.
   - Never modify any original file inside `mod_path`.
3. **Render via PathGuard:**
   - Call `render_modagent_job(job_id, payload_json)` (or write `agent_payload.json` to `payload_file` and run `python -m src.antigravity_bridge render <job_id>`).
   - Report the completed output file paths concisely to the user.
