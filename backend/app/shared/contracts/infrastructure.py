"""Infrastructure Intelligence output contracts (§4.2, §5.1, §20.2.2)."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Any

from pydantic import Field

from app.shared.evidence.claim_guard import AnalysisMode
from app.shared.versioning import CONTRACT_SCHEMA_VERSION, VersionedModel


def utcnow() -> datetime:
    """Return the current UTC timestamp for contract defaults.

    Purpose: Shared default factory for contract timestamps such as captured_at and
             observed_at.
    Use case: An Evidence record created without an explicit captured_at gets a
              timezone-aware UTC timestamp.
    Tables: none (pure helper)
    """
    return datetime.now(UTC)


class ValueStatus(str, Enum):
    DECLARED = "DECLARED"
    DEFAULTED = "DEFAULTED"
    INFERRED = "INFERRED"
    OBSERVED = "OBSERVED"
    UNKNOWN = "UNKNOWN"
    SENSITIVE = "SENSITIVE"


class EvidenceClass(str, Enum):
    TERRAFORM_DECLARED = "TERRAFORM_DECLARED"
    PLAN_DERIVED = "PLAN_DERIVED"
    AWS_OBSERVED = "AWS_OBSERVED"
    UNKNOWN = "UNKNOWN"


class RelationshipType(str, Enum):
    REFERENCES = "REFERENCES"
    DEPENDS_ON = "DEPENDS_ON"
    CONTAINS = "CONTAINS"
    ATTACHED_TO = "ATTACHED_TO"
    ALLOWS_TRAFFIC_TO = "ALLOWS_TRAFFIC_TO"
    MAY_ROUTE_TO = "MAY_ROUTE_TO"
    ASSUMES_ROLE = "ASSUMES_ROLE"
    GRANTS_IAM = "GRANTS_IAM"
    CRYPTO_ASSOCIATION = "CRYPTO_ASSOCIATION"
    SERVES = "SERVES"


class EdgeStatus(str, Enum):
    DECLARED = "DECLARED"
    RESOLVED = "RESOLVED"
    OBSERVED = "OBSERVED"
    INFERRED = "INFERRED"
    EVALUATED = "EVALUATED"


class CoverageStatus(str, Enum):
    ASSESSED = "ASSESSED"
    NOT_ASSESSED = "NOT_ASSESSED"
    UNSUPPORTED = "UNSUPPORTED"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    STALE = "STALE"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    UNKNOWN = "UNKNOWN"


class AnalysisStatus(str, Enum):
    CREATED = "CREATED"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    PARTIAL = "PARTIAL"
    COMPLETED_WITH_WARNINGS = "COMPLETED_WITH_WARNINGS"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class StageStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    WAITING = "WAITING"
    RETRYING = "RETRYING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"
    CANCELLED = "CANCELLED"


class RetryOutcome(str, Enum):
    RETRYABLE = "RETRYABLE"
    NON_RETRYABLE = "NON_RETRYABLE"
    EXHAUSTED = "EXHAUSTED"


class AnalysisMetadata(VersionedModel):
    analysis_id: str
    organization_id: str
    project_id: str
    environment_id: str | None = None
    repository_id: str | None = None
    commit_sha: str | None = None
    root_module: str | None = None
    workspace: str | None = None
    analysis_mode: AnalysisMode
    captured_at: datetime = Field(default_factory=utcnow)
    tool_versions: dict[str, str] = Field(default_factory=dict)


class ClaimEnvelope(VersionedModel):
    analysis_mode: AnalysisMode
    scope: dict[str, Any] = Field(default_factory=dict)
    evidence_timestamp: datetime = Field(default_factory=utcnow)
    coverage: dict[str, CoverageStatus] = Field(default_factory=dict)
    limitations: list[str] = Field(default_factory=list)
    versions: dict[str, str] = Field(default_factory=dict)


class ResourceAttribute(VersionedModel):
    attribute_path: str
    value: Any = None
    value_status: ValueStatus
    expression: str | None = None
    provenance: str | None = None
    sensitivity: str = "public"


class Resource(VersionedModel):
    resource_id: str
    terraform_address: str
    resource_type: str
    provider_source: str | None = None
    provider_alias: str | None = None
    module_path: str = "root"
    source_file: str | None = None
    source_line_range: list[int] | None = None
    account_id: str | None = None
    region: str | None = None
    physical_id: str | None = None
    classification: str = "resource"
    attributes: dict[str, ResourceAttribute] = Field(default_factory=dict)

    def attr_value(self, path: str) -> Any:
        """Return a resource attribute's value only when not UNKNOWN.

        Purpose: Convenience accessor that masks unknown or missing attributes as None so
                 callers never treat an unresolved value as real.
        Use case: Scanner code checks attr_value('cidr_block') and skips candidates when
                  the true value is unresolved.
        Tables: none (pure helper)
        """
        attr = self.attributes.get(path)
        return attr.value if attr and attr.value_status != ValueStatus.UNKNOWN else None

    def attr_status(self, path: str) -> ValueStatus:
        """Return the ValueStatus for an attribute path.

        Purpose: Returns the stored value_status or ValueStatus.UNKNOWN when the attribute
                 is absent.
        Use case: Evaluators use attr_status to distinguish INFERRED references from
                  literal values.
        Tables: none (pure helper)
        """
        attr = self.attributes.get(path)
        return attr.value_status if attr else ValueStatus.UNKNOWN


class Relationship(VersionedModel):
    edge_id: str
    source_id: str
    target_id: str
    relationship_type: RelationshipType
    direction: str = "FORWARD"
    derivation_method: str
    status: EdgeStatus = EdgeStatus.DECLARED
    evidence_refs: list[str] = Field(default_factory=list)
    confidence: str = "HIGH"
    limitations: list[str] = Field(default_factory=list)


class Evidence(VersionedModel):
    evidence_id: str
    source_type: str
    source_locator: str
    subject_resource: str | None = None
    captured_at: datetime = Field(default_factory=utcnow)
    observed_at: datetime | None = None
    digest: str
    classification: EvidenceClass = EvidenceClass.TERRAFORM_DECLARED
    redaction_state: str = "NONE"
    provenance: str = "infrastructure_intelligence"
    content: str | None = None


class Finding(VersionedModel):
    finding_id: str
    occurrence_id: str
    fingerprint: str
    rule_id: str
    rule_version: str
    category: str
    severity: str
    affected_resources: list[str] = Field(default_factory=list)
    source_location: str | None = None
    description: str
    evidence_refs: list[str] = Field(default_factory=list)
    lifecycle_status: str = "NEW"


class Coverage(VersionedModel):
    scope: str
    capability: str
    status: CoverageStatus
    reason: str | None = None
    attempted_at: datetime = Field(default_factory=utcnow)
    source_or_permission_limitation: str | None = None


class ValidationReport(VersionedModel):
    parse_errors: list[str] = Field(default_factory=list)
    unsupported_syntax: list[str] = Field(default_factory=list)
    unsupported_resource_types: list[str] = Field(default_factory=list)
    unresolved_dependencies: list[str] = Field(default_factory=list)
    plan_errors: list[str] = Field(default_factory=list)
    scanner_failures: list[str] = Field(default_factory=list)
    partial_result_reasons: list[str] = Field(default_factory=list)


class InfrastructureSnapshot(VersionedModel):
    metadata: AnalysisMetadata
    claim_envelope: ClaimEnvelope
    resources: list[Resource] = Field(default_factory=list)
    relationships: list[Relationship] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    coverage: list[Coverage] = Field(default_factory=list)
    validation_report: ValidationReport = Field(default_factory=ValidationReport)


DEFAULT_SCHEMA_VERSION = CONTRACT_SCHEMA_VERSION
