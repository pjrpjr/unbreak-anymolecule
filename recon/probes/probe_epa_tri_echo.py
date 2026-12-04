#!/usr/bin/env python3
"""Live probe for US EPA Envirofacts TRI REST API, TRI Basic/Basic Plus CSV downloads, and EPA ECHO API."""
import json
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"
SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
HEADERS = {"User-Agent": "UnbreakAnyMolecule-Recon/1.0", "Accept": "application/json"}


def fetch(url: str, timeout: int = 30, max_bytes: int = 200000, retries: int = 3):
    last_err = None
    for attempt in range(retries):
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
                    "content_length": resp.headers.get("Content-Length"),
                    "body": raw.decode("utf-8", errors="replace"),
                }
        except Exception as e:
            last_err = str(e)
            time.sleep(1.0 * (attempt + 1))
    return {"url": url, "error": last_err}


def main():
    out = {"envirofacts_tables": {}, "envirofacts_queries": {}, "tri_basic_csv_links": {}, "echo": {}}

    # 1. Probe Envirofacts TRI core tables (check full JSON schemas!)
    tables = [
        "tri_facility",
        "tri_reporting_form",
        "tri_chem_info",
        "tri_form_r_schedule_1",
        "tri_facility_naics",
        "tri_water_stream",
        "tri_release_qty",
        "tri_transfer_qty",
        "tri_source_reduct_method",
        "tri_basic_data_file",
        "tri_facility_history",
        "mv_tri_basic_download",
    ]
    for tbl in tables:
        url = f"https://data.epa.gov/efservice/{tbl}/rows/0:2/json"
        r = fetch(url, timeout=25)
        if "body" in r:
            try:
                rows = json.loads(r["body"])
                cols = list(rows[0].keys()) if isinstance(rows, list) and rows else []
                out["envirofacts_tables"][tbl] = {
                    "url": url,
                    "status": r["status"],
                    "elapsed_ms": r["elapsed_ms"],
                    "row_count": len(rows) if isinstance(rows, list) else 0,
                    "columns": cols,
                    "sample_row": rows[0] if isinstance(rows, list) and rows else rows,
                }
                if tbl in ("tri_facility", "tri_reporting_form", "tri_chem_info", "tri_form_r_schedule_1", "tri_facility_naics"):
                    (SAMPLES_DIR / f"epa_{tbl}_sample.json").write_text(json.dumps(rows, indent=2))
            except Exception as e:
                out["envirofacts_tables"][tbl] = {"url": url, "status": r["status"], "parse_error": str(e), "snippet": r["body"][:300]}
        else:
            out["envirofacts_tables"][tbl] = r

    # 2. Test filtered Envirofacts TRI queries:
    #    - HF (CAS 7664-39-3 -> tri_chem_id 007664393) in 2023/2024
    #    - Joining tri_reporting_form + tri_facility + tri_chem_info
    #    - Filtering by reporting_year and NAICS 325180
    queries = {
        "hf_chem_info": "https://data.epa.gov/efservice/tri_chem_info/cas_chem_name/CONTAINING/HYDROGEN%20FLUORIDE/rows/0:5/json",
        "hf_by_tri_chem_id": "https://data.epa.gov/efservice/tri_chem_info/tri_chem_id/007664393/rows/0:5/json",
        "hf_forms_2023": "https://data.epa.gov/efservice/tri_reporting_form/tri_chem_id/007664393/reporting_year/2023/rows/0:5/json",
        "hf_forms_2024": "https://data.epa.gov/efservice/tri_reporting_form/tri_chem_id/007664393/reporting_year/2024/rows/0:5/json",
        "hf_forms_2023_count": "https://data.epa.gov/efservice/tri_reporting_form/tri_chem_id/007664393/reporting_year/2023/count/json",
        "hf_forms_2023_join_fac": "https://data.epa.gov/efservice/tri_reporting_form/tri_chem_id/007664393/reporting_year/2023/tri_facility/rows/0:3/json",
        "naics_325180_fac": "https://data.epa.gov/efservice/tri_facility_naics/naics_code/325180/rows/0:5/json",
        "nmp_forms_2023": "https://data.epa.gov/efservice/tri_reporting_form/tri_chem_id/000872504/reporting_year/2023/rows/0:5/json",
        "tri_reporting_form_2024_sample": "https://data.epa.gov/efservice/tri_reporting_form/reporting_year/2024/rows/0:2/json",
        "tri_reporting_form_2023_count": "https://data.epa.gov/efservice/tri_reporting_form/reporting_year/2023/count/json",
    }
    for name, url in queries.items():
        r = fetch(url, timeout=30)
        if "body" in r:
            try:
                data = json.loads(r["body"])
                out["envirofacts_queries"][name] = {
                    "url": url,
                    "status": r["status"],
                    "elapsed_ms": r["elapsed_ms"],
                    "count_or_len": len(data) if isinstance(data, list) else data,
                    "sample": data[0] if isinstance(data, list) and data else data,
                }
                if name in ("hf_forms_2023", "hf_forms_2023_join_fac"):
                    (SAMPLES_DIR / f"epa_{name}.json").write_text(json.dumps(data, indent=2))
            except Exception as e:
                out["envirofacts_queries"][name] = {"url": url, "status": r["status"], "parse_error": str(e), "snippet": r["body"][:300]}
        else:
            out["envirofacts_queries"][name] = r

    # 3. Inspect EPA TRI Basic Data Files & Basic Plus pages for direct CSV/ZIP URLs
    for page_key, page_url in [
        ("basic_page", "https://www.epa.gov/toxics-release-inventory-tri-program/tri-basic-data-files-calendar-years-1987-present"),
        ("basic_plus_page", "https://www.epa.gov/toxics-release-inventory-tri-program/tri-basic-plus-data-files-calendar-years-1987-present"),
    ]:
        r = fetch(page_url, timeout=25, max_bytes=400000)
        if "body" in r:
            links = sorted(set(re.findall(r'https?://[^\s"\'<>]+(?:\.csv|\.zip|tri_basic|mv_tri|efservice)[^\s"\'<>]*', r["body"], re.I)))
            # Also find JS/data attributes with data.epa.gov or edap-ord-data-commons or s3
            s3_links = sorted(set(re.findall(r'https?://[^\s"\'<>]*(?:data\.epa\.gov|epa\.gov/system/files|amazonaws\.com|tri_basic|basic_plus)[^\s"\'<>]*', r["body"], re.I)))
            out["tri_basic_csv_links"][page_key] = {
                "url": page_url,
                "status": r["status"],
                "csv_zip_links": links[:25],
                "epa_data_links": s3_links[:25],
            }
        else:
            out["tri_basic_csv_links"][page_key] = r

    # Also test known EPA TRI Basic Data Files direct S3 / data.epa.gov patterns
    direct_candidates = [
        "https://data.epa.gov/efservice/downloads/tri/mv_tri_basic_download/2023_US/csv",
        "https://data.epa.gov/efservice/downloads/tri/mv_tri_basic_download/2024_US/csv",
        "https://data.epa.gov/efservice/downloads/tri/mv_tri_basic_download/2022_US/csv",
        "https://data.epa.gov/efservice/downloads/tri/mv_tri_basic_download/2023_TX/csv",
    ]
    out["tri_direct_csv_tests"] = {}
    for u in direct_candidates:
        r = fetch(u, timeout=30, max_bytes=32768)
        if "body" in r:
            lines = r["body"].splitlines()
            out["tri_direct_csv_tests"][u] = {
                "status": r["status"],
                "elapsed_ms": r["elapsed_ms"],
                "content_type": r["content_type"],
                "content_length": r["content_length"],
                "header_count": len(lines[0].split(",")) if lines else 0,
                "header_preview": lines[0][:500] if lines else "",
                "row1_preview": lines[1][:400] if len(lines) > 1 else "",
            }
            if "2023_TX" in u and r["status"] == 200:
                (SAMPLES_DIR / "epa_tri_basic_2023_TX_head.csv").write_text("\n".join(lines[:10]) + "\n")
        else:
            out["tri_direct_csv_tests"][u] = r

    # 4. Probe EPA ECHO API endpoints (get_facilities -> get_qid -> get_dfr)
    echo_tests = {
        "echo_get_facilities_naics325180": "https://echodata.epa.gov/echo/echo_rest_services.get_facilities?output=JSON&p_naics=325180&p_st=LA&responseset=5",
        "echo_get_facilities_tri_flag": "https://echodata.epa.gov/echo/echo_rest_services.get_facilities?output=JSON&p_tri=Y&p_naics=3251&p_st=TX&responseset=5",
        "air_get_facilities": "https://echodata.epa.gov/echo/air_rest_services.get_facilities?output=JSON&p_naics=325180&p_st=LA&responseset=3",
        "cwa_get_facilities": "https://echodata.epa.gov/echo/cwa_rest_services.get_facilities?output=JSON&p_naics=325180&p_st=LA&responseset=3",
    }
    first_qid = None
    first_frs = None
    for name, u in echo_tests.items():
        r = fetch(u, timeout=35)
        if "body" in r:
            try:
                data = json.loads(r["body"])
                res = data.get("Results", {})
                qid = res.get("QueryID")
                facs = res.get("Facilities", [])
                out["echo"][name] = {
                    "url": u,
                    "status": r["status"],
                    "elapsed_ms": r["elapsed_ms"],
                    "QueryID": qid,
                    "QueryRows": res.get("QueryRows"),
                    "Message": res.get("Message"),
                    "returned_facilities": len(facs),
                    "facility_keys": list(facs[0].keys()) if facs else [],
                    "sample_facility": facs[0] if facs else None,
                }
                if name == "echo_get_facilities_naics325180" and qid:
                    first_qid = qid
                if facs and not first_frs:
                    first_frs = facs[0].get("RegistryID")
                if name == "echo_get_facilities_tri_flag":
                    (SAMPLES_DIR / "epa_echo_tri_tx_sample.json").write_text(json.dumps(data, indent=2)[:20000])
            except Exception as e:
                out["echo"][name] = {"url": u, "status": r["status"], "parse_error": str(e), "snippet": r["body"][:300]}
        else:
            out["echo"][name] = r

    # Test ECHO get_qid pagination & dfr_rest_services.get_dfr
    if first_qid:
        qid_url = f"https://echodata.epa.gov/echo/echo_rest_services.get_qid?output=JSON&qid={first_qid}&pageno=1&responseset=3"
        r = fetch(qid_url, timeout=30)
        if "body" in r:
            data = json.loads(r["body"])
            facs = data.get("Results", {}).get("Facilities", [])
            out["echo"]["echo_get_qid"] = {
                "url": qid_url,
                "status": r["status"],
                "elapsed_ms": r["elapsed_ms"],
                "returned_facilities": len(facs),
                "facility_keys": list(facs[0].keys()) if facs else [],
                "sample_facility": facs[0] if facs else None,
            }
            if facs and not first_frs:
                first_frs = facs[0].get("RegistryID")
            (SAMPLES_DIR / "epa_echo_qid_sample.json").write_text(json.dumps(data, indent=2)[:20000])
        else:
            out["echo"]["echo_get_qid"] = r

    if first_frs:
        dfr_url = f"https://echodata.epa.gov/echo/dfr_rest_services.get_dfr?output=JSON&p_id={first_frs}"
        r = fetch(dfr_url, timeout=30)
        if "body" in r:
            try:
                data = json.loads(r["body"])
                res = data.get("Results", {})
                out["echo"]["dfr_get_dfr"] = {
                    "url": dfr_url,
                    "status": r["status"],
                    "elapsed_ms": r["elapsed_ms"],
                    "frs_id_tested": first_frs,
                    "result_sections": list(res.keys()),
                }
                (SAMPLES_DIR / "epa_echo_dfr_sample.json").write_text(json.dumps(data, indent=2)[:25000])
            except Exception as e:
                out["echo"]["dfr_get_dfr"] = {"url": dfr_url, "parse_error": str(e)}
        else:
            out["echo"]["dfr_get_dfr"] = r

    (SAMPLES_DIR / "epa_tri_echo_probe_result.json").write_text(json.dumps(out, indent=2))
    print(json.dumps({
        "envirofacts_tables_summary": {k: {"status": v.get("status"), "cols": len(v.get("columns", [])), "err": v.get("error")} for k, v in out["envirofacts_tables"].items()},
        "envirofacts_queries_summary": {k: {"status": v.get("status"), "count": v.get("count_or_len"), "err": v.get("error")} for k, v in out["envirofacts_queries"].items()},
        "tri_direct_csv_tests": out["tri_direct_csv_tests"],
        "echo_summary": {k: {"status": v.get("status"), "rows": v.get("QueryRows"), "facs": v.get("returned_facilities"), "err": v.get("error")} for k, v in out["echo"].items()},
    }, indent=2))


if __name__ == "__main__":
    main()
