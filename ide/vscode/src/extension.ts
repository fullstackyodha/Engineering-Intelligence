import * as crypto from 'crypto';
import * as fs from 'fs';
import * as path from 'path';
import * as vscode from 'vscode';
import {
  Anchor,
  Decision,
  anchorKey,
  cachedAnchorsMatchFingerprint,
  computeInlineDiff,
  documentLines,
  locateBlock,
  normalizePath,
  parseDecisionsFile,
  planFileEdits,
  proposedLines,
  serializeDecisionsFile,
} from './diff';

export type { Anchor } from './diff';
export { proposedLines } from './diff';

const TF_SUFFIXES = ['.tf', '.tfvars', '.tf.json'];
const DECISIONS_STATE_KEY = 'ei.reviewDecisions';

let anchors: Anchor[] = [];
let decisionFingerprint = '';
let decisions = new Map<string, Decision>();
let sessionToken = '';
let context: vscode.ExtensionContext | undefined;
let outputChannel: vscode.OutputChannel;
let diagnosticCollection: vscode.DiagnosticCollection;
let removedDecoration: vscode.TextEditorDecorationType;
let addedDecoration: vscode.TextEditorDecorationType;
let ghostDecoration: vscode.TextEditorDecorationType;
let inlayProvider: vscode.Disposable | undefined;
let statusBar: vscode.StatusBarItem;

function config(): vscode.WorkspaceConfiguration {
  return vscode.workspace.getConfiguration('engineeringIntelligence');
}

/** Content-addressed fingerprint identical to backend/app/shared/evidence/workspace.py. */
export async function computeWorkspaceFingerprint(root: string): Promise<string> {
  const files: string[] = [];
  async function walk(dir: string): Promise<void> {
    let entries: fs.Dirent[];
    try {
      entries = await fs.promises.readdir(dir, { withFileTypes: true });
    } catch {
      return;
    }
    for (const entry of entries) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        await walk(full);
      } else if (entry.isFile() && TF_SUFFIXES.some((s) => entry.name.endsWith(s))) {
        files.push(full);
      }
    }
  }
  await walk(root);
  files.sort((a, b) =>
    path
      .relative(root, a)
      .split(path.sep)
      .join('/')
      .localeCompare(path.relative(root, b).split(path.sep).join('/'))
  );
  const digest = crypto.createHash('sha256');
  for (const full of files) {
    const rel = path.relative(root, full).split(path.sep).join('/');
    const content = await fs.promises.readFile(full);
    digest.update(rel, 'utf8');
    digest.update(Buffer.from([0]));
    digest.update(crypto.createHash('sha256').update(content).digest());
  }
  return digest.digest('hex');
}

async function resolveFingerprint(): Promise<string> {
  const override = config().get<string>('workspaceFingerprint', '').trim();
  if (override) {
    return override;
  }
  const root = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;
  if (!root) {
    return '';
  }
  return computeWorkspaceFingerprint(root);
}

function headers(): Record<string, string> {
  const c = config();
  const h: Record<string, string> = {
    'X-Organization-Id': c.get<string>('organizationId', 'demo-org'),
    'X-Actor': c.get<string>('actor', 'alice'),
    'X-Role': c.get<string>('role', 'ANALYST'),
    'Content-Type': 'application/json',
  };
  const token = c.get<string>('token', '').trim() || sessionToken;
  if (token) {
    h['Authorization'] = `Bearer ${token}`;
  }
  return h;
}

function workspaceRoot(): string | undefined {
  return vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;
}

function decisionsFilePath(): string | undefined {
  const setting = config().get<string>('decisionsFile', '').trim();
  if (!setting) {
    return undefined;
  }
  const root = workspaceRoot();
  return path.isAbsolute(setting) || !root ? setting : path.join(root, setting);
}

function logOutput(title: string, payload: unknown): void {
  outputChannel.clear();
  outputChannel.appendLine(`=== ${title} ===`);
  outputChannel.appendLine(typeof payload === 'string' ? payload : JSON.stringify(payload, null, 2));
  outputChannel.show(true);
}

