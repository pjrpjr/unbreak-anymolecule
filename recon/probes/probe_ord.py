#!/usr/bin/env python3
"""Live probe for Open Reaction Database (ORD) GitHub repo & sample .pb.gz file."""
import gzip
import json
import time
import urllib.request
from pathlib import Path

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"
SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
HEADERS = {"User-Agent": "UnbreakAnyMolecule-Recon/1.0", "Accept": "application/vnd.github+json"}


def fetch_json(url: str):
    t0 = time.time()
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return {
            "status": resp.status,
            "elapsed_ms": round((time.time() - t0) * 1000, 1),
            "rate_limit_remaining": resp.headers.get("X-RateLimit-Remaining"),
            "rate_limit_limit": resp.headers.get("X-RateLimit-Limit"),
            "data": json.loads(resp.read().decode("utf-8")),
        }


def main():
    out = {}
    repo = fetch_json("https://api.github.com/repos/open-reaction-database/ord-data")
    out["repo"] = {
        "full_name": repo["data"]["full_name"],
        "default_branch": repo["data"]["default_branch"],
        "size_kb": repo["data"]["size"],
        "pushed_at": repo["data"]["pushed_at"],
        "rate_limit_remaining": repo["rate_limit_remaining"],
        "rate_limit_limit": repo["rate_limit_limit"],
    }

    root = fetch_json("https://api.github.com/repos/open-reaction-database/ord-data/contents")
    out["root_entries"] = [{"name": e["name"], "type": e["type"], "size": e.get("size")} for e in root["data"]]

    data_dir = fetch_json("https://api.github.com/repos/open-reaction-database/ord-data/contents/data")
    out["data_shard_count"] = len(data_dir["data"])
    out["data_shards_sample"] = [e["name"] for e in data_dir["data"][:15]]

    # Inspect shard 00
    shard00 = fetch_json("https://api.github.com/repos/open-reaction-database/ord-data/contents/data/00")
    out["shard_00_count"] = len(shard00["data"])
    out["shard_00_files"] = [
        {"name": e["name"], "size": e["size"], "download_url": e["download_url"]}
        for e in shard00["data"][:10]
    ]

    # Check if there is a dataset index / README / metadata
    # Pick smallest .pb.gz in shard 00 to download as sample
    pb_files = [e for e in shard00["data"] if e["name"].endswith(".pb.gz")]
    if pb_files:
        smallest = sorted(pb_files, key=lambda x: x["size"])[0]
        raw_url = smallest["download_url"]
        t0 = time.time()
        req = urllib.request.Request(raw_url, headers={"User-Agent": "UnbreakAnyMolecule-Recon/1.0"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            gz_bytes = resp.read()
        raw_pb = gzip.decompress(gz_bytes)
        sample_path = SAMPLES_DIR / smallest["name"]
        sample_path.write_bytes(gz_bytes)
        out["sample_pb_gz"] = {
            "name": smallest["name"],
            "download_url": raw_url,
            "compressed_bytes": len(gz_bytes),
            "decompressed_bytes": len(raw_pb),
            "elapsed_ms": round((time.time() - t0) * 1000, 1),
            "saved_to": str(sample_path),
            "printable_ascii_preview": "".join(chr(b) if 32 <= b < 127 else "." for b in raw_pb[:400]),
        }

    # Check ord-schema repo latest release on GitHub / PyPI
    pypi = fetch_json("https://pypi.org/pypi/ord-schema/json")
    info = pypi["data"]["info"]
    out["ord_schema_pypi"] = {
        "version": info["version"],
        "requires_python": info.get("requires_python"),
        "requires_dist": info.get("requires_dist"),
        "summary": info.get("summary"),
    }

    (SAMPLES_DIR / "ord_probe_result.json").write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
