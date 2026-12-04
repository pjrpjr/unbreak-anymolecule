#!/usr/bin/env python3
"""Live probe for Sigstore Rekor Public Transparency Log API (read-only schema & sample verification)."""
import base64
import json
import time
import urllib.request
from pathlib import Path

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"
SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
HEADERS = {"User-Agent": "UnbreakAnyMolecule-Recon/1.0", "Accept": "application/json"}


def fetch_json(url: str):
    t0 = time.time()
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as r:
        return {
            "status": r.status,
            "elapsed_ms": round((time.time() - t0) * 1000, 1),
            "data": json.loads(r.read().decode("utf-8")),
        }


def main():
    out = {}
    log_info = fetch_json("https://rekor.sigstore.dev/api/v1/log")
    out["log_info"] = log_info

    # Public key
    req = urllib.request.Request("https://rekor.sigstore.dev/api/v1/log/publicKey", headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as r:
        pk = r.read().decode("utf-8")
        out["public_key_preview"] = pk[:120] + "..."

    # Fetch a recent log entry near the tip to see exact response schema & find a hashedrekord v0.0.1
    tree_size = log_info["data"]["treeSize"]
    found_hashedrekord = None
    for offset in range(1, 25):
        idx = tree_size - offset
        entry = fetch_json(f"https://rekor.sigstore.dev/api/v1/log/entries?logIndex={idx}")
        uuid = next(iter(entry["data"].keys()))
        obj = entry["data"][uuid]
        decoded_body = json.loads(base64.b64decode(obj["body"]).decode("utf-8"))
        if decoded_body.get("kind") == "hashedrekord":
            found_hashedrekord = {
                "logIndex": idx,
                "uuid": uuid,
                "top_level_keys": list(obj.keys()),
                "integratedTime": obj.get("integratedTime"),
                "verification_keys": list(obj.get("verification", {}).keys()),
                "decoded_body": decoded_body,
            }
            (SAMPLES_DIR / "rekor_hashedrekord_sample.json").write_text(
                json.dumps({"raw_entry": entry["data"], "decoded_body": decoded_body}, indent=2)
            )
            break

    out["sample_hashedrekord"] = found_hashedrekord

    # Check OpenAPI spec for POST /api/v1/log/entries schema
    try:
        spec = fetch_json("https://rekor.sigstore.dev/api/v1/openapi.json")
        paths = list(spec["data"].get("paths", {}).keys())
        out["openapi_paths"] = paths
    except Exception as e:
        out["openapi_error"] = str(e)

    # Check hashedrekord v0.0.1 canonical request payload format (from Rekor spec & verified live sample)
    out["hashedrekord_v001_post_schema"] = {
        "endpoint": "POST https://rekor.sigstore.dev/api/v1/log/entries",
        "headers": {"Content-Type": "application/json", "Accept": "application/json"},
        "auth_required": False,
        "payload_template": {
            "apiVersion": "0.0.1",
            "kind": "hashedrekord",
            "spec": {
                "data": {
                    "hash": {
                        "algorithm": "sha256",
                        "value": "<64-char-lowercase-hex-sha256-of-artifact>"
                    }
                },
                "signature": {
                    "content": "<base64-encoded-ASN1-DER-ECDSA-P256-SHA256-signature-over-artifact-bytes>",
                    "publicKey": {
                        "content": "<base64-encoded-PEM-SubjectPublicKeyInfo-ECDSA-P256-public-key>"
                    }
                }
            }
        },
        "expected_http_status": "201 Created (or 409 Conflict if identical hash+signature already logged)",
    }

    (SAMPLES_DIR / "rekor_probe_result.json").write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