async function apiRequest<T>(method: string, apiPath: string, body?: unknown): Promise<T> {
  const base = config().get<string>('endpoint', 'http://127.0.0.1:8000').replace(/\/$/, '');
  const resp = await fetch(`${base}${apiPath}`, {
    method,
    headers: headers(),
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const text = await resp.text();
  if (!resp.ok) {
    throw new Error(`HTTP ${resp.status}: ${text}`);
  }
  return (text ? JSON.parse(text) : {}) as T;
}

async function readRepoContext(): Promise<Record<string, any>> {
  const root = workspaceRoot();
  if (!root) {
    return {};
  }
  try {
    const data = JSON.parse(await fs.promises.readFile(path.join(root, '.ei', 'context.json'), 'utf8'));
    return data && typeof data === 'object' ? data : {};
  } catch {
    return {};
  }
}

function anchorFileUri(anchor: Anchor): vscode.Uri | undefined {
  const root = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;
  const rel = normalizePath(anchor.file_path);
  if (root) {
    const candidate = path.join(root, rel);
    if (fs.existsSync(candidate)) {
      return vscode.Uri.file(candidate);
    }
  }
  if (path.isAbsolute(rel) && fs.existsSync(rel)) {
    return vscode.Uri.file(rel);
  }
  return undefined;
}

function relativePath(uri: vscode.Uri): string {
  return normalizePath(vscode.workspace.asRelativePath(uri, false));
}

function anchorsForFile(uri: vscode.Uri): Anchor[] {
  const rel = relativePath(uri);
  return anchors.filter((a) => normalizePath(a.file_path) === rel);
}

function decisionFor(anchor: Anchor): Decision | undefined {
  return decisions.get(anchorKey(anchor));
}

function pendingForFile(uri: vscode.Uri): Anchor[] {
  return anchorsForFile(uri).filter((a) => decisionFor(a) === undefined);
}

async function loadDecisionsForFingerprint(fingerprint: string): Promise<void> {
  decisionFingerprint = fingerprint;
  const file = decisionsFilePath();
  if (file) {
    try {
      decisions = parseDecisionsFile(await fs.promises.readFile(file, 'utf8'), fingerprint) ?? new Map();
    } catch {
      decisions = new Map();
    }
    if (decisions.size === 0) {
      void persistDecisions();
    }
    return;
  }
  const saved = context?.workspaceState.get<{ fingerprint: string; entries: [string, Decision][] }>(
    DECISIONS_STATE_KEY
  );
  decisions = saved?.fingerprint === fingerprint ? new Map(saved.entries ?? []) : new Map();
  if (saved?.fingerprint !== fingerprint) {
    void persistDecisions();
  }
}

async function persistDecisions(): Promise<void> {
  const file = decisionsFilePath();
  if (file) {
    try {
      await fs.promises.mkdir(path.dirname(file), { recursive: true });
      await fs.promises.writeFile(file, serializeDecisionsFile(decisionFingerprint, decisions), 'utf8');
    } catch (err) {
      void vscode.window.showWarningMessage(`EI: could not persist decisions to ${file}: ${String(err)}`);
    }
    return;
  }
  await context?.workspaceState.update(DECISIONS_STATE_KEY, {
    fingerprint: decisionFingerprint,
    entries: [...decisions.entries()],
  });
}

function setDecision(anchor: Anchor, decision: Decision): void {
  decisions.set(anchorKey(anchor), decision);
  void persistDecisions();
  renderDecorations();
}

function updateStatusBar(): void {
  let pending = 0;
  let accepted = 0;
  let rejected = 0;
  for (const a of anchors) {
    const d = decisionFor(a);
    if (d === 'accepted') {
      accepted++;
    } else if (d === 'rejected') {
      rejected++;
    } else {
      pending++;
    }
  }
  statusBar.text = `$(shield) EI: ${pending} pending · ${accepted} accepted · ${rejected} rejected`;
}

function renderDecorations(): void {
  diagnosticCollection.clear();
  const inlineDiffEnabled = config().get<boolean>('inlineDiff.enabled', true);
  const showGhostText = config().get<boolean>('showGhostText', true) && !inlineDiffEnabled;

  for (const editor of vscode.window.visibleTextEditors) {
    const lines = documentLines(editor.document.getText());
    const uri = editor.document.uri;
    const removed: vscode.DecorationOptions[] = [];
    const added: vscode.DecorationOptions[] = [];
    const ghost: vscode.DecorationOptions[] = [];

    for (const a of anchorsForFile(uri)) {
      const decision = decisionFor(a);
      if (decision !== undefined) {
        continue;
      }
      const loc = locateBlock(a, lines);
      const start = new vscode.Position(
        Math.max(0, (loc?.startLine1 ?? a.line_start) - 1),
        0
      );
      const endLineIndex = Math.min(lines.length - 1, (loc?.endLine1 ?? a.line_end) - 1);
      const end = new vscode.Position(Math.max(start.line, endLineIndex), lines[endLineIndex]?.length ?? 0);
      const message = `${a.requirement_id} (${a.policy_scope} ${a.policy_version_id}) · ${a.tf_address} · ${a.plan_action}`;
      const diag = new vscode.Diagnostic(
        loc ? new vscode.Range(start, end) : new vscode.Range(start, start),
        loc ? message : `${message} — anchor text no longer matches buffer; refresh anchors`,
        vscode.DiagnosticSeverity.Warning
      );
      diag.source = 'Engineering Intelligence';
      diag.code = a.requirement_id;
      diag.relatedInformation = (a.evidence_refs ?? []).slice(0, 5).map((ref) =>
        new vscode.DiagnosticRelatedInformation(new vscode.Location(uri, start), `Evidence: ${ref}`)
      );
      diagnosticCollection.set(uri, [...(diagnosticCollection.get(uri) ?? []), diag]);

      if (!loc) {
        continue;
      }

      if (inlineDiffEnabled) {
        const diff = computeInlineDiff(a);
        const base = loc.startLine1 - 1;
        const hover = `${message}\nRED: current implementation · GREEN: suggested change\nUse Accept / Reject in the CodeLens above or Quick Fix.`;
        for (const offset of diff.redOffsets) {
          const lineIndex = base + offset;
          if (lineIndex < 0 || lineIndex >= lines.length) {
            continue;
          }
          removed.push({
            range: new vscode.Range(lineIndex, 0, lineIndex, lines[lineIndex].length),
            hoverMessage: hover,
          });
        }
        if (diff.greenLines.length) {
          const target =
            base + (diff.redOffsets.length ? Math.max(...diff.redOffsets) : Math.max(0, a.line_start - 1));
          const lineIndex = Math.min(Math.max(0, target), lines.length - 1);
          added.push({
            range: new vscode.Range(lineIndex, lines[lineIndex].length, lineIndex, lines[lineIndex].length),
            hoverMessage: hover,
            renderOptions: {
              after: {
                contentText: diff.greenLines.map((l) => `+ ${l}`).join('\n'),
                color: '#7ee2a8',
                backgroundColor: 'rgba(46, 160, 67, 0.28)',
                fontStyle: 'bold',
              },
            },
          });
        }
      } else if (showGhostText) {
        const proposed = proposedLines(a.unified_diff);
        if (proposed.length) {
          ghost.push({
            range: new vscode.Range(start, start),
            renderOptions: { after: { contentText: `  // EI ${a.requirement_id}: ${proposed.join(' ')}`, color: '#61a8ff' } },
          });
        }
      }
    }

    editor.setDecorations(removedDecoration, removed);
    editor.setDecorations(addedDecoration, added);
    editor.setDecorations(ghostDecoration, ghost);
  }
  updateStatusBar();
}

async function fetchAnchors(): Promise<void> {
  const c = config();
  const fingerprint = await resolveFingerprint();
  const base = c.get<string>('endpoint', 'http://127.0.0.1:8000').replace(/\/$/, '');
  const params = new URLSearchParams();
  if (fingerprint) {
    params.set('workspace_fingerprint', fingerprint);
  }
  params.set('preferred_only', String(c.get<boolean>('preferredOnly', true)));
  const url = `${base}/v1/anchors?${params.toString()}`;

  try {
    const resp = await fetch(url, { headers: headers() });
    if (!resp.ok) {
      throw new Error(`HTTP ${resp.status}: ${await resp.text()}`);
    }
    const data = (await resp.json()) as { anchors: Anchor[] };
    anchors = data.anchors ?? [];
    await loadDecisionsForFingerprint(fingerprint);
    statusBar.tooltip = `Workspace fingerprint: ${fingerprint || 'not computed'}\nAPI: ${url}`;
    renderDecorations();
  } catch (err) {
    const root = workspaceRoot();
    let cached = false;
    if (root) {
      try {
        const data = JSON.parse(await fs.promises.readFile(path.join(root, '.ei', 'anchors.json'), 'utf8')) as {
          anchors?: Anchor[];
        };
        if (cachedAnchorsMatchFingerprint(data, fingerprint)) {
          anchors = data.anchors ?? [];
          cached = true;
          await loadDecisionsForFingerprint(fingerprint);
        }
      } catch {
        cached = false;
      }
    }
    if (!cached) {
      anchors = [];
    }
    renderDecorations();
    statusBar.text = cached ? '$(warning) EI: cached anchors' : '$(warning) EI: offline';
    statusBar.tooltip = cached
      ? `Cached .ei/anchors.json (fingerprint ${fingerprint || 'not computed'}); API error: ${String(err)}`
      : `${String(err)}`;
  }
}

async function openAnchorInEditor(anchor: Anchor): Promise<void> {
  const uri = anchorFileUri(anchor);
  if (!uri) {
    void vscode.window.showWarningMessage(`Anchor file not found in workspace: ${anchor.file_path}`);
    return;
  }
  const doc = await vscode.workspace.openTextDocument(uri);
  const editor = await vscode.window.showTextDocument(doc, {
    selection: new vscode.Range(anchor.line_start - 1, 0, anchor.line_start - 1, 0),
  });
  editor.revealRange(editor.selection, vscode.TextEditorRevealType.InCenter);
  // Deep link usable from the console / chat / issue trackers:
  // vscode://file/<abs-path>:<line>
  statusBar.tooltip = `Deep link: vscode://file/${uri.fsPath.replace(/\\/g, '/')}:${anchor.line_start}`;
}

function colorizeDiff(unifiedDiff: string): string {
  return escapeHtml(unifiedDiff)
    .split('\n')
    .map((line) => {
      const cls = line.startsWith('+') && !line.startsWith('+++')
        ? ' class="add"'
        : line.startsWith('-') && !line.startsWith('---')
          ? ' class="del"'
          : '';
      return `<span${cls}>${line}</span>`;
    })
    .join('');
}

async function showDecisionWebview(anchor: Anchor | undefined): Promise<void> {
  const c = config();
  const base = c.get<string>('endpoint', 'http://127.0.0.1:8000').replace(/\/$/, '');
  const fp = await resolveFingerprint();
  const panel = vscode.window.createWebviewPanel(
    'eiRecommendation',
    anchor ? `EI · ${anchor.requirement_id}` : 'Engineering Intelligence',
    vscode.ViewColumn.Beside,
    { enableScripts: true, retainContextWhenHidden: true }
  );
  const advisory = anchor
    ? `<h3>Advisory context (never authoritative)</h3>
       <ul>${[...(anchor.assumptions ?? []), ...(anchor.ai_assumptions ?? []), ...(anchor.evidence_gaps ?? []), ...(anchor.reviewer_questions ?? [])]
         .map((v) => `<li>${escapeHtml(v)}</li>`).join('')}</ul>`
    : '';
  panel.webview.html = `<!doctype html><html><head><meta charset="utf-8">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; frame-src ${base}; style-src 'unsafe-inline';">
    <style>body{font:14px/1.5 system-ui,sans-serif;background:#0b1020;color:#e6edff;padding:16px}
      h2,h3{color:#61a8ff}pre{background:#080d1a;border:1px solid #2b3a5e;padding:10px;overflow:auto;border-radius:6px}
      .add{color:#7ee2a8;background:rgba(46,160,67,.22);display:block}
      .del{color:#ffb4be;background:rgba(244,63,94,.22);display:block;text-decoration:line-through}
      a{color:#61a8ff}iframe{border:1px solid #2b3a5e;border-radius:6px;width:100%;height:420px;margin-top:12px;background:#0f172b}</style>
    </head><body>
      <h2>Engineering Intelligence${anchor ? ` · ${escapeHtml(anchor.requirement_id)}` : ''}</h2>
      ${anchor ? `<p><strong>Policy:</strong> ${escapeHtml(anchor.policy_scope)} ${escapeHtml(anchor.policy_version_id ?? '')} &nbsp;
        <strong>Org/BU/Project:</strong> ${escapeHtml(anchor.organization_id)} / ${escapeHtml(anchor.business_unit_id ?? '—')} / ${escapeHtml(anchor.project_id)} &nbsp;
        <strong>Resource:</strong> <code>${escapeHtml(anchor.tf_address)}</code> &nbsp;
        <strong>Line:</strong> ${escapeHtml(anchor.file_path)}:${anchor.line_start}</p>
        <p><strong>Recommended option:</strong> <code>${escapeHtml(anchor.option_id)}</code> (${escapeHtml(anchor.plan_action)}, ${escapeHtml(anchor.validation_status)})</p>
        ${anchor.summary ? `<p>${escapeHtml(anchor.summary)}</p>` : ''}
        <pre>${colorizeDiff(anchor.unified_diff)}</pre>${advisory}` : '<p>No anchor selected on the current line.</p>'}
      <h3>Console</h3>
      <iframe src="${base}/ui/?workspace_fingerprint=${encodeURIComponent(fp)}" title="Engineering Intelligence Console"></iframe>
    </body></html>`;
}

function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch] ?? ch);
}

