#!/usr/bin/env python3
"""
WISH-P08 (Unbreak-AnyMolecule) Independent External HTTPS, Zero-Upload & Sigstore Rekor Verifier.

Independently verifies R22 Art. 25 live external proofs over the public internet:
  1. Live Public HTTPS Portal & Strict Zero-Upload Verification:
     - Fetches live HTTPS URL (rejecting localhost, RFC1918 private IPs, and forbidden host 206.189.67.53).
     - Audits HTTP/HTML Content-Security-Policy (`form-action`, `connect-src`).
     - Fetches same-origin JS bundles and scans HTML + JS for forbidden BOM exfiltration sinks
       (`POST`/`PUT`/`PATCH` fetch/XHR, `navigator.sendBeacon`, `WebSocket`, `<form method="post">`).
     - Optionally verifies published observatory JSON manifest covers >= 100 tracked Tier-3 complexes.
  2. Independent Sigstore Rekor Cryptographic Inclusion Verification:
     - Queries `https://rekor.sigstore.dev/api/v1/log/publicKey` and
       `https://rekor.sigstore.dev/api/v1/log/entries?logIndex=<N>` over IPv4 HTTP/1.1 with retry.
     - Cryptographically verifies RFC 6962 / Trillian SHA-256 Merkle inclusion proof & checkpoint root.
     - Cryptographically verifies Rekor Signed Entry Timestamp (SET) ECDSA-SHA256 signature via OpenSSL.
     - Decodes `hashedrekord` v0.0.1 body and matches `spec.data.hash.value` against claimed/on-disk SHA-256
       and verifies signer ECDSA signature over the raw artifact when present.
  3. Optional Public GitHub Actions Run Verification (`--gh-repo owner/name`).

Usage:
  python3 receipts/verify_external_proofs.py \\
    [--url https://pjrpjr.github.io/unbreak-anymolecule/] \\
    [--db data/unbreak.db] \\
    [--log-index 4114953400] \\
    [--gh-repo pjrpjr/unbreak-anymolecule] \\
    [--json]
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import ipaddress
import json
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urljoin, urlparse

DEFAULT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = DEFAULT_ROOT / "data" / "unbreak.db"
REKOR_BASE = "https://rekor.sigstore.dev/api/v1"

ALLOWED_CONNECT_ORIGINS = {
    "'none'",
    "'self'",
    "https://rekor.sigstore.dev",
    "https://api.github.com",
    "https://pubchem.ncbi.nlm.nih.gov",
}

UPLOAD_SINK_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("FETCH_MUTATING_METHOD", re.compile(r"""(?i)\bmethod\s*:\s*['"](?:POST|PUT|PATCH)['"]""")),
    ("XHR_MUTATING_OPEN", re.compile(r"""(?i)\.open\s*\(\s*['"](?:POST|PUT|PATCH)['"]""")),
    ("NAVIGATOR_SEND_BEACON", re.compile(r"""\bnavigator\s*\.\s*sendBeacon\s*\(""")),
    ("WEBSOCKET_USAGE", re.compile(r"""\bnew\s+WebSocket\s*\(""")),
]


@dataclass
class ProofCheck:
    check_id: str
    passed: bool
    severity: str  # KILL_CRITERION | HIGH | INFO
    detail: str
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class ExternalProofReport:
    checked_at: str
    passed: bool = True
    checks: list[ProofCheck] = field(default_factory=list)
    rekor_results: list[dict[str, Any]] = field(default_factory=list)
    https_result: dict[str, Any] = field(default_factory=dict)
    github_ci_result: dict[str, Any] = field(default_factory=dict)

    def add(
        self,
        check_id: str,
        passed: bool,
        severity: str,
        detail: str,
        evidence: dict[str, Any] | None = None,
    ) -> None:
        self.checks.append(
            ProofCheck(
                check_id=check_id,
                passed=passed,
                severity=severity,
                detail=detail,
                evidence=evidence or {},
            )
        )
        if not passed and severity in {"KILL_CRITERION", "HIGH"}:
            self.passed = False


class ZeroUploadHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.meta_csp: list[str] = []
        self.script_srcs: list[str] = []
        self.inline_scripts: list[str] = []
        self.forms: list[dict[str, str]] = []
        self._in_script = False
        self._script_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if tag_l == "meta":
            if attr_map.get("http-equiv", "").lower() == "content-security-policy":
                if attr_map.get("content"):
                    self.meta_csp.append(attr_map["content"])
        elif tag_l == "script":
            src = attr_map.get("src", "").strip()
            if src:
                self.script_srcs.append(src)
            else:
                self._in_script = True
                self._script_buf = []
        elif tag_l == "form":
            self.forms.append(
                {
                    "method": attr_map.get("method", "get").lower(),
                    "action": attr_map.get("action", ""),
                }
            )

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script" and self._in_script:
            self.inline_scripts.append("".join(self._script_buf))
            self._in_script = False
            self._script_buf = []

    def handle_data(self, data: str) -> None:
        if self._in_script:
            self._script_buf.append(data)


def curl_fetch(url: str, include_headers: bool = False, timeout: int = 25, retries: int = 4) -> tuple[int, dict[str, str], str]:
    """Fetch URL over IPv4 HTTP/1.1 with retries (avoids HTTP/2 framing & IPv6 TLS hangs)."""
    with tempfile.NamedTemporaryFile(delete=False) as hdr_file:
        hdr_path = Path(hdr_file.name)
    try:
        cmd = [
            "curl",
            "-4",
            "--http1.1",
            "-sS",
            "-L",
            "--retry",
            str(retries),
            "--retry-all-errors",
            "--retry-delay",
            "2",
            "-m",
            str(timeout),
            "-A",
            "Unbreak-AnyMolecule-ReceiptVerifier/1.0",
            "-D",
            str(hdr_path),
            "-w",
            "\n__HTTP_CODE__:%{http_code}",
            url,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"curl failed (rc={proc.returncode}): {proc.stderr.strip()}")
        marker = "\n__HTTP_CODE__:"
        idx = proc.stdout.rfind(marker)
        if idx == -1:
            raise RuntimeError("Failed to parse HTTP status code from curl output.")
        body = proc.stdout[:idx]
        status_code = int(proc.stdout[idx + len(marker) :].strip())

        headers: dict[str, str] = {}
        if include_headers and hdr_path.exists():
            raw_hdr = hdr_path.read_text(encoding="utf-8", errors="replace")
            # Keep last response block after any redirects
            blocks = [b for b in re.split(r"\r?\n\r?\n", raw_hdr.strip()) if b.strip()]
            if blocks:
                for line in blocks[-1].splitlines()[1:]:
                    if ":" in line:
                        k, v = line.split(":", 1)
                        headers[k.strip().lower()] = v.strip()
        return status_code, headers, body
    finally:
        hdr_path.unlink(missing_ok=True)


def validate_public_https_url(url: str) -> tuple[bool, str]:
    parsed = urlparse(url)
    if parsed.scheme != "https":
        return False, f"URL scheme must be https, got {parsed.scheme!r}"
    host = (parsed.hostname or "").lower()
    if not host:
        return False, "Missing hostname"
    if host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"} or host.endswith(".local"):
        return False, f"Local/non-public host rejected: {host}"
    if host == "206.189.67.53":
        return False, "Strictly forbidden legacy host 206.189.67.53 rejected"
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return False, f"Non-public IP address rejected: {host}"
    except ValueError:
        # Resolve DNS to make sure it does not point to localhost/private/forbidden IP
        try:
            infos = socket.getaddrinfo(host, 443, family=socket.AF_INET, type=socket.SOCK_STREAM)
            for info in infos:
                addr = info[4][0]
                if addr == "206.189.67.53":
                    return False, f"Hostname {host} resolves to forbidden IP 206.189.67.53"
                ip = ipaddress.ip_address(addr)
                if ip.is_private or ip.is_loopback or ip.is_link_local:
                    return False, f"Hostname {host} resolves to non-public IP {addr}"
        except OSError as exc:
            return False, f"DNS resolution failed for {host}: {exc}"
    return True, f"Verified public HTTPS host: {host}"


