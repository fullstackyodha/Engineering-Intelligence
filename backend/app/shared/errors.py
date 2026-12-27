"""Domain errors mapped to RFC 9457 problem details."""

from __future__ import annotations


class DomainError(Exception):
    code: str = "DOMAIN_ERROR"
    status_code: int = 400

    error_code: str | None = None
    details: dict[str, object] | None = None

    def __init__(self, detail: str, *, code: str | None = None, status_code: int | None = None):
        """Initialise a domain error with detail, code and HTTP status.

        Purpose: Stores the human detail message and optional code/status overrides so
                 every domain exception renders uniformly through the FastAPI error
                 handler.
        Use case: Raising ConflictError('Unresolved mandatory policy conflict') produces a
                  409 problem response with code CONFLICT.
        Tables: none (pure helper)
        """
        super().__init__(detail)
        self.detail = detail
        if code:
            self.code = code
        if status_code:
            self.status_code = status_code

    def to_problem(self) -> dict[str, object]:
        """Render the error as an RFC 7807 problem payload.

        Purpose: Builds the application/problem+json body with type URN, title, status,
                 detail, optional error_code and extra fields.
        Use case: A CLI_CONTEXT_REQUIRED 409 includes next_action and other guidance
                  fields for the interactive CLI setup flow.
        Tables: none (pure helper)
        """
        payload = {
            "type": f"urn:ei:error:{self.code.lower().replace('_', '-')}",
            "title": self.code.replace("_", " ").title(),
            "status": self.status_code,
            "detail": self.detail,
        }
        error_code = getattr(self, "error_code", None)
        if error_code:
            payload["error_code"] = error_code
        details = getattr(self, "details", None)
        if details:
            payload.update(details if isinstance(details, dict) else {"details": details})
        return payload


class UnauthorizedError(DomainError):
    code, status_code = "TENANT_SCOPE_VIOLATION", 403


class NotFoundError(DomainError):
    code, status_code = "NOT_FOUND", 404


class ConflictError(DomainError):
    code, status_code = "CONFLICT", 409


class ContractVersionError(DomainError):
    code, status_code = "CONTRACT_VERSION_MISMATCH", 422


class UnsupportedClaimError(DomainError):
    code, status_code = "UNSUPPORTED_CLAIM", 422


class InvalidRuleError(DomainError):
    code, status_code = "INVALID_POLICY_RULE", 422


class ProviderError(DomainError):
    code, status_code = "PROVIDER_UNAVAILABLE", 503


class InvalidInputError(DomainError):
    code, status_code = "INVALID_INPUT", 400


class ForbiddenError(DomainError):
    code, status_code = "FORBIDDEN", 403


class RateLimitError(DomainError):
    code, status_code = "RATE_LIMIT_EXCEEDED", 429


class AnalysisCancelledError(DomainError):
    code, status_code = "ANALYSIS_CANCELLED", 409