function anchorAt(editor: vscode.TextEditor): Anchor | undefined {
  const rel = relativePath(editor.document.uri);
  const line = editor.selection.active.line + 1;
  return anchors.find(
    (a) => normalizePath(a.file_path) === rel && line >= a.line_start && line <= Math.max(a.line_end, a.line_start)
  );
}

function anchorByKey(key: string): Anchor | undefined {
  return anchors.find((a) => anchorKey(a) === key);
}

async function applyPlannedEdits(editor: vscode.TextEditor, edits: ReturnType<typeof planFileEdits>['edits']): Promise<boolean> {
  return editor.edit((builder) => {
    for (const e of edits) {
      const endsAtEof = e.endLine1 >= editor.document.lineCount;
      builder.replace(
        new vscode.Range(e.startLine1 - 1, 0, e.endLine1, 0),
        e.replacementLines.join('\n') + (endsAtEof ? '' : '\n')
      );
    }
  });
}

const BUFFER_ONLY_NOTICE =
  'Applied to editor buffer only (unsaved). Nothing was written to disk, committed, pushed or deployed.';

async function confirmDestructive(anchorsToAccept: Anchor[]): Promise<boolean> {
  if (!anchorsToAccept.some((a) => a.destructive) || !config().get<boolean>('inlineDiff.confirmDestructive', true)) {
    return true;
  }
  const choice = await vscode.window.showWarningMessage(
    `EI: ${anchorsToAccept.length} suggestion(s) are marked destructive. Accept into editor buffer only?`,
    { modal: true },
    'Accept to buffer',
    'Cancel'
  );
  return choice === 'Accept to buffer';
}