def parse_csp(csp_str: str) -> dict[str, list[str]]:
    directives: dict[str, list[str]] = {}
    for part in csp_str.split(";"):
        tokens = part.strip().split()
        if not tokens:
            continue
        directives[tokens[0].lower()] = tokens[1:]
    return directives


def verify_https_zero_upload(url: str, report: ExternalProofReport, observatory_json_url: str | None = None) -> None:
    ok_url, msg = validate_public_https_url(url)
    report.add("HTTPS_PUBLIC_URL", ok_url, "KILL_CRITERION", msg, {"url": url})
    if not ok_url:
        return

    try:
        status, headers, html = curl_fetch(url, include_headers=True)
    except Exception as exc:
        report.add("HTTPS_LIVE_FETCH", False, "KILL_CRITERION", f"Live HTTPS fetch failed: {exc}", {"url": url})
        return

    report.add(
        "HTTPS_LIVE_FETCH",
        status == 200 and len(html) > 200,
        "KILL_CRITERION",
        f"GET {url} returned HTTP {status} ({len(html)} bytes).",
        {"status": status, "bytes": len(html)},
    )
    if status != 200:
        return

    parser = ZeroUploadHTMLParser()
    parser.feed(html)

    # Check CSP from either HTTP header or HTML <meta>
    csp_raw = headers.get("content-security-policy") or (parser.meta_csp[0] if parser.meta_csp else "")
    csp_directives = parse_csp(csp_raw) if csp_raw else {}
    connect_src = csp_directives.get("connect-src", csp_directives.get("default-src", []))
    form_action = csp_directives.get("form-action", [])

    csp_present = bool(csp_raw)
    connect_safe = bool(connect_src) and all(
        tok.lower() in ALLOWED_CONNECT_ORIGINS for tok in connect_src
    )
    form_safe = (form_action == ["'none'"]) or (
        not any(f["method"] == "post" or f["action"].startswith("http") for f in parser.forms)
    )

    report.add(
        "ZERO_UPLOAD_STRICT_CSP",
        csp_present and connect_safe and form_safe,
        "KILL_CRITERION",
        (
            f"Strict zero-upload CSP verified (connect-src={connect_src}, form-action={form_action or 'no-post-forms'})."
            if (csp_present and connect_safe and form_safe)
            else f"CSP violation or missing CSP: present={csp_present}, connect-src={connect_src}, form-action={form_action}"
        ),
        {"csp_raw": csp_raw, "connect_src": connect_src, "form_action": form_action, "forms": parser.forms},
    )

    # Scan HTML inline scripts + same-origin external scripts for BOM upload sinks
    parsed_base = urlparse(url)
    sink_hits: list[dict[str, Any]] = []
    scripts_checked = 0

    for idx, code in enumerate(parser.inline_scripts):
        scripts_checked += 1
        for rule_name, pat in UPLOAD_SINK_PATTERNS:
            if pat.search(code):
                sink_hits.append({"source": f"inline_script[{idx}]", "rule": rule_name})

    for src in parser.script_srcs:
        resolved = urljoin(url, src)
        p_src = urlparse(resolved)
        if p_src.hostname != parsed_base.hostname:
            sink_hits.append({"source": resolved, "rule": "THIRD_PARTY_SCRIPT_ORIGIN"})
            continue
        try:
            sc, _, js_code = curl_fetch(resolved, include_headers=False)
            if sc != 200:
                sink_hits.append({"source": resolved, "rule": f"SCRIPT_HTTP_{sc}"})
                continue
            scripts_checked += 1
            for rule_name, pat in UPLOAD_SINK_PATTERNS:
                if pat.search(js_code):
                    sink_hits.append({"source": resolved, "rule": rule_name})
        except Exception as exc:
            sink_hits.append({"source": resolved, "rule": f"SCRIPT_FETCH_ERROR: {exc}"})

    # Also ensure zero <form method="post">
    post_forms = [f for f in parser.forms if f["method"] == "post"]
    report.add(
        "ZERO_UPLOAD_NO_EXFIL_SINKS",
        len(sink_hits) == 0 and len(post_forms) == 0,
        "KILL_CRITERION",
        (
            f"Audited {scripts_checked} client script(s) & {len(parser.forms)} form(s): zero upload/POST/sendBeacon/WebSocket sinks."
            if (not sink_hits and not post_forms)
            else f"Detected potential upload sinks or POST forms: sinks={sink_hits}, post_forms={post_forms}"
        ),
        {"scripts_checked": scripts_checked, "sink_hits": sink_hits, "post_forms": post_forms},
    )

    report.https_result = {
        "url": url,
        "http_status": status,
        "bytes": len(html),
        "csp_present": csp_present,
        "connect_src": connect_src,
        "scripts_checked": scripts_checked,
        "sink_hits": sink_hits,
    }

    if observatory_json_url:
        ok_obs, obs_msg = validate_public_https_url(observatory_json_url)
        if not ok_obs:
            report.add("OBSERVATORY_FEED_URL", False, "HIGH", obs_msg, {"url": observatory_json_url})
            return
        try:
            sc, _, raw_json = curl_fetch(observatory_json_url)
            obs_data = json.loads(raw_json)
            complexes = (
                obs_data
                if isinstance(obs_data, list)
                else obs_data.get("complexes")
                or obs_data.get("facilities")
                or obs_data.get("chokepoints")
                or []
            )
            count = len(complexes) if isinstance(complexes, list) else 0
            report.add(
                "OBSERVATORY_LIVE_COMPLEXES",
                sc == 200 and count >= 100,
                "KILL_CRITERION",
                f"Live observatory feed returned {count} tracked Tier-3 complexes.",
                {"url": observatory_json_url, "count": count},
            )
        except Exception as exc:
            report.add(
                "OBSERVATORY_LIVE_COMPLEXES",
                False,
                "HIGH",
                f"Failed to fetch/parse observatory JSON: {exc}",
                {"url": observatory_json_url},
            )


