"""Independent verification of material AI claims against scoped evidence (§20.3.4, ADR-051)."""

from __future__ import annotations

import re
from datetime import UTC, timedelta

from sqlalchemy.orm import Session

from app.db.models.ai import AIClaimRecord
from app.shared.contracts.ai import (
    ClaimVerificationRecord,
    ReasoningResult,
    VerificationStatus,
)
from app.shared.contracts.infrastructure import InfrastructureSnapshot
from app.shared.contracts.policy import Outcome, PolicyEvaluation
from app.shared.errors import UnsupportedClaimError
from app.shared.evidence.claim_guard import AnalysisMode, assert_claim_allowed

MAX_EVIDENCE_AGE = timedelta(days=7)
_RESOURCE_TOKEN = re.compile(r"\b(?:data\.)?aws_[a-z0-9_]+\.[A-Za-z0-9_-]+\b")
_UNSUPPORTED_STATIC_PHRASES = (
    "is secure",
    "is reachable",
    "is fully compliant",
    "is private",
    "is safe",
)


def _claim_scope(claim_text: str) -> str:
    """Classify a claim into live-existence, full-compliance or static-outcome scope.

    Purpose: Keyword classifier that maps free-text AI claim language to one of the
             claim-envelope scopes checked by assert_claim_allowed (live resource
             existence, full compliance or static rule outcomes).
    Use case: An AI observation saying 'the database is reachable from the internet' is
              classified as live_resource_existence and rejected for a SOURCE_STATIC
              analysis.
    Tables: none (pure helper)
    """
    text = claim_text.lower()
    if "reachable" in text or "live" in text or "deployed" in text:
        return "live_resource_existence"
    if "fully compliant" in text or "is secure" in text or "is safe" in text:
        return "full_compliance"
    return "static_rule_outcomes"


def verify_claims(
    db: Session,
    *,
    result: ReasoningResult,
    snapshot: InfrastructureSnapshot,
    evaluations: list[PolicyEvaluation],
) -> list[ClaimVerificationRecord]:
    """Verify each AI claim against scoped evidence and persist the verdict.

    Purpose: Independently checks every claim's evidence IDs against the analysis evidence
             index, rejects stale or out-of-scope evidence, enforces the claim envelope
             for the analysis mode, detects contradictions with FAIL evaluations, and
             inserts one ai_claims row per claim.
    Use case: An AI claim that aws_db_instance.main 'is secure' gets verification_status
              CONTRADICTED because ORG-NET-01 failed on that resource; the console AI
              claims panel shows the reasons.
    Tables: ai_claims
    """
    evidence_index = {ev.evidence_id: ev for ev in snapshot.evidence}
    resource_addresses = {r.terraform_address for r in snapshot.resources}
    failed_resources = {
        e.subject_id for e in evaluations if e.outcome == Outcome.FAIL and e.subject_id
    }
    now = snapshot.metadata.captured_at
    verified: list[ClaimVerificationRecord] = []
    for claim in result.claims:
        reasons: list[str] = []
        status = VerificationStatus.SUPPORTED
        refs = claim.evidence_refs
        if not refs:
            status, reasons = VerificationStatus.UNSUPPORTED, ["No evidence references supplied"]
        else:
            valid = [r for r in refs if r in evidence_index]
            if len(valid) < len(refs):
                reasons.append("One or more evidence IDs do not exist in this analysis")
                status = (
                    VerificationStatus.PARTIALLY_SUPPORTED
                    if valid
                    else VerificationStatus.UNSUPPORTED
                )
            if not valid:
                reasons.append("Evidence scope check failed")
            for ref in valid:
                ev = evidence_index[ref]
                if ev.subject_resource and ev.subject_resource not in resource_addresses:
                    reasons.append(f"Evidence {ref} subject outside analysis scope")
                    status = VerificationStatus.UNSUPPORTED
                captured_at = ev.captured_at
                if captured_at.tzinfo is None:
                    captured_at = captured_at.replace(tzinfo=UTC)
                if now - captured_at > MAX_EVIDENCE_AGE:
                    reasons.append(f"Evidence {ref} is stale for current-state claims")
                    status = VerificationStatus.NEEDS_REVIEW
                tokens = set(_RESOURCE_TOKEN.findall(claim.text))
                if tokens and not (tokens & {ev.subject_resource or ""}):
                    # Partial support when some resources are evidenced but others are not.
                    reasons.append(
                        f"Evidence {ref} does not refer to the resource named in the claim"
                    )
                    if status == VerificationStatus.SUPPORTED:
                        status = VerificationStatus.PARTIALLY_SUPPORTED
        lower = claim.text.lower()
        try:
            assert_claim_allowed(snapshot.metadata.analysis_mode, _claim_scope(claim.text))
        except UnsupportedClaimError:
            reasons.append("Claim exceeds analysis mode and claim envelope")
            status = VerificationStatus.UNSUPPORTED
        if snapshot.metadata.analysis_mode != AnalysisMode.LIVE_CLOUD and any(
            phrase in lower for phrase in _UNSUPPORTED_STATIC_PHRASES
        ):
            reasons.append("Unsupported broad safety assertion from static configuration")
            status = VerificationStatus.UNSUPPORTED
        claim_tokens = set(_RESOURCE_TOKEN.findall(claim.text))
        if claim_tokens & failed_resources and any(
            p in lower for p in ("pass", "secure", "compliant", "safe")
        ):
            reasons.append("Claim contradicts a FAIL policy evaluation on the same resource")
            status = VerificationStatus.CONTRADICTED
        record = ClaimVerificationRecord(
            claim_text=claim.text, status=status, reasons=reasons, evidence_refs=refs
        )
        verified.append(record)
        db.add(
            AIClaimRecord(
                task_run_id=result.task_run_id,
                analysis_id=result.analysis_id,
                claim_text=claim.text,
                evidence_refs=refs,
                verification_status=status.value,
                reasons=reasons,
            )
        )
    db.flush()
    return verified
