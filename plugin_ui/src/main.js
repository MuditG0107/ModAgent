import { App, applyDocumentTheme, applyHostStyleVariables } from '@modelcontextprotocol/ext-apps/app-with-deps';
import { marked } from 'marked';

const CORE_BOTS = [
  { id: 'master_deck', name: 'Master Deck', badge: 'PPTX', desc: 'Summary slides, code & tables' },
  { id: 'practice_exam', name: 'Practice Exam', badge: '2x PDF', desc: 'Exam + worked solutions' },
  { id: 'notebook_packager', name: 'NotebookLM Pack', badge: '3x PDF', desc: 'Dense PDFs + coverage audit' },
  { id: 'coding_grader', name: 'Coding Grader', badge: 'MD', desc: 'Syntax check + rubric review' },
];

const CHIPS = [
  'Weeks 1-6 mid-term prep, hard exam',
  'Just master deck from all weeks',
  'Skip practice exam, build NotebookLM pack',
];

const CLI_PROVIDERS = [
  { id: 'claude', label: 'Claude Code' },
  { id: 'codex', label: 'Codex CLI' },
  { id: 'gemini_cli', label: 'Gemini CLI' },
  { id: 'generic', label: 'Cursor / Other' },
];

const state = {
  settings: { engine: 'antigravity', cli_provider: 'claude', model: 'gemini-3.5-flash-lite', api_key_configured: false, detected_cli_agents: {} },
  modPath: '',
  runName: 'Mid-Term Prac',
  prompt: '',
  enabledBots: ['master_deck', 'practice_exam', 'notebook_packager'],
  targetCodePaths: [],
  quickBots: [],
  selectedQuickBots: [],
  quickBotUserFiles: {},
  indexSummary: null,
  plan: null,
  activeJob: null,
  outputs: [],
  markdownPreviews: {},
  audit: null,
  preview: null,
  error: '',
  busy: '',
  showSettings: false,
  showQuickCreate: false,
  qbForm: { name: '', description: '', system_instructions: '', output_format: 'md', output_filename: 'review.md', needs_user_file: false },
  qbPrompt: '',
  canMessage: false,
  copied: false,
  copiedCli: false,
  pollTimer: null,
};

const app = new App({ name: 'ModAgent', version: '1.2.0' }, {});

