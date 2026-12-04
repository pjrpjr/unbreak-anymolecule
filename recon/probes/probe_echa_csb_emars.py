#!/usr/bin/env python3
"""Deep live probe for ECHA CHEM JSON API, US CSB investigations & Incident Reporting Rule data, EU eMARS, and EPA FRS/RMP."""
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"
SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
HEADERS = {"User-Agent": "UnbreakAnyMolecule-Recon/1.0", "Accept": "application/json, text/html;q=0.9"}


def fetch(url: str, timeout: int = 25, max_bytes: int = 250000):
    t0 = time.time()
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(max_bytes)
            return {
                "url": url,
                "status": resp.status,
                "elapsed_ms": round((time.time() - t0) * 1000, 1),
                "content_type": resp.headers.get("Content-Type"),
                "body": raw.decode("utf-8", errors="replace"),
            }
    except urllib.error.HTTPError as e:
        eb = ""
        try:
            eb = e.read(2000).decode("utf-8", errors="replace")
        except Exception:
            pass
        return {"url": url, "status": e.code, "error": str(e), "snippet": eb[:500]}
    except Exception as e:
        return {"url": url, "error": str(e)}


def main():
    out = {"echa_chem": {}, "csb": {}, "emars": {}, "epa_rmp_check": {}}

    # 1. ECHA CHEM live JSON API probe
    for label, cas in [("hf", "7664-39-3"), ("nmp", "872-50-4"), ("mdi", "101-68-8")]:
        u = f"https://chem.echa.europa.eu/api-substance/v1/substance?searchText={urllib.parse.quote(cas)}&pageIndex=1&pageSize=5"
        r = fetch(u)
        if "body" in r:
            try:
                data = json.loads(r["body"])
                out["echa_chem"][f"search_{label}"] = {
                    "url": u,
                    "status": r["status"],
                    "elapsed_ms": r["elapsed_ms"],
                    "top_keys": list(data.keys()) if isinstance(data, dict) else type(data).__name__,
                    "sample": data,
                }
                if label == "hf":
                    (SAMPLES_DIR / "echa_chem_hf_search.json").write_text(json.dumps(data, indent=2)[:25000])
            except Exception as e:
                out["echa_chem"][f"search_{label}"] = {"status": r["status"], "parse_err": str(e), "snippet": r["body"][:400]}
        else:
            out["echa_chem"][f"search_{label}"] = r

    # Check if ECHA CHEM has a dossier/registration or bulk endpoint listed in its public JS config
    cfg = fetch("https://chem.echa.europa.eu/assets/config/config.json")
    if "body" in cfg:
        out["echa_chem"]["config_json"] = {"status": cfg["status"], "body": cfg["body"][:2000]}
    else:
        # Check index HTML for script URLs or API paths
        home = fetch("https://chem.echa.europa.eu/")
        if "body" in home:
            scripts = re.findall(r'src="([^"]+\.js)"', home["body"])
            out["echa_chem"]["home_scripts"] = scripts[:10]

    # Try ECHA CHEM dossier/reach API with RML ID if found from HF search
    hf_data = out["echa_chem"].get("search_hf", {}).get("sample")
    if isinstance(hf_data, dict):
        items = hf_data.get("items") or hf_data.get("substances") or hf_data.get("content") or []
        if items and isinstance(items, list):
            first = items[0]
            rml = first.get("rmlId") or first.get("substanceIndex", {}).get("rmlId") or first.get("id")
            out["echa_chem"]["discovered_rml_id"] = rml
            if rml:
                for ep_name, ep_url in [
                    ("substance_detail", f"https://chem.echa.europa.eu/api-substance/v1/substance/{rml}"),
                    ("dossiers_v1", f"https://chem.echa.europa.eu/api-dossier/v1/dossiers?rmlId={rml}"),
                    ("reach_reg_v1", f"https://chem.echa.europa.eu/api-reach-registrations/v1/registrations?rmlId={rml}"),
                ]:
                    rr = fetch(ep_url)
                    if "body" in rr:
                        out["echa_chem"][ep_name] = {"url": ep_url, "status": rr["status"], "snippet": rr["body"][:800]}
                        if rr["status"] == 200:
                            (SAMPLES_DIR / f"echa_chem_{ep_name}.json").write_text(rr["body"][:25000])
                    else:
                        out["echa_chem"][ep_name] = rr

    # 2. CSB Current, Completed, and Incident Reporting Rule pages
    for k, u in [
        ("current", "https://www.csb.gov/investigations/current-investigations/?Type=1"),
        ("completed_p1", "https://www.csb.gov/investigations/completed-investigations/?Type=2"),
        ("irr_page", "https://www.csb.gov/news/incident-report-rule-form-/"),
        ("irr_data", "https://www.csb.gov/investigations/incident-reporting-rule-data/"),
    ]:
        r = fetch(u, max_bytes=300000)
        if "body" in r:
            body = r["body"]
            # Extract investigation cards/links
            inv_links = re.findall(r'<a[^>]+href="(/(?:investigations/)?[^"]+)"[^>]*>\s*([^<]{10,160})\s*</a>', body)
            # Filter out nav links
            cleaned = []
            for href, text in inv_links:
                t = re.sub(r"\s+", " ", text).strip()
                if any(skip in href for skip in ["/news/", "/recommendations/", "/media-room/", "/about-", "/subscribe", "Type="]):
                    continue
                if len(t) > 15 and href.count("/") <= 3 and href.endswith("/"):
                    cleaned.append({"href": href, "title": t})
            # Also find xlsx/csv/pdf links
            files = sorted(set(re.findall(r'href="([^"]+\.(?:xlsx|xls|csv|zip))"', body, re.I)))
            out["csb"][k] = {
                "url": u,
                "status": r["status"],
                "elapsed_ms": r["elapsed_ms"],
                "investigation_links_count": len(cleaned),
                "investigation_links_sample": cleaned[:10],
                "data_file_links": files[:10],
            }
            if k == "current":
                (SAMPLES_DIR / "csb_current_investigations.html").write_text(body[:40000])
        else:
            out["csb"][k] = r

    # 3. eMARS accident search page inspection
    em = fetch("https://emars.jrc.ec.europa.eu/en/emars/accident/search", max_bytes=200000)
    if "body" in em:
        body = em["body"]
        forms = re.findall(r'<form[^>]+action="([^"]*)"[^>]*method="([^"]*)"', body, re.I)
        links = sorted(set(re.findall(r'href="([^"]*(?:accident|export|csv|xml|json)[^"]*)"', body, re.I)))
        out["emars"]["search_page"] = {
            "status": em["status"],
            "forms": forms[:5],
            "relevant_links": links[:15],
        }
    else:
        out["emars"]["search_page"] = em

    # 4. EPA FRS program acronyms & RMP check
    for k, u in [
        ("frs_pgm_sample", "https://data.epa.gov/efservice/frs_program_facility/rows/0:5/json"),
        ("frs_tris", "https://data.epa.gov/efservice/frs_program_facility/pgm_sys_acrnm/TRIS/rows/0:2/json"),
        ("frs_rmp_interest", "https://data.epa.gov/efservice/frs_interest/pgm_sys_acrnm/RMP/rows/0:2/json"),
        ("epa_rmp_echo", "https://echodata.epa.gov/echo/echo_rest_services.get_facilities?output=JSON&p_rmp=Y&p_st=LA&responseset=3"),
    ]:
        r = fetch(u, timeout=30)
        if "body" in r:
            try:
                j = json.loads(r["body"])
                out["epa_rmp_check"][k] = {
                    "url": u,
                    "status": r["status"],
                    "len_or_keys": len(j) if isinstance(j, list) else list(j.keys()),
                    "sample": j[0] if isinstance(j, list) and j else (j.get("Results", {}).get("QueryRows") if isinstance(j, dict) else j),
                }
            except Exception as e:
                out["epa_rmp_check"][k] = {"url": u, "status": r["status"], "parse_err": str(e)}
        else:
            out["epa_rmp_check"][k] = r

    (SAMPLES_DIR / "echa_csb_emars_probe_result.json").write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2)[:8000])


if __name__ == "__main__":
    main()
