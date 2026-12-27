"""Runtime configuration from environment; no secrets are logged."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    database_url: str = field(
        default_factory=lambda: os.getenv("DATABASE_URL", "sqlite:///./engineering_intelligence.db")
    )
    env: str = field(default_factory=lambda: os.getenv("ENV", "local"))
    log_level: str = field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO").upper())

    # AI gateway (single provider in first version, §7.3)
    llm_provider: str = field(
        default_factory=lambda: os.getenv("LLM_PROVIDER", "deterministic_mock")
    )
    llm_base_url: str = field(default_factory=lambda: os.getenv("LLM_BASE_URL", ""))
    llm_api_key: str = field(default_factory=lambda: os.getenv("LLM_API_KEY", ""))
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", "mock-1"))
    # Task-based model routing overrides (§7.1): JSON mapping AITask name ->
    # {"model", "max_tokens", "timeout_seconds", "max_cost_usd"}.
    llm_task_model_profiles: str = field(
        default_factory=lambda: os.getenv("LLM_TASK_MODEL_PROFILES", "{}")
    )
    llm_timeout_seconds: float = field(
        default_factory=lambda: float(os.getenv("LLM_TIMEOUT_SECONDS", "20"))
    )
    llm_max_tokens: int = field(default_factory=lambda: int(os.getenv("LLM_MAX_TOKENS", "3000")))
    llm_max_cost_usd: float = field(
        default_factory=lambda: float(os.getenv("LLM_MAX_COST_USD", "0.5"))
    )

    # Safe intake + worker limits (§20.2.4)
    max_archive_bytes: int = field(
        default_factory=lambda: int(os.getenv("MAX_ARCHIVE_BYTES", str(50 * 1024 * 1024)))
    )
    max_file_bytes: int = field(
        default_factory=lambda: int(os.getenv("MAX_FILE_BYTES", str(5 * 1024 * 1024)))
    )
    max_files: int = field(default_factory=lambda: int(os.getenv("MAX_FILES", "2000")))
    max_path_depth: int = field(default_factory=lambda: int(os.getenv("MAX_PATH_DEPTH", "12")))
    max_context_tokens: int = field(
        default_factory=lambda: int(os.getenv("MAX_CONTEXT_TOKENS", "6000"))
    )
    max_stage_attempts: int = field(
        default_factory=lambda: int(os.getenv("MAX_STAGE_ATTEMPTS", "3"))
    )
    org_worker_quota: int = field(default_factory=lambda: int(os.getenv("ORG_WORKER_QUOTA", "4")))
    terraform_runner: str = field(default_factory=lambda: os.getenv("TERRAFORM_RUNNER", "none"))
    terraform_image: str = field(
        default_factory=lambda: os.getenv("TERRAFORM_IMAGE", "hashicorp/terraform:1.9.8")
    )
    terraform_timeout_seconds: int = field(
        default_factory=lambda: int(os.getenv("TERRAFORM_TIMEOUT_SECONDS", "120"))
    )

    # Runtime profile and public/IDE boundary (Phase A-D expansion)
    runtime_profile: str = field(default_factory=lambda: os.getenv("RUNTIME_PROFILE", "local"))
    auth_mode: str = field(default_factory=lambda: os.getenv("AUTH_MODE", "trusted_headers"))
    jwt_secret: str = field(default_factory=lambda: os.getenv("JWT_SECRET", ""))
    jwt_issuer: str = field(default_factory=lambda: os.getenv("JWT_ISSUER", ""))
    jwt_audience: str = field(default_factory=lambda: os.getenv("JWT_AUDIENCE", ""))
    api_keys: str = field(default_factory=lambda: os.getenv("API_KEYS", "{}"))
    cors_origins: str = field(
        default_factory=lambda: os.getenv("CORS_ORIGINS", "http://localhost:4200")
    )
    rate_limit_per_minute: int = field(
        default_factory=lambda: int(os.getenv("RATE_LIMIT_PER_MINUTE", "600"))
    )
    max_request_bytes: int = field(
        default_factory=lambda: int(os.getenv("MAX_REQUEST_BYTES", str(20 * 1024 * 1024)))
    )
    artifact_backend: str = field(default_factory=lambda: os.getenv("ARTIFACT_BACKEND", "local"))
    artifact_root: str = field(default_factory=lambda: os.getenv("ARTIFACT_ROOT", "./artifacts"))
    graph_backend: str = field(default_factory=lambda: os.getenv("GRAPH_BACKEND", "relational"))
    neo4j_uri: str = field(default_factory=lambda: os.getenv("NEO4J_URI", ""))
    neo4j_user: str = field(default_factory=lambda: os.getenv("NEO4J_USER", "neo4j"))
    neo4j_password: str = field(default_factory=lambda: os.getenv("NEO4J_PASSWORD", ""))
    apply_enabled: bool = field(
        default_factory=lambda: os.getenv("APPLY_ENABLED", "false").lower() == "true"
    )
    ui_enabled: bool = field(
        default_factory=lambda: os.getenv("UI_ENABLED", "false").lower() == "true"
    )
    ui_dist: str = field(default_factory=lambda: os.getenv("UI_DIST", "../ui/dist/console/browser"))
    worker_lease_seconds: int = field(
        default_factory=lambda: int(os.getenv("WORKER_LEASE_SECONDS", "120"))
    )
    worker_enabled: bool = field(
        default_factory=lambda: os.getenv("WORKER_ENABLED", "false").lower() == "true"
    )
    worker_id: str = field(default_factory=lambda: os.getenv("WORKER_ID", "worker-local"))
    langgraph_enabled: bool = field(
        default_factory=lambda: os.getenv("LANGGRAPH_ENABLED", "false").lower() == "true"
    )
    service_role: str = field(default_factory=lambda: os.getenv("SERVICE_ROLE", "all"))

    # Enterprise CLI + scoped RBAC (additive, backward compatible defaults)
    enterprise_rbac_enabled: bool = field(
        default_factory=lambda: os.getenv("ENTERPRISE_RBAC_ENABLED", "false").lower() == "true"
    )
    interactive_context_required: bool = field(
        default_factory=lambda: os.getenv("INTERACTIVE_CONTEXT_REQUIRED", "false").lower() == "true"
    )
    cli_session_ttl_minutes: int = field(
        default_factory=lambda: int(os.getenv("CLI_SESSION_TTL_MINUTES", "720"))
    )
    cli_bootstrap_rate_limit_per_minute: int = field(
        default_factory=lambda: int(os.getenv("CLI_BOOTSTRAP_RATE_LIMIT_PER_MINUTE", "20"))
    )
    allow_unverified_email_bootstrap: bool = field(
        default_factory=lambda: (
            os.getenv("ALLOW_UNVERIFIED_EMAIL_BOOTSTRAP", "false").lower() == "true"
        )
    )

    # Policy document storage (PDF/DOCX only; private S3 bucket in AWS deployments)
    document_storage_backend: str = field(
        default_factory=lambda: os.getenv("DOCUMENT_STORAGE_BACKEND", "local").lower()
    )
    policy_docs_bucket: str = field(default_factory=lambda: os.getenv("POLICY_DOCS_BUCKET", ""))
    s3_region: str = field(default_factory=lambda: os.getenv("S3_REGION", "us-east-1"))
    s3_endpoint_url: str = field(default_factory=lambda: os.getenv("S3_ENDPOINT_URL", ""))
    max_policy_doc_bytes: int = field(
        default_factory=lambda: int(os.getenv("MAX_POLICY_DOC_BYTES", str(10 * 1024 * 1024)))
    )
    presigned_url_ttl_seconds: int = field(
        default_factory=lambda: int(os.getenv("PRESIGNED_URL_TTL_SECONDS", "900"))
    )


settings = Settings()