def verify_rfc6962_inclusion(body_b64: str, inclusion_proof: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    """Verify RFC 6962 / Trillian SHA-256 Merkle inclusion proof & checkpoint root."""
    leaf_bytes = base64.b64decode(body_b64)
    cur = hashlib.sha256(b"\x00" + leaf_bytes).digest()
    fn = int(inclusion_proof["logIndex"])
    sn = int(inclusion_proof["treeSize"]) - 1
    expected_root = str(inclusion_proof["rootHash"]).lower()

    for h_hex in inclusion_proof.get("hashes", []):
        sibling = bytes.fromhex(h_hex)
        if sn == 0:
            return False, {"error": "Proof contains extra hashes beyond tree root"}
        if (fn & 1) == 1 or fn == sn:
            cur = hashlib.sha256(b"\x01" + sibling + cur).digest()
            while (fn & 1) == 0 and fn != 0:
                fn >>= 1
                sn >>= 1
        else:
            cur = hashlib.sha256(b"\x01" + cur + sibling).digest()
        fn >>= 1
        sn >>= 1

    computed_root = cur.hex()
    root_match = computed_root == expected_root

    checkpoint = str(inclusion_proof.get("checkpoint", "")).strip().splitlines()
    checkpoint_root_match = False
    if len(checkpoint) >= 3:
        try:
            cp_root_hex = base64.b64decode(checkpoint[2]).hex()
            checkpoint_root_match = cp_root_hex == expected_root
        except Exception:
            checkpoint_root_match = False

    return (root_match and checkpoint_root_match), {
        "computed_root": computed_root,
        "expected_root": expected_root,
        "root_match": root_match,
        "checkpoint_root_match": checkpoint_root_match,
        "tree_size": inclusion_proof.get("treeSize"),
    }


def openssl_verify_ecdsa_sha256(pub_pem: str, signature_bytes: bytes, payload_bytes: bytes) -> tuple[bool, str]:
    """Verify ECDSA-SHA256 signature using system OpenSSL CLI (zero Python crypto deps required)."""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".pem") as fpub, \
         tempfile.NamedTemporaryFile(mode="wb", suffix=".sig") as fsig, \
         tempfile.NamedTemporaryFile(mode="wb", suffix=".dat") as fdat:
        fpub.write(pub_pem)
        fpub.flush()
        fsig.write(signature_bytes)
        fsig.flush()
        fdat.write(payload_bytes)
        fdat.flush()
        proc = subprocess.run(
            ["openssl", "dgst", "-sha256", "-verify", fpub.name, "-signature", fsig.name, fdat.name],
            capture_output=True,
            text=True,
            check=False,
        )
        ok = proc.returncode == 0 and "Verified OK" in proc.stdout
        return ok, (proc.stdout.strip() or proc.stderr.strip())


