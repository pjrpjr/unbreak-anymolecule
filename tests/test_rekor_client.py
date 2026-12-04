"""Unit tests for Sigstore Rekor v1 client (ECDSA P-256 signing, 0600 permissions, verification)."""

from __future__ import annotations

import base64
import json
import stat
from pathlib import Path

import httpx

from unbreak_anymolecule.db import init_db
from unbreak_anymolecule.rekor import (
    build_hashedrekord_payload,
    ensure_p256_keypair,
    publish_artifact,
    verify_online,
    verify_signature_locally,
)


def test_keypair_created_with_strict_0600_permissions(tmp_path: Path) -> None:
    key_path = tmp_path / ".keys" / "rekor_p256.pem"
    key = ensure_p256_keypair(key_path)
    assert key_path.exists()
    mode = stat.S_IMODE(key_path.stat().st_mode)
    assert mode == 0o600
    # Loading again returns the same public key
    key2 = ensure_p256_keypair(key_path)
    assert key.public_key().public_numbers() == key2.public_key().public_numbers()


def test_hashedrekord_payload_signs_and_verifies_locally(tmp_path: Path) -> None:
    key = ensure_p256_keypair(tmp_path / ".keys" / "rekor_p256.pem")
    data = b'{"snapshot":"2026-12-03","complexes":120}'
    payload, digest_hex = build_hashedrekord_payload(data, key)

    assert payload["apiVersion"] == "0.0.1"
    assert payload["kind"] == "hashedrekord"
    assert payload["spec"]["data"]["hash"]["algorithm"] == "sha256"
    assert payload["spec"]["data"]["hash"]["value"] == digest_hex

    sig_b64 = payload["spec"]["signature"]["content"]
    pub_b64 = payload["spec"]["signature"]["publicKey"]["content"]
    assert verify_signature_locally(digest_hex, sig_b64, pub_b64) is True
    # Tampered hash fails verification
    bad_hex = ("0" if digest_hex[0] != "0" else "1") + digest_hex[1:]
    assert verify_signature_locally(bad_hex, sig_b64, pub_b64) is False


def test_publish_and_verify_online_with_mock_transport(tmp_path: Path) -> None:
    artifact = tmp_path / "thermal_snapshot.json"
    artifact.write_bytes(b'{"date":"2026-12-03","status":"ok"}')
    key_path = tmp_path / ".keys" / "rekor_p256.pem"

    stored_body_b64: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/api/v1/log/entries":
            body_json = json.loads(request.content.decode("utf-8"))
            b64 = base64.b64encode(json.dumps(body_json).encode("utf-8")).decode("ascii")
            stored_body_b64["b64"] = b64
            return httpx.Response(
                201,
                json={
                    "deadbeef00112233": {
                        "body": b64,
                        "integratedTime": 1796300000,
                        "logID": "c0d23d6ad406973f9559f3ba2d1ca01f84147d8ffc5b8445c224f98b9591801d",
                        "logIndex": 150000001,
                        "verification": {
                            "inclusionProof": {
                                "rootHash": "abcd1234",
                                "checkpoint": "rekor.sigstore.dev - 150000001",
                            }
                        },
                    }
                },
            )
        if request.method == "GET" and request.url.path == "/api/v1/log/entries":
            return httpx.Response(
                200,
                json={
                    "deadbeef00112233": {
                        "body": stored_body_b64["b64"],
                        "integratedTime": 1796300000,
                        "logIndex": 150000001,
                        "verification": {
                            "inclusionProof": {
                                "rootHash": "abcd1234",
                                "checkpoint": "rekor.sigstore.dev - 150000001",
                            }
                        },
                    }
                },
            )
        return httpx.Response(404)

    conn = init_db(":memory:")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        res = publish_artifact(
            artifact,
            "viirs_thermal_snapshot",
            key_path=key_path,
            db_conn=conn,
            client=client,
        )
        assert res.rekor_log_index == 150000001
        assert res.verified_online is True
        assert res.already_existed is False

        row = conn.execute("SELECT * FROM rekor_proofs WHERE proof_id = ?", (res.proof_id,)).fetchone()
        assert row is not None
        assert row["verified_online"] == 1

        v_res = verify_online(
            expected_sha256=res.artifact_sha256,
            log_index=150000001,
            client=client,
        )
        assert v_res.verified is True
        assert v_res.signature_valid is True
        assert v_res.has_inclusion_proof is True
    conn.close()
