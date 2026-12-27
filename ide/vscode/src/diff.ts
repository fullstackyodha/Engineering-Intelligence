/** Pure, VS Code-independent helpers for inline red/green anchor review. */

export interface Anchor {
  schema_version: string;
  analysis_id: string;
  organization_id: string;
  business_unit_id?: string | null;
  project_id: string;
  environment_id?: string | null;
  repository_id?: string | null;
  commit_sha?: string | null;
  workspace_fingerprint?: string | null;
  file_path: string;
  line_start: number;
  line_end: number;
  tf_address: string;
  requirement_id: string;
  policy_version_id?: string | null;
  policy_scope: string;
  finding_id?: string | null;
  option_id: string;
  preferred_option_id?: string | null;
  is_preferred: boolean;
  before_text: string;
  after_text: string;
  unified_diff: string;
  summary: string;
  plan_action: string;
  destructive: boolean;
  validation_status: string;
  evidence_refs: string[];
  assumptions: string[];
  ai_assumptions: string[];
  evidence_gaps: string[];
  reviewer_questions: string[];
}

export type Decision = 'accepted' | 'rejected';

export interface LineRange {
  /** 1-based inclusive start line. */
  startLine1: number;
  /** 1-based inclusive end line. */
  endLine1: number;
}

export interface PlannedEdit extends LineRange {
  anchor: Anchor;
  key: string;
  replacementLines: string[];
}

export interface SkippedEdit {
  anchor: Anchor;
  key: string;
  reason: string;
}

export interface EditPlan {
  /** Sorted descending by startLine1 so edits can be applied in one WorkspaceEdit. */
  edits: PlannedEdit[];
  skipped: SkippedEdit[];
}

export interface InlineDiff {
  /** 0-based offsets into beforeLines that should be shown in red. */
  redOffsets: number[];
  /** Proposed lines that should be shown in green. */
  greenLines: string[];
  /** 0-based offset into beforeLines after which green lines should render. */
  greenAfterOffset: number;
}

export function normalizePath(filePath: string): string {
  return filePath.replace(/\\/g, '/').replace(/^\/+/, '');
}

export function anchorKey(anchor: Anchor): string {
  return [
    normalizePath(anchor.file_path),
    anchor.line_start,
    anchor.line_end,
    anchor.option_id,
    anchor.requirement_id,
  ].join(':');
}

/** Split patch text into lines without a trailing empty element for a final newline. */
export function splitLines(text: string): string[] {
  if (!text) {
    return [];
  }
  const lines = text.replace(/\r\n/g, '\n').replace(/\r/g, '\n').split('\n');
  if (lines.length > 1 && lines[lines.length - 1] === '') {
    lines.pop();
  }
  return lines;
}

export function documentLines(text: string): string[] {
  return text.replace(/\r\n/g, '\n').replace(/\r/g, '\n').split('\n');
}

/** Extract proposed replacement lines from a unified diff anchor. */
export function proposedLines(unifiedDiff: string): string[] {
  return unifiedDiff
    .split(/\r?\n/)
    .filter((line) => line.startsWith('+') && !line.startsWith('+++'))
    .map((line) => line.slice(1));
}

/** Extract removed (current) lines from a unified diff anchor. */
export function removedLines(unifiedDiff: string): string[] {
  return unifiedDiff
    .split(/\r?\n/)
    .filter((line) => line.startsWith('-') && !line.startsWith('---'))
    .map((line) => line.slice(1));
}

export function beforeLines(anchor: Anchor): string[] {
  return anchor.before_text ? splitLines(anchor.before_text) : removedLines(anchor.unified_diff);
}

export function afterLines(anchor: Anchor): string[] {
  return anchor.after_text ? splitLines(anchor.after_text) : proposedLines(anchor.unified_diff);
}

/** Normalize line endings and trailing spaces only; leading indentation is significant. */
export function normalizeLine(line: string): string {
  return line.replace(/\r$/, '').replace(/[ \t]+$/, '');
}

/**
 * Find the exact original block described by anchor.before_text in the current buffer.
 * Accepts line shifts caused by earlier accepted anchors; returns undefined if stale.
 */
export function locateBlock(anchor: Anchor, lines: string[]): LineRange | undefined {
  const before = beforeLines(anchor);
  if (before.length === 0) {
    const start = Math.max(1, anchor.line_start);
    const end = Math.max(start, anchor.line_end);
    return end <= lines.length ? { startLine1: start, endLine1: end } : undefined;
  }

  const window = 200;
  const lo = Math.max(0, anchor.line_start - 1 - window);
  const hi = Math.min(lines.length - before.length, anchor.line_start - 1 + window);
  let best: { range: LineRange; score: number } | undefined;
  for (let i = lo; i <= hi; i++) {
    let matches = true;
    for (let j = 0; j < before.length; j++) {
      if (normalizeLine(lines[i + j]) !== normalizeLine(before[j])) {
        matches = false;
        break;
      }
    }
    if (!matches) {
      continue;
    }
    const startLine1 = i + 1;
    const endLine1 = i + before.length;
    const containsAnchor = anchor.line_start >= startLine1 && anchor.line_start <= endLine1;
    const score = (containsAnchor ? 0 : 100000) + Math.abs(startLine1 - anchor.line_start);
    if (!best || score < best.score) {
      best = { range: { startLine1, endLine1 }, score };
    }
  }
  return best?.range;
}

