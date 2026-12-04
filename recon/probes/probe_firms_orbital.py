#!/usr/bin/env python3
"""Live probe for NASA FIRMS VIIRS NRT CSVs (no API key), NOAA EOG Nightfire, and Element84 Earth Search STAC."""
import csv
import io
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"
SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
HEADERS = {"User-Agent": "UnbreakAnyMolecule-Recon/1.0"}


def probe_firms_csv(name: str, url: str, save_sample: bool = False):
    t0 = time.time()
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            content_len = resp.headers.get("Content-Length")
            last_mod = resp.headers.get("Last-Modified")
            # For 7d files, read first 100KB to check headers/sample; for 24h read all to get exact row count
            if "_7d.csv" in url and not save_sample:
                chunk = resp.read(65536).decode("utf-8", errors="replace")
                lines = chunk.splitlines()
                return {
                    "url": url,
                    "status": resp.status,
                    "elapsed_ms": round((time.time() - t0) * 1000, 1),
                    "content_length_bytes": int(content_len) if content_len and content_len.isdigit() else content_len,
                    "last_modified": last_mod,
                    "header": lines[0].split(",") if lines else [],
                    "sample_rows": lines[1:4],
                }
            raw = resp.read().decode("utf-8", errors="replace")
            lines = raw.splitlines()
            if save_sample:
                (SAMPLES_DIR / f"firms_{name}_head20.csv").write_text("\n".join(lines[:21]) + "\n")
            return {
                "url": url,
                "status": resp.status,
                "elapsed_ms": round((time.time() - t0) * 1000, 1),
                "bytes_downloaded": len(raw.encode("utf-8")),
                "last_modified": last_mod,
                "row_count": max(0, len(lines) - 1),
                "header": lines[0].split(",") if lines else [],
                "sample_rows": lines[1:4],
            }
    except Exception as e:
        return {"url": url, "error": str(e)}


def main():
    firms_urls = [
        ("suomi_24h", "https://firms.modaps.eosdis.nasa.gov/data/active_fire/suomi-npp-viirs-c2/csv/SUOMI_VIIRS_C2_Global_24h.csv", True),
        ("noaa20_24h", "https://firms.modaps.eosdis.nasa.gov/data/active_fire/noaa-20-viirs-c2/csv/J1_VIIRS_C2_Global_24h.csv", True),
        ("noaa21_24h", "https://firms.modaps.eosdis.nasa.gov/data/active_fire/noaa-21-viirs-c2/csv/J2_VIIRS_C2_Global_24h.csv", True),
        ("suomi_48h", "https://firms.modaps.eosdis.nasa.gov/data/active_fire/suomi-npp-viirs-c2/csv/SUOMI_VIIRS_C2_Global_48h.csv", False),
        ("suomi_7d", "https://firms.modaps.eosdis.nasa.gov/data/active_fire/suomi-npp-viirs-c2/csv/SUOMI_VIIRS_C2_Global_7d.csv", False),
        ("noaa20_7d", "https://firms.modaps.eosdis.nasa.gov/data/active_fire/noaa-20-viirs-c2/csv/J1_VIIRS_C2_Global_7d.csv", False),
        ("noaa21_7d", "https://firms.modaps.eosdis.nasa.gov/data/active_fire/noaa-21-viirs-c2/csv/J2_VIIRS_C2_Global_7d.csv", False),
        ("suomi_usa_7d", "https://firms.modaps.eosdis.nasa.gov/data/active_fire/suomi-npp-viirs-c2/csv/SUOMI_VIIRS_C2_USA_contiguous_and_Hawaii_7d.csv", False),
    ]
    out = {"firms": {}, "eog_nightfire": {}, "element84_stac": {}}
    for name, url, save in firms_urls:
        out["firms"][name] = probe_firms_csv(name, url, save_sample=save)

    # Probe NOAA EOG VIIRS Nightfire public pages/directories
    for label, u in [
        ("vnf_landing", "https://eogdata.mines.edu/products/vnf/"),
        ("vnf_v30_index", "https://eogdata.mines.edu/nighttime_light/annual/v21/"),
        ("vnf_global_data", "https://eogdata.mines.edu/wwwdata/viirs_products/vnf/v30/"),
    ]:
        try:
            req = urllib.request.Request(u, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=15) as r:
                txt = r.read(2000).decode("utf-8", errors="replace")
                out["eog_nightfire"][label] = {
                    "url": u,
                    "status": r.status,
                    "content_type": r.headers.get("Content-Type"),
                    "snippet": txt[:400],
                }
        except Exception as e:
            out["eog_nightfire"][label] = {"url": u, "error": str(e)}

    # Probe Element84 Earth Search STAC search over Geismar LA chemical corridor (-91.05, 30.20)
    try:
        stac_url = "https://earth-search.aws.element84.com/v1/search"
        payload = json.dumps({
            "collections": ["sentinel-2-l2a", "landsat-c2-l2"],
            "bbox": [-91.10, 30.18, -90.98, 30.25],
            "limit": 3,
        }).encode("utf-8")
        req = urllib.request.Request(
            stac_url,
            data=payload,
            headers={**HEADERS, "Content-Type": "application/json"},
            method="POST",
        )
        t0 = time.time()
        with urllib.request.urlopen(req, timeout=20) as r:
            body = json.loads(r.read().decode("utf-8"))
            feats = body.get("features", [])
            out["element84_stac"]["search_geismar_la"] = {
                "url": stac_url,
                "status": r.status,
                "elapsed_ms": round((time.time() - t0) * 1000, 1),
                "matched": body.get("context", {}),
                "sample_items": [
                    {
                        "id": f["id"],
                        "collection": f.get("collection"),
                        "datetime": f.get("properties", {}).get("datetime"),
                        "cloud_cover": f.get("properties", {}).get("eo:cloud_cover"),
                        "asset_keys": list(f.get("assets", {}).keys())[:10],
                    }
                    for f in feats
                ],
            }
            (SAMPLES_DIR / "element84_stac_geismar_sample.json").write_text(json.dumps(body, indent=2)[:15000])
    except Exception as e:
        out["element84_stac"]["error"] = str(e)

    (SAMPLES_DIR / "firms_orbital_probe_result.json").write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