async function acceptAnchorByKey(key: string): Promise<void> {
  const editor = vscode.window.activeTextEditor;
  const anchor = anchorByKey(key);
  if (!editor || !anchor) {
    void vscode.window.showWarningMessage('EI: no active anchor to accept.');
    return;
  }
  if (!(await confirmDestructive([anchor]))) {
    return;
  }
  const plan = planFileEdits([anchor], documentLines(editor.document.getText()));
  if (plan.edits.length !== 1) {
    const reason = plan.skipped[0]?.reason ?? 'anchor no longer matches buffer';
    void vscode.window.showWarningMessage(`EI: could not accept ${anchor.requirement_id}: ${reason}.`);
    return;
  }
  const applied = await applyPlannedEdits(editor, plan.edits);
  if (applied) {
    setDecision(anchor, 'accepted');
    void vscode.window.showInformationMessage(`EI: accepted ${anchor.requirement_id}. ${BUFFER_ONLY_NOTICE}`);
  }
}

function rejectAnchorByKey(key: string): void {
  const anchor = anchorByKey(key);
  if (!anchor) {
    return;
  }
  setDecision(anchor, 'rejected');
  void vscode.window.showInformationMessage(`EI: rejected ${anchor.requirement_id} for this session.`);
}

async function acceptAllInFile(editor?: vscode.TextEditor): Promise<void> {
  const target = editor ?? vscode.window.activeTextEditor;
  if (!target) {
    return;
  }
  const pending = pendingForFile(target.document.uri);
  if (pending.length === 0) {
    void vscode.window.showInformationMessage('EI: no pending suggestions in this file.');
    return;
  }
  if (!(await confirmDestructive(pending))) {
    return;
  }
  const plan = planFileEdits(pending, documentLines(target.document.getText()));
  if (plan.edits.length === 0) {
    void vscode.window.showWarningMessage(
      `EI: no suggestions could be applied (${plan.skipped.map((s) => s.reason).join(', ')}).`
    );
    return;
  }
  const applied = await applyPlannedEdits(target, plan.edits);
  if (applied) {
    for (const e of plan.edits) {
      decisions.set(e.key, 'accepted');
    }
    persistDecisions();
    renderDecorations();
    const skipped = plan.skipped.length
      ? ` ${plan.skipped.length} skipped (${plan.skipped.map((s) => `${s.anchor.requirement_id}: ${s.reason}`).join('; ')}).`
      : '';
    void vscode.window.showInformationMessage(
      `EI: accepted ${plan.edits.length} of ${pending.length} suggestion(s) in ${path.basename(target.document.uri.fsPath)}.${skipped} ${BUFFER_ONLY_NOTICE}`
    );
  }
}