def verify_rekor_entries(
    targets: list[dict[str, Any]],
    root: Path,
    report: ExternalProofReport,
) -> None:
    if not targets:
        report.add(
            "REKOR_PROOFS_PRESENT",
            False,
            "KILL_CRITERION",
            "No Rekor proofs supplied via --log-index, SQLite rekor_proofs, or WISH_STATE.json.",
        )
        return

    try:
        sc, _, rekor_pub_pem = curl_fetch(f"{REKOR_BASE}/log/publicKey")
        if sc != 200 or "BEGIN PUBLIC KEY" not in rekor_pub_pem:
            raise RuntimeError(f"Unexpected publicKey response (HTTP {sc})")
    except Exception as exc:
        report.add(
            "REKOR_PUBLIC_KEY_FETCH",
            False,
            "KILL_CRITERION",
            f"Failed to fetch live Rekor public key: {exc}",
        )
        return

    verified_count = 0
    for tgt in targets:
        log_index = tgt.get("log_index")
        expected_uuid = tgt.get("uuid")
        expected_sha256 = (tgt.get("artifact_sha256") or "").lower()
        artifact_path = tgt.get("artifact_path")

        if log_index is not None:
            query_url = f"{REKOR_BASE}/log/entries?logIndex={log_index}"
        elif expected_uuid:
            query_url = f"{REKOR_BASE}/log/entries/{expected_uuid}"
        else:
            continue

        entry_res: dict[str, Any] = {
            "query_url": query_url,
            "expected_log_index": log_index,
            "expected_uuid": expected_uuid,
            "expected_sha256": expected_sha256,
            "verified": False,
        }

        try:
            sc, _, raw = curl_fetch(query_url)
            if sc != 200:
                entry_res["error"] = f"HTTP {sc}"
                report.rekor_results.append(entry_res)
                continue
            payload = json.loads(raw)
            uuid, entry = next(iter(payload.items()))
            entry_res["actual_uuid"] = uuid
            entry_res["actual_log_index"] = entry.get("logIndex")
            entry_res["integrated_time"] = entry.get("integratedTime")

            # 1. Match claimed logIndex / UUID if provided
            id_match = True
            if log_index is not None and int(entry.get("logIndex", -1)) != int(log_index):
                id_match = False
            if expected_uuid and expected_uuid not in {uuid, uuid[-64:]}:
                id_match = False

            # 2. Verify RFC 6962 Merkle inclusion proof
            verification = entry.get("verification", {})
            ip = verification.get("inclusionProof", {})
            merkle_ok, merkle_info = verify_rfc6962_inclusion(entry["body"], ip)
            entry_res["merkle_verified"] = merkle_ok
            entry_res["merkle"] = merkle_info

            # 3. Verify Rekor Signed Entry Timestamp (SET) against official Rekor public key
            set_payload = json.dumps(
                {
                    "body": entry["body"],
                    "integratedTime": entry["integratedTime"],
                    "logID": entry["logID"],
                    "logIndex": entry["logIndex"],
                },
                separators=(",", ":"),
                sort_keys=True,
            ).encode("utf-8")
            set_sig = base64.b64decode(verification["signedEntryTimestamp"])
            set_ok, set_msg = openssl_verify_ecdsa_sha256(rekor_pub_pem, set_sig, set_payload)
            entry_res["set_verified"] = set_ok
            entry_res["set_detail"] = set_msg

            # 4. Decode hashedrekord body & verify artifact SHA-256 (+ local file + signer sig if available)
            body_obj = json.loads(base64.b64decode(entry["body"]).decode("utf-8"))
            entry_res["body_kind"] = body_obj.get("kind")
            hash_match = True
            disk_hash_match: bool | None = None
            signer_sig_ok: bool | None = None

            if body_obj.get("kind") == "hashedrekord":
                spec = body_obj.get("spec", {})
                rekor_hash = str(spec.get("data", {}).get("hash", {}).get("value", "")).lower()
                entry_res["rekor_artifact_sha256"] = rekor_hash
                if expected_sha256:
                    hash_match = rekor_hash == expected_sha256

                if artifact_path:
                    fpath = Path(artifact_path)
                    if not fpath.is_absolute():
                        fpath = root / fpath
                    if fpath.exists() and fpath.is_file():
                        file_bytes = fpath.read_bytes()
                        disk_sha = hashlib.sha256(file_bytes).hexdigest()
                        disk_hash_match = disk_sha == rekor_hash
                        entry_res["disk_sha256"] = disk_sha
                        entry_res["disk_hash_match"] = disk_hash_match
                        # Also verify signer signature over raw artifact file
                        sig_b64 = spec.get("signature", {}).get("content", "")
                        pub_b64 = spec.get("signature", {}).get("publicKey", {}).get("content", "")
                        if sig_b64 and pub_b64:
                            signer_pub_pem = base64.b64decode(pub_b64).decode("utf-8")
                            signer_sig_ok, signer_msg = openssl_verify_ecdsa_sha256(
                                signer_pub_pem,
                                base64.b64decode(sig_b64),
                                file_bytes,
                            )
                            entry_res["signer_signature_verified"] = signer_sig_ok
                            entry_res["signer_signature_detail"] = signer_msg
            elif expected_sha256:
                hash_match = False

            all_ok = (
                id_match
                and merkle_ok
                and set_ok
                and hash_match
                and (disk_hash_match is not False)
                and (signer_sig_ok is not False)
            )
            entry_res["verified"] = all_ok
            if all_ok:
                verified_count += 1
        except Exception as exc:
            entry_res["error"] = str(exc)

        report.rekor_results.append(entry_res)

    report.add(
        "REKOR_CRYPTOGRAPHIC_VERIFICATION",
        verified_count == len(targets) and verified_count > 0,
        "KILL_CRITERION",
        f"Independently verified {verified_count}/{len(targets)} Sigstore Rekor entries (RFC 6962 Merkle + Rekor SET ECDSA + artifact SHA-256).",
        {"verified_count": verified_count, "total_checked": len(targets)},
    )


