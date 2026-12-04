"""Live US EPA ECHO facility compliance & enforcement status enricher.

CRITICAL PARAMETER: Uses `p_ncs=<NAICS>` (NOT `p_naics`, which ECHO silently ignores).
Cross-links real compliance/enforcement status (`FacComplianceStatus`, `FacSNCFlg`,
`FacTotalPenalties`) onto `facilities` via EPA `RegistryID` (`epa_frs_id`) and `TRIIDs`.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

from unbreak_anymolecule.db import utc_now_iso
from unbreak_anymolecule.ingest.http_client import get_with_retries, make_http_client

ECHO_BASE = "https://echodata.epa.gov/echo"
DEFAULT_ECHO_CACHE = (
    Path(__file__).resolve().parents[3] / "data" / "raw_cache" / "epa_echo_compliance.json"
)

PRIORITY_ECHO_NAICS: tuple[str, ...] = (
    "325110",  # Petrochemicals
    "325120",  # Industrial Gases
    "325180",  # Basic Inorganic Chemicals
    "325199",  # Basic Organic Chemicals
    "325211",  # Plastics Material & Resin
    "324110",  # Petroleum Refineries
)

PRIORITY_ECHO_STATES: tuple[str, ...] = (
    "TX", "LA", "OH", "NJ", "IL", "PA", "CA", "MI", "NC", "KY", "TN", "AL", "WV", "IN", "SC",
)


def _format_compliance_status(fac: dict[str, Any]) -> str:
    snc = str(fac.get("FacSNCFlg") or "").strip().upper()
    status = str(fac.get("FacComplianceStatus") or "").strip()
    caa = str(fac.get("CAAComplianceStatus") or "").strip()
    if snc == "Y" or "High Priority" in caa or "Significant" in status:
        return status or "Significant Noncompliance"
    if status:
        return status
    if caa:
        return caa
    return "No Violation Identified"


def enrich_facilities_from_echo(
    conn: sqlite3.Connection,
    *,
    naics_codes: tuple[str, ...] = PRIORITY_ECHO_NAICS,
    states: tuple[str, ...] = PRIORITY_ECHO_STATES,
    cache_path: Path = DEFAULT_ECHO_CACHE,
    use_cache_if_present: bool = True,
    max_pages_per_query: int = 3,
    page_size: int = 200,
    timeout: float = 35.0,
) -> dict[str, int]:
    """Fetch ECHO compliance records and enrich matching `facilities` rows."""
    compliance_by_frs: dict[str, str] = {}
    compliance_by_tri: dict[str, str] = {}

    if use_cache_if_present and cache_path.exists():
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        compliance_by_frs = cached.get("by_frs", {})
        compliance_by_tri = cached.get("by_tri", {})
    else:
        queries_ok = 0
        with make_http_client(timeout=timeout) as client:
            for naics in naics_codes:
                for st in states:
                    try:
                        q_resp = get_with_retries(
                            client,
                            f"{ECHO_BASE}/echo_rest_services.get_facilities",
                            params={
                                "output": "JSON",
                                "p_ncs": naics,
                                "p_st": st,
                                "responseset": str(page_size),
                            },
                        )
                        if q_resp.status_code != 200:
                            continue
                        results = q_resp.json().get("Results", {})
                        qid = results.get("QueryID")
                        qrows = int(results.get("QueryRows") or 0)
                        if not qid or qrows <= 0:
                            continue
                        queries_ok += 1

                        pages = min(max_pages_per_query, (qrows + page_size - 1) // page_size)
                        for pageno in range(1, pages + 1):
                            p_resp = get_with_retries(
                                client,
                                f"{ECHO_BASE}/echo_rest_services.get_qid",
                                params={
                                    "output": "JSON",
                                    "qid": str(qid),
                                    "pageno": str(pageno),
                                    "responseset": str(page_size),
                                },
                            )
                            if p_resp.status_code != 200:
                                break
                            facs = p_resp.json().get("Results", {}).get("Facilities", []) or []
                            for f in facs:
                                status = _format_compliance_status(f)
                                frs = str(f.get("RegistryID") or "").strip()
                                if frs:
                                    compliance_by_frs[frs] = status
                                tri_raw = str(f.get("TRIIDs") or "").strip()
                                if tri_raw:
                                    for tid in tri_raw.split():
                                        compliance_by_tri[tid.strip()] = status
                            time.sleep(0.12)
                    except (httpx.HTTPError, ValueError, KeyError, json.JSONDecodeError) as exc:
                        logger.warning("ECHO query skipped (%s/%s): %s", naics, st, exc)

        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(
            json.dumps(
                {
                    "fetched_at_utc": utc_now_iso(),
                    "queries_ok": queries_ok,
                    "by_frs": compliance_by_frs,
                    "by_tri": compliance_by_tri,
                },
                indent=2,
            ),
            encoding="utf-8",
        )

    # Apply ECHO compliance updates to SQLite `facilities`
    updated = 0
    rows = conn.execute(
        "SELECT facility_id, epa_frs_id FROM facilities WHERE country = 'US'"
    ).fetchall()
    now = utc_now_iso()
    for r in rows:
        fid = r["facility_id"]
        frs = r["epa_frs_id"]
        status = compliance_by_tri.get(fid) or (compliance_by_frs.get(frs) if frs else None)
        if status:
            conn.execute(
                "UPDATE facilities SET echo_compliance_status = ?, updated_at = ? WHERE facility_id = ?",
                (status, now, fid),
            )
            updated += 1
    conn.commit()
    return {
        "echo_frs_records": len(compliance_by_frs),
        "echo_tri_records": len(compliance_by_tri),
        "facilities_enriched": updated,
    }
