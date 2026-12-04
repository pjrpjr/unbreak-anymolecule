"""Live EU ECHA CHEM public JSON API REACH tonnage band enricher.

Queries:
  1. `GET https://chem.echa.europa.eu/api-substance/v1/substance?searchText={cas}&pageIndex=1&pageSize=5`
     (strictly filters exact `item["substanceIndex"]["rmlCas"] == cas` to prevent substring false matches!)
  2. `GET https://chem.echa.europa.eu/api-substance/v1/substance/{rmlId}`
     to retrieve exact REACH `tonnageBand` (e.g., `"100,000 - 1,000,000 tonnes"`).
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

import httpx

from unbreak_anymolecule.chem import normalize_cas
from unbreak_anymolecule.db import utc_now_iso
from unbreak_anymolecule.ingest.http_client import get_with_retries, make_http_client

ECHA_API_BASE = "https://chem.echa.europa.eu/api-substance/v1/substance"
DEFAULT_ECHA_CACHE = (
    Path(__file__).resolve().parents[3] / "data" / "raw_cache" / "echa_chem_cache.json"
)


def _load_cache(path: Path) -> dict[str, dict[str, Any]]:
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
    return {}


def _save_cache(path: Path, data: dict[str, dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def fetch_echa_substance_by_cas(cas_number: str, client: Any) -> dict[str, Any] | None:
    """Resolve an exact CAS match in ECHA CHEM API and return REACH tonnage metadata."""
    norm = normalize_cas(cas_number)
    if not norm:
        return None

    search_resp = get_with_retries(
        client,
        ECHA_API_BASE,
        params={"searchText": norm, "pageIndex": "1", "pageSize": "5"},
        headers={"Accept": "application/json"},
    )
    if search_resp.status_code != 200:
        return None
    items = search_resp.json().get("items", []) or []

    matched_rml_id: str | None = None
    for item in items:
        idx = item.get("substanceIndex") or {}
        rml_cas = str(idx.get("rmlCas") or "").strip()
        cas_list = idx.get("casNumber") or []
        if rml_cas == norm or norm in [str(c).strip() for c in cas_list]:
            matched_rml_id = str(idx.get("rmlId") or "").strip()
            break

    if not matched_rml_id:
        return None

    detail_resp = get_with_retries(
        client,
        f"{ECHA_API_BASE}/{matched_rml_id}",
        headers={"Accept": "application/json"},
    )
    if detail_resp.status_code != 200:
        return None
    detail = detail_resp.json()
    return {
        "cas_number": norm,
        "rml_id": matched_rml_id,
        "ec_number": detail.get("rmlEc"),
        "name": detail.get("rmlName"),
        "tonnage_band": detail.get("tonnageBand"),
        "list_participation": detail.get("listParticipation") or [],
        "source_url": f"https://chem.echa.europa.eu/substance-information/{matched_rml_id}",
    }


def enrich_molecules_from_echa(
    conn: sqlite3.Connection,
    *,
    cas_numbers: list[str] | None = None,
    limit: int = 120,
    cache_path: Path = DEFAULT_ECHA_CACHE,
    min_interval_sec: float = 0.25,
    timeout: float = 25.0,
) -> dict[str, int]:
    """Enrich priority molecules in SQLite with real EU ECHA REACH `echa_tonnage_band`."""
    if cas_numbers is None:
        rows = conn.execute(
            """
            SELECT cas_number FROM molecules
            WHERE echa_tonnage_band IS NULL
            ORDER BY criticality_tier ASC, cas_number ASC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        targets = [r["cas_number"] for r in rows]
    else:
        targets = cas_numbers[:limit]

    cache = _load_cache(cache_path)
    dirty = False
    stats = {"evaluated": 0, "enriched_tonnage": 0, "cache_hits": 0, "live_fetches": 0}
    now = utc_now_iso()

    with make_http_client(timeout=timeout) as client:
        for cas in targets:
            norm = normalize_cas(cas)
            if not norm:
                continue
            stats["evaluated"] += 1

            if norm in cache:
                rec = cache[norm] or None
                stats["cache_hits"] += 1
            else:
                try:
                    rec = fetch_echa_substance_by_cas(norm, client)
                except (httpx.HTTPError, ValueError, KeyError, json.JSONDecodeError):
                    rec = None
                cache[norm] = rec or {}
                dirty = True
                stats["live_fetches"] += 1
                if stats["live_fetches"] % 20 == 0:
                    _save_cache(cache_path, cache)
                time.sleep(min_interval_sec)

            if rec and rec.get("tonnage_band"):
                conn.execute(
                    "UPDATE molecules SET echa_tonnage_band = ?, updated_at = ? WHERE cas_number = ?",
                    (str(rec["tonnage_band"]), now, norm),
                )
                stats["enriched_tonnage"] += 1

    conn.commit()
    if dirty:
        _save_cache(cache_path, cache)
    return stats