def verify_github_ci(gh_repo: str, report: ExternalProofReport) -> None:
    url = f"https://api.github.com/repos/{gh_repo}/actions/runs?status=completed&per_page=10"
    try:
        sc, _, raw = curl_fetch(url)
        if sc != 200:
            report.add("GITHUB_ACTIONS_CI", False, "HIGH", f"GitHub Actions API returned HTTP {sc} for {gh_repo}")
            return
        data = json.loads(raw)
        runs = data.get("workflow_runs", [])
        passing = [
            {
                "id": r.get("id"),
                "name": r.get("name"),
                "conclusion": r.get("conclusion"),
                "html_url": r.get("html_url"),
                "updated_at": r.get("updated_at"),
            }
            for r in runs
            if r.get("conclusion") == "success"
        ]
        report.github_ci_result = {"repo": gh_repo, "total_completed": len(runs), "passing_runs": passing[:5]}
        report.add(
            "GITHUB_ACTIONS_CI",
            len(passing) >= 1,
            "HIGH",
            f"Found {len(passing)} passing public GitHub Actions workflow run(s) on {gh_repo}.",
            {"passing_count": len(passing), "latest": passing[0] if passing else None},
        )
    except Exception as exc:
        report.add("GITHUB_ACTIONS_CI", False, "HIGH", f"GitHub Actions check failed: {exc}")


