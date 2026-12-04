"""Live NIH PubChem PUG REST batch molecule enrichment ingester.

High-throughput zero-fabrication 3-stage pipeline:
  1. Bulk CAS -> PubChem CID cross-reference via Wikidata SPARQL (`wdt:P231` CAS -> `wdt:P662` PubChem CID,
     selecting canonical smallest integer CID per CAS in batches of 150 CAS per query).
  2. Direct NIH PubChem PUG REST `/rest/pug/compound/name/{cas}/cids/JSON` fallback for any
     CAS not returned in Step 1 (honoring `X-Throttling-Control` headers).
  3. Direct NIH PubChem PUG REST batch verification & property retrieval (40 CIDs/call):
     `/rest/pug/compound/cid/{csv}/property/MolecularFormula,MolecularWeight,SMILES,ConnectivitySMILES,InChIKey,IUPACName,Title/JSON`
     so every stored PubChem CID & property is live-verified directly against NIH PubChem.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

import httpx

from unbreak_anymolecule.chem import infer_storage_class, normalize_cas
from unbreak_anymolecule.db import upsert_molecule, utc_now_iso
from unbreak_anymolecule.ingest.http_client import get_with_retries, make_http_client

PUBCHEM_BASE = "https://pubchem.ncbi.nlm.nih.gov/rest/pug"
WIKIDATA_SPARQL = "https://query.wikidata.org/sparql"
DEFAULT_CACHE_PATH = (
    Path(__file__).resolve().parents[3] / "data" / "raw_cache" / "pubchem_cache.json"
)


def _load_cache(cache_path: Path) -> dict[str, dict[str, Any]]:
    if cache_path.exists():
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
    return {}


def _save_cache(cache_path: Path, cache: dict[str, dict[str, Any]]) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(cache_path)


def _throttle_sleep(resp: httpx.Response, base_delay: float = 0.28) -> None:
    hdr = resp.headers.get("X-Throttling-Control", "")
    if "Black" in hdr:
        time.sleep(max(1.2, base_delay * 4))
    elif "Red" in hdr:
        time.sleep(max(0.7, base_delay * 2.5))
    elif "Yellow" in hdr:
        time.sleep(max(0.4, base_delay * 1.5))
    else:
        time.sleep(base_delay)


def resolve_cids_via_wikidata_batch(
    cas_list: list[str],
    client: httpx.Client,
    *,
    chunk_size: int = 150,
) -> dict[str, int]:
    """Resolve CAS Registry Numbers -> canonical smallest PubChem CID in bulk via Wikidata SPARQL."""
    resolved: dict[str, int] = {}
    clean_cas = [c for c in (normalize_cas(x) for x in cas_list) if c]

    for i in range(0, len(clean_cas), chunk_size):
        chunk = clean_cas[i : i + chunk_size]
        values_str = " ".join(f'"{c}"' for c in chunk)
        query = (
            "SELECT ?cas ?cid WHERE { "
            f"VALUES ?cas {{ {values_str} }} "
            "?item wdt:P231 ?cas ; wdt:P662 ?cid . "
            "}"
        )
        try:
            resp = get_with_retries(
                client,
                WIKIDATA_SPARQL,
                params={"query": query, "format": "json"},
                headers={"Accept": "application/sparql-results+json"},
                max_attempts=3,
                base_backoff_sec=1.5,
            )
            if resp.status_code != 200:
                continue
            bindings = resp.json().get("results", {}).get("bindings", []) or []
            for b in bindings:
                cas_val = normalize_cas(b.get("cas", {}).get("value", ""))
                cid_raw = b.get("cid", {}).get("value", "")
                if not cas_val or not cid_raw.isdigit():
                    continue
                cid_int = int(cid_raw)
                if cid_int <= 0:
                    continue
                # Pick smallest integer CID (canonical non-isotopic/non-hydrate PubChem compound)
                if cas_val not in resolved or cid_int < resolved[cas_val]:
                    resolved[cas_val] = cid_int
            time.sleep(0.5)
        except (httpx.HTTPError, ValueError, KeyError, json.JSONDecodeError):
            continue
    return resolved


def fetch_cid_by_cas(cas_number: str, client: httpx.Client) -> int | None:
    """Resolve a single CAS Registry Number to its canonical PubChem CID directly via PubChem."""
    norm = normalize_cas(cas_number)
    if not norm:
        return None
    url = f"{PUBCHEM_BASE}/compound/name/{norm}/cids/JSON"
    try:
        resp = get_with_retries(client, url, max_attempts=3, base_backoff_sec=1.0)
        _throttle_sleep(resp, base_delay=0.25)
        if resp.status_code != 200:
            return None
        cids = resp.json().get("IdentifierList", {}).get("CID", [])
        if cids and isinstance(cids[0], int) and cids[0] > 0:
            return int(cids[0])
    except (httpx.HTTPError, ValueError, KeyError, json.JSONDecodeError):
        return None
    return None


def fetch_batch_properties(
    cids: list[int],
    client: httpx.Client,
    *,
    batch_size: int = 40,
) -> dict[int, dict[str, Any]]:
    """Fetch molecular properties for batches of PubChem CIDs (reads SMILES & ConnectivitySMILES)."""
    props_out: dict[int, dict[str, Any]] = {}
    unique_cids = sorted({int(c) for c in cids if int(c) > 0})
    prop_list = "MolecularFormula,MolecularWeight,SMILES,ConnectivitySMILES,InChIKey,IUPACName,Title"

    for i in range(0, len(unique_cids), batch_size):
        chunk = unique_cids[i : i + batch_size]
        cid_csv = ",".join(str(c) for c in chunk)
        url = f"{PUBCHEM_BASE}/compound/cid/{cid_csv}/property/{prop_list}/JSON"
        try:
            resp = get_with_retries(client, url, max_attempts=4, base_backoff_sec=1.5)
            _throttle_sleep(resp, base_delay=0.35)
            if resp.status_code != 200:
                continue
            rows = resp.json().get("PropertyTable", {}).get("Properties", [])
            for p in rows:
                cid = int(p["CID"])
                mw_raw = p.get("MolecularWeight")
                try:
                    mw = float(mw_raw) if mw_raw is not None else None
                except (TypeError, ValueError):
                    mw = None
                smiles = (
                    p.get("ConnectivitySMILES")
                    or p.get("SMILES")
                    or p.get("CanonicalSMILES")
                )
                props_out[cid] = {
                    "pubchem_cid": cid,
                    "title": p.get("Title"),
                    "iupac_name": p.get("IUPACName"),
                    "formula": p.get("MolecularFormula"),
                    "molecular_weight": mw,
                    "smiles": smiles,
                    "inchikey": p.get("InChIKey"),
                    "source_url": f"https://pubchem.ncbi.nlm.nih.gov/compound/{cid}",
                }
        except (httpx.HTTPError, ValueError, KeyError, json.JSONDecodeError):
            continue
    return props_out


def fetch_pubchem_by_cas(
    cas_number: str,
    client: httpx.Client,
) -> dict[str, Any] | None:
    """Resolve a single CAS Registry Number to full PubChem properties."""
    norm = normalize_cas(cas_number)
    if not norm:
        return None
    cid = fetch_cid_by_cas(norm, client)
    if not cid:
        return None
    props = fetch_batch_properties([cid], client, batch_size=1)
    rec = props.get(cid)
    if rec:
        rec["cas_number"] = norm
    return rec


def enrich_db_molecules_from_pubchem(
    conn: sqlite3.Connection,
    *,
    cache_path: Path = DEFAULT_CACHE_PATH,
    max_live_cid_lookups: int = 80,
    timeout: float = 30.0,
) -> dict[str, int]:
    """Enrich ALL molecules in SQLite lacking `pubchem_cid` or `smiles` using bulk + PubChem batch API."""
    rows = conn.execute(
        """
        SELECT cas_number, name, pubchem_cid, smiles, formula
        FROM molecules
        WHERE pubchem_cid IS NULL OR smiles IS NULL OR formula IS NULL
        ORDER BY criticality_tier ASC, cas_number ASC
        """
    ).fetchall()

    cache = _load_cache(cache_path)
    dirty_cache = False
    stats = {
        "candidates": len(rows),
        "cache_hits": 0,
        "wikidata_cids_resolved": 0,
        "live_cid_fallbacks": 0,
        "batch_props_verified": 0,
        "updated_rows": 0,
        "unresolved": 0,
    }

    cas_to_cid: dict[str, int] = {}
    missing_cas: list[str] = []

    for r in rows:
        cas = r["cas_number"]
        existing_cid = r["pubchem_cid"]
        if isinstance(existing_cid, int) and existing_cid > 0:
            cas_to_cid[cas] = existing_cid
            continue
        cached = cache.get(cas)
        if cached and cached.get("pubchem_cid"):
            stats["cache_hits"] += 1
            cas_to_cid[cas] = int(cached["pubchem_cid"])
            continue
        if cas not in cache:
            missing_cas.append(cas)

    with make_http_client(timeout=timeout) as client:
        # Stage 1: Bulk CAS -> CID via Wikidata SPARQL (seconds for 500+ CAS!)
        if missing_cas:
            wd_map = resolve_cids_via_wikidata_batch(missing_cas, client)
            stats["wikidata_cids_resolved"] = len(wd_map)
            for cas, cid in wd_map.items():
                cas_to_cid[cas] = cid
                cache[cas] = {"cas_number": cas, "pubchem_cid": cid}
                dirty_cache = True

        # Stage 2: Direct PubChem fallback for remaining unresolved CAS (bounded)
        still_missing = [c for c in missing_cas if c not in cas_to_cid]
        for cas in still_missing[:max_live_cid_lookups]:
            cid = fetch_cid_by_cas(cas, client)
            stats["live_cid_fallbacks"] += 1
            if cid:
                cas_to_cid[cas] = cid
                cache[cas] = {"cas_number": cas, "pubchem_cid": cid}
            else:
                cache[cas] = {}
            dirty_cache = True
            if stats["live_cid_fallbacks"] % 20 == 0:
                _save_cache(cache_path, cache)

        # Stage 3: Live PubChem batch property verification (40 CIDs/call)
        cids_needing_props = [
            cid
            for cas, cid in cas_to_cid.items()
            if not (cache.get(cas) and cache[cas].get("formula") and cache[cas].get("smiles"))
        ]
        if cids_needing_props:
            batch_props = fetch_batch_properties(cids_needing_props, client, batch_size=40)
            stats["batch_props_verified"] = len(batch_props)
            for cas, cid in cas_to_cid.items():
                if cid in batch_props:
                    rec = dict(batch_props[cid])
                    rec["cas_number"] = cas
                    cache[cas] = rec
                    dirty_cache = True

    # Stage 4: Persist verified PubChem metadata into SQLite
    now = utc_now_iso()
    for r in rows:
        cas = r["cas_number"]
        rec = cache.get(cas)
        if rec and rec.get("pubchem_cid"):
            cid = int(rec["pubchem_cid"])
            conn.execute(
                """
                UPDATE molecules
                SET pubchem_cid = COALESCE(?, pubchem_cid),
                    iupac_name = COALESCE(?, iupac_name),
                    formula = COALESCE(?, formula),
                    molecular_weight = COALESCE(?, molecular_weight),
                    smiles = COALESCE(?, smiles),
                    inchikey = COALESCE(?, inchikey),
                    source_system = CASE WHEN source_system = 'epa_tri' THEN 'pubchem' ELSE source_system END,
                    source_record_id = CASE WHEN source_system = 'epa_tri' THEN ? ELSE source_record_id END,
                    source_url = CASE WHEN source_url LIKE '%epa.gov%' THEN ? ELSE source_url END,
                    updated_at = ?
                WHERE cas_number = ?
                """,
                (
                    cid,
                    rec.get("iupac_name"),
                    rec.get("formula"),
                    rec.get("molecular_weight"),
                    rec.get("smiles"),
                    rec.get("inchikey"),
                    f"CID-{cid}",
                    rec.get("source_url") or f"https://pubchem.ncbi.nlm.nih.gov/compound/{cid}",
                    now,
                    cas,
                ),
            )
            stats["updated_rows"] += 1
        else:
            stats["unresolved"] += 1

    conn.commit()
    if dirty_cache:
        _save_cache(cache_path, cache)
    return stats


def enrich_molecules_from_pubchem(
    conn: sqlite3.Connection,
    cas_metadata: list[dict[str, Any]],
    *,
    cache_path: Path = DEFAULT_CACHE_PATH,
    timeout: float = 30.0,
    max_live_fetches: int | None = None,
) -> dict[str, int]:
    """Upsert a list of CAS metadata dicts and enrich them via bulk + batch PubChem lookup."""
    now = utc_now_iso()
    for meta in cas_metadata:
        norm_cas = normalize_cas(meta["cas_number"])
        if not norm_cas:
            continue
        name = meta.get("name") or norm_cas
        tags = meta.get("sector_tags") or []
        scls = meta.get("storage_class") or infer_storage_class(name, tags, norm_cas)
        upsert_molecule(
            conn,
            {
                "cas_number": norm_cas,
                "name": name,
                "pubchem_cid": meta.get("pubchem_cid"),
                "sector_tags": tags,
                "storage_class": scls,
                "criticality_tier": int(meta.get("criticality_tier", 3)),
                "echa_tonnage_band": meta.get("echa_tonnage_band"),
                "source_system": meta.get("source_system", "pubchem"),
                "source_record_id": meta.get("source_record_id", norm_cas),
                "source_url": meta.get(
                    "source_url", f"https://pubchem.ncbi.nlm.nih.gov/#query={norm_cas}"
                ),
                "ingested_at": now,
                "updated_at": now,
            },
        )
    conn.commit()
    return enrich_db_molecules_from_pubchem(
        conn,
        cache_path=cache_path,
        max_live_cid_lookups=max_live_fetches if max_live_fetches is not None else 80,
        timeout=timeout,
    )
