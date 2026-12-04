"""Sigstore Rekor v1 transparency log client (hashedrekord v0.0.1, ECDSA P-256)."""

from .client import (
    DEFAULT_KEY_PATH,
    REKOR_BASE_URL,
    RekorPublishResult,
    RekorVerifyResult,
    build_hashedrekord_payload,
    ensure_p256_keypair,
    publish_artifact,
    verify_online,
    verify_signature_locally,
)

__all__ = [
    "DEFAULT_KEY_PATH",
    "REKOR_BASE_URL",
    "RekorPublishResult",
    "RekorVerifyResult",
    "build_hashedrekord_payload",
    "ensure_p256_keypair",
    "publish_artifact",
    "verify_online",
    "verify_signature_locally",
]
