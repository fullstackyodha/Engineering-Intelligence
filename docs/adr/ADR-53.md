# ADR-53: Finding severity, risk priority, confidence and assessment coverage remain separate, versioned outputs

Status: Accepted

## Context
Severity, confidence and coverage answer different questions and collapse badly into one opaque score.
Design §20.3.6 requires visible severity, exposure, exploitability, asset criticality, business impact, compensating controls, confidence and coverage.
Numerical weights should not be introduced before a reviewed calibration dataset exists.

## Decision
Output separate, versioned fields for severity (impact if true), exposure, exploitability, asset criticality, business impact, compensating controls, confidence and coverage.
Use a transparent decision table to produce a priority band (CRITICAL, HIGH, MEDIUM, LOW, INFO) with the factors that drove it.
Keep confidence and coverage distinct so low evidence confidence neither lowers severity nor turns a risk into a pass.

## Consequences
Prioritization decisions are explainable and testable on a golden dataset.
Version changes to the decision table are regression-tested against the same fixtures.
Coverage and confidence gaps remain visible alongside high-severity findings.
