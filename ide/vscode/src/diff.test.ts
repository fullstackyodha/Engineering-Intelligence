import test from 'node:test';
import assert from 'node:assert/strict';
import {
  Anchor,
  afterLines,
  anchorKey,
  beforeLines,
  cachedAnchorsMatchFingerprint,
  computeInlineDiff,
  documentLines,
  locateBlock,
  parseDecisionsFile,
  planFileEdits,
  proposedLines,
  removedLines,
  serializeDecisionsFile,
} from './diff';

function makeAnchor(overrides: Partial<Anchor> = {}): Anchor {
  return {
    schema_version: '1.3',
    analysis_id: 'analysis-1',
    organization_id: 'demo-org',
    project_id: 'stage3-project',
    file_path: 'rds.tf',
    line_start: 46,
    line_end: 46,
    tf_address: 'aws_security_group_rule.db_ingress_bad',
    requirement_id: 'ORG-NET-01',
    policy_version_id: 'ORG-BASELINE-v1.0',
    policy_scope: 'ORG',
    option_id: 'opt:a4756962948f',
    is_preferred: true,
    before_text: [
      'resource "aws_security_group_rule" "db_ingress_bad" {',
      '  type              = "ingress"',
      '  description       = "BAD: Postgres open to internet"',
      '  from_port         = 5432',
      '  to_port           = 5432',
      '  protocol          = "tcp"',
      '  cidr_blocks       = ["0.0.0.0/0"]',
      '  security_group_id = aws_security_group.db.id',
      '}',
    ].join('\n'),
    after_text: [
      'resource "aws_security_group_rule" "db_ingress_bad" {',
      '  type              = "ingress"',
      '  description       = "BAD: Postgres open to internet"',
      '  from_port         = 5432',
      '  to_port           = 5432',
      '  protocol          = "tcp"',
      '  security_group_id = aws_security_group.db.id',
      '  source_security_group_id = aws_security_group.ecs_tasks.id',
      '}',
    ].join('\n'),
    unified_diff: [
      '--- a/rds.tf',
      '+++ b/rds.tf',
      '@@ -43,8 +43,8 @@',
      '   from_port         = 5432',
      '   to_port           = 5432',
      '   protocol          = "tcp"',
      '-  cidr_blocks       = ["0.0.0.0/0"]',
      '   security_group_id = aws_security_group.db.id',
      '+  source_security_group_id = aws_security_group.ecs_tasks.id',
      ' }',
    ].join('\n'),
    summary: 'Replace open CIDR with ECS tasks security group',
    plan_action: 'update',
    destructive: false,
    validation_status: 'VALIDATED',
    evidence_refs: [],
    assumptions: [],
    ai_assumptions: [],
    evidence_gaps: [],
    reviewer_questions: [],
    ...overrides,
  };
}

const FILE = [
  '# Terraform',
  '',
  'resource "aws_security_group_rule" "db_ingress_bad" {',
  '  type              = "ingress"',
  '  description       = "BAD: Postgres open to internet"',
  '  from_port         = 5432',
  '  to_port           = 5432',
  '  protocol          = "tcp"',
  '  cidr_blocks       = ["0.0.0.0/0"]',
  '  security_group_id = aws_security_group.db.id',
  '}',
  '',
  'resource "aws_db_instance" "postgres" {',
  '  identifier = "postgres"',
  '}',
].join('\n');

test('diff helpers extract proposed and removed lines', () => {
  const a = makeAnchor();
  assert.deepEqual(proposedLines(a.unified_diff), ['  source_security_group_id = aws_security_group.ecs_tasks.id']);
  assert.deepEqual(removedLines(a.unified_diff), ['  cidr_blocks       = ["0.0.0.0/0"]']);
  assert.equal(beforeLines(a).length, 9);
  assert.equal(afterLines(a).length, 9);
});

