from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.crypto import OAuthTokenVault, TokenVaultError
from app.main import app
from app.storage_r2 import CloudflareR2Storage


def test_oauth_token_vault_aes256_gcm_roundtrip_and_aad_tamper_protection() -> None:
    key_b64 = OAuthTokenVault.generate_key_base64()
    vault = OAuthTokenVault(key_b64)

    bundle = vault.encrypt_pair(
        platform="youtube",
        account_ref="channel_001",
        access_token="ya29.secret_access_token",
        refresh_token="1//secret_refresh_token",
    )
    assert b"secret_access_token" not in bundle.access_token_ciphertext
    assert bundle.refresh_token_ciphertext is not None
    assert b"secret_refresh_token" not in bundle.refresh_token_ciphertext
    assert len(bundle.nonce) == 12

    access, refresh = vault.decrypt_pair(
        platform="youtube",
        account_ref="channel_001",
        bundle=bundle,
    )
    assert access == "ya29.secret_access_token"
    assert refresh == "1//secret_refresh_token"

    # Cross-platform AAD substitution MUST fail authentication
    with pytest.raises(TokenVaultError):
        vault.decrypt_pair(
            platform="tiktok",
            account_ref="channel_001",
            bundle=bundle,
        )

    # Wrong key length rejected
    with pytest.raises(TokenVaultError):
        OAuthTokenVault("dG9vX3Nob3J0")


def test_r2_storage_dry_run_and_mock_s3_upload() -> None:
    dry_r2 = CloudflareR2Storage()
    assert dry_r2.is_configured is False
    dry_receipt = dry_r2.put_bytes(
        object_key="voiceovers/story-1/audio.wav",
        data=b"RIFFWAVE",
        content_type="audio/wav",
    )
    assert dry_receipt.dry_run is True
    assert dry_receipt.uploaded is False
    assert len(dry_receipt.sha256) == 64

    class FakeS3:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []

        def put_object(self, **kwargs):
            self.calls.append(kwargs)
            return {"ETag": '"abc"'}

        def generate_presigned_url(self, op, Params, ExpiresIn):
            return f"https://signed.example/{Params['Bucket']}/{Params['Key']}?exp={ExpiresIn}"

    fake = FakeS3()
    r2 = CloudflareR2Storage(
        bucket_media="newsroom-media",
        public_base_url="https://media.example.com",
        s3_client=fake,
    )
    receipt = r2.put_bytes(
        object_key="/voiceovers/story-1/audio.wav",
        data=b"RIFFWAVE",
        content_type="audio/wav",
        metadata={"eu-ai-act-synthetic-voice": "false"},
    )
    assert receipt.uploaded is True
    assert receipt.dry_run is False
    assert receipt.public_url == "https://media.example.com/voiceovers/story-1/audio.wav"
    assert len(fake.calls) == 1
    assert r2.generate_presigned_get("voiceovers/story-1/audio.wav") is not None


def test_trace_id_middleware_readyz_and_daily_spend_endpoints() -> None:
    client = TestClient(app)

    resp = client.get("/readyz", headers={"X-Trace-Id": "trace-custom-123"})
    assert resp.status_code == 200
    assert resp.headers["X-Trace-Id"] == "trace-custom-123"
    assert resp.json()["ready"] is True

    spend = client.get("/v1/llm/daily-spend")
    assert spend.status_code == 200
    assert spend.json()["hard_stopped"] is False
    assert "X-Trace-Id" in spend.headers
