from __future__ import annotations

import base64
import os
from dataclasses import dataclass

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class TokenVaultError(ValueError):
    """Raised when OAuth token encryption/decryption fails validation."""


@dataclass(frozen=True)
class EncryptedTokenBundle:
    access_token_ciphertext: bytes
    refresh_token_ciphertext: bytes | None
    nonce: bytes


class OAuthTokenVault:
    """AES-256-GCM encryption vault for social OAuth tokens stored in PostgreSQL.

    - Key MUST be 32 raw bytes encoded as Base64 (`OAUTH_TOKENS_ENCRYPTION_KEY_BASE64`).
    - Uses per-record 96-bit cryptographically random nonce (`os.urandom(12)`).
    - Binds ciphertext to AAD (`platform:account_ref`) to prevent cross-platform swapping.
    """

    def __init__(self, key_base64: str) -> None:
        if not key_base64 or not key_base64.strip():
            raise TokenVaultError("oauth_encryption_key_missing")
        try:
            raw_key = base64.b64decode(key_base64.strip(), validate=True)
        except Exception as exc:
            raise TokenVaultError("oauth_encryption_key_invalid_base64") from exc
        if len(raw_key) != 32:
            raise TokenVaultError(f"oauth_encryption_key_must_be_32_bytes_got_{len(raw_key)}")
        self._aesgcm = AESGCM(raw_key)

    @staticmethod
    def generate_key_base64() -> str:
        return base64.b64encode(AESGCM.generate_key(bit_length=256)).decode("ascii")

    def _aad(self, platform: str, account_ref: str, kind: str) -> bytes:
        return f"newsroom:{platform}:{account_ref}:{kind}".encode("utf-8")

    def encrypt_pair(
        self,
        *,
        platform: str,
        account_ref: str,
        access_token: str,
        refresh_token: str | None = None,
    ) -> EncryptedTokenBundle:
        if not access_token:
            raise TokenVaultError("empty_access_token")
        nonce = os.urandom(12)
        access_ct = self._aesgcm.encrypt(
            nonce,
            access_token.encode("utf-8"),
            self._aad(platform, account_ref, "access"),
        )
        refresh_ct: bytes | None = None
        if refresh_token:
            # Distinct AAD guarantees safe reuse of nonce within the same bundle? No: NEVER
            # reuse a GCM nonce even with different AAD! Derive/use independent 12-byte nonce
            # prefixed onto refresh ciphertext so every GCM invocation has a unique nonce.
            r_nonce = os.urandom(12)
            refresh_ct = r_nonce + self._aesgcm.encrypt(
                r_nonce,
                refresh_token.encode("utf-8"),
                self._aad(platform, account_ref, "refresh"),
            )
        return EncryptedTokenBundle(
            access_token_ciphertext=access_ct,
            refresh_token_ciphertext=refresh_ct,
            nonce=nonce,
        )

    def decrypt_pair(
        self,
        *,
        platform: str,
        account_ref: str,
        bundle: EncryptedTokenBundle,
    ) -> tuple[str, str | None]:
        try:
            access_plain = self._aesgcm.decrypt(
                bundle.nonce,
                bundle.access_token_ciphertext,
                self._aad(platform, account_ref, "access"),
            ).decode("utf-8")
            refresh_plain: str | None = None
            if bundle.refresh_token_ciphertext is not None:
                if len(bundle.refresh_token_ciphertext) <= 12:
                    raise TokenVaultError("corrupted_refresh_ciphertext")
                r_nonce = bundle.refresh_token_ciphertext[:12]
                r_ct = bundle.refresh_token_ciphertext[12:]
                refresh_plain = self._aesgcm.decrypt(
                    r_nonce,
                    r_ct,
                    self._aad(platform, account_ref, "refresh"),
                ).decode("utf-8")
            return access_plain, refresh_plain
        except TokenVaultError:
            raise
        except Exception as exc:
            raise TokenVaultError("token_decryption_or_aad_authentication_failed") from exc
