"""Real Sigstore Rekor v1 `hashedrekord` publisher and independent online verifier.

Private ECDSA P-256 signing keys are generated and persisted strictly with `0600`
permissions inside `.keys/rekor_p256.pem` (gitignored) and are NEVER printed or logged.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sqlite3
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

from unbreak_anymolecule.db import upsert_rekor_proof, utc_now_iso

REKOR_BASE_URL = "https://rekor.sigstore.dev"
DEFAULT_KEY_PATH = Path(__file__).resolve().parents[3] / ".keys" / "rekor_p256.pem"


def _make_rekor_client(timeout: float = 30.0) -> httpx.Client:
    """Create an IPv4 + HTTP/1.1 + retry-enabled httpx.Client for Sigstore Rekor.

    Avoids HTTP/2 framing errors and IPv6 TLS handshake timeouts observed on macOS hosts.
    """
    transport = httpx.HTTPTransport(local_address="0.0.0.0", retries=3, http2=False)
    return httpx.Client(transport=transport, timeout=timeout, http2=False)


@dataclass(frozen=True)
class RekorPublishResult:
    proof_id: str
    artifact_type: str
    artifact_path: str
    artifact_sha256: str
    rekor_log_index: int
    rekor_uuid: str
    integrated_time: int
    rekor_url: str
    verified_online: bool
    already_existed: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RekorVerifyResult:
    verified: bool
    rekor_log_index: int
    rekor_uuid: str
    rekor_url: str
    artifact_sha256_matches: bool
    signature_valid: bool
    has_inclusion_proof: bool
    integrated_time: int
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def ensure_p256_keypair(key_path: Path | str = DEFAULT_KEY_PATH) -> ec.EllipticCurvePrivateKey:
    """Load or generate an ECDSA P-256 private key with strict 0600 file permissions."""
    path = Path(key_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)

    if path.exists():
        # Enforce 0600 permissions on existing key file
        os.chmod(path, 0o600)
        key_bytes = path.read_bytes()
        loaded = serialization.load_pem_private_key(key_bytes, password=None)
        if not isinstance(loaded, ec.EllipticCurvePrivateKey):
            raise ValueError(f"Expected ECDSA private key at {path}")
        return loaded

    private_key = ec.generate_private_key(ec.SECP256R1())
    pem_bytes = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )

    # Atomic 0600 creation via os.open
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, pem_bytes)
    finally:
        os.close(fd)
    os.chmod(path, 0o600)
    return private_key


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_hashedrekord_payload(
    artifact_bytes: bytes,
    private_key: ec.EllipticCurvePrivateKey,
) -> tuple[dict[str, Any], str]:
    """Build a valid Rekor `hashedrekord` v0.0.1 entry payload and return (payload, sha256_hex)."""
    digest = hashlib.sha256(artifact_bytes).digest()
    digest_hex = digest.hex()

    # ASN.1 DER signature over SHA-256 digest of artifact bytes
    sig_der = private_key.sign(digest, ec.ECDSA(utils.Prehashed(hashes.SHA256())))
    pubkey_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )

    payload: dict[str, Any] = {
        "apiVersion": "0.0.1",
        "kind": "hashedrekord",
        "spec": {
            "data": {
                "hash": {
                    "algorithm": "sha256",
                    "value": digest_hex,
                }
            },
            "signature": {
                "content": base64.b64encode(sig_der).decode("ascii"),
                "publicKey": {
                    "content": base64.b64encode(pubkey_pem).decode("ascii"),
                },
            },
        },
    }
    return payload, digest_hex


def verify_signature_locally(
    artifact_sha256_hex: str,
    signature_b64: str,
    pubkey_pem_b64: str,
) -> bool:
    """Verify an ECDSA P-256 Rekor hashedrekord signature against a SHA-256 digest hex."""
    try:
        digest = bytes.fromhex(artifact_sha256_hex)
        sig_der = base64.b64decode(signature_b64)
        pubkey_pem = base64.b64decode(pubkey_pem_b64)
        pubkey = serialization.load_pem_public_key(pubkey_pem)
        if not isinstance(pubkey, ec.EllipticCurvePublicKey):
            return False
        pubkey.verify(sig_der, digest, ec.ECDSA(utils.Prehashed(hashes.SHA256())))
        return True
    except (ValueError, InvalidSignature):
        return False


def _parse_entry_response(resp_json: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    if not isinstance(resp_json, dict) or len(resp_json) != 1:
        raise ValueError("Unexpected Rekor log entry response shape")
    uuid, entry = next(iter(resp_json.items()))
    return str(uuid), dict(entry)


def verify_online(
    *,
    expected_sha256: str,
    log_index: int | None = None,
    rekor_uuid: str | None = None,
    base_url: str = REKOR_BASE_URL,
    client: httpx.Client | None = None,
    timeout: float = 20.0,
) -> RekorVerifyResult:
    """Independently fetch and verify a Rekor transparency log entry online."""
    if log_index is None and not rekor_uuid:
        raise ValueError("Provide either log_index or rekor_uuid")

    if log_index is not None:
        url = f"{base_url.rstrip('/')}/api/v1/log/entries?logIndex={int(log_index)}"
    else:
        url = f"{base_url.rstrip('/')}/api/v1/log/entries/{rekor_uuid}"

    own_client = client is None
    http = client or _make_rekor_client(timeout=timeout)
    try:
        resp = http.get(url, headers={"Accept": "application/json"})
        resp.raise_for_status()
        uuid, entry = _parse_entry_response(resp.json())

        entry_log_index = int(entry["logIndex"])
        integrated_time = int(entry["integratedTime"])
        body_bytes = base64.b64decode(entry["body"])
        body_obj = json.loads(body_bytes.decode("utf-8"))

        spec = body_obj.get("spec", {})
        recorded_hash = str(spec.get("data", {}).get("hash", {}).get("value", "")).lower()
        sig_b64 = str(spec.get("signature", {}).get("content", ""))
        pub_b64 = str(spec.get("signature", {}).get("publicKey", {}).get("content", ""))

        hash_matches = recorded_hash == expected_sha256.lower()
        sig_valid = verify_signature_locally(recorded_hash, sig_b64, pub_b64) if recorded_hash else False

        verification = entry.get("verification", {}) or {}
        incl = verification.get("inclusionProof") or {}
        has_inclusion = bool(incl.get("rootHash") and incl.get("checkpoint"))

        canonical_url = f"{base_url.rstrip('/')}/api/v1/log/entries?logIndex={entry_log_index}"
        verified = bool(hash_matches and sig_valid and has_inclusion)
        return RekorVerifyResult(
            verified=verified,
            rekor_log_index=entry_log_index,
            rekor_uuid=uuid,
            rekor_url=canonical_url,
            artifact_sha256_matches=hash_matches,
            signature_valid=sig_valid,
            has_inclusion_proof=has_inclusion,
            integrated_time=integrated_time,
            error=None if verified else "hash/signature/inclusion check failed",
        )
    except (httpx.HTTPError, ValueError, KeyError, json.JSONDecodeError) as exc:
        return RekorVerifyResult(
            verified=False,
            rekor_log_index=int(log_index) if log_index is not None else -1,
            rekor_uuid=rekor_uuid or "",
            rekor_url=url,
            artifact_sha256_matches=False,
            signature_valid=False,
            has_inclusion_proof=False,
            integrated_time=0,
            error=str(exc),
        )
    finally:
        if own_client:
            http.close()


def publish_artifact(
    artifact_path: Path | str,
    artifact_type: str,
    *,
    key_path: Path | str = DEFAULT_KEY_PATH,
    base_url: str = REKOR_BASE_URL,
    db_conn: sqlite3.Connection | None = None,
    verify_after_publish: bool = True,
    client: httpx.Client | None = None,
    timeout: float = 30.0,
) -> RekorPublishResult:
    """Hash, sign, publish an artifact to Sigstore Rekor v1, verify online, and persist proof."""
    path = Path(artifact_path)
    artifact_bytes = path.read_bytes()
    private_key = ensure_p256_keypair(key_path)
    payload, digest_hex = build_hashedrekord_payload(artifact_bytes, private_key)

    own_client = client is None
    http = client or _make_rekor_client(timeout=timeout)
    try:
        entries_url = f"{base_url.rstrip('/')}/api/v1/log/entries"
        resp = http.post(
            entries_url,
            json=payload,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        already_existed = False
        if resp.status_code == 201:
            uuid, entry = _parse_entry_response(resp.json())
        elif resp.status_code == 409:
            already_existed = True
            location = resp.headers.get("Location") or resp.headers.get("location")
            if not location:
                raise RuntimeError("Rekor returned 409 Conflict without Location header")
            fetch_url = (
                location
                if location.startswith("http")
                else f"{base_url.rstrip('/')}/{location.lstrip('/')}"
            )
            get_resp = http.get(fetch_url, headers={"Accept": "application/json"})
            get_resp.raise_for_status()
            uuid, entry = _parse_entry_response(get_resp.json())
        else:
            resp.raise_for_status()
            raise RuntimeError(f"Unexpected Rekor status: {resp.status_code}")

        log_index = int(entry["logIndex"])
        integrated_time = int(entry["integratedTime"])
        rekor_url = f"{base_url.rstrip('/')}/api/v1/log/entries?logIndex={log_index}"

        verified_online = False
        if verify_after_publish:
            v_res = verify_online(
                expected_sha256=digest_hex,
                log_index=log_index,
                base_url=base_url,
                client=http,
            )
            verified_online = v_res.verified

        proof_id = f"REKOR-{log_index}-{digest_hex[:12]}"
        result = RekorPublishResult(
            proof_id=proof_id,
            artifact_type=artifact_type,
            artifact_path=str(path),
            artifact_sha256=digest_hex,
            rekor_log_index=log_index,
            rekor_uuid=uuid,
            integrated_time=integrated_time,
            rekor_url=rekor_url,
            verified_online=verified_online,
            already_existed=already_existed,
        )

        if db_conn is not None:
            upsert_rekor_proof(
                db_conn,
                {
                    "proof_id": result.proof_id,
                    "artifact_type": result.artifact_type,
                    "artifact_path": result.artifact_path,
                    "artifact_sha256": result.artifact_sha256,
                    "rekor_log_index": result.rekor_log_index,
                    "rekor_uuid": result.rekor_uuid,
                    "integrated_time": result.integrated_time,
                    "rekor_url": result.rekor_url,
                    "verified_online": result.verified_online,
                    "source_system": "sigstore_rekor",
                    "source_record_id": result.rekor_uuid,
                    "source_url": result.rekor_url,
                    "ingested_at": utc_now_iso(),
                },
            )
            db_conn.commit()

        return result
    finally:
        if own_client:
            http.close()