function rejectAllInFile(editor?: vscode.TextEditor): void {
  const target = editor ?? vscode.window.activeTextEditor;
  if (!target) {
    return;
  }
  const pending = pendingForFile(target.document.uri);
  if (pending.length === 0) {
    void vscode.window.showInformationMessage('EI: no pending suggestions in this file.');
    return;
  }
  for (const a of pending) {
    decisions.set(anchorKey(a), 'rejected');
  }
  persistDecisions();
  renderDecorations();
  void vscode.window.showInformationMessage(`EI: rejected ${pending.length} suggestion(s) in ${path.basename(target.document.uri.fsPath)}.`);
}

function clearDecisions(): void {
  decisions = new Map();
  void persistDecisions();
  renderDecorations();
  void vscode.window.showInformationMessage('EI: cleared accept/reject decisions for this workspace fingerprint.');
}

async function runCliCommand(title: string, action: () => Promise<void>): Promise<void> {
  try {
    await action();
  } catch (err) {
    const message = String(err);
    void vscode.window.showErrorMessage(`EI: ${title} failed — ${message}`);
    logOutput(`EI: ${title} failed`, message);
  }
}

async function pickKey(
  items: Array<Record<string, any>>,
  field: 'key' | 'id',
  placeHolder: string
): Promise<string | undefined> {
  if (items.length === 0) {
    return undefined;
  }
  if (items.length === 1) {
    return String(items[0][field]);
  }
  const choices: Array<vscode.QuickPickItem & { value?: string }> = [
    { label: 'None (skip)', value: undefined },
    ...items.map((i) => ({ label: String(i[field]), value: String(i[field]) })),
  ];
  const picked = await vscode.window.showQuickPick(choices, { placeHolder });
  return picked?.value;
}

async function bootstrapContext(): Promise<void> {
  const c = config();
  const defaultActor = c.get<string>('actor', '');
  const email = await vscode.window.showInputBox({
    title: 'Engineering Intelligence: Bootstrap Context',
    prompt: 'Git email for verified organisation domain discovery',
    value: defaultActor.includes('@') ? defaultActor : '',
    ignoreFocusOut: true,
  });
  if (!email?.trim()) {
    return;
  }
  const fp = await resolveFingerprint();
  const discovered = await apiRequest<{ discovery_status: string; organization?: { key: string }; message?: string }>(
    'POST',
    '/v1/cli/bootstrap/discover',
    { email: email.trim(), repo_remote: '', workspace_fingerprint: fp }
  );
  if (discovered.discovery_status !== 'ORG_DISCOVERED' || !discovered.organization) {
    throw new Error(`Org discovery failed: ${discovered.message ?? discovered.discovery_status}`);
  }
  const orgKey = discovered.organization.key;
  let token = c.get<string>('token', '').trim();
  if (!token) {
    try {
      const login = await apiRequest<{ session_token: string }>('POST', '/v1/cli/auth/demo', {
        email: email.trim(),
        organization_key: orgKey,
        role: 'ORG_ADMIN',
      });
      sessionToken = login.session_token;
      token = login.session_token;
    } catch (err) {
      throw new Error(
        `Demo CLI login unavailable (${String(err)}). In JWT mode set engineeringIntelligence.token in User settings first.`
      );
    }
  }
  const options = await apiRequest<{
    business_units: Array<Record<string, any>>;
    projects: Array<Record<string, any>>;
    environments: Array<Record<string, any>>;
    repositories: Array<Record<string, any>>;
    terraform_roots: Array<Record<string, any>>;
  }>('GET', '/v1/cli/context/options');
  const selected = await apiRequest<{ context: Record<string, any>; effective_policy: unknown; missing: string[] }>(
    'POST',
    '/v1/cli/context/select',
    {
      organization_key: orgKey,
      business_unit_key: await pickKey(options.business_units, 'key', 'Business unit'),
      project_key: await pickKey(options.projects, 'key', 'Project'),
      environment_key: await pickKey(options.environments, 'key', 'Environment'),
      repository_key: await pickKey(options.repositories, 'key', 'Repository'),
      terraform_root_key: await pickKey(options.terraform_roots, 'id', 'Terraform root'),
      workspace_fingerprint: fp,
      policy_selection: {},
    }
  );
  const wsCfg = vscode.workspace.getConfiguration('engineeringIntelligence');
  await wsCfg.update('organizationId', orgKey, vscode.ConfigurationTarget.Workspace);
  if (selected.context.project_key) {
    await wsCfg.update('projectId', String(selected.context.project_key), vscode.ConfigurationTarget.Workspace);
  }
  if (fp) {
    await wsCfg.update('workspaceFingerprint', fp, vscode.ConfigurationTarget.Workspace);
  }
  logOutput('EI: context bootstrap', {
    organization: orgKey,
    context: selected.context,
    effective_policy: selected.effective_policy,
    missing: selected.missing,
    note: 'Session token is kept in memory only; no token was written to workspace settings.',
  });
  void vscode.window.showInformationMessage(`EI: configured context for ${orgKey}.`);
  await fetchAnchors();
}

