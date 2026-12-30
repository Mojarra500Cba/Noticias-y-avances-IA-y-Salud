from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, Optional

import boto3
from botocore.config import Config as BotoConfig


@dataclass(frozen=True)
class R2UploadReceipt:
    uploaded: bool
    dry_run: bool
    bucket: str
    object_key: str
    size_bytes: int
    sha256: str
    public_url: Optional[str] = None
    reason: Optional[str] = None


class CloudflareR2Storage:
    """S3-compatible Cloudflare R2 client with strict dry-run fallback when unconfigured."""

    def __init__(
        self,
        *,
        account_id: str = "",
        access_key_id: str = "",
        secret_access_key: str = "",
        bucket_media: str = "newsroom-media",
        public_base_url: str = "",
        s3_client: Optional[Any] = None,
    ) -> None:
        self._account_id = account_id.strip()
        self._bucket_media = bucket_media
        self._public_base_url = public_base_url.rstrip("/")
        self._configured = bool(
            s3_client is not None
            or (self._account_id and access_key_id.strip() and secret_access_key.strip())
        )
        if s3_client is not None:
            self._client = s3_client
        elif self._configured:
            self._client = boto3.client(
                "s3",
                endpoint_url=f"https://{self._account_id}.r2.cloudflarestorage.com",
                aws_access_key_id=access_key_id.strip(),
                aws_secret_access_key=secret_access_key.strip(),
                region_name="auto",
                config=BotoConfig(signature_version="s3v4", retries={"max_attempts": 3}),
            )
        else:
            self._client = None

    @property
    def is_configured(self) -> bool:
        return self._configured

    def put_bytes(
        self,
        *,
        object_key: str,
        data: bytes,
        content_type: str,
        metadata: Optional[dict[str, str]] = None,
        bucket: Optional[str] = None,
    ) -> R2UploadReceipt:
        target_bucket = bucket or self._bucket_media
        digest = hashlib.sha256(data).hexdigest()
        clean_key = object_key.lstrip("/")
        if not self._configured or self._client is None:
            return R2UploadReceipt(
                uploaded=False,
                dry_run=True,
                bucket=target_bucket,
                object_key=clean_key,
                size_bytes=len(data),
                sha256=digest,
                reason="r2_credentials_not_configured_dry_run",
            )

        meta = {str(k): str(v) for k, v in (metadata or {}).items()}
        meta["sha256"] = digest
        self._client.put_object(
            Bucket=target_bucket,
            Key=clean_key,
            Body=data,
            ContentType=content_type,
            Metadata=meta,
        )
        public_url = f"{self._public_base_url}/{clean_key}" if self._public_base_url else None
        return R2UploadReceipt(
            uploaded=True,
            dry_run=False,
            bucket=target_bucket,
            object_key=clean_key,
            size_bytes=len(data),
            sha256=digest,
            public_url=public_url,
        )

    def generate_presigned_get(
        self, object_key: str, *, expires_in: int = 3600, bucket: Optional[str] = None
    ) -> Optional[str]:
        if not self._configured or self._client is None:
            return None
        return str(
            self._client.generate_presigned_url(
                "get_object",
                Params={"Bucket": bucket or self._bucket_media, "Key": object_key.lstrip("/")},
                ExpiresIn=expires_in,
            )
        )
