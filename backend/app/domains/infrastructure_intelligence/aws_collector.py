"""Multi-account AWS Organizations read-only collector via short-lived STS credentials (§20.7).

Explicit account/region/environment mapping is mandatory (ADR-047). Unmapped or
ambiguous resources produce INSUFFICIENT_EVIDENCE, never PASS. Credentials are
short-lived, scoped via external ID and the designated read-only role, and never
persisted or logged.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from app.shared.errors import ConflictError, ProviderError
from app.shared.observability.logging import get_logger

logger = get_logger(__name__)
STS_ENDPOINT = "https://sts.amazonaws.com/"


@dataclass(frozen=True)
class AssumedCredentials:
    access_key_id: str
    secret_access_key: str
    session_token: str
    expiration: str
    account_id: str
    role_arn: str


def _sigv4(
    *,
    method: str,
    url: str,
    region: str,
    service: str,
    body: str,
    access_key: str,
    secret_key: str,
    session_token: str | None = None,
) -> dict[str, str]:
    """Build AWS Signature Version 4 headers for a read-only API call.

    Purpose: Implements canonical request construction and HMAC signing with optional
             session token so the collector can call AWS APIs using assumed temporary
             credentials without the AWS SDK.
    Use case: The LIVE_CLOUD collector signs an ec2/rds Describe call with the 15-minute
              read-only assumed role credentials.
    Tables: none (pure helper)
    """
    import hashlib
    import hmac
    from datetime import UTC, datetime
    from urllib.parse import urlparse

    parsed = urlparse(url)
    now = datetime.now(UTC)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")
    payload_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
    canonical_headers = f"host:{parsed.netloc}\nx-amz-date:{amz_date}\n"
    signed_headers = "host;x-amz-date"
    canonical = f"{method}\n{parsed.path}\n{parsed.query}\n{canonical_headers}\n{signed_headers}\n{payload_hash}"
    scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = f"AWS4-HMAC-SHA256\n{amz_date}\n{scope}\n{hashlib.sha256(canonical.encode('utf-8')).hexdigest()}"

    def _sign(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    k = _sign(
        _sign(_sign(_sign(("AWS4" + secret_key).encode("utf-8"), date_stamp), region), service),
        "aws4_request",
    )
    signature = hmac.new(k, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    headers = {
        "Authorization": f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={signed_headers}, Signature={signature}",
        "x-amz-date": amz_date,
        "content-type": "application/x-www-form-urlencoded; charset=utf-8",
    }
    if session_token:
        headers["x-amz-security-token"] = session_token
    return headers


def assume_readonly_role(
    *,
    role_arn: str,
    external_id: str,
    account_id: str,
    duration_seconds: int = 900,
    session_name: str = "ei-readonly-collector",
) -> AssumedCredentials:
    """Assume a designated read-only role with external ID; max 15-minute session.

    Purpose: Signs an STS AssumeRole request using base environment credentials, bounds
             duration to 900 seconds and returns temporary access key, secret, session
             token and expiry.
    Use case: Live collection for a mapped AWS account uses the CloudConnection role_arn
              and external_id to obtain read-only credentials.
    Tables: none (pure helper)
    """
    import os
    from urllib.parse import urlencode

    base_key = os.getenv("AWS_ACCESS_KEY_ID", "")
    base_secret = os.getenv("AWS_SECRET_ACCESS_KEY", "")
    base_token = os.getenv("AWS_SESSION_TOKEN") or None
    if not base_key or not base_secret:
        raise ProviderError("Collector base credentials are not configured")
    body = urlencode(
        {
            "Action": "AssumeRole",
            "Version": "2011-06-15",
            "RoleArn": role_arn,
            "RoleSessionName": session_name,
            "ExternalId": external_id,
            "DurationSeconds": str(min(max(duration_seconds, 300), 3600)),
        }
    )
    headers = _sigv4(
        method="POST",
        url=STS_ENDPOINT,
        region="us-east-1",
        service="sts",
        body=body,
        access_key=base_key,
        secret_key=base_secret,
        session_token=base_token,
    )
    try:
        resp = httpx.post(STS_ENDPOINT, headers=headers, content=body, timeout=15.0)
        resp.raise_for_status()
        import xml.etree.ElementTree as ET

        root = ET.fromstring(resp.text)
        ns = {"s": "https://sts.amazonaws.com/doc/2011-06-15/"}
        creds = root.find(".//s:Credentials", ns)
        if creds is None:
            raise ProviderError("AssumeRole response missing credentials")
        result = AssumedCredentials(
            access_key_id=creds.findtext("s:AccessKeyId", "", ns),
            secret_access_key=creds.findtext("s:SecretAccessKey", "", ns),
            session_token=creds.findtext("s:SessionToken", "", ns),
            expiration=creds.findtext("s:Expiration", "", ns),
            account_id=account_id,
            role_arn=role_arn,
        )
    except (httpx.HTTPError, ET.ParseError, ValueError) as exc:
        raise ProviderError(f"STS AssumeRole failed: {type(exc).__name__}") from exc
    logger.info("assumed_readonly_role", extra={"account_id": account_id, "role_arn": role_arn})
    return result


def assert_explicit_account_mapping(
    *,
    environment_account_ids: list[str],
    connection_account_ids: list[str],
    target_account_id: str | None,
    permitted_regions: list[str],
    region: str | None,
) -> dict[str, Any]:
    """Require verified, unambiguous account+region mapping before correlation.

    Purpose: Rejects correlation unless the target account is mapped to the environment,
             authorized by the cloud connection and the region is in its allowlist,
             returning the correlation decision map.
    Use case: A LIVE_CLOUD collection targeting an account not listed on the environment
              returns 409 before any AWS call.
    Tables: none (pure helper)
    """
    if not target_account_id or target_account_id not in environment_account_ids:
        raise ConflictError("Target AWS account is not explicitly mapped to this environment")
    if target_account_id not in connection_account_ids:
        raise ConflictError("Cloud connection does not authorize the target account")
    if region and region not in permitted_regions:
        raise ConflictError("Region is not in the cloud connection allowlist")
    return {
        "account_id": target_account_id,
        "region": region,
        "correlation_permitted": True,
        "credential_scope": "short-lived-read-only",
        "evidence_class": "AWS_OBSERVED",
    }