function esc(str) {
  return String(str ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

function shortName(p) {
  return String(p || '').split(/[\\/]/).pop();
}

function applyTheme(ctx) {
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
}

function stopPolling() {
  if (state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

async function callTool(name, args = {}) {
  const res = await app.callServerTool({ name, arguments: args });
  if (res.isError) {
    const msg = res.content?.[0]?.text || `Tool ${name} failed.`;
    throw new Error(msg);
  }
  return res.structuredContent || {};
}

function hydrateState(data) {
  if (data?.settings) state.settings = { ...state.settings, ...data.settings };
  if (Array.isArray(data?.quick_bots)) state.quickBots = data.quick_bots;
}

function startPolling() {
  stopPolling();
  state.pollTimer = setInterval(async () => {
    if (!state.activeJob) return;
    try {
      const updated = await callTool('app_get_job_status', { job_id: state.activeJob.job_id });
      state.activeJob = updated;
      if (updated.status === 'completed') {
        state.outputs = updated.outputs || [];
        state.markdownPreviews = updated.markdown_previews || {};
        state.audit = updated.audit || null;
        stopPolling();
      } else if (updated.status === 'failed') {
        state.error = updated.error || 'Job failed.';
        stopPolling();
      }
      render();
    } catch (err) {
      state.error = err.message;
      stopPolling();
      render();
    }
  }, 2000);
}

async function withBusy(label, fn) {
  state.error = '';
  state.busy = label;
  render();
  try {
    await fn();
  } catch (err) {
    state.error = err.message || String(err);
  } finally {
    state.busy = '';
    render();
  }
}

function render() {
  const root = document.getElementById('root');
  if (!root) return;
  const allFiles = state.indexSummary ? state.indexSummary.files.map((f) => f.rel_path) : [];
  const isAg = state.settings.engine === 'antigravity';
  const isCli = state.settings.engine === 'cli_agent';
  const isApi = state.settings.engine === 'gemini_api';
  const cliProv = state.settings.cli_provider || 'claude';
  const cliLabel = CLI_PROVIDERS.find((p) => p.id === cliProv)?.label || cliProv;
  const activeCliCmd = state.activeJob?.cli_commands?.[cliProv] || '';
  const canLaunchCli = Boolean(state.settings.detected_cli_agents?.[cliProv]);
  const dispatchHint = isAg
    ? (state.canMessage ? '1-click automatic dispatch into this Antigravity chat.' : 'Global view: copy the prompt or open ModAgent from a chat + pane for 1-click dispatch.')
    : 'Generates ready-to-run prompt & CLI command for Claude Code, Codex, Gemini CLI, or Cursor.';

  root.innerHTML = `
    <div class="topbar">
      <div class="brand">
        <div class="brand-icon">M</div>
        <div>
          <div class="brand-title">ModAgent</div>
          <div class="brand-sub">PathGuard active · Local SQLite FTS5</div>
        </div>
      </div>
      <div class="controls">
        <div class="segmented">
          <button data-act="engine-ag" class="${isAg ? 'active-ag' : ''}">Antigravity</button>
          <button data-act="engine-cli" class="${isCli ? 'active-cli' : ''}">CLI</button>
          <button data-act="engine-api" class="${isApi ? 'active-api' : ''}">Gemini API</button>
        </div>
        <button class="btn btn-sm" data-act="toggle-settings">Settings</button>
      </div>
    </div>

    ${state.error ? `<div class="banner-err"><span>${esc(state.error)}</span><button class="btn btn-sm" data-act="clear-error">Dismiss</button></div>` : ''}

    ${state.showSettings ? `
      <div class="card">
        <div class="card-title"><span>Settings</span><button class="btn btn-sm" data-act="toggle-settings">Close</button></div>
        <label class="muted">Gemini Model (API Mode)</label>
        <input id="inp-model" type="text" value="${esc(state.settings.model)}" />
        <label class="muted">Gemini API Key (leave blank to keep existing)</label>
        <input id="inp-key" type="password" placeholder="AIza..." />
        <button class="btn btn-primary" data-act="save-settings">Save Settings</button>
      </div>
    ` : ''}

    <div class="card">
      <div class="card-title"><span>01 · Module &amp; Run Setup</span><span>${state.busy ? esc(state.busy) : ''}</span></div>
      <button class="btn btn-primary" data-act="pick-mod">${state.modPath ? 'Switch Module Folder' : 'Pick Module Folder'}</button>
      ${state.modPath ? `<div class="mono-box">${esc(state.modPath)}</div>` : ''}
      ${state.indexSummary ? `
        <div class="pills">
          ${state.indexSummary.weeks_detected?.length ? `<span class="pill pill-indigo">${state.indexSummary.weeks_detected.length} Weeks</span>` : ''}
          ${(state.indexSummary.languages_detected || []).slice(0, 2).map((l) => `<span class="pill pill-cyan">${esc(l)}</span>`).join('')}
          <span class="pill">${state.indexSummary.total_files} Files · ${state.indexSummary.skipped_cached_files} cached</span>
          ${state.indexSummary.exam_samples?.length ? `<span class="pill pill-warn">${state.indexSummary.exam_samples.length} Sample Exams</span>` : ''}
        </div>
      ` : ''}
      <label class="muted">Output Run Folder (inside module folder)</label>
      <input id="inp-run" type="text" value="${esc(state.runName)}" placeholder="Mid-Term Prac" />
      <label class="muted">Smart Scope Prompt</label>
      <textarea id="inp-prompt" rows="2" placeholder="Weeks 1-6 mid-term prep, hard exam, skip deck...">${esc(state.prompt)}</textarea>
      <div class="pills">
        ${CHIPS.map((c, i) => `<button class="btn btn-sm" data-act="chip" data-idx="${i}">${esc(c)}</button>`).join('')}
      </div>
    </div>

    <div class="card">
      <div class="card-title"><span>02 · Bot Dock</span></div>
      <div class="grid-2">
        ${CORE_BOTS.map((b) => `
          <button class="bot-card ${state.enabledBots.includes(b.id) ? 'selected' : ''}" data-act="toggle-bot" data-id="${b.id}">
            <div class="row"><span class="name">${esc(b.name)}</span><span class="pill">${esc(b.badge)}</span></div>
            <div class="desc">${esc(b.desc)}</div>
          </button>
        `).join('')}
      </div>

      <div class="code-bar">
        <div>
          <div style="font-weight:700;color:#10b981;font-size:12px;">Grade My Code</div>
          <div class="muted">Read-only syntax check + rubric review</div>
        </div>
        <div class="row-gap">
          <button class="btn btn-sm btn-success" data-act="pick-code-file">File</button>
          <button class="btn btn-sm" data-act="pick-code-folder">Folder</button>
        </div>
      </div>
      ${state.targetCodePaths.length ? `
        <div class="pills">
          ${state.targetCodePaths.map((p, i) => `<span class="pill pill-ok">${esc(shortName(p))} <button style="background:none;border:none;color:inherit;cursor:pointer;" data-act="rm-code" data-idx="${i}">&times;</button></span>`).join('')}
        </div>
      ` : ''}

      <div class="row-between">
        <span class="muted" style="font-weight:700;text-transform:uppercase;">Quick Bots</span>
        <button class="btn btn-sm" data-act="toggle-qb">+ New Quick Bot</button>
      </div>
      ${state.showQuickCreate ? `
        <div style="display:flex;flex-direction:column;gap:7px;padding:9px;border-radius:10px;background:var(--bg);border:1px solid var(--border);">
          <textarea id="qb-prompt" rows="2" placeholder="Describe bot in 1 sentence (e.g., Ethics Essay Grader checking APA)">${esc(state.qbPrompt)}</textarea>
          <button class="btn btn-sm btn-primary" data-act="qb-generate">Generate Config from Prompt</button>
          <input id="qb-name" type="text" placeholder="Bot Name" value="${esc(state.qbForm.name)}" />
          <input id="qb-desc" type="text" placeholder="Short description" value="${esc(state.qbForm.description)}" />
          <textarea id="qb-inst" rows="2" placeholder="System instructions">${esc(state.qbForm.system_instructions)}</textarea>
          <div class="grid-2">
            <select id="qb-fmt">
              <option value="md" ${state.qbForm.output_format === 'md' ? 'selected' : ''}>Markdown (.md)</option>
              <option value="pdf" ${state.qbForm.output_format === 'pdf' ? 'selected' : ''}>PDF (.pdf)</option>
              <option value="pptx" ${state.qbForm.output_format === 'pptx' ? 'selected' : ''}>Slides (.pptx)</option>
            </select>
            <input id="qb-file" type="text" placeholder="output.md" value="${esc(state.qbForm.output_filename)}" />
          </div>
          <label class="muted" style="display:flex;gap:6px;align-items:center;">
            <input id="qb-needs" type="checkbox" ${state.qbForm.needs_user_file ? 'checked' : ''} /> Needs input file
          </label>
          <button class="btn btn-sm btn-success" data-act="qb-save">Save Quick Bot</button>
        </div>
      ` : ''}
      ${state.quickBots.length ? state.quickBots.map((qb) => `
        <div class="row-between" style="padding:7px 9px;border-radius:9px;border:1px solid var(--border);background:var(--bg);">
          <label style="display:flex;align-items:center;gap:6px;font-size:12px;font-weight:600;cursor:pointer;">
            <input type="checkbox" data-act="toggle-qb-sel" data-id="${esc(qb.bot_id)}" ${state.selectedQuickBots.includes(qb.bot_id) ? 'checked' : ''} />
            <span>${esc(qb.name)}</span>
            <span class="pill">${esc(qb.output_format.toUpperCase())}</span>
          </label>
          <div class="row-gap">
            ${qb.needs_user_file && state.selectedQuickBots.includes(qb.bot_id) ? `<button class="btn btn-sm" data-act="pick-qb-file" data-id="${esc(qb.bot_id)}">${state.quickBotUserFiles[qb.bot_id] ? esc(shortName(state.quickBotUserFiles[qb.bot_id])) : 'Pick File'}</button>` : ''}
            <button class="btn btn-sm btn-danger" data-act="del-qb" data-id="${esc(qb.bot_id)}">Delete</button>
          </div>
        </div>
      `).join('') : `<div class="muted">No custom Quick Bots yet.</div>`}

      <button class="btn btn-primary" data-act="build-plan" ${!state.modPath || state.busy ? 'disabled' : ''}>
        ${!isApi ? 'Preview Pre-Flight Plan · 0 Usage' : 'Preview Pre-Flight Plan'}
      </button>
    </div>

    <div class="card">
      <div class="card-title">
        <span>03 · Pre-Flight &amp; Execution</span>
        ${state.plan ? `<span class="pill pill-indigo">~${Number(state.plan.estimated_tokens || 0).toLocaleString()} tokens</span>` : ''}
      </div>

      ${!state.plan && !state.activeJob && !state.outputs.length ? `<div class="muted">Pick a module folder and click <b>Preview Pre-Flight Plan</b> to review exact files and token cost before running.</div>` : ''}

      ${state.plan ? `
        <div class="row-between">
          <strong style="font-size:12px;">${esc(state.plan.scope_summary)}</strong>
          <div class="segmented">
            ${['hard', 'medium', 'easy'].map((d) => `<button data-act="diff" data-val="${d}" class="${state.plan.exam_difficulty === d ? 'active-ag' : ''}">${d}</button>`).join('')}
          </div>
        </div>
        <div class="muted">Primary Files (${state.plan.primary_files.length})</div>
        <div class="checklist">
          ${allFiles.map((f) => `<label><input type="checkbox" data-act="toggle-pfile" data-path="${esc(f)}" ${state.plan.primary_files.includes(f) ? 'checked' : ''} /><span>${esc(f)}</span></label>`).join('')}
        </div>
        <div class="muted">FTS5 Cross-Referenced (${state.plan.cross_ref_files.length})</div>
        <div class="pills">
          ${state.plan.cross_ref_files.length ? state.plan.cross_ref_files.map((c) => `<span class="pill pill-cyan">${esc(c)}</span>`).join('') : '<span class="muted">None matched.</span>'}
        </div>
        <button class="btn ${isApi ? 'btn-success' : 'btn-primary'}" data-act="approve-run" ${state.busy ? 'disabled' : ''}>
          ${isAg ? (state.canMessage ? 'Approve & Run in Antigravity' : 'Approve & Queue for Antigravity') : (isCli ? `Approve & Queue for ${esc(cliLabel)}` : 'Approve & Run via Gemini API')}
        </button>
        <div class="muted">${esc(!isApi ? dispatchHint : `Runs via ${state.settings.model} with 0 Antigravity usage.`)}</div>
      ` : ''}

      ${state.activeJob ? `
        <div class="job-box">
          <div class="row-between">
            <span style="font-weight:700;font-size:12px;">Job ${esc(state.activeJob.job_id)}</span>
            <span class="pill ${state.activeJob.status === 'completed' ? 'pill-ok' : state.activeJob.status === 'failed' ? 'pill-warn' : 'pill-indigo'}">${esc(state.activeJob.status)}</span>
          </div>
          ${isCli ? `
            <div class="pills">
              ${CLI_PROVIDERS.map((p) => `<button class="btn btn-sm ${cliProv === p.id ? 'active-cli' : ''}" style="${cliProv === p.id ? 'background:#7c3aed;color:#fff;border-color:#7c3aed;' : ''}" data-act="cli-prov" data-id="${p.id}">${state.settings.detected_cli_agents?.[p.id] ? '● ' : ''}${esc(p.label)}</button>`).join('')}
            </div>
          ` : ''}
          <div class="mono-box">${esc(state.activeJob.trigger_prompt)}</div>
          ${isCli && cliProv !== 'generic' && activeCliCmd ? `<div class="mono-box" style="color:#67e8f9;">${esc(activeCliCmd)}</div>` : ''}
          <div class="row-gap">
            <button class="btn btn-sm btn-primary" data-act="copy-trigger">${state.copied ? 'Copied!' : 'Copy Prompt'}</button>
            ${isCli && cliProv !== 'generic' && activeCliCmd ? `<button class="btn btn-sm" data-act="copy-cli">${state.copiedCli ? 'Copied CLI!' : 'Copy CLI'}</button>` : ''}
            ${isCli && canLaunchCli && state.activeJob.status === 'queued' ? `<button class="btn btn-sm btn-success" data-act="launch-cli">Run via ${esc(cliLabel)}</button>` : ''}
            <button class="btn btn-sm" data-act="refresh-job">Refresh</button>
          </div>
        </div>
      ` : ''}

      ${state.outputs.length ? `
        <div class="row-between">
          <span class="muted" style="font-weight:700;text-transform:uppercase;">Outputs (${state.outputs.length})</span>
          <button class="btn btn-sm btn-primary" data-act="open-folder">Open Output Folder</button>
        </div>
        <div class="pills">
          ${state.outputs.map((o) => `<button class="btn btn-sm ${o.endsWith('.md') ? 'pill-indigo' : o.endsWith('.pptx') ? 'pill-warn' : 'pill-cyan'}" data-act="preview" data-path="${esc(o)}">${esc(o)}</button>`).join('')}
        </div>
      ` : ''}

      ${state.audit ? `<div class="pill pill-indigo">Audit: ${state.audit.missing_items?.length || 0} patched · ${state.audit.copied_references?.length || 0} refs copied</div>` : ''}

      ${state.preview ? `
        <div class="row-between">
          <span class="mono-box" style="padding:3px 7px;">${esc(state.preview.path)}</span>
          <button class="btn btn-sm" data-act="close-preview">Close</button>
        </div>
        <div class="md-view">${marked.parse(state.preview.content || '')}</div>
      ` : ''}
    </div>
  `;

  bindInputs();
  bindActions();
}

function bindInputs() {
  const run = document.getElementById('inp-run');
  if (run) run.oninput = (e) => { state.runName = e.target.value; };
  const prompt = document.getElementById('inp-prompt');
  if (prompt) prompt.oninput = (e) => { state.prompt = e.target.value; };
  const qbp = document.getElementById('qb-prompt');
  if (qbp) qbp.oninput = (e) => { state.qbPrompt = e.target.value; };
  const qbn = document.getElementById('qb-name');
  if (qbn) qbn.oninput = (e) => { state.qbForm.name = e.target.value; };
  const qbd = document.getElementById('qb-desc');
  if (qbd) qbd.oninput = (e) => { state.qbForm.description = e.target.value; };
  const qbi = document.getElementById('qb-inst');
  if (qbi) qbi.oninput = (e) => { state.qbForm.system_instructions = e.target.value; };
  const qbf = document.getElementById('qb-fmt');
  if (qbf) qbf.onchange = (e) => { state.qbForm.output_format = e.target.value; };
  const qbfn = document.getElementById('qb-file');
  if (qbfn) qbfn.oninput = (e) => { state.qbForm.output_filename = e.target.value; };
  const qbnf = document.getElementById('qb-needs');
  if (qbnf) qbnf.onchange = (e) => { state.qbForm.needs_user_file = e.target.checked; };
}

function bindActions() {
  document.querySelectorAll('[data-act]').forEach((el) => {
    const act = el.getAttribute('data-act');
    if (el.tagName === 'INPUT' && el.type === 'checkbox') {
      el.onchange = () => handleAction(act, el);
    } else {
      el.onclick = () => handleAction(act, el);
    }
  });
}

async function handleAction(act, el) {
  if (act === 'clear-error') { state.error = ''; render(); return; }
  if (act === 'toggle-settings') { state.showSettings = !state.showSettings; render(); return; }
  if (act === 'toggle-qb') { state.showQuickCreate = !state.showQuickCreate; render(); return; }
  if (act === 'close-preview') { state.preview = null; render(); return; }
  if (act === 'chip') { state.prompt = CHIPS[Number(el.getAttribute('data-idx'))]; render(); return; }
  if (act === 'diff') { state.plan.exam_difficulty = el.getAttribute('data-val'); render(); return; }
  if (act === 'rm-code') { state.targetCodePaths.splice(Number(el.getAttribute('data-idx')), 1); render(); return; }

  if (act === 'engine-ag' || act === 'engine-cli' || act === 'engine-api') {
    const engine = act === 'engine-ag' ? 'antigravity' : (act === 'engine-cli' ? 'cli_agent' : 'gemini_api');
    await withBusy('Switching engine...', async () => {
      const data = await callTool('app_update_settings', { engine });
      state.settings = data;
    });
    return;
  }
  if (act === 'cli-prov') {
    const cli_provider = el.getAttribute('data-id');
    await withBusy('Updating CLI agent...', async () => {
      state.settings = await callTool('app_update_settings', { cli_provider });
    });
    return;
  }
  if (act === 'save-settings') {
    const model = document.getElementById('inp-model')?.value || state.settings.model;
    const api_key = document.getElementById('inp-key')?.value?.trim();
    const args = { engine: state.settings.engine, model };
    if (api_key) args.api_key = api_key;
    await withBusy('Saving...', async () => {
      state.settings = await callTool('app_update_settings', args);
      state.showSettings = false;
    });
    return;
  }
  if (act === 'pick-mod') {
    await withBusy('Picking & indexing...', async () => {
      const picked = await callTool('app_pick_folder');
      if (!picked.path) return;
      stopPolling();
      state.modPath = picked.path;
      state.plan = null;
      state.activeJob = null;
      state.outputs = [];
      state.markdownPreviews = {};
      state.audit = null;
      state.preview = null;
      state.indexSummary = await callTool('app_index_module', { mod_path: picked.path });
      const qb = await callTool('app_list_quick_bots', { mod_path: picked.path });
      state.quickBots = qb.bots || [];
    });
    return;
  }
  if (act === 'toggle-bot') {
    const id = el.getAttribute('data-id');
    const idx = state.enabledBots.indexOf(id);
    if (idx === -1) state.enabledBots.push(id);
    else state.enabledBots.splice(idx, 1);
    render();
    return;
  }
  if (act === 'pick-code-file' || act === 'pick-code-folder') {
    if (!state.modPath) { state.error = 'Pick a module folder first.'; render(); return; }
    const mode = act === 'pick-code-folder' ? 'folder' : 'file';
    await withBusy('Selecting...', async () => {
      const picked = await callTool('app_pick_file', { initial_dir: state.modPath, mode, title: mode === 'folder' ? 'Select Code Folder' : 'Select Code File' });
      if (picked.path && !state.targetCodePaths.includes(picked.path)) {
        state.targetCodePaths.push(picked.path);
        if (!state.enabledBots.includes('coding_grader')) state.enabledBots.push('coding_grader');
      }
    });
    return;
  }
  if (act === 'toggle-qb-sel') {
    const id = el.getAttribute('data-id');
    if (el.checked && !state.selectedQuickBots.includes(id)) state.selectedQuickBots.push(id);
    if (!el.checked) state.selectedQuickBots = state.selectedQuickBots.filter((x) => x !== id);
    render();
    return;
  }
  if (act === 'pick-qb-file') {
    const id = el.getAttribute('data-id');
    await withBusy('Picking file...', async () => {
      const picked = await callTool('app_pick_file', { initial_dir: state.modPath, mode: 'file', title: 'Select Quick Bot Input File' });
      if (picked.path) state.quickBotUserFiles[id] = picked.path;
    });
    return;
  }
  if (act === 'qb-generate') {
    if (!state.qbPrompt.trim()) return;
    await withBusy('Generating...', async () => {
      const cfg = await callTool('app_generate_quick_bot', { description: state.qbPrompt, scope: state.modPath || 'global' });
      state.qbForm = { ...cfg };
    });
    return;
  }
  if (act === 'qb-save') {
    await withBusy('Saving Quick Bot...', async () => {
      await callTool('app_create_quick_bot', { ...state.qbForm, scope: state.modPath || 'global' });
      const qb = await callTool('app_list_quick_bots', { mod_path: state.modPath || undefined });
      state.quickBots = qb.bots || [];
      state.showQuickCreate = false;
      state.qbPrompt = '';
    });
    return;
  }
  if (act === 'del-qb') {
    const id = el.getAttribute('data-id');
    await withBusy('Deleting...', async () => {
      await callTool('app_delete_quick_bot', { bot_id: id });
      state.selectedQuickBots = state.selectedQuickBots.filter((x) => x !== id);
      const qb = await callTool('app_list_quick_bots', { mod_path: state.modPath || undefined });
      state.quickBots = qb.bots || [];
    });
    return;
  }
  if (act === 'toggle-pfile') {
    const p = el.getAttribute('data-path');
    if (el.checked && !state.plan.primary_files.includes(p)) state.plan.primary_files.push(p);
    if (!el.checked) state.plan.primary_files = state.plan.primary_files.filter((x) => x !== p);
    render();
    return;
  }
  if (act === 'build-plan') {
    await withBusy('Planning...', async () => {
      state.plan = await callTool('app_build_plan', {
        mod_path: state.modPath,
        prompt: state.prompt,
        enabled_bots: state.enabledBots,
        target_code_paths: state.targetCodePaths,
        quick_bot_ids: state.selectedQuickBots,
      });
    });
    return;
  }
  if (act === 'approve-run') {
    if (!state.plan) return;
    if (state.settings.engine !== 'gemini_api') {
      await withBusy('Queueing job...', async () => {
        const job = await callTool('app_queue_antigravity_job', {
          mod_path: state.modPath,
          run_name: state.runName,
          prompt: state.prompt,
          plan: state.plan,
          quick_bot_user_files: state.quickBotUserFiles,
        });
        state.activeJob = job;
        state.outputs = [];
        state.markdownPreviews = {};
        state.audit = null;
        state.preview = null;
        startPolling();
        if (state.settings.engine === 'antigravity' && state.canMessage) {
          await app.sendMessage({
            role: 'user',
            content: [{ type: 'text', text: job.trigger_prompt }],
          });
        }
      });
    } else {
      await withBusy('Running Gemini API...', async () => {
        const data = await callTool('app_run_gemini_api', {
          mod_path: state.modPath,
          run_name: state.runName,
          prompt: state.prompt,
          plan: state.plan,
          quick_bot_user_files: state.quickBotUserFiles,
        });
        const final = data.final || {};
        if (final.stage === 'error') throw new Error(final.message || 'Run failed.');
        state.activeJob = null;
        state.outputs = final.outputs || [];
        state.markdownPreviews = final.markdown_previews || {};
        state.audit = final.audit || null;
      });
    }
    return;
  }
  if (act === 'copy-trigger') {
    if (!state.activeJob) return;
    try {
      await navigator.clipboard.writeText(state.activeJob.trigger_prompt);
      state.copied = true;
      render();
      setTimeout(() => { state.copied = false; render(); }, 1800);
    } catch {
      state.error = 'Select and copy the trigger prompt manually.';
      render();
    }
    return;
  }
  if (act === 'copy-cli') {
    const prov = state.settings.cli_provider || 'claude';
    const cmd = state.activeJob?.cli_commands?.[prov] || '';
    if (!cmd) return;
    try {
      await navigator.clipboard.writeText(cmd);
      state.copiedCli = true;
      render();
      setTimeout(() => { state.copiedCli = false; render(); }, 1800);
    } catch {
      state.error = 'Select and copy the CLI command manually.';
      render();
    }
    return;
  }
  if (act === 'launch-cli') {
    if (!state.activeJob) return;
    await withBusy('Launching CLI agent...', async () => {
      await callTool('app_launch_cli_agent', { job_id: state.activeJob.job_id, provider: state.settings.cli_provider || 'claude' });
      state.activeJob.status = 'running';
      startPolling();
    });
    return;
  }
  if (act === 'refresh-job') {
    if (!state.activeJob) return;
    await withBusy('Checking status...', async () => {
      const updated = await callTool('app_get_job_status', { job_id: state.activeJob.job_id });
      state.activeJob = updated;
      if (updated.status === 'completed') {
        state.outputs = updated.outputs || [];
        state.markdownPreviews = updated.markdown_previews || {};
        state.audit = updated.audit || null;
        stopPolling();
      }
    });
    return;
  }
  if (act === 'preview') {
    const path = el.getAttribute('data-path');
    if (!path.endsWith('.md')) return;
    if (state.markdownPreviews[path]) {
      state.preview = { path, content: state.markdownPreviews[path] };
      render();
      return;
    }
    await withBusy('Loading preview...', async () => {
      const res = await callTool('app_read_output', { mod_path: state.modPath, run_name: state.runName, rel_path: path });
      state.preview = { path: res.rel_path, content: res.content };
    });
    return;
  }
  if (act === 'open-folder') {
    await withBusy('Opening folder...', async () => {
      await callTool('app_open_output_folder', { mod_path: state.modPath, run_name: state.runName });
    });
  }
}

app.ontoolinput = () => {};
app.ontoolresult = (result) => {
  hydrateState(result?.structuredContent);
  render();
};
app.onhostcontextchanged = (ctx) => {
  applyTheme(ctx);
};

async function boot() {
  render();
  await app.connect();
  applyTheme(app.getHostContext());
  state.canMessage = Boolean(app.getHostCapabilities()?.message);
  try {
    hydrateState(await callTool('app_get_state'));
  } catch (err) {
    state.error = err.message;
  }
  render();
}

boot();
