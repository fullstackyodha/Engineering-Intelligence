# ADR-37: Assessments record the exact infrastructure, policy, evaluator and model versions

Status: Accepted

## Context
Results drift when tool, rule, policy, model or prompt versions are unrecorded.
Design §20.2.1, §20.3.4 and Appendix C require reproducibility metadata.
Decision packages must support audit and reproduction from fixture inputs.

## Decision
Record commit SHA, snapshot IDs, analysis mode, Terraform CLI, provider/module versions, parser, normalizer, scanner and rule bundle versions.
Record effective policy version, requirement IDs, evaluator ID/version, model version, prompt version and output schema version.
Bind every evaluation, AI reasoning result and validation step to these versions.

## Consequences
A reviewer can reproduce the same analysis from the recorded inputs and versions.
Versioned regression benchmarks detect changes in evaluator or model behavior.
Missing version metadata is a coverage limitation, not an implicit pass.