def load_rekor_targets(db_path: Path | None, root: Path, cli_log_indices: list[int]) -> list[dict[str, Any]]:
    targets: list[dict[str, Any]] = []
    seen: set[tuple[Any, Any]] = set()

    for idx in cli_log_indices:
        key = (idx, None)
        if key not in seen:
            seen.add(key)
            targets.append({"log_index": idx, "source": "cli"})

    if db_path and db_path.exists():
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            tbl = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='rekor_proofs'"
            ).fetchone()
            if tbl:
                for row in conn.execute(
                    "SELECT rekor_log_index, rekor_uuid, artifact_sha256, artifact_path FROM rekor_proofs"
                ).fetchall():
                    key = (row["rekor_log_index"], row["rekor_uuid"])
                    if key not in seen:
                        seen.add(key)
                        targets.append(
                            {
                                "log_index": row["rekor_log_index"],
                                "uuid": row["rekor_uuid"],
                                "artifact_sha256": row["artifact_sha256"],
                                "artifact_path": row["artifact_path"],
                                "source": "sqlite:rekor_proofs",
                            }
                        )
        finally:
            conn.close()

    # Also inspect WISH_STATE.json for any Rekor URLs
    ws = root / "WISH_STATE.json"
    if ws.exists():
        try:
            data = json.loads(ws.read_text(encoding="utf-8"))
            for rcpt in data.get("receipts", []):
                proof = str(rcpt.get("proof_url_or_hash", ""))
                if "rekor.sigstore.dev" in proof:
                    parsed = urlparse(proof)
                    qs = parse_qs(parsed.query)
                    if "logIndex" in qs:
                        idx = int(qs["logIndex"][0])
                        if all(t.get("log_index") != idx for t in targets):
                            targets.append({"log_index": idx, "source": "WISH_STATE.json"})
                    elif "/entries/" in parsed.path:
                        uuid = parsed.path.rsplit("/entries/", 1)[-1].strip("/")
                        if uuid and all(t.get("uuid") != uuid for t in targets):
                            targets.append({"uuid": uuid, "source": "WISH_STATE.json"})
        except Exception:
            pass

    return targets


def main() -> int:
    parser = argparse.ArgumentParser(description="WISH-P08 Independent External HTTPS, Zero-Upload & Rekor Verifier")
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--url", type=str, default=None, help="Live public HTTPS URL of deployed portal")
    parser.add_argument("--observatory-json", type=str, default=None, help="Live HTTPS URL of observatory JSON feed")
    parser.add_argument("--log-index", type=int, action="append", default=[], help="Rekor logIndex to verify")
    parser.add_argument("--skip-rekor", action="store_true", help="Skip Rekor check")
    parser.add_argument("--gh-repo", type=str, default=None, help="Public GitHub repo (owner/name) to verify Actions CI")
    parser.add_argument("--json", action="store_true", help="Emit JSON report")
    args = parser.parse_args()

    root = args.root.resolve()
    report = ExternalProofReport(
        checked_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )

    if args.url:
        verify_https_zero_upload(args.url, report, observatory_json_url=args.observatory_json)

    if not args.skip_rekor:
        targets = load_rekor_targets(args.db, root, args.log_index)
        verify_rekor_entries(targets, root, report)

    if args.gh_repo:
        verify_github_ci(args.gh_repo, report)

    if not args.url and args.skip_rekor and not args.gh_repo:
        report.add("NO_CHECKS_SPECIFIED", False, "HIGH", "Specify at least one of --url, Rekor proofs, or --gh-repo.")

    if args.json:
        print(json.dumps(asdict(report), indent=2))
    else:
        status = "PASS" if report.passed else "FAIL"
        print(f"[WISH-P08 EXTERNAL PROOFS AUDIT] {status}")
        print(f"  Checked At : {report.checked_at}")
        for chk in report.checks:
            mark = "PASS" if chk.passed else "FAIL"
            print(f"  [{mark}] ({chk.severity}) {chk.check_id}: {chk.detail}")
        for rr in report.rekor_results:
            print(
                f"  Rekor logIndex={rr.get('actual_log_index', rr.get('expected_log_index'))} "
                f"verified={rr.get('verified')} merkle={rr.get('merkle_verified')} "
                f"set={rr.get('set_verified')} kind={rr.get('body_kind')}"
            )

    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