async function contextStatus(): Promise<void> {
  const resp = await apiRequest<unknown>('GET', '/v1/cli/context');
  logOutput('EI: CLI context', resp);
}

async function doctor(): Promise<void> {
  const c = config();
  const fp = await resolveFingerprint();
  let contextConfigured = false;
  let anchorCount: number | undefined;
  let error: string | undefined;
  try {
    const resp = await apiRequest<{ context?: Record<string, any> }>('GET', '/v1/cli/context');
    contextConfigured = Boolean(resp.context);
  } catch (err) {
    error = `CLI context: ${String(err)}`;
  }
  try {
    const params = new URLSearchParams();
    if (fp) {
      params.set('workspace_fingerprint', fp);
    }
    const resp = await apiRequest<{ anchors?: Anchor[] }>('GET', `/v1/anchors?${params.toString()}`);
    anchorCount = resp.anchors?.length ?? 0;
  } catch (err) {
    error = `${error ? error + '; ' : ''}Anchors: ${String(err)}`;
  }
  logOutput('EI: doctor', {
    endpoint: c.get<string>('endpoint', ''),
    organizationId: c.get<string>('organizationId', ''),
    projectId: c.get<string>('projectId', ''),
    actor: c.get<string>('actor', ''),
    role: c.get<string>('role', ''),
    authenticated: Boolean(c.get<string>('token', '').trim() || sessionToken),
    context_configured: contextConfigured,
    workspace_fingerprint: fp,
    anchor_count: anchorCount,
    error: error ?? null,
  });
}

async function scopeKeysFromContext(): Promise<{
  organization_key: string;
  business_unit_key?: string;
  project_key?: string;
  environment_key?: string;
  repository_key?: string;
  terraform_root_key?: string;
}> {
  const c = config();
  const ctx = await readRepoContext();
  return {
    organization_key: ctx.organization?.key ?? c.get<string>('organizationId', 'demo-org'),
    business_unit_key: ctx.business_unit?.key,
    project_key: ctx.project?.key ?? c.get<string>('projectId', 'stage3-project'),
    environment_key: ctx.environment?.key,
    repository_key: ctx.repository?.key,
    terraform_root_key: ctx.terraform_root?.id,
  };
}

async function policyCatalog(): Promise<void> {
  const keys = await scopeKeysFromContext();
  const params = new URLSearchParams({ organization_key: keys.organization_key, scope_type: 'PROJECT' });
  if (keys.project_key) {
    params.set('scope_key', keys.project_key);
  }
  const resp = await apiRequest<unknown>('GET', `/v1/cli/policies/catalog?${params.toString()}`);
  logOutput('EI: policy catalog', resp);
}

async function policySelect(): Promise<void> {
  const keys = await scopeKeysFromContext();
  const params = new URLSearchParams({ organization_key: keys.organization_key, scope_type: 'PROJECT' });
  if (keys.project_key) {
    params.set('scope_key', keys.project_key);
  }
  const catalog = await apiRequest<{
    items: Array<{ policy_key: string; approved_versions: Array<{ version: string }> }>;
  }>('GET', `/v1/cli/policies/catalog?${params.toString()}`);
  const choices = (catalog.items ?? []).flatMap((item) =>
    (item.approved_versions ?? []).map((v) => ({
      label: `${item.policy_key}@${v.version}`,
      description: 'APPROVED',
      value: { policy_key: item.policy_key, version: v.version },
    }))
  );
  if (choices.length === 0) {
    void vscode.window.showWarningMessage('EI: no approved policy versions found for this organisation.');
    return;
  }
  const picked = await vscode.window.showQuickPick(choices, { placeHolder: 'Approved policy version for this session' });
  if (!picked) {
    return;
  }
  const scopeChoice = await vscode.window.showQuickPick(
    [
      { label: 'project', value: 'project' },
      { label: 'org', value: 'org' },
      { label: 'bu', value: 'business_unit' },
    ],
    { placeHolder: 'Policy selection scope' }
  );
  if (!scopeChoice) {
    return;
  }
  const field = scopeChoice.value;
  const resp = await apiRequest<unknown>('POST', '/v1/cli/context/select', {
    ...keys,
    workspace_fingerprint: await resolveFingerprint(),
    policy_selection: { [field]: { policy_key: picked.value.policy_key, version: picked.value.version } },
  });
  logOutput('EI: policy selected', resp);
  await fetchAnchors();
}

async function scanCreate(): Promise<void> {
  const keys = await scopeKeysFromContext();
  const fp = await resolveFingerprint();
  const root = workspaceRoot();
  const created = await apiRequest<{ analysis_id?: string; id?: string }>('POST', '/v1/analyses', {
    project_id: keys.project_key,
    environment_id: keys.environment_key,
    repository_id: keys.repository_key,
    analysis_mode: 'SOURCE_STATIC',
    snapshot_root: root ?? '',
    idempotency_key: fp,
  });
  const id = created.analysis_id ?? created.id;
  let runResult: unknown = null;
  if (id) {
    runResult = await apiRequest<unknown>('POST', `/v1/analyses/${id}/run`);
  }
  logOutput('EI: assessment created & run', { analysis_id: id, workspace_fingerprint: fp, created, run: runResult });
  await fetchAnchors();
}

