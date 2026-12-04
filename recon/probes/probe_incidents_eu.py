#!/usr/bin/env python3
"""Live probe for EU ECHA CHEM, EEA E-PRTR, US CSB, OSHA severe injury, and EU Seveso/eMARS."""
import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"
SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
HEADERS = {
    "User-Agent": "UnbreakAnyMolecule-Recon/1.0 (+https://github.com/unbreak-anymolecule)",
    "Accept": "text/html,application/xhtml+xml,application/json,application/xml;q=0.9,*/*;q=0.8",
}


def probe(url: str, timeout: int = 25, max_bytes: int = 150000):
    t0 = time.time()
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(max_bytes)
            txt = raw.decode("utf-8", errors="replace")
            # Detect CAPTCHA / Cloudflare / Turnstile / bot blocks honestly
            lower = txt.lower()
            bot_signals = [
                sig for sig in [
                    "cf-turnstile", "challenges.cloudflare.com", "just a moment...",
                    "recaptcha", "hcaptcha", "captcha", "access denied", "attention required",
                    "bot protection", "incapsula", "akamai"
                ]
                if sig in lower
            ]
            return {
                "url": url,
                "final_url": resp.geturl(),
                "status": resp.status,
                "elapsed_ms": round((time.time() - t0) * 1000, 1),
                "content_type": resp.headers.get("Content-Type"),
                "content_length": resp.headers.get("Content-Length"),
                "bytes_read": len(raw),
                "bot_or_captcha_signals": bot_signals,
                "body": txt,
            }
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read(2000).decode("utf-8", errors="replace")
        except Exception:
            pass
        lower = err_body.lower()
        bot_signals = [
            sig for sig in ["cf-turnstile", "cloudflare", "captcha", "access denied", "bot"]
            if sig in lower
        ]
        return {
            "url": url,
            "status": e.code,
            "error": str(e),
            "bot_or_captcha_signals": bot_signals,
            "snippet": err_body[:400],
        }
    except Exception as e:
        return {"url": url, "error": str(e)}


def main():
    targets = {
        "echa_chem_home": "https://chem.echa.europa.eu/",
        "echa_chem_api_probe": "https://chem.echa.europa.eu/api-substance/v1/substance?pageIndex=1&pageSize=5",
        "echa_chem_bulk_probe": "https://chem.echa.europa.eu/reach-registrations",
        "eea_industry_home": "https://industry.eea.europa.eu/",
        "eea_datahub_eprtr": "https://www.eea.europa.eu/en/datahub/datahubitem-view/9405f714-8015-4b5b-a63c-280b82861b3d",
        "eea_discomap_eprtr": "https://discomap.eea.europa.eu/arcgis/rest/services/Industry/IndustrialReporting_v11/MapServer?f=pjson",
        "csb_investigations": "https://www.csb.gov/investigations/",
        "csb_completed": "https://www.csb.gov/investigations/completed-investigations/",
        "csb_rss": "https://www.csb.gov/rss/",
        "osha_severe_injury_page": "https://www.osha.gov/severeinjury",
        "osha_severe_injury_csv": "https://www.osha.gov/sites/default/files/2024-03/severeinjury.csv",
        "osha_severe_injury_zip": "https://www.osha.gov/severeinjury/xml/severeinjury.csv",
        "emars_home": "https://emars.jrc.ec.europa.eu/en/emars/content",
        "emars_accident_search": "https://emars.jrc.ec.europa.eu/en/emars/accident/search",
        "epa_rmp_frs_envirofacts": "https://data.epa.gov/efservice/frs_program_facility/pgm_sys_acrnm/RMP/rows/0:3/json",
    }

    summary = {}
    for k, u in targets.items():
        r = probe(u)
        body = r.pop("body", "")
        if body:
            title_m = re.search(r"<title[^>]*>(.*?)</title>", body, re.I | re.S)
            r["title"] = re.sub(r"\s+", " ", title_m.group(1)).strip() if title_m else None
            # Extract interesting csv/zip/json/api links
            dl_links = sorted(set(re.findall(r'https?://[^\s"\'<>]+(?:\.csv|\.zip|\.xlsx|\.gpkg|\.sqlite|api)[^\s"\'<>]*', body, re.I)))
            rel_dl_links = sorted(set(re.findall(r'href=["\']([^"\']+(?:\.csv|\.zip|\.xlsx|/investigations/[^"\']+))["\']', body, re.I)))
            r["download_links_sample"] = dl_links[:12]
            r["rel_links_sample"] = rel_dl_links[:12]
            r["snippet"] = body[:500]
            if k in ("csb_investigations", "csb_completed", "epa_rmp_frs_envirofacts", "osha_severe_injury_page"):
                ext = "json" if "json" in (r.get("content_type") or "") else "html"
                (SAMPLES_DIR / f"{k}_sample.{ext}").write_text(body[:25000])
        summary[k] = r

    (SAMPLES_DIR / "incidents_eu_probe_result.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps({
        k: {
            "status": v.get("status"),
            "final_url": v.get("final_url"),
            "content_type": v.get("content_type"),
            "title": v.get("title"),
            "bot_signals": v.get("bot_or_captcha_signals"),
            "dl_links": v.get("download_links_sample", [])[:4],
            "rel_links": v.get("rel_links_sample", [])[:4],
            "err": v.get("error"),
        }
        for k, v in summary.items()
    }, indent=2))


if __name__ == "__main__":
    main()