/** Compute an LCS line diff between the original and proposed block. */
export function lineDiff(
  before: string[],
  after: string[]
): { removed: number[]; added: Array<{ afterIndex: number; text: string }> } {
  const n = before.length;
  const m = after.length;
  const dp: number[][] = Array.from({ length: n + 1 }, () => new Array<number>(m + 1).fill(0));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      dp[i][j] =
        normalizeLine(before[i]) === normalizeLine(after[j])
          ? dp[i + 1][j + 1] + 1
          : Math.max(dp[i + 1][j], dp[i][j + 1]);
    }
  }
  const keptBefore = new Set<number>();
  const keptAfter = new Set<number>();
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (normalizeLine(before[i]) === normalizeLine(after[j])) {
      keptBefore.add(i);
      keptAfter.add(j);
      i++;
      j++;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      i++;
    } else {
      j++;
    }
  }
  return {
    removed: Array.from({ length: n }, (_, k) => k).filter((k) => !keptBefore.has(k)),
    added: Array.from({ length: m }, (_, k) => k)
      .filter((k) => !keptAfter.has(k))
      .map((k) => ({ afterIndex: k, text: after[k] })),
  };
}

/** Minimal red/green inline diff for one anchor's block. */
export function computeInlineDiff(anchor: Anchor): InlineDiff {
  const before = beforeLines(anchor);
  const after = afterLines(anchor);
  if (before.length === 0 || after.length === 0) {
    return { redOffsets: [], greenLines: after, greenAfterOffset: 0 };
  }
  const diff = lineDiff(before, after);
  return {
    redOffsets: diff.removed,
    greenLines: diff.added.map((a) => a.text),
    greenAfterOffset: diff.removed.length ? Math.max(...diff.removed) : 0,
  };
}

/**
 * Plan non-overlapping, exact-match edits for a file.
 * Skips stale anchors (buffer changed) and overlapping ranges with explicit reasons.
 */
export function planFileEdits(anchors: Anchor[], lines: string[]): EditPlan {
  const candidates = anchors
    .map((anchor) => ({ anchor, key: anchorKey(anchor), range: locateBlock(anchor, lines) }))
    .sort(
      (a, b) =>
        (a.range?.startLine1 ?? a.anchor.line_start) -
        (b.range?.startLine1 ?? b.anchor.line_start)
    );

  const occupied: LineRange[] = [];
  const edits: PlannedEdit[] = [];
  const skipped: SkippedEdit[] = [];
  for (const candidate of candidates) {
    if (!candidate.range) {
      skipped.push({
        anchor: candidate.anchor,
        key: candidate.key,
        reason: 'anchor text no longer matches buffer',
      });
      continue;
    }
    if (
      occupied.some(
        (o) =>
          candidate.range!.startLine1 <= o.endLine1 && candidate.range!.endLine1 >= o.startLine1
      )
    ) {
      skipped.push({
        anchor: candidate.anchor,
        key: candidate.key,
        reason: 'overlaps another suggestion',
      });
      continue;
    }
    const replacementLines = afterLines(candidate.anchor);
    if (replacementLines.length === 0) {
      skipped.push({ anchor: candidate.anchor, key: candidate.key, reason: 'empty replacement' });
      continue;
    }
    occupied.push(candidate.range);
    edits.push({
      anchor: candidate.anchor,
      key: candidate.key,
      startLine1: candidate.range.startLine1,
      endLine1: candidate.range.endLine1,
      replacementLines,
    });
  }
  edits.sort((a, b) => b.startLine1 - a.startLine1);
  return { edits, skipped };
}

export interface DecisionsFile {
  version: number;
  fingerprint: string;
  entries: Record<string, Decision>;
}

/** Parse the shared .ei/review-decisions.json written by the ei CLI. */
export function parseDecisionsFile(text: string, fingerprint: string): Map<string, Decision> | undefined {
  try {
    const data = JSON.parse(text) as Partial<DecisionsFile>;
    if (!data || typeof data.fingerprint !== 'string' || typeof data.entries !== 'object' || !data.entries) {
      return undefined;
    }
    const entries = new Map<string, Decision>();
    if (data.fingerprint !== fingerprint) {
      return entries;
    }
    for (const [key, value] of Object.entries(data.entries)) {
      if (value === 'accepted' || value === 'rejected') {
        entries.set(key, value);
      }
    }
    return entries;
  } catch {
    return undefined;
  }
}

/** Serialize decisions in the exact format consumed by the ei CLI. */
export function serializeDecisionsFile(fingerprint: string, decisions: Map<string, Decision>): string {
  const entries: Record<string, Decision> = {};
  for (const key of [...decisions.keys()].sort()) {
    const value = decisions.get(key);
    if (value) {
      entries[key] = value;
    }
  }
  return JSON.stringify({ version: 1, fingerprint, entries }, null, 2) + '\n';
}

/** Check whether cached .ei/anchors.json belongs to the current workspace fingerprint. */
export function cachedAnchorsMatchFingerprint(data: { anchors?: Anchor[] }, fingerprint: string): boolean {
  const anchors = data?.anchors;
  if (!Array.isArray(anchors) || anchors.length === 0) {
    return false;
  }
  if (!fingerprint) {
    return true;
  }
  return anchors.every((a) => !a.workspace_fingerprint || a.workspace_fingerprint === fingerprint);
}