async function scanStatus(): Promise<void> {
  const list = await apiRequest<{ items?: Array<Record<string, any>> }>('GET', '/v1/analyses');
  const choices = (list.items ?? []).map((a) => ({
    label: `${a.analysis_id} · ${a.status}`,
    description: `${a.analysis_mode ?? ''} ${a.project_id ?? ''}`,
    value: String(a.analysis_id),
  }));
  if (choices.length === 0) {
    void vscode.window.showWarningMessage('EI: no assessments found.');
    return;
  }
  const picked = await vscode.window.showQuickPick(choices, { placeHolder: 'Assessment to inspect' });
  if (!picked) {
    return;
  }
  const detail = await apiRequest<unknown>('GET', `/v1/analyses/${encodeURIComponent(picked.value)}`);
  logOutput(`EI: assessment ${picked.value}`, detail);
}

export function activate(extContext: vscode.ExtensionContext): void {
  context = extContext;
  outputChannel = vscode.window.createOutputChannel('Engineering Intelligence');
  diagnosticCollection = vscode.languages.createDiagnosticCollection('engineering-intelligence');
  removedDecoration = vscode.window.createTextEditorDecorationType({
    isWholeLine: true,
    backgroundColor: 'rgba(244, 63, 94, 0.22)',
    color: '#ffb4be',
    textDecoration: 'line-through',
    overviewRulerColor: 'rgba(244, 63, 94, 0.8)',
    overviewRulerLane: vscode.OverviewRulerLane.Right,
  });
  addedDecoration = vscode.window.createTextEditorDecorationType({ isWholeLine: false });
  ghostDecoration = vscode.window.createTextEditorDecorationType({ isWholeLine: false });
  statusBar = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 100);
  statusBar.command = 'engineeringIntelligence.refreshAnchors';
  statusBar.show();
  context.subscriptions.push(
    outputChannel,
    diagnosticCollection,
    removedDecoration,
    addedDecoration,
    ghostDecoration,
    statusBar
  );

  if (!config().get<string>('decisionsFile', '').trim()) {
    const saved = extContext.workspaceState.get<{ fingerprint: string; entries: [string, Decision][] }>(
      DECISIONS_STATE_KEY
    );
    if (saved?.fingerprint) {
      decisionFingerprint = saved.fingerprint;
      decisions = new Map(saved.entries ?? []);
    }
  }

  context.subscriptions.push(
    vscode.commands.registerCommand('engineeringIntelligence.refreshAnchors', () => fetchAnchors()),
    vscode.commands.registerCommand('engineeringIntelligence.openDecision', () =>
      showDecisionWebview(vscode.window.activeTextEditor ? anchorAt(vscode.window.activeTextEditor) : undefined)
    ),
    vscode.commands.registerCommand('engineeringIntelligence.acceptAnchor', (key?: string) =>
      acceptAnchorByKey(key ?? (vscode.window.activeTextEditor ? anchorKeyLocal(vscode.window.activeTextEditor) : ''))
    ),
    vscode.commands.registerCommand('engineeringIntelligence.rejectAnchor', (key?: string) =>
      rejectAnchorByKey(key ?? (vscode.window.activeTextEditor ? anchorKeyLocal(vscode.window.activeTextEditor) : ''))
    ),
    vscode.commands.registerCommand('engineeringIntelligence.acceptAllInFile', () => acceptAllInFile()),
    vscode.commands.registerCommand('engineeringIntelligence.rejectAllInFile', () => rejectAllInFile()),
    vscode.commands.registerCommand('engineeringIntelligence.clearDecisions', () => clearDecisions()),
    vscode.commands.registerCommand('engineeringIntelligence.bootstrapContext', () =>
      runCliCommand('context bootstrap', bootstrapContext)
    ),
    vscode.commands.registerCommand('engineeringIntelligence.contextStatus', () =>
      runCliCommand('context status', contextStatus)
    ),
    vscode.commands.registerCommand('engineeringIntelligence.doctor', () => runCliCommand('doctor', doctor)),
    vscode.commands.registerCommand('engineeringIntelligence.policyCatalog', () =>
      runCliCommand('policy catalog', policyCatalog)
    ),
    vscode.commands.registerCommand('engineeringIntelligence.policySelect', () =>
      runCliCommand('policy select', policySelect)
    ),
    vscode.commands.registerCommand('engineeringIntelligence.scanCreate', () =>
      runCliCommand('create & run assessment', scanCreate)
    ),
    vscode.commands.registerCommand('engineeringIntelligence.scanStatus', () =>
      runCliCommand('assessment status', scanStatus)
    ),
    vscode.commands.registerCommand('engineeringIntelligence.applyPreferredQuickFix', () => {
      const editor = vscode.window.activeTextEditor;
      const anchor = editor ? anchorAt(editor) : undefined;
      if (anchor) {
        return acceptAnchorByKey(anchorKey(anchor));
      }
      return undefined;
    }),
    vscode.workspace.onDidChangeTextDocument((event) => {
      if (anchors.length && event.document.uri.scheme === 'file') {
        renderDecorations();
      }
    }),
    vscode.window.onDidChangeVisibleTextEditors(() => {
      if (anchors.length) {
        renderDecorations();
      }
    }),
    vscode.workspace.onDidChangeConfiguration((event) => {
      if (event.affectsConfiguration('engineeringIntelligence')) {
        renderDecorations();
      }
    })
  );

  context.subscriptions.push(
    vscode.languages.registerCodeLensProvider({ language: 'terraform', scheme: 'file' }, {
      provideCodeLenses(document: vscode.TextDocument): vscode.CodeLens[] {
        const pending = pendingForFile(document.uri);
        const lenses: vscode.CodeLens[] = [];
        if (pending.length > 1) {
          lenses.push(
            new vscode.CodeLens(new vscode.Range(0, 0, 0, 0), {
              title: `$(checklist) EI: Accept all ${pending.length} suggestions in this file (buffer only)`,
              command: 'engineeringIntelligence.acceptAllInFile',
            }),
            new vscode.CodeLens(new vscode.Range(0, 0, 0, 0), {
              title: `$(circle-slash) EI: Reject all ${pending.length}`,
              command: 'engineeringIntelligence.rejectAllInFile',
            })
          );
        }
        for (const a of anchorsForFile(document.uri)) {
          if (decisionFor(a) !== undefined) {
            continue;
          }
          const range = new vscode.Range(Math.max(0, a.line_start - 1), 0, Math.max(0, a.line_start - 1), 0);
          const key = anchorKey(a);
          lenses.push(
            new vscode.CodeLens(range, {
              title: `$(check) Accept`,
              command: 'engineeringIntelligence.acceptAnchor',
              arguments: [key],
            }),
            new vscode.CodeLens(range, {
              title: `$(x) Reject`,
              command: 'engineeringIntelligence.rejectAnchor',
              arguments: [key],
            }),
            new vscode.CodeLens(range, {
              title: `$(shield) ${a.requirement_id} · ${a.policy_scope} ${a.policy_version_id} · ${a.plan_action} — View recommendation`,
              command: 'engineeringIntelligence.openDecision',
            })
          );
        }
        return lenses;
      },
    })
  );

  context.subscriptions.push(
    vscode.languages.registerCodeActionsProvider({ language: 'terraform', scheme: 'file' }, {
      provideCodeActions(document: vscode.TextDocument, range: vscode.Range): vscode.CodeAction[] {
        const rel = relativePath(document.uri);
        const line = range.start.line + 1;
        const matched = anchors
          .filter(
            (a) =>
              normalizePath(a.file_path) === rel &&
              decisionFor(a) === undefined &&
              line >= a.line_start &&
              line <= Math.max(a.line_end, a.line_start)
          );
        const actions: vscode.CodeAction[] = [];
        for (const a of matched) {
          const key = anchorKey(a);
          const accept = new vscode.CodeAction(
            `EI: Accept ${a.requirement_id} proposed change (${a.option_id}) — editor buffer only`,
            vscode.CodeActionKind.QuickFix
          );
          accept.isPreferred = a.is_preferred;
          accept.diagnostics = diagnosticCollection.get(document.uri)?.filter((d) => d.code === a.requirement_id);
          accept.command = { command: 'engineeringIntelligence.acceptAnchor', title: 'Accept', arguments: [key] };
          actions.push(accept);

          const reject = new vscode.CodeAction(
            `EI: Reject ${a.requirement_id}`,
            vscode.CodeActionKind.QuickFix
          );
          reject.command = { command: 'engineeringIntelligence.rejectAnchor', title: 'Reject', arguments: [key] };
          actions.push(reject);
        }
        const pending = pendingForFile(document.uri);
        if (pending.length > 1) {
          const all = new vscode.CodeAction(
            `EI: Accept all ${pending.length} suggestions in this file — editor buffer only`,
            vscode.CodeActionKind.QuickFix
          );
          all.command = { command: 'engineeringIntelligence.acceptAllInFile', title: 'Accept all' };
          actions.push(all);
        }
        return actions;
      },
    }, { providedCodeActionKinds: [vscode.CodeActionKind.QuickFix] })
  );

  inlayProvider = vscode.languages.registerInlayHintsProvider({ language: 'terraform', scheme: 'file' }, {
    provideInlayHints(document: vscode.TextDocument, range: vscode.Range): vscode.InlayHint[] {
      if (!config().get<boolean>('showGhostText', true) || config().get<boolean>('inlineDiff.enabled', true)) {
        return [];
      }
      const rel = relativePath(document.uri);
      return anchors
        .filter(
          (a) =>
            normalizePath(a.file_path) === rel &&
            decisionFor(a) === undefined &&
            a.line_start - 1 >= range.start.line &&
            a.line_start - 1 <= range.end.line
        )
        .map((a) => {
          const proposed = proposedLines(a.unified_diff);
          const hint = new vscode.InlayHint(
            new vscode.Position(a.line_start - 1, document.lineAt(a.line_start - 1).text.length),
            `// EI ${a.requirement_id}: ${proposed.join(' ')}`,
            vscode.InlayHintKind.Parameter
          );
          hint.tooltip = 'Proposed replacement (advisory; edits editor buffer only on Accept)';
          hint.paddingLeft = true;
          return hint;
        });
    },
  });
  context.subscriptions.push(inlayProvider);

  void fetchAnchors();
}

function anchorKeyLocal(editor: vscode.TextEditor): string {
  const a = anchorAt(editor);
  return a ? anchorKey(a) : '';
}

export function deactivate(): void {
  diagnosticCollection?.dispose();
  removedDecoration?.dispose();
  addedDecoration?.dispose();
  ghostDecoration?.dispose();
  inlayProvider?.dispose();
}