test('computeInlineDiff isolates the changed red line and green suggested line', () => {
  const diff = computeInlineDiff(makeAnchor());
  assert.deepEqual(diff.redOffsets, [6]);
  assert.deepEqual(diff.greenLines, ['  source_security_group_id = aws_security_group.ecs_tasks.id']);
  assert.equal(diff.greenAfterOffset, 6);
});

test('locateBlock matches the exact before_text block and relocates after line shifts', () => {
  const a = makeAnchor({ line_start: 9, line_end: 9 });
  const lines = documentLines(FILE);
  assert.deepEqual(locateBlock(a, lines), { startLine1: 3, endLine1: 11 });

  const shifted = ['# extra 1', '# extra 2', ...lines];
  assert.deepEqual(locateBlock(a, documentLines(shifted.join('\n'))), { startLine1: 5, endLine1: 13 });

  const edited = lines.map((l) => l.replace('0.0.0.0/0', '10.0.0.0/8'));
  assert.equal(locateBlock(a, edited), undefined);
});

test('planFileEdits orders edits descending and skips stale or overlapping anchors', () => {
  const lines = documentLines(FILE);
  const first = makeAnchor({ line_start: 9, line_end: 9, option_id: 'opt:1' });
  const second = makeAnchor({
    line_start: 14,
    line_end: 14,
    option_id: 'opt:2',
    requirement_id: 'ORG-DATA-01',
    before_text: 'resource "aws_db_instance" "postgres" {\n  identifier = "postgres"\n}',
    after_text: 'resource "aws_db_instance" "postgres" {\n  identifier = "postgres"\n  encrypted = true\n}',
  });
  const overlapping = makeAnchor({ line_start: 9, line_end: 9, option_id: 'opt:3', requirement_id: 'ORG-NET-02' });
  const stale = makeAnchor({
    line_start: 20,
    line_end: 20,
    option_id: 'opt:4',
    requirement_id: 'ORG-NET-03',
    before_text: 'resource "aws_stale" "missing" {\n  value = true\n}',
    after_text: 'resource "aws_stale" "missing" {\n  value = false\n}',
  });

  const plan = planFileEdits([first, second, overlapping, stale], lines);
  assert.deepEqual(
    plan.edits.map((e) => [e.key, e.startLine1, e.endLine1]),
    [
      [anchorKey(second), 13, 15],
      [anchorKey(first), 3, 11],
    ]
  );
  assert.equal(plan.skipped.length, 2);
  assert.ok(plan.skipped.some((s) => s.reason === 'overlaps another suggestion'));
  assert.ok(plan.skipped.some((s) => s.reason === 'anchor text no longer matches buffer'));
});

test('anchorKey is stable across path separators', () => {
  const a = makeAnchor({ file_path: 'sub\\dir\\main.tf' });
  const b = makeAnchor({ file_path: 'sub/dir/main.tf' });
  assert.equal(anchorKey(a), anchorKey(b));
});

test('shared decisions file round-trips with the CLI format and fingerprint scoping', () => {
  const key = anchorKey(makeAnchor());
  const entries = new Map<string, 'accepted' | 'rejected'>([[key, 'accepted']]);
  const text = serializeDecisionsFile('fp-1', entries);
  assert.deepEqual(parseDecisionsFile(text, 'fp-1'), entries);
  assert.equal(parseDecisionsFile(text, 'fp-2')?.size, 0);
  assert.equal(parseDecisionsFile('not json', 'fp-1'), undefined);
});

test('cached anchors only match the current workspace fingerprint', () => {
  const a = makeAnchor({ workspace_fingerprint: 'fp-1' });
  assert.equal(cachedAnchorsMatchFingerprint({ anchors: [a] }, 'fp-1'), true);
  assert.equal(cachedAnchorsMatchFingerprint({ anchors: [a] }, 'fp-2'), false);
  assert.equal(cachedAnchorsMatchFingerprint({ anchors: [] }, 'fp-1'), false);
});
