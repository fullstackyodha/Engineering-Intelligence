"""Private object storage for original PDF/DOCX policy documents (S3 + local adapter)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from app.config import settings
from app.shared.errors import InvalidInputError, UnauthorizedError

LOCAL_BUCKET = "local-policy-docs"


@dataclass(frozen=True)
class StoredDocument:
    backend: str
    bucket: str
    key: str
    s3_url: str
    content_type: str


def safe_object_key(
    *, organization_id: str, policy_key: str, document_id: str, filename: str
) -> str:
    """Build a tenant-prefixed, traversal-free object key.

    Purpose: Sanitises organization, policy key, document id and filename into the key
             layout orgs/{org}/policies/{policy}/{document_id}_{filename}, stripping path
             separators and control characters.
    Use case: Uploading '../secret.pdf' for demo-org ORG_BASELINE produces a key confined
              under orgs/demo-org/policies/ORG_BASELINE/.
    Tables: none (pure helper)
    """
    parts = [
        re.sub(r"[^A-Za-z0-9._-]", "_", p).strip("._") or "x" for p in (organization_id, policy_key)
    ]
    name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(filename).name).strip("._") or "policy"
    safe_id = re.sub(r"[^A-Za-z0-9-]", "", document_id) or "doc"
    return f"orgs/{parts[0]}/policies/{parts[1]}/{safe_id}_{name[:160]}"


def assert_document_scope(key: str, organization_id: str) -> None:
    """Assert a storage key belongs to the authenticated organization.

    Purpose: Checks the orgs/{organization_id}/policies/ prefix before reading or deleting
             any object, preventing cross-tenant storage access even if a key is tampered.
    Use case: A stored reference pointing at another tenant's prefix raises
              UnauthorizedError before any bytes are read.
    Tables: none (pure helper)
    """
    prefix = f"orgs/{organization_id}/policies/"
    if not key.startswith(prefix):
        raise UnauthorizedError("Document does not belong to the authenticated organization")


class DocumentStorage(Protocol):
    backend: str

    def put(
        self,
        *,
        organization_id: str,
        policy_key: str,
        document_id: str,
        filename: str,
        data: bytes,
        content_type: str,
        metadata: dict[str, str] | None = None,
    ) -> StoredDocument:
        """Store original document bytes and return a storage reference.



        Purpose: Protocol method every backend implements to persist raw policy document

                 bytes under the tenant-scoped key with content type and metadata.

        Use case: Policy ingestion stores the uploaded PDF before extracting text and

                  creating the DRAFT version.

        Tables: none (pure helper)

        """

        ...

    def presigned_get(
        self, stored: StoredDocument, *, document_id: str, filename: str, inline: bool
    ) -> str:
        """Return a short-lived download URL for a stored document.



        Purpose: Protocol method producing a time-limited GET URL (or local content path)

                 with inline/attachment disposition.

        Use case: The download endpoint obtains a URL from the configured storage backend

                  without knowing which backend is active.

        Tables: none (pure helper)

        """

        ...

    def read(self, stored: StoredDocument, *, organization_id: str) -> bytes:
        """Read stored original bytes for the owning organization.



        Purpose: Protocol method used by local streaming and compensation paths to fetch

                 bytes after asserting tenant scope.

        Use case: The local content endpoint and compensation cleanup read bytes through

                  the same interface used by S3.

        Tables: none (pure helper)

        """

        ...

    def delete(self, stored: StoredDocument) -> None:
        """Best-effort delete of a stored document object.



        Purpose: Protocol method used to compensate when database persistence fails after

                 an object was stored.

        Use case: Ingestion rolls back the stored object when persisting the

                  policy_documents row fails.

        Tables: none (pure helper)

        """

        ...


class S3DocumentStorage:
    """Private S3 bucket access via instance profile (EC2) or IRSA (EKS)."""

    backend = "s3"

    def __init__(self, bucket: str, region: str, endpoint_url: str = "") -> None:
        """Configure the private S3 document storage backend.

        Purpose: Requires POLICY_DOCS_BUCKET and stores bucket, region and optional custom
                 endpoint used for boto3 S3 calls.
        Use case: AWS deployments with DOCUMENT_STORAGE_BACKEND=s3 and
                  POLICY_DOCS_BUCKET=ei-policy-docs-prod read and write versioned private
                  objects.
        Tables: none (pure helper)
        """
        if not bucket:
            raise RuntimeError("POLICY_DOCS_BUCKET is required when DOCUMENT_STORAGE_BACKEND=s3")
        self.bucket = bucket
        self.region = region
        self.endpoint_url = endpoint_url

    def _client(self) -> Any:
        """Create a boto3 S3 client using the ambient AWS credentials.

        Purpose: Lazily builds the S3 client with region and optional endpoint URL,
                 relying on EKS IRSA or the EC2 instance profile in AWS.
        Use case: The API pod gets temporary S3 credentials from its service account
                  without static keys.
        Tables: none (pure helper)
        """
        import boto3

        kwargs: dict[str, Any] = {"region_name": self.region}
        if self.endpoint_url:
            kwargs["endpoint_url"] = self.endpoint_url
        return boto3.client("s3", **kwargs)

    def put(
        self,
        *,
        organization_id: str,
        policy_key: str,
        document_id: str,
        filename: str,
        data: bytes,
        content_type: str,
        metadata: dict[str, str] | None = None,
    ) -> StoredDocument:
        """Store a policy document object in the private S3 bucket.

        Purpose: Generates the tenant-scoped key and calls S3 put_object with ContentType
                 and metadata (organization, SHA-256, uploaded-by) without ever making the
                 bucket public.
        Use case: Uploading a PDF writes a new private versioned object and returns its
                  s3://bucket/key URL for policy_documents.s3_url.
        Tables: none (pure helper)
        """
        key = safe_object_key(
            organization_id=organization_id,
            policy_key=policy_key,
            document_id=document_id,
            filename=filename,
        )
        self._client().put_object(
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            Metadata=metadata or {},
            ServerSideEncryption="AES256",
        )
        return StoredDocument(
            backend=self.backend,
            bucket=self.bucket,
            key=key,
            s3_url=f"s3://{self.bucket}/{key}",
            content_type=content_type,
        )

    def presigned_get(
        self, stored: StoredDocument, *, document_id: str, filename: str, inline: bool
    ) -> str:
        """Sign a short-lived S3 GET URL for the original document.

        Purpose: Calls generate_presigned_url('get_object') with
                 response-content-disposition inline or attachment and the configured TTL.
        Use case: Clicking Preview on a policy document downloads it directly from S3
                  using a 900-second presigned URL.
        Tables: none (pure helper)
        """
        disposition = ("inline" if inline else "attachment") + f'; filename="{Path(filename).name}"'
        return self._client().generate_presigned_url(
            "get_object",
            Params={
                "Bucket": stored.bucket,
                "Key": stored.key,
                "ResponseContentDisposition": disposition,
            },
            ExpiresIn=settings.presigned_url_ttl_seconds,
        )

    def read(self, stored: StoredDocument, *, organization_id: str) -> bytes:
        """Read original bytes from S3 after tenant scope validation.

        Purpose: Asserts the key belongs to the organization and streams get_object Body
                 for use by internal callers and tests.
        Use case: A re-parse or verification job fetches the exact stored bytes for the
                  owning tenant.
        Tables: none (pure helper)
        """
        assert_document_scope(stored.key, organization_id)
        return self._client().get_object(Bucket=stored.bucket, Key=stored.key)["Body"].read()

    def delete(self, stored: StoredDocument) -> None:
        """Best-effort removal of an S3 object.

        Purpose: Issues delete_object and swallows failures as compensation for orphaned
                 uploads, noting versioned buckets retain delete markers.
        Use case: If creating the policy_documents row fails after upload, the stored
                  object is cleaned up.
        Tables: none (pure helper)
        """
        try:
            self._client().delete_object(Bucket=stored.bucket, Key=stored.key)
        except Exception:  # best-effort compensation for an orphan object
            pass


class LocalDocumentStorage:
    """Filesystem adapter for local Compose/demo (no AWS credentials required)."""

    backend = "local"

    def __init__(self, root: str | None = None) -> None:
        """Configure the local filesystem storage backend.

        Purpose: Sets the storage root to ARTIFACT_ROOT/policy-docs, the default for
                 Docker Compose where no S3 bucket exists.
        Use case: Local Compose demo stores uploads under
                  /artifacts/policy-docs/orgs/demo-org/... inside the API container.
        Tables: none (pure helper)
        """
        self.root = Path(root or settings.artifact_root) / "policy-docs"

    def _path(self, key: str) -> Path:
        """Resolve a storage key safely under the local root.

        Purpose: Joins the root and key, resolves symlinks/traversal and raises
                 InvalidInputError if the result escapes the storage root.
        Use case: A crafted key containing '..' cannot read files outside
                  /artifacts/policy-docs.
        Tables: none (pure helper)
        """
        candidate = (self.root / key).resolve()
        if not candidate.is_relative_to(self.root.resolve()):
            raise InvalidInputError("Invalid document key")
        return candidate

    def put(
        self,
        *,
        organization_id: str,
        policy_key: str,
        document_id: str,
        filename: str,
        data: bytes,
        content_type: str,
        metadata: dict[str, str] | None = None,
    ) -> StoredDocument:
        """Write document bytes under the local storage root.

        Purpose: Builds the safe key, creates parent directories, writes the bytes to disk
                 and returns a StoredDocument with a local:// s3_url and bucket 'local'.
        Use case: The local demo stores the uploaded PDF and records
                  local://local-policy-docs/orgs/demo-org/... in policy_documents.s3_url.
        Tables: none (pure helper)
        """
        key = safe_object_key(
            organization_id=organization_id,
            policy_key=policy_key,
            document_id=document_id,
            filename=filename,
        )
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return StoredDocument(
            backend=self.backend,
            bucket=LOCAL_BUCKET,
            key=key,
            s3_url=f"local://{LOCAL_BUCKET}/{key}",
            content_type=content_type,
        )

    def presigned_get(
        self, stored: StoredDocument, *, document_id: str, filename: str, inline: bool
    ) -> str:
        """Return the API content endpoint path for local documents.

        Purpose: Represents the download URL as /v1/policy-documents/{document_id}/content
                 so the API can stream the file with auth.
        Use case: The console's Download button opens the authenticated local content
                  endpoint instead of an S3 URL.
        Tables: none (pure helper)
        """
        # Local adapter serves bytes through the authenticated /content endpoint.
        return f"/v1/policy-documents/{document_id}/content"

    def read(self, stored: StoredDocument, *, organization_id: str) -> bytes:
        """Read document bytes from local storage with tenant validation.

        Purpose: Asserts the key belongs to the organization, resolves the safe path and
                 returns bytes or raises InvalidInputError when the file is unavailable.
        Use case: GET /v1/policy-documents/{id}/content streams exactly the bytes that
                  were uploaded.
        Tables: none (pure helper)
        """
        assert_document_scope(stored.key, organization_id)
        path = self._path(stored.key)
        if not path.is_file():
            raise InvalidInputError("Stored policy document is unavailable")
        return path.read_bytes()

    def delete(self, stored: StoredDocument) -> None:
        """Remove a locally stored document file if present.

        Purpose: Best-effort unlink of the safe path used to compensate failed uploads.
        Use case: Cleaning up after a failed metadata insert leaves no orphan file in
                  /artifacts/policy-docs.
        Tables: none (pure helper)
        """
        try:
            self._path(stored.key).unlink(missing_ok=True)
        except OSError:
            pass


def get_document_storage() -> DocumentStorage:
    """Instantiate the storage backend selected by configuration.

    Purpose: Returns S3DocumentStorage when DOCUMENT_STORAGE_BACKEND=s3,
             LocalDocumentStorage when local, otherwise raises RuntimeError.
    Use case: The same upload code writes to local disk in Compose and to S3 on AWS purely
              from configuration.
    Tables: none (pure helper)
    """
    backend = settings.document_storage_backend
    if backend == "s3":
        return S3DocumentStorage(
            bucket=settings.policy_docs_bucket,
            region=settings.s3_region,
            endpoint_url=settings.s3_endpoint_url,
        )
    if backend == "local":
        return LocalDocumentStorage()
    raise RuntimeError(f"Unsupported DOCUMENT_STORAGE_BACKEND: {backend}")


def stored_from_url(s3_url: str, bucket: str, content_type: str) -> StoredDocument:
    """Reconstruct a storage reference from persisted bucket/key fields.

    Purpose: Determines backend (s3 for s3:// URLs, else local) and extracts the object
             key after the scheme so later download/read calls can use stored references.
    Use case: GET /v1/policy-documents/{id}/download rebuilds the storage handle from
              policy_documents.s3_url and s3_bucket.
    Tables: none (pure helper)
    """
    backend = "s3" if s3_url.startswith("s3://") else "local"
    key = s3_url.split("/", 3)[-1] if "://" in s3_url else s3_url
    return StoredDocument(
        backend=backend,
        bucket=bucket,
        key=key,
        s3_url=s3_url,
        content_type=content_type,
    )
