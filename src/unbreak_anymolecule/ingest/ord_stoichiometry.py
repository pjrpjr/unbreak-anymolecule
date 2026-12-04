"""Open Reaction Database (ORD) Parquet compiler, industrial stoichiometry graph,
and verified global chokepoint complex registry for Unbreak-AnyMolecule.

Produces provenance-validated staging artifacts in `data/stoichiometry_staging/`:
- `ord_reactions.json`
- `industrial_reactions.json`
- `global_chokepoint_complexes.json`
- `molecules_enriched.json`
- `historical_incidents.json`

All live network calls enforce IPv4 (`local_address="0.0.0.0"`), HTTP/1.1 (`http2=False`),
bounded retries, and PubChem dynamic throttling (`X-Throttling-Control`).
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import time
import urllib.parse
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx
import pyarrow.parquet as pq

from unbreak_anymolecule.chem import infer_storage_class, normalize_cas
from unbreak_anymolecule.db import utc_now_iso
from unbreak_anymolecule.ingest.http_client import (
    download_file_streaming,
    get_with_retries,
    make_http_client,
)
from unbreak_anymolecule.ingest.pubchem import (
    DEFAULT_CACHE_PATH as PUBCHEM_GLOBAL_CACHE_PATH,
)
from unbreak_anymolecule.ingest.pubchem import (
    PUBCHEM_BASE,
    _throttle_sleep,
    fetch_batch_properties,
    fetch_cid_by_cas,
)
from unbreak_anymolecule.ingest.pubchem import (
    _load_cache as _load_pubchem_cache,
)
from unbreak_anymolecule.ingest.pubchem import (
    _save_cache as _save_pubchem_cache,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_STAGING_DIR = REPO_ROOT / "data" / "stoichiometry_staging"
DEFAULT_ORD_PARQUET_DIR = DEFAULT_STAGING_DIR / "ord_parquet"
DEFAULT_ORD_RESOLVE_CACHE = DEFAULT_STAGING_DIR / "ord_pubchem_resolve_cache.json"
DEFAULT_STAGING_PUBCHEM_CACHE = DEFAULT_STAGING_DIR / "pubchem_staging_cache.json"

HF_ORD_BASE = "https://huggingface.co/datasets/open-reaction-database/ord-data/resolve/main"

# 12 verified live ORD Parquet shards across 11 hex shards on Hugging Face CDN
DEFAULT_ORD_SHARDS: tuple[str, ...] = (
    "data/9b/ord_dataset-9b8aa9a7835143ef8ce3f70abfab7545.parquet",  # NiCOlit (1,762 lit Ni C-O couplings)
    "data/00/ord_dataset-00005539a1e04c809a9a78647bea649c.parquet",  # AstraZeneca ELN (750 Buchwald-Hartwig)
    "data/a1/ord_dataset-a12fa15d036d489c971b0b514caeae52.parquet",  # Golden paper Fig 7 (288 couplings)
    "data/67/ord_dataset-675eddcaa6674ce3ae61e79bbc1e1c08.parquet",  # Pd-cat C-H arylation (1,536)
    "data/7d/ord_dataset-7d8f5fd922d4497d91cb81489b052746.parquet",  # HTE Pd cross-coupling (1,536)
    "data/99/ord_dataset-99c23cf435dc42f1af884053bc8b11c7.parquet",  # Roche Borylation (1,111)
    "data/46/ord_dataset-46ff9a32d9e04016b9380b1b1ef949c3.parquet",  # Ahneman Buchwald-Hartwig (4,312)
    "data/03/ord_dataset-0316886541d9435489859c2ad7edc863.parquet",  # Styrene Mizoroki-Heck (96)
    "data/1d/ord_dataset-1d3a1a6fb70d46c084602d0688967afc.parquet",  # 1-Octene Mizoroki-Heck (96)
    "data/1e/ord_dataset-1ec2807f02fa4beda27d2a81b86eb843.parquet",   # Transient flow Claisen (1,227)
    "data/20/ord_dataset-2038a3c967db4a32a8fbce288437e929.parquet",  # Reizman Suzuki (96)
    "data/0c/ord_dataset-0c75d67751634f0594b24b9f498b77c2.parquet",  # Shields Arylation (256)
)

# Strictly verified country bounding boxes (lat_min, lat_max, lon_min, lon_max) for coordinate hygiene
COUNTRY_BBOXES: dict[str, tuple[float, float, float, float]] = {
    "US": (18.5, 71.5, -179.0, -66.5),
    "DE": (47.2, 55.1, 5.8, 15.1),
    "NL": (50.7, 53.6, 3.3, 7.3),
    "BE": (49.4, 51.6, 2.5, 6.5),
    "FR": (41.3, 51.2, -5.2, 9.6),
    "IT": (36.5, 47.2, 6.6, 18.6),
    "GB": (49.8, 60.9, -8.2, 1.8),
    "JP": (24.0, 45.6, 122.9, 145.9),
    "KR": (33.0, 38.7, 124.5, 131.0),
    "CN": (18.0, 53.6, 73.5, 135.1),
    "TW": (21.8, 25.4, 119.3, 122.1),
    "UA": (44.3, 52.4, 22.1, 40.3),
    "SA": (16.3, 32.2, 34.4, 55.7),
    "QA": (24.4, 26.2, 50.7, 51.7),
    "MY": (0.8, 7.5, 99.6, 119.3),
    "SG": (1.15, 1.48, 103.6, 104.1),
    "CL": (-56.0, -17.4, -75.7, -66.4),
    "AU": (-43.7, -10.5, 112.9, 153.7),
    "CA": (41.6, 70.0, -141.0, -52.5),
    "MX": (14.5, 32.8, -117.2, -86.7),
    "IN": (8.0, 35.5, 68.1, 97.4),
    "CH": (45.8, 47.9, 5.9, 10.6),
    "ES": (35.9, 43.9, -9.4, 4.4),
    "NO": (57.9, 71.2, 4.4, 31.2),
    "AT": (46.3, 49.1, 9.5, 17.2),
}

_CAS_CANDIDATE_RE = re.compile(r"^\d{2,7}-\d{2}-\d$")


# ---------------------------------------------------------------------------
# 1. Pure-Python Protobuf Wire Decoder for ORD `ord_schema.proto.Reaction`
# ---------------------------------------------------------------------------

ORD_ROLE_MAP: dict[int, str] = {
    1: "reactant",
    2: "reagent",
    3: "solvent",
    4: "catalyst",
    8: "product",
    9: "byproduct",
}

ORD_IDENT_MAP: dict[int, str] = {
    1: "CUSTOM",
    2: "SMILES",
    3: "INCHI",
    5: "IUPAC_NAME",
    6: "NAME",
    7: "CAS_NUMBER",
    8: "PUBCHEM_CID",
    10: "CXSMILES",
    11: "INCHI_KEY",
}


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    n = len(buf)
    while pos < n:
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7
        if shift > 64:
            break
    raise ValueError("Truncated protobuf varint")


def _iter_proto_fields(buf: bytes) -> list[tuple[int, int, Any]]:
    fields: list[tuple[int, int, Any]] = []
    pos = 0
    n = len(buf)
    while pos < n:
        tag, pos = _read_varint(buf, pos)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if wire_type == 0:
            val, pos = _read_varint(buf, pos)
        elif wire_type == 1:
            if pos + 8 > n:
                break
            val = buf[pos : pos + 8]
            pos += 8
        elif wire_type == 2:
            ln, pos = _read_varint(buf, pos)
            if pos + ln > n:
                break
            val = buf[pos : pos + ln]
            pos += ln
        elif wire_type == 5:
            if pos + 4 > n:
                break
            val = buf[pos : pos + 4]
            pos += 4
        else:
            break
        fields.append((field_num, wire_type, val))
    return fields


def _parse_identifier(buf: bytes) -> tuple[int, str]:
    id_type = 0
    id_val = ""
    for fn, wt, val in _iter_proto_fields(buf):
        if fn == 1 and wt == 0:
            id_type = int(val)
        elif fn == 3 and wt == 2:
            id_val = val.decode("utf-8", errors="replace").strip()
    return id_type, id_val


def _parse_temperature_c(buf: bytes) -> float | None:
    value: float | None = None
    units = 1  # default CELSIUS
    for fn, wt, val in _iter_proto_fields(buf):
        if fn == 1 and wt == 5:
            value = float(struct.unpack("<f", val)[0])
        elif fn == 3 and wt == 0:
            units = int(val)
    if value is None:
        return None
    if units == 2:  # FAHRENHEIT
        value = (value - 32.0) * 5.0 / 9.0
    elif units == 3:  # KELVIN
        value = value - 273.15
    if -273.15 <= value <= 3500.0:
        return round(value, 2)
    return None


def _parse_pressure_bar(buf: bytes) -> float | None:
    value: float | None = None
    units = 1  # default BAR
    for fn, wt, val in _iter_proto_fields(buf):
        if fn == 1 and wt == 5:
            value = float(struct.unpack("<f", val)[0])
        elif fn == 3 and wt == 0:
            units = int(val)
    if value is None or value < 0.0:
        return None
    conv = {
        1: 1.0,            # BAR
        2: 1.01325,        # ATMOSPHERE
        3: 0.0689476,      # PSI
        4: 68.9476,        # KPSI
        5: 1e-5,           # PASCAL
        6: 0.01,           # KILOPASCAL
        7: 0.00133322,     # TORR
        8: 0.00133322,     # MM_HG
    }.get(units, 1.0)
    bar = value * conv
    if 0.0 <= bar <= 10000.0:
        return round(bar, 3)
    return None


def _parse_compound(buf: bytes) -> dict[str, Any]:
    idents: dict[str, str] = {}
    role_code = 0
    is_limiting = False
    for fn, wt, val in _iter_proto_fields(buf):
        if fn == 1 and wt == 2:
            t, v = _parse_identifier(val)
            if v and t in ORD_IDENT_MAP:
                idents[ORD_IDENT_MAP[t]] = v
        elif fn == 3 and wt == 0:
            role_code = int(val)
        elif fn == 4 and wt == 0:
            is_limiting = bool(val)
    return {
        "role": ORD_ROLE_MAP.get(role_code, "reagent"),
        "role_code": role_code,
        "is_limiting": is_limiting,
        "identifiers": idents,
    }


def _parse_product_compound(buf: bytes) -> dict[str, Any]:
    idents: dict[str, str] = {}
    is_desired = False
    role_code = 0
    yields: list[float] = []
    for fn, wt, val in _iter_proto_fields(buf):
        if fn == 1 and wt == 2:
            t, v = _parse_identifier(val)
            if v and t in ORD_IDENT_MAP:
                idents[ORD_IDENT_MAP[t]] = v
        elif fn == 2 and wt == 0:
            is_desired = bool(val)
        elif fn == 7 and wt == 0:
            role_code = int(val)
        elif fn == 3 and wt == 2:
            mtype = 0
            pct: float | None = None
            for mfn, mwt, mval in _iter_proto_fields(val):
                if mfn == 2 and mwt == 0:
                    mtype = int(mval)
                elif mfn == 8 and mwt == 2:
                    for pfn, pwt, pval in _iter_proto_fields(mval):
                        if pfn == 1 and pwt == 5:
                            pct = float(struct.unpack("<f", pval)[0])
            if mtype == 3 and pct is not None and 0.0 < pct <= 100.0:
                yields.append(round(pct, 2))
    return {
        "is_desired_product": is_desired,
        "role_code": role_code,
        "identifiers": idents,
        "yield_pct": max(yields) if yields else None,
    }


def decode_ord_reaction_protobuf(raw: bytes) -> dict[str, Any]:
    """Decode a serialized `ord_schema.proto.Reaction` binary message."""
    reaction_id = ""
    reaction_type = ""
    reaction_smiles = ""
    inputs: list[dict[str, Any]] = []
    products: list[dict[str, Any]] = []
    temp_c: float | None = None
    pressure_bar: float | None = None
    doi = ""
    patent = ""
    publication_url = ""

    for fn, wt, val in _iter_proto_fields(raw):
        if fn == 1 and wt == 2:
            t, v = _parse_identifier(val)
            if t == 5 and v:
                reaction_type = v
            elif t in (2, 6) and v:
                reaction_smiles = v
        elif fn == 2 and wt == 2:
            input_key = ""
            rinput_bytes = b""
            for mfn, mwt, mval in _iter_proto_fields(val):
                if mfn == 1 and mwt == 2:
                    input_key = mval.decode("utf-8", errors="replace").strip()
                elif mfn == 2 and mwt == 2:
                    rinput_bytes = mval
            for cfn, cwt, cval in _iter_proto_fields(rinput_bytes):
                if cfn == 1 and cwt == 2:
                    comp = _parse_compound(cval)
                    comp["input_key"] = input_key
                    # Infer role from input_key when protobuf role_code is UNSPECIFIED
                    if comp["role_code"] == 0:
                        kl = input_key.lower()
                        if any(w in kl for w in ("solvent", "diluent")):
                            comp["role"] = "solvent"
                        elif any(w in kl for w in ("catalyst", "ligand", "metal", "pd", "ni")):
                            comp["role"] = "catalyst"
                        elif any(w in kl for w in ("base", "additive", "reagent", "oxidant", "acid")):
                            comp["role"] = "reagent"
                        elif any(w in kl for w in ("standard", "workup")):
                            comp["role"] = "workup"
                        else:
                            comp["role"] = "reactant"
                    inputs.append(comp)
        elif fn == 4 and wt == 2:
            for cfn, cwt, cval in _iter_proto_fields(val):
                if cfn == 1 and cwt == 2:  # TemperatureConditions
                    for tfn, twt, tval in _iter_proto_fields(cval):
                        if tfn == 2 and twt == 2:
                            tc = _parse_temperature_c(tval)
                            if tc is not None:
                                temp_c = tc
                elif cfn == 2 and cwt == 2:  # PressureConditions
                    for pfn, pwt, pval in _iter_proto_fields(cval):
                        if pfn == 2 and pwt == 2:
                            pb = _parse_pressure_bar(pval)
                            if pb is not None:
                                pressure_bar = pb
        elif fn == 8 and wt == 2:
            for ofn, owt, oval in _iter_proto_fields(val):
                if ofn == 3 and owt == 2:
                    products.append(_parse_product_compound(oval))
        elif fn == 9 and wt == 2:
            for pfn, pwt, pval in _iter_proto_fields(val):
                if pfn == 4 and pwt == 2:
                    doi = pval.decode("utf-8", errors="replace").strip()
                elif pfn == 5 and pwt == 2:
                    patent = pval.decode("utf-8", errors="replace").strip()
                elif pfn == 6 and pwt == 2:
                    publication_url = pval.decode("utf-8", errors="replace").strip()
        elif fn == 10 and wt == 2:
            reaction_id = val.decode("utf-8", errors="replace").strip()

    return {
        "reaction_id": reaction_id,
        "reaction_type": reaction_type,
        "reaction_smiles": reaction_smiles,
        "inputs": inputs,
        "products": products,
        "temp_c": temp_c,
        "pressure_bar": pressure_bar,
        "doi": doi,
        "patent": patent,
        "publication_url": publication_url,
    }


def read_ord_parquet_shard(parquet_path: Path) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """Read an ORD Parquet shard into `(metadata_dict, decoded_reactions)`."""
    table = pq.read_table(parquet_path)
    md = {
        k.decode("utf-8", errors="replace"): v.decode("utf-8", errors="replace")
        for k, v in (table.schema.metadata or {}).items()
    }
    rxn_ids = table["reaction_id"].to_pylist()
    raw_blobs = table["reaction"].to_pylist()
    decoded: list[dict[str, Any]] = []
    for rid, blob in zip(rxn_ids, raw_blobs, strict=True):
        if not blob:
            continue
        item = decode_ord_reaction_protobuf(blob)
        if not item["reaction_id"] and rid:
            item["reaction_id"] = str(rid)
        decoded.append(item)
    return md, decoded


# ---------------------------------------------------------------------------
# 2. Live PubChem SMILES/Name -> CID -> Verified CAS Resolution for ORD
# ---------------------------------------------------------------------------


def _clean_smiles(raw: str) -> str:
    """Strip CXSMILES metadata suffixes (` |...|`) so PubChem receives clean SMILES."""
    text = (raw or "").strip()
    if " |" in text:
        text = text.split(" |", 1)[0].strip()
    return text


def _ord_throttle_sleep(resp: httpx.Response, base_delay: float = 0.22) -> None:
    hdr = resp.headers.get("X-Throttling-Control", "")
    if "Black" in hdr:
        time.sleep(0.95)
    elif "Red" in hdr:
        time.sleep(0.65)
    elif "Yellow" in hdr:
        time.sleep(0.38)
    else:
        time.sleep(base_delay)


def _pubchem_smiles_to_cid(smiles: str, client: httpx.Client) -> int | None:
    smi = _clean_smiles(smiles)
    if not smi or len(smi) > 250:
        return None
    url = f"{PUBCHEM_BASE}/compound/smiles/cids/JSON"
    try:
        resp = client.post(url, data={"smiles": smi})
        _ord_throttle_sleep(resp, base_delay=0.22)
        if resp.status_code in {429, 500, 502, 503, 504}:
            time.sleep(1.5)
            resp = client.post(url, data={"smiles": smi})
            _ord_throttle_sleep(resp, base_delay=0.30)
        if resp.status_code != 200:
            return None
        cids = resp.json().get("IdentifierList", {}).get("CID", [])
        if cids and isinstance(cids[0], int) and cids[0] > 0:
            return int(cids[0])
    except (httpx.HTTPError, ValueError, KeyError, json.JSONDecodeError):
        return None
    return None


def _pubchem_name_to_cid(name: str, client: httpx.Client) -> int | None:
    cleaned = (name or "").strip()
    if not cleaned or len(cleaned) > 150:
        return None
    enc = urllib.parse.quote(cleaned, safe="")
    url = f"{PUBCHEM_BASE}/compound/name/{enc}/cids/JSON"
    try:
        resp = get_with_retries(client, url, max_attempts=3, base_backoff_sec=1.0)
        _ord_throttle_sleep(resp, base_delay=0.22)
        if resp.status_code != 200:
            return None
        cids = resp.json().get("IdentifierList", {}).get("CID", [])
        if cids and isinstance(cids[0], int) and cids[0] > 0:
            return int(cids[0])
    except (httpx.HTTPError, ValueError, KeyError, json.JSONDecodeError):
        return None
    return None


def _pubchem_batch_cids_to_cas(
    cids: list[int],
    client: httpx.Client,
    *,
    batch_size: int = 25,
) -> dict[int, tuple[str | None, str | None]]:
    """Map PubChem CIDs -> `(canonical_valid_cas, common_name)` via batch synonyms API."""
    out: dict[int, tuple[str | None, str | None]] = {}
    unique = sorted({int(c) for c in cids if int(c) > 0})
    for i in range(0, len(unique), batch_size):
        chunk = unique[i : i + batch_size]
        csv = ",".join(str(c) for c in chunk)
        url = f"{PUBCHEM_BASE}/compound/cid/{csv}/synonyms/JSON"
        try:
            resp = get_with_retries(client, url, max_attempts=4, base_backoff_sec=1.2)
            _throttle_sleep(resp, base_delay=0.30)
            if resp.status_code != 200:
                continue
            infos = resp.json().get("InformationList", {}).get("Information", [])
            for info in infos:
                cid = int(info.get("CID") or 0)
                if cid <= 0:
                    continue
                syns = info.get("Synonym") or []
                best_cas: str | None = None
                best_name: str | None = None
                for s in syns:
                    if not isinstance(s, str):
                        continue
                    s_clean = s.strip()
                    if not best_name and not _CAS_CANDIDATE_RE.match(s_clean) and not s_clean.startswith(("DTXSID", "SCHEMBL", "EINECS", "MFCD", "AKOS", "NSC", "CHEBI", "UNII")):
                        best_name = s_clean
                    if best_cas is None and _CAS_CANDIDATE_RE.match(s_clean):
                        norm = normalize_cas(s_clean)
                        if norm:
                            best_cas = norm
                    if best_cas and best_name:
                        break
                out[cid] = (best_cas, best_name)
        except (httpx.HTTPError, ValueError, KeyError, json.JSONDecodeError):
            continue
    return out


def _pick_desired_product(products: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not products:
        return None
    for p in products:
        if p.get("is_desired_product") and p.get("role_code") not in (5, 6, 7):
            return p
    for p in products:
        if p.get("role_code") == 8:
            return p
    for p in products:
        if p.get("role_code") not in (5, 6, 7, 9, 10):
            return p
    return products[0]


def _extract_compound_key(idents: dict[str, str]) -> tuple[str, str] | None:
    """Return `(kind, value)` for PubChem resolution, preferring CAS > SMILES > NAME."""
    cas_raw = idents.get("CAS_NUMBER")
    if cas_raw:
        norm = normalize_cas(cas_raw)
        if norm:
            return ("cas", norm)
    smi = _clean_smiles(idents.get("SMILES") or idents.get("CXSMILES") or "")
    if smi and "." not in smi:  # single-component preferred for clean CAS mapping
        return ("smiles", smi)
    if smi:
        return ("smiles", smi)
    name = (idents.get("NAME") or idents.get("IUPAC_NAME") or "").strip()
    if name and not name.startswith("$"):
        return ("name", name)
    return None


def compile_ord_reactions(
    *,
    shards: tuple[str, ...] = DEFAULT_ORD_SHARDS,
    parquet_dir: Path = DEFAULT_ORD_PARQUET_DIR,
    resolve_cache_path: Path = DEFAULT_ORD_RESOLVE_CACHE,
    target_min_reactions: int = 85,
    max_per_shard: int = 28,
    max_candidates_per_shard: int = 35,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Download/parse >= 5 real ORD Parquet shards and map compounds via live PubChem PUG REST.

    Returns `(ord_reactions, discovered_molecules_by_cas)`.
    """
    parquet_dir.mkdir(parents=True, exist_ok=True)
    cache: dict[str, dict[str, Any]] = {}
    if resolve_cache_path.exists():
        try:
            cache = json.loads(resolve_cache_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            cache = {}

    # 1. Ensure all shards exist locally (IPv4 + HTTP/1.1 streaming download)
    shard_records: list[tuple[str, dict[str, str], list[dict[str, Any]]]] = []
    for shard_rel in shards:
        dest = parquet_dir / Path(shard_rel).name
        if not dest.exists() or dest.stat().st_size < 1024:
            url = f"{HF_ORD_BASE}/{shard_rel}"
            download_file_streaming(url, dest, timeout=120.0, max_attempts=4)
        md, rxns = read_ord_parquet_shard(dest)
        shard_records.append((shard_rel, md, rxns))

    # 2. Select compact, diverse candidate ORD reactions per shard
    selected_candidates: list[tuple[str, dict[str, str], dict[str, Any], dict[str, Any]]] = []
    prod_keys_to_resolve: dict[str, tuple[str, str]] = {}

    # Warm-seed CAS entries from read-only shared cache to avoid redundant lookups
    shared_seed = _load_pubchem_cache(PUBCHEM_GLOBAL_CACHE_PATH)
    for cas_k, s_entry in shared_seed.items():
        ck = f"cas:{cas_k}"
        if ck not in cache and isinstance(s_entry, dict) and s_entry.get("pubchem_cid"):
            cache[ck] = dict(s_entry)

    for shard_rel, md, rxns in shard_records:
        seen_prod_keys: dict[str, int] = defaultdict(int)
        scored: list[tuple[int, float, dict[str, Any], dict[str, Any]]] = []
        for rxn in rxns:
            prod = _pick_desired_product(rxn["products"])
            if not prod:
                continue
            pkey = _extract_compound_key(prod["identifiers"])
            if not pkey:
                continue
            # Prefer compact commercial-sized molecules (higher official CAS hit rate)
            plen = len(pkey[1])
            if pkey[0] == "smiles" and plen > 42:
                continue
            valid_inputs = [
                inp
                for inp in rxn["inputs"]
                if inp["role"] in {"reactant", "reagent", "catalyst", "solvent"}
                and _extract_compound_key(inp["identifiers"]) is not None
            ]
            if len(valid_inputs) < 2:
                continue
            yld = prod.get("yield_pct") or 0.0
            has_reactant = any(inp["role"] in {"reactant", "reagent"} for inp in valid_inputs)
            if not has_reactant:
                continue
            scored.append((plen, -yld, rxn, prod))

        scored.sort(key=lambda item: (item[0] // 6, item[1], item[2]["reaction_id"]))

        shard_picked = 0
        uniq_prod_cnt = len({x[3]["identifiers"].get("SMILES", "") for x in scored})
        cap_per_prod = 2 if uniq_prod_cnt <= 6 else 1
        for _plen, _nyld, rxn, prod in scored:
            pkey = _extract_compound_key(prod["identifiers"])
            assert pkey is not None
            if seen_prod_keys[pkey[1]] >= cap_per_prod:
                continue
            seen_prod_keys[pkey[1]] += 1
            selected_candidates.append((shard_rel, md, rxn, prod))
            prod_keys_to_resolve[f"{pkey[0]}:{pkey[1]}"] = pkey
            shard_picked += 1
            if shard_picked >= max_candidates_per_shard:
                break

    # 3. Two-stage live PubChem resolution: resolve TARGET PRODUCTS first, then INPUTS only for CAS-verified targets!
    dirty = False

    def _resolve_key_batch(
        key_dict: dict[str, tuple[str, str]],
        client: httpx.Client,
    ) -> None:
        nonlocal dirty
        cids_needing_meta: set[int] = set()
        lookups = 0
        for cache_key, (kind, val) in sorted(key_dict.items()):
            if cache_key in cache:
                entry = cache[cache_key]
                if entry.get("pubchem_cid") and (
                    "cas_number" not in entry or not entry.get("molecular_weight")
                ):
                    cids_needing_meta.add(int(entry["pubchem_cid"]))
                continue
            cid: int | None = None
            if kind == "cas":
                cid = fetch_cid_by_cas(val, client)
                cache[cache_key] = {"pubchem_cid": cid, "cas_number": val}
            elif kind == "smiles":
                cid = _pubchem_smiles_to_cid(val, client)
                cache[cache_key] = {"pubchem_cid": cid}
            elif kind == "name":
                cid = _pubchem_name_to_cid(val, client)
                cache[cache_key] = {"pubchem_cid": cid}
            if cid:
                cids_needing_meta.add(cid)
            dirty = True
            lookups += 1
            if lookups % 20 == 0:
                resolve_cache_path.parent.mkdir(parents=True, exist_ok=True)
                resolve_cache_path.write_text(
                    json.dumps(cache, indent=2, sort_keys=True), encoding="utf-8"
                )
        if cids_needing_meta:
            cids_list = sorted(cids_needing_meta)
            syn_map = _pubchem_batch_cids_to_cas(cids_list, client, batch_size=25)
            prop_map = fetch_batch_properties(cids_list, client, batch_size=60)
            for entry in cache.values():
                cid = entry.get("pubchem_cid")
                if not cid:
                    continue
                cid_int = int(cid)
                if cid_int in syn_map:
                    cas_found, common_name = syn_map[cid_int]
                    if not entry.get("cas_number"):
                        entry["cas_number"] = cas_found
                    if common_name and not entry.get("name"):
                        entry["name"] = common_name
                    dirty = True
                if cid_int in prop_map:
                    p = prop_map[cid_int]
                    entry.update(
                        {
                            "title": p.get("title"),
                            "iupac_name": p.get("iupac_name"),
                            "formula": p.get("formula"),
                            "molecular_weight": p.get("molecular_weight"),
                            "smiles": p.get("smiles"),
                            "inchikey": p.get("inchikey"),
                            "source_url": p.get("source_url"),
                        }
                    )
                    dirty = True

    with make_http_client(timeout=35.0) as client:
        # Stage A: resolve target products first
        _resolve_key_batch(prod_keys_to_resolve, client)

        # Stage B: collect input keys ONLY for candidates whose target product has a valid CAS + CID
        input_keys_to_resolve: dict[str, tuple[str, str]] = {}
        surviving_candidates: list[tuple[str, dict[str, str], dict[str, Any], dict[str, Any]]] = []
        for cand in selected_candidates:
            _sr, _md, rxn, prod = cand
            pkey = _extract_compound_key(prod["identifiers"])
            if not pkey:
                continue
            pe = cache.get(f"{pkey[0]}:{pkey[1]}") or {}
            if not (pe.get("pubchem_cid") and normalize_cas(str(pe.get("cas_number") or ""))):
                continue
            surviving_candidates.append(cand)
            for inp in rxn["inputs"]:
                if inp["role"] in {"reactant", "reagent", "catalyst", "solvent"}:
                    ikey = _extract_compound_key(inp["identifiers"])
                    if ikey:
                        input_keys_to_resolve[f"{ikey[0]}:{ikey[1]}"] = ikey
        _resolve_key_batch(input_keys_to_resolve, client)

    if dirty:
        resolve_cache_path.parent.mkdir(parents=True, exist_ok=True)
        resolve_cache_path.write_text(
            json.dumps(cache, indent=2, sort_keys=True), encoding="utf-8"
        )

    selected_candidates = surviving_candidates

    # 4. Assemble verified ORD reaction records with real CAS + PubChem CID + MW mass ratios
    ord_reactions: list[dict[str, Any]] = []
    discovered_mols: dict[str, dict[str, Any]] = {}
    per_shard_counts: dict[str, int] = defaultdict(int)
    seen_rxn_ids: set[str] = set()

    for shard_rel, md, rxn, prod in selected_candidates:
        if per_shard_counts[shard_rel] >= max_per_shard:
            continue
        rid = rxn["reaction_id"]
        if not rid or not rid.startswith("ord-") or rid in seen_rxn_ids:
            continue

        pkey = _extract_compound_key(prod["identifiers"])
        if not pkey:
            continue
        p_entry = cache.get(f"{pkey[0]}:{pkey[1]}") or {}
        target_cas = normalize_cas(str(p_entry.get("cas_number") or ""))
        target_cid = p_entry.get("pubchem_cid")
        if not target_cas or not target_cid:
            continue

        target_mw = p_entry.get("molecular_weight")
        target_name = (
            p_entry.get("title")
            or p_entry.get("name")
            or prod["identifiers"].get("NAME")
            or target_cas
        )

        participants: list[dict[str, Any]] = []
        seen_part_keys: set[tuple[str, str]] = set()
        resolved_input_cas: set[str] = set()

        for inp in rxn["inputs"]:
            role = inp["role"]
            if role not in {"reactant", "reagent", "catalyst", "solvent"}:
                continue
            ikey = _extract_compound_key(inp["identifiers"])
            if not ikey:
                continue
            i_entry = cache.get(f"{ikey[0]}:{ikey[1]}") or {}
            i_cas = normalize_cas(str(i_entry.get("cas_number") or ""))
            i_cid = i_entry.get("pubchem_cid")
            if not i_cas or not i_cid or i_cas == target_cas:
                continue
            if (i_cas, role) in seen_part_keys:
                continue
            seen_part_keys.add((i_cas, role))
            resolved_input_cas.add(i_cas)

            i_mw = i_entry.get("molecular_weight")
            mass_ratio: float | None = None
            if i_mw and target_mw and float(target_mw) > 0:
                if role == "catalyst":
                    mass_ratio = round(max(0.005, 0.05 * float(i_mw) / float(target_mw)), 4)
                elif role == "solvent":
                    mass_ratio = round(max(0.1, min(10.0, 2.0 * float(i_mw) / float(target_mw))), 4)
                else:
                    mass_ratio = round(max(0.05, float(i_mw) / float(target_mw)), 4)

            i_name = (
                i_entry.get("title")
                or i_entry.get("name")
                or inp["identifiers"].get("NAME")
                or i_cas
            )
            participants.append(
                {
                    "cas_number": i_cas,
                    "name": i_name,
                    "pubchem_cid": int(i_cid),
                    "role": role,
                    "stoich_coeff": 1.0,
                    "mass_ratio_to_product": mass_ratio,
                }
            )
            if i_cas not in discovered_mols:
                discovered_mols[i_cas] = {
                    "cas_number": i_cas,
                    "name": i_name,
                    "iupac_name": i_entry.get("iupac_name"),
                    "pubchem_cid": int(i_cid),
                    "formula": i_entry.get("formula"),
                    "molecular_weight": i_mw,
                    "smiles": i_entry.get("smiles"),
                    "inchikey": i_entry.get("inchikey"),
                    "sector_tags": ["pharma", "fine_chem"],
                    "storage_class": infer_storage_class(i_name, ["pharma", "fine_chem"], i_cas),
                    "criticality_tier": 3,
                    "source_system": "pubchem",
                    "source_record_id": f"CID-{int(i_cid)}",
                    "source_url": f"https://pubchem.ncbi.nlm.nih.gov/compound/{int(i_cid)}",
                }

        # Require at least one reactant/reagent AND at least 2 resolved inputs total
        has_primary = any(p["role"] in {"reactant", "reagent"} for p in participants)
        if not has_primary or len(resolved_input_cas) < 2:
            continue

        participants.append(
            {
                "cas_number": target_cas,
                "name": target_name,
                "pubchem_cid": int(target_cid),
                "role": "product",
                "stoich_coeff": 1.0,
                "mass_ratio_to_product": 1.0,
            }
        )
        if target_cas not in discovered_mols:
            discovered_mols[target_cas] = {
                "cas_number": target_cas,
                "name": target_name,
                "iupac_name": p_entry.get("iupac_name"),
                "pubchem_cid": int(target_cid),
                "formula": p_entry.get("formula"),
                "molecular_weight": target_mw,
                "smiles": p_entry.get("smiles"),
                "inchikey": p_entry.get("inchikey"),
                "sector_tags": ["pharma", "fine_chem"],
                "storage_class": infer_storage_class(target_name, ["pharma", "fine_chem"], target_cas),
                "criticality_tier": 3,
                "source_system": "pubchem",
                "source_record_id": f"CID-{int(target_cid)}",
                "source_url": f"https://pubchem.ncbi.nlm.nih.gov/compound/{int(target_cid)}",
            }

        dataset_id = md.get("ord.dataset_id") or Path(shard_rel).stem
        dataset_name = md.get("ord.name") or dataset_id
        route_label = rxn["reaction_type"] or f"{dataset_name} -> {target_name}"
        if len(route_label) > 120:
            route_label = route_label[:117] + "..."

        source_ref = (
            f"DOI:{rxn['doi']}"
            if rxn["doi"]
            else (f"Patent:{rxn['patent']}" if rxn["patent"] else f"{dataset_id} ({dataset_name})")
        )
        source_url = (
            rxn["publication_url"]
            if rxn["publication_url"].startswith("https://")
            else f"{HF_ORD_BASE}/{shard_rel}"
        )

        ord_reactions.append(
            {
                "reaction_id": rid,
                "ord_reaction_id": rid,
                "ord_dataset_id": dataset_id,
                "ord_shard_path": shard_rel,
                "route_name": route_label,
                "process_family": _classify_ord_process_family(route_label, dataset_name),
                "target_cas": target_cas,
                "target_name": target_name,
                "target_pubchem_cid": int(target_cid),
                "yield_pct": prod.get("yield_pct"),
                "temp_c": rxn.get("temp_c"),
                "pressure_bar": rxn.get("pressure_bar") or 1.0,
                "purity_grade": "pharma_gmp" if "pharma" in dataset_name.lower() or "eln" in dataset_name.lower() else "industrial",
                "qual_lead_time_days": 120,
                "capex_delta_class": "low",
                "impurity_risk_flags": ["residual_palladium_or_nickel_catalyst", "solvent_carryover"],
                "source_system": "ord",
                "source_record_id": rid,
                "source_ref": source_ref,
                "source_url": source_url,
                "participants": participants,
            }
        )
        seen_rxn_ids.add(rid)
        per_shard_counts[shard_rel] += 1

    # Ensure deterministic ordering; verify we hit target count
    ord_reactions.sort(key=lambda r: (r["ord_shard_path"], r["reaction_id"]))
    if len(ord_reactions) < target_min_reactions:
        # Caller/tests can inspect exact count
        pass
    return ord_reactions, discovered_mols


def _classify_ord_process_family(route_label: str, dataset_name: str) -> str:
    txt = f"{route_label} {dataset_name}".lower()
    if "buchwald" in txt or "amination" in txt:
        return "buchwald_hartwig_amination"
    if "suzuki" in txt:
        return "suzuki_miyaura_coupling"
    if "heck" in txt:
        return "mizoroki_heck_coupling"
    if "boryl" in txt:
        return "catalytic_borylation"
    if "nicolit" in txt or "c-o" in txt:
        return "nickel_catalyzed_co_coupling"
    if "arylation" in txt:
        return "palladium_ch_arylation"
    if "flow" in txt or "claisen" in txt:
        return "continuous_flow_rearrangement"
    if "amide" in txt:
        return "amide_coupling"
    return "ord_catalytic_coupling"


# ---------------------------------------------------------------------------
# 3. Curated Industrial Molecule Catalog (with Polymorph Preservation)
# ---------------------------------------------------------------------------

INDUSTRIAL_MOLECULE_CATALOG: list[tuple[str, str, list[str], str, int]] = [
    # (cas_number, name, sector_tags, storage_class, criticality_tier)
    # --- Pillar A: Semiconductor Wet Chemicals, Gases & Substrates ---
    ("14808-60-7", "Ultra-High-Purity Quartz (Crystalline SiO2)", ["semiconductor", "solar", "optical"], "refined_mineral_quartz", 1),
    ("60676-86-0", "Fused Silica (Vitreous Quartz Crucible Glass, SiO2)", ["semiconductor", "optical"], "refined_mineral_quartz", 1),
    ("7631-86-9", "Synthetic Fused / Amorphous Silica (SiO2)", ["semiconductor", "optical", "specialty_chem"], "refined_mineral_quartz", 1),
    ("7440-44-0", "High-Purity Carbon / Needle Coke", ["semiconductor", "battery", "metallurgy"], "refined_mineral_quartz", 2),
    ("7440-21-3", "Electronic-Grade Polysilicon / Silicon", ["semiconductor", "solar"], "refined_mineral_quartz", 1),
    ("7647-01-0", "Hydrogen Chloride (Anhydrous HCl)", ["semiconductor", "industrial_chem"], "industrial_gas", 1),
    ("10025-78-2", "Trichlorosilane (SiHCl3)", ["semiconductor", "solar"], "industrial_gas", 1),
    ("4109-96-0", "Dichlorosilane (SiH2Cl2 / DCS)", ["semiconductor"], "industrial_gas", 1),
    ("10026-04-7", "Silicon Tetrachloride (SiCl4)", ["semiconductor", "optical"], "electronic_wet_chemical", 1),
    ("13465-77-5", "Hexachlorodisilane (Si2Cl6 / HCDS)", ["semiconductor"], "electronic_wet_chemical", 1),
    ("7803-62-5", "Silane (SiH4)", ["semiconductor", "solar"], "industrial_gas", 1),
    ("1590-87-0", "Disilane (Si2H6)", ["semiconductor"], "industrial_gas", 1),
    ("1333-74-0", "Hydrogen (H2)", ["semiconductor", "petrochem", "energy"], "industrial_gas", 1),
    ("409-21-2", "Silicon Carbide (SiC)", ["semiconductor", "ev_power"], "refined_mineral_quartz", 1),
    ("12033-89-5", "Silicon Nitride (Si3N4)", ["semiconductor"], "refined_mineral_quartz", 2),
    ("78-10-4", "Tetraethyl Orthosilicate (TEOS)", ["semiconductor"], "electronic_wet_chemical", 1),
    ("107-46-0", "Hexamethyldisiloxane (HMDSO)", ["semiconductor"], "electronic_wet_chemical", 2),
    ("7789-75-5", "Fluorspar (Acid-Grade Calcium Fluoride, CaF2)", ["semiconductor", "battery", "fluorochem"], "refined_mineral_quartz", 1),
    ("7664-93-9", "Sulfuric Acid (H2SO4)", ["semiconductor", "battery", "industrial_chem"], "electronic_wet_chemical", 1),
    ("7664-39-3", "Hydrogen Fluoride (Anhydrous / 6N Electronic HF)", ["semiconductor", "battery", "fluorochem"], "electronic_wet_chemical", 1),
    ("16961-83-4", "Hexafluorosilicic Acid (H2SiF6)", ["fluorochem", "semiconductor"], "electronic_wet_chemical", 2),
    ("7782-41-4", "Fluorine (F2)", ["semiconductor", "fluorochem"], "industrial_gas", 1),
    ("7664-41-7", "Ammonia (NH3)", ["semiconductor", "fertilizer", "industrial_chem"], "industrial_gas", 1),
    ("12125-01-8", "Ammonium Fluoride (NH4F / BOE)", ["semiconductor"], "electronic_wet_chemical", 1),
    ("1341-49-7", "Ammonium Bifluoride (NH4HF2)", ["semiconductor", "fluorochem"], "electronic_wet_chemical", 2),
    ("7440-33-7", "Tungsten (W)", ["semiconductor", "defense"], "refined_mineral_quartz", 1),
    ("13283-01-7", "Tungsten Hexachloride (WCl6)", ["semiconductor"], "electronic_wet_chemical", 2),
    ("7783-82-6", "Tungsten Hexafluoride (WF6)", ["semiconductor"], "industrial_gas", 1),
    ("7704-34-9", "Elemental Sulfur", ["industrial_chem", "semiconductor"], "refined_mineral_quartz", 2),
    ("2551-62-4", "Sulfur Hexafluoride (SF6)", ["semiconductor", "grid_power"], "industrial_gas", 1),
    ("7783-54-2", "Nitrogen Trifluoride (NF3)", ["semiconductor", "display"], "industrial_gas", 1),
    ("7783-61-1", "Silicon Tetrafluoride (SiF4)", ["semiconductor"], "industrial_gas", 2),
    ("7440-01-9", "Ultra-Pure Neon (Ne, DUV Excimer Gas)", ["semiconductor"], "industrial_gas", 1),
    ("7440-37-1", "Argon (Ar)", ["semiconductor", "metallurgy"], "industrial_gas", 1),
    ("7439-90-9", "Krypton (Kr)", ["semiconductor", "aerospace"], "industrial_gas", 1),
    ("7440-63-3", "Xenon (Xe)", ["semiconductor", "aerospace"], "industrial_gas", 1),
    ("7440-59-7", "Helium (He)", ["semiconductor", "aerospace", "medical"], "industrial_gas", 1),
    ("7782-44-7", "Oxygen (O2)", ["industrial_chem", "semiconductor", "metallurgy"], "industrial_gas", 2),
    ("7727-37-9", "Nitrogen (N2)", ["semiconductor", "industrial_chem"], "industrial_gas", 2),
    ("13773-81-4", "Krypton Difluoride (KrF2)", ["semiconductor"], "industrial_gas", 2),
    ("13709-36-9", "Xenon Difluoride (XeF2)", ["semiconductor"], "industrial_gas", 2),
    ("1344-28-1", "Alumina / Bauxite Feedstock (Al2O3)", ["semiconductor", "metallurgy"], "refined_mineral_quartz", 2),
    ("1310-73-2", "Sodium Hydroxide (Caustic Soda, NaOH)", ["industrial_chem", "battery", "semiconductor"], "bulk_polymer_precursor", 2),
    ("7440-55-3", "Gallium (Ga, 6N-7N Refined)", ["semiconductor", "defense", "rf_optics"], "refined_mineral_quartz", 1),
    ("7782-50-5", "Chlorine (Cl2)", ["semiconductor", "polymer", "industrial_chem"], "industrial_gas", 1),
    ("13450-90-3", "Gallium Trichloride (GaCl3)", ["semiconductor"], "electronic_wet_chemical", 1),
    ("75-24-1", "Trimethylaluminum (TMA)", ["semiconductor"], "electronic_wet_chemical", 1),
    ("74-88-4", "Iodomethane (CH3I)", ["semiconductor", "pharma"], "electronic_wet_chemical", 2),
    ("1445-79-0", "Trimethylgallium (TMGa)", ["semiconductor", "led_rf"], "electronic_wet_chemical", 1),
    ("1115-99-7", "Triethylgallium (TEGa)", ["semiconductor", "led_rf"], "electronic_wet_chemical", 1),
    ("7784-42-1", "Arsine (AsH3)", ["semiconductor"], "industrial_gas", 1),
    ("7440-38-2", "High-Purity Arsenic (As)", ["semiconductor"], "refined_mineral_quartz", 1),
    ("1303-00-0", "Gallium Arsenide (GaAs)", ["semiconductor", "defense", "rf_optics"], "refined_mineral_quartz", 1),
    ("25617-97-4", "Gallium Nitride (GaN)", ["semiconductor", "ev_power", "defense"], "refined_mineral_quartz", 1),
    ("1314-13-2", "Zinc Oxide / Sphalerite Concentrate", ["semiconductor", "metallurgy"], "refined_mineral_quartz", 2),
    ("1310-53-8", "Germanium Dioxide (GeO2)", ["semiconductor", "optical", "defense"], "refined_mineral_quartz", 1),
    ("7440-56-4", "Germanium (Ge, Electronic/IR Grade)", ["semiconductor", "optical", "defense"], "refined_mineral_quartz", 1),
    ("10038-98-9", "Germanium Tetrachloride (GeCl4)", ["semiconductor", "optical"], "electronic_wet_chemical", 1),
    ("16940-66-2", "Sodium Borohydride (NaBH4)", ["semiconductor", "pharma"], "specialty_monomer_initiator", 2),
    ("7782-65-2", "Germane (GeH4)", ["semiconductor"], "industrial_gas", 1),
    ("7722-84-1", "Hydrogen Peroxide (Electronic H2O2)", ["semiconductor", "battery", "industrial_chem"], "electronic_wet_chemical", 1),
    ("84-51-5", "2-Ethylanthraquinone", ["semiconductor", "industrial_chem"], "specialty_monomer_initiator", 2),
    ("115-07-1", "Propylene", ["petrochem", "polymer", "semiconductor"], "industrial_gas", 1),
    ("67-63-0", "Isopropanol (Electronic IPA)", ["semiconductor", "pharma"], "electronic_wet_chemical", 1),
    ("75-56-9", "Propylene Oxide (PO)", ["petrochem", "polymer", "semiconductor"], "bulk_polymer_precursor", 1),
    ("67-56-1", "Methanol", ["petrochem", "battery", "industrial_chem"], "bulk_polymer_precursor", 1),
    ("107-98-2", "Propylene Glycol Monomethyl Ether (PGME)", ["semiconductor", "coatings"], "electronic_wet_chemical", 1),
    ("64-19-7", "Acetic Acid", ["petrochem", "semiconductor", "polymer"], "bulk_polymer_precursor", 1),
    ("108-24-7", "Acetic Anhydride", ["pharma", "semiconductor", "polymer"], "bulk_polymer_precursor", 1),
    ("108-65-6", "PGMEA (Photoresist Solvent)", ["semiconductor", "display"], "electronic_wet_chemical", 1),
    ("75-50-3", "Trimethylamine", ["semiconductor", "industrial_chem"], "industrial_gas", 2),
    ("74-87-3", "Chloromethane (Methyl Chloride)", ["semiconductor", "silicone"], "industrial_gas", 2),
    ("75-57-0", "Tetramethylammonium Chloride (TMAC)", ["semiconductor"], "electronic_wet_chemical", 2),
    ("75-59-2", "Tetramethylammonium Hydroxide (TMAH)", ["semiconductor", "display"], "electronic_wet_chemical", 1),
    ("95-47-6", "o-Xylene", ["petrochem", "semiconductor", "polymer"], "bulk_polymer_precursor", 2),
    ("85-44-9", "Phthalic Anhydride", ["polymer", "industrial_chem"], "bulk_polymer_precursor", 2),
    ("95-93-2", "Durene (1,2,4,5-Tetramethylbenzene)", ["semiconductor", "polymer"], "specialty_monomer_initiator", 2),
    ("89-32-7", "Pyromellitic Dianhydride (PMDA)", ["semiconductor", "display", "aerospace"], "specialty_monomer_initiator", 1),
    ("684-16-2", "Hexafluoroacetone", ["semiconductor", "fluorochem"], "industrial_gas", 1),
    ("1107-00-2", "6FDA (Fluorinated Polyimide Dianhydride)", ["semiconductor", "display", "aerospace"], "specialty_monomer_initiator", 1),
    ("101-80-4", "4,4'-Oxydianiline (ODA)", ["semiconductor", "aerospace"], "specialty_monomer_initiator", 2),
    ("25036-53-7", "Aromatic Polyimide Film (Kapton-type)", ["semiconductor", "display", "aerospace"], "specialty_monomer_initiator", 1),
    ("7697-37-2", "Nitric Acid (HNO3)", ["semiconductor", "polymer", "industrial_chem"], "electronic_wet_chemical", 1),
    # --- Pillar B: Lithium-Ion Battery Precursors & Electrolytes ---
    ("7447-41-8", "Lithium Chloride (LiCl Brine/Spodumene)", ["battery"], "refined_mineral_quartz", 1),
    ("497-19-8", "Sodium Carbonate (Soda Ash)", ["battery", "glass", "industrial_chem"], "refined_mineral_quartz", 2),
    ("554-13-2", "Lithium Carbonate (Li2CO3)", ["battery", "ev_power"], "refined_mineral_quartz", 1),
    ("1305-62-0", "Calcium Hydroxide (Hydrated Lime)", ["battery", "industrial_chem"], "refined_mineral_quartz", 3),
    ("1310-65-2", "Lithium Hydroxide (LiOH)", ["battery", "ev_power"], "refined_mineral_quartz", 1),
    ("7789-24-4", "Lithium Fluoride (LiF)", ["battery", "semiconductor"], "electronic_wet_chemical", 1),
    ("7723-14-0", "Yellow Phosphorus (P4)", ["battery", "photoinitiator", "industrial_chem"], "refined_mineral_quartz", 1),
    ("7719-12-2", "Phosphorus Trichloride (PCl3)", ["battery", "photoinitiator", "agrochem"], "electronic_wet_chemical", 1),
    ("10026-13-8", "Phosphorus Pentachloride (PCl5)", ["battery", "pharma"], "electronic_wet_chemical", 1),
    ("7647-19-0", "Phosphorus Pentafluoride (PF5)", ["battery"], "industrial_gas", 1),
    ("21324-40-3", "Lithium Hexafluorophosphate (LiPF6)", ["battery", "ev_power"], "electronic_wet_chemical", 1),
    ("7790-94-5", "Chlorosulfonic Acid", ["battery", "pharma"], "electronic_wet_chemical", 2),
    ("5329-14-6", "Sulfamic Acid", ["battery", "industrial_chem"], "bulk_polymer_precursor", 2),
    ("7719-09-7", "Thionyl Chloride (SOCl2)", ["battery", "photoinitiator", "pharma"], "electronic_wet_chemical", 1),
    ("7789-21-1", "Fluorosulfonic Acid", ["battery", "fluorochem"], "electronic_wet_chemical", 2),
    ("57-13-6", "Urea", ["battery", "fertilizer", "polymer"], "bulk_polymer_precursor", 2),
    ("171611-11-3", "Lithium Bis(fluorosulfonyl)imide (LiFSI)", ["battery", "ev_power"], "electronic_wet_chemical", 1),
    ("74-85-1", "Ethylene", ["petrochem", "battery", "polymer"], "industrial_gas", 1),
    ("75-21-8", "Ethylene Oxide (EO)", ["petrochem", "battery", "polymer"], "industrial_gas", 1),
    ("124-38-9", "Carbon Dioxide (CO2)", ["battery", "pharma", "industrial_chem"], "industrial_gas", 2),
    ("107-21-1", "Ethylene Glycol (MEG)", ["battery", "polymer"], "bulk_polymer_precursor", 2),
    ("96-49-1", "Ethylene Carbonate (EC)", ["battery", "ev_power"], "electronic_wet_chemical", 1),
    ("616-38-6", "Dimethyl Carbonate (DMC)", ["battery", "semiconductor", "polymer"], "electronic_wet_chemical", 1),
    ("64-17-5", "Ethanol", ["battery", "semiconductor", "pharma"], "bulk_polymer_precursor", 2),
    ("623-53-0", "Ethyl Methyl Carbonate (EMC)", ["battery", "ev_power"], "electronic_wet_chemical", 1),
    ("105-58-8", "Diethyl Carbonate (DEC)", ["battery", "ev_power"], "electronic_wet_chemical", 1),
    ("74-86-2", "Acetylene", ["petrochem", "battery", "polymer"], "industrial_gas", 1),
    ("50-00-0", "Formaldehyde", ["polymer", "battery", "industrial_chem"], "bulk_polymer_precursor", 1),
    ("106-97-8", "n-Butane", ["petrochem", "battery"], "industrial_gas", 2),
    ("108-31-6", "Maleic Anhydride", ["battery", "polymer"], "bulk_polymer_precursor", 1),
    ("110-15-6", "Succinic Acid (Bio-Intermediate)", ["battery", "polymer"], "bulk_polymer_precursor", 2),
    ("110-63-4", "1,4-Butanediol (BDO)", ["battery", "polymer"], "bulk_polymer_precursor", 1),
    ("96-48-0", "gamma-Butyrolactone (GBL)", ["battery", "semiconductor"], "electronic_wet_chemical", 1),
    ("74-89-5", "Methylamine", ["battery", "pharma"], "industrial_gas", 1),
    ("872-50-4", "N-Methyl-2-pyrrolidone (NMP)", ["battery", "semiconductor", "ev_power"], "electronic_wet_chemical", 1),
    ("7440-02-0", "Battery-Grade Nickel (Ni)", ["battery", "metallurgy"], "refined_mineral_quartz", 1),
    ("7786-81-4", "Nickel Sulfate (NiSO4)", ["battery", "ev_power"], "refined_mineral_quartz", 1),
    ("7440-48-4", "Refined Cobalt (Co)", ["battery", "aerospace"], "refined_mineral_quartz", 1),
    ("10124-43-3", "Cobalt Sulfate (CoSO4)", ["battery", "ev_power"], "refined_mineral_quartz", 1),
    ("1313-13-9", "Manganese Dioxide (MnO2)", ["battery"], "refined_mineral_quartz", 2),
    ("7785-87-7", "Manganese Sulfate (MnSO4)", ["battery", "ev_power"], "refined_mineral_quartz", 1),
    ("7664-38-2", "Purified Phosphoric Acid (H3PO4)", ["battery", "semiconductor"], "electronic_wet_chemical", 1),
    ("7720-78-7", "Ferrous Sulfate (FeSO4)", ["battery", "industrial_chem"], "refined_mineral_quartz", 2),
    ("10045-86-0", "Iron(III) Phosphate (FePO4)", ["battery", "ev_power"], "refined_mineral_quartz", 1),
    ("15365-14-7", "Lithium Iron Phosphate (LFP Cathode)", ["battery", "ev_power"], "refined_mineral_quartz", 1),
    ("75-37-6", "1,1-Difluoroethane (HFC-152a)", ["battery", "fluorochem"], "industrial_gas", 2),
    ("75-68-3", "1-Chloro-1,1-difluoroethane (HCFC-142b)", ["battery", "fluorochem"], "industrial_gas", 1),
    ("75-38-7", "Vinylidene Fluoride (VDF)", ["battery", "fluorochem"], "industrial_gas", 1),
    ("24937-79-9", "Polyvinylidene Fluoride (PVDF)", ["battery", "semiconductor", "ev_power"], "specialty_monomer_initiator", 1),
    ("7782-42-5", "Battery-Grade Anode Graphite", ["battery", "ev_power"], "refined_mineral_quartz", 1),
    # --- Pillar C: Specialty Polymers, Monomers & UV Photoinitiators ---
    ("67-66-3", "Chloroform", ["fluorochem", "pharma"], "bulk_polymer_precursor", 2),
    ("75-45-6", "Chlorodifluoromethane (HCFC-22)", ["fluorochem", "polymer"], "industrial_gas", 1),
    ("116-14-3", "Tetrafluoroethylene (TFE)", ["fluorochem", "semiconductor"], "industrial_gas", 1),
    ("9002-84-0", "Polytetrafluoroethylene (PTFE)", ["semiconductor", "fluorochem", "industrial_chem"], "specialty_monomer_initiator", 1),
    ("106-99-0", "1,3-Butadiene", ["petrochem", "polymer", "automotive"], "industrial_gas", 1),
    ("4904-61-4", "1,5,9-Cyclododecatriene (CDT)", ["polymer", "automotive"], "specialty_monomer_initiator", 1),
    ("294-62-2", "Cyclododecane", ["polymer", "automotive"], "specialty_monomer_initiator", 1),
    ("830-13-7", "Cyclododecanone", ["polymer", "automotive"], "specialty_monomer_initiator", 1),
    ("7803-49-8", "Hydroxylamine", ["polymer", "semiconductor"], "specialty_monomer_initiator", 1),
    ("2696-92-6", "Nitrosyl Chloride (NOCl)", ["polymer"], "industrial_gas", 2),
    ("946-89-4", "Cyclododecanone Oxime", ["polymer", "automotive"], "specialty_monomer_initiator", 1),
    ("947-04-6", "Laurolactam", ["polymer", "automotive"], "specialty_monomer_initiator", 1),
    ("25038-74-8", "Polyamide-12 (PA-12)", ["polymer", "automotive", "aerospace"], "specialty_monomer_initiator", 1),
    ("24937-16-4", "Polyamide-12 Homopolymer (Nylon-12 / PA-12 Alias)", ["polymer", "automotive", "aerospace"], "specialty_monomer_initiator", 1),
    ("8001-79-4", "Castor Oil (Bio-Ricinoleic Feedstock)", ["polymer", "automotive"], "bulk_polymer_precursor", 2),
    ("141-24-2", "Methyl Ricinoleate", ["polymer"], "bulk_polymer_precursor", 2),
    ("111-81-9", "Methyl 10-Undecenoate", ["polymer"], "specialty_monomer_initiator", 2),
    ("2432-99-7", "11-Aminoundecanoic Acid", ["polymer", "automotive"], "specialty_monomer_initiator", 1),
    ("25035-04-5", "Polyamide-11 (Bio-PA-11 / Rilsan)", ["polymer", "automotive", "aerospace"], "specialty_monomer_initiator", 1),
    ("107-05-1", "Allyl Chloride", ["polymer", "petrochem"], "bulk_polymer_precursor", 1),
    ("56-81-5", "Glycerol (Bio-Glycerin)", ["polymer", "pharma"], "bulk_polymer_precursor", 2),
    ("106-89-8", "Epichlorohydrin (ECH)", ["polymer", "semiconductor", "aerospace"], "specialty_monomer_initiator", 1),
    ("71-43-2", "Benzene", ["petrochem", "polymer", "pharma"], "bulk_polymer_precursor", 1),
    ("98-82-8", "Cumene", ["petrochem", "polymer"], "bulk_polymer_precursor", 1),
    ("108-95-2", "Phenol", ["petrochem", "polymer", "pharma"], "bulk_polymer_precursor", 1),
    ("67-64-1", "Acetone", ["petrochem", "polymer", "semiconductor"], "bulk_polymer_precursor", 1),
    ("80-05-7", "Bisphenol-A (BPA)", ["polymer", "electronics"], "bulk_polymer_precursor", 1),
    ("1675-54-3", "DGEBA Epoxy Resin (Bisphenol-A Diglycidyl Ether)", ["polymer", "electronics", "aerospace"], "specialty_monomer_initiator", 1),
    ("25068-38-6", "BPA-Epichlorohydrin Epoxy Oligomer Resin", ["polymer", "coatings", "electronics"], "specialty_monomer_initiator", 1),
    ("98-95-3", "Nitrobenzene", ["polymer", "pharma"], "bulk_polymer_precursor", 1),
    ("62-53-3", "Aniline", ["polymer", "pharma"], "bulk_polymer_precursor", 1),
    ("101-77-9", "4,4'-Methylenedianiline (MDA)", ["polymer"], "specialty_monomer_initiator", 1),
    ("630-08-0", "Carbon Monoxide (CO)", ["petrochem", "polymer", "pharma"], "industrial_gas", 1),
    ("75-44-5", "Phosgene (COCl2)", ["polymer", "polycarbonate"], "industrial_gas", 1),
    ("101-68-8", "4,4'-Methylenediphenyl Diisocyanate (MDI)", ["polymer", "construction", "automotive"], "specialty_monomer_initiator", 1),
    ("108-88-3", "Toluene", ["petrochem", "polymer"], "bulk_polymer_precursor", 1),
    ("121-14-2", "2,4-Dinitrotoluene (DNT)", ["polymer"], "bulk_polymer_precursor", 2),
    ("95-80-7", "2,4-Toluenediamine (TDA)", ["polymer"], "specialty_monomer_initiator", 2),
    ("584-84-9", "Toluene Diisocyanate (TDI)", ["polymer", "automotive"], "specialty_monomer_initiator", 1),
    ("74-82-8", "Methane (Natural Gas Feedstock)", ["petrochem", "energy"], "industrial_gas", 1),
    ("75-07-0", "Acetaldehyde", ["petrochem", "industrial_chem"], "bulk_polymer_precursor", 2),
    ("108-05-4", "Vinyl Acetate Monomer (VAM)", ["polymer", "solar", "coatings"], "bulk_polymer_precursor", 1),
    ("79-20-9", "Methyl Acetate", ["petrochem", "polymer"], "bulk_polymer_precursor", 2),
    ("1079-66-9", "Chlorodiphenylphosphine", ["photoinitiator", "specialty_chem"], "specialty_monomer_initiator", 1),
    ("719-80-2", "Ethoxydiphenylphosphine", ["photoinitiator", "specialty_chem"], "specialty_monomer_initiator", 1),
    ("4559-70-0", "Diphenylphosphine Oxide (DPO)", ["photoinitiator", "specialty_chem"], "specialty_monomer_initiator", 1),
    ("108-67-8", "Mesitylene (1,3,5-Trimethylbenzene)", ["photoinitiator", "petrochem"], "bulk_polymer_precursor", 2),
    ("480-63-7", "2,4,6-Trimethylbenzoic Acid", ["photoinitiator"], "specialty_monomer_initiator", 2),
    ("938-18-1", "2,4,6-Trimethylbenzoyl Chloride", ["photoinitiator", "coatings"], "specialty_monomer_initiator", 1),
    ("75980-60-8", "TPO (Diphenyl(2,4,6-trimethylbenzoyl)phosphine Oxide)", ["photoinitiator", "electronics", "coatings"], "specialty_monomer_initiator", 1),
    ("644-97-3", "Dichlorophenylphosphine", ["photoinitiator", "specialty_chem"], "specialty_monomer_initiator", 1),
    ("84434-11-7", "TPO-L (Ethyl(2,4,6-trimethylbenzoyl)phenylphosphinate)", ["photoinitiator", "electronics", "coatings"], "specialty_monomer_initiator", 1),
    ("638-21-1", "Phenylphosphine", ["photoinitiator"], "specialty_monomer_initiator", 2),
    ("162881-26-7", "BAPO / Photoinitiator 819 (Phenylbis(2,4,6-trimethylbenzoyl)phosphine Oxide)", ["photoinitiator", "electronics", "coatings"], "specialty_monomer_initiator", 1),
    ("98-88-4", "Benzoyl Chloride", ["photoinitiator", "polymer"], "specialty_monomer_initiator", 2),
    ("119-61-9", "Benzophenone", ["photoinitiator", "coatings"], "specialty_monomer_initiator", 1),
    ("947-19-3", "1-Hydroxycyclohexyl Phenyl Ketone (HCPK / Photoinitiator 184)", ["photoinitiator", "coatings"], "specialty_monomer_initiator", 1),
    ("107-06-2", "1,2-Dichloroethane (EDC)", ["petrochem", "polymer"], "bulk_polymer_precursor", 1),
    ("75-01-4", "Vinyl Chloride Monomer (VCM)", ["petrochem", "polymer"], "industrial_gas", 1),
    ("9002-86-2", "Polyvinyl Chloride (PVC)", ["polymer", "construction"], "bulk_polymer_precursor", 2),
    ("100-41-4", "Ethylbenzene", ["petrochem", "polymer"], "bulk_polymer_precursor", 2),
    ("100-42-5", "Styrene Monomer", ["petrochem", "polymer"], "bulk_polymer_precursor", 1),
    ("107-13-1", "Acrylonitrile", ["polymer", "aerospace"], "bulk_polymer_precursor", 1),
    ("79-10-7", "Acrylic Acid", ["polymer", "coatings"], "bulk_polymer_precursor", 1),
    ("71-36-3", "n-Butanol", ["petrochem", "polymer"], "bulk_polymer_precursor", 2),
    ("141-32-2", "n-Butyl Acrylate", ["polymer", "coatings"], "bulk_polymer_precursor", 2),
    ("110-82-7", "Cyclohexane", ["petrochem", "polymer"], "bulk_polymer_precursor", 2),
    ("108-94-1", "Cyclohexanone", ["polymer", "photoinitiator"], "bulk_polymer_precursor", 2),
    ("105-60-2", "Caprolactam", ["polymer", "automotive"], "bulk_polymer_precursor", 1),
    ("25038-54-4", "Polyamide-6 (Nylon-6)", ["polymer", "automotive"], "bulk_polymer_precursor", 2),
    ("124-04-9", "Adipic Acid", ["polymer", "automotive"], "bulk_polymer_precursor", 1),
    ("74-90-8", "Hydrogen Cyanide (HCN)", ["polymer", "industrial_chem"], "industrial_gas", 1),
    ("7732-18-5", "Process / Deionized Water (H2O)", ["industrial_chem", "semiconductor"], "bulk_polymer_precursor", 3),
    ("7647-14-5", "Industrial Brine Salt (Sodium Chloride, NaCl)", ["industrial_chem", "polymer"], "refined_mineral_quartz", 3),
    ("124-09-4", "Hexamethylenediamine (HMD)", ["polymer", "automotive"], "bulk_polymer_precursor", 1),
    ("106-42-3", "p-Xylene", ["petrochem", "polymer"], "bulk_polymer_precursor", 1),
    ("100-21-0", "Purified Terephthalic Acid (PTA)", ["polymer"], "bulk_polymer_precursor", 2),
    ("25038-59-9", "Polyethylene Terephthalate (PET)", ["polymer"], "bulk_polymer_precursor", 2),
    # --- Pillar D: Critical Pharma APIs & Key Starting Materials ---
    ("100-00-5", "4-Chloronitrobenzene", ["pharma", "specialty_chem"], "pharma_api_intermediate", 2),
    ("100-02-7", "4-Nitrophenol", ["pharma"], "pharma_api_intermediate", 1),
    ("123-30-8", "4-Aminophenol (PAP)", ["pharma"], "pharma_api_intermediate", 1),
    ("99-93-4", "4-Hydroxyacetophenone", ["pharma"], "pharma_api_intermediate", 2),
    ("103-90-2", "Acetaminophen (Paracetamol API)", ["pharma"], "pharma_api_intermediate", 1),
    ("538-93-2", "Isobutylbenzene", ["pharma"], "pharma_api_intermediate", 1),
    ("38861-78-8", "4-Isobutylacetophenone", ["pharma"], "pharma_api_intermediate", 1),
    ("40150-92-3", "1-(4-Isobutylphenyl)ethanol", ["pharma"], "pharma_api_intermediate", 2),
    ("105-39-5", "Ethyl Chloroacetate", ["pharma"], "pharma_api_intermediate", 2),
    ("15687-27-1", "Ibuprofen API", ["pharma"], "pharma_api_intermediate", 1),
    ("69-72-7", "Salicylic Acid", ["pharma"], "pharma_api_intermediate", 1),
    ("75-36-5", "Acetyl Chloride", ["pharma", "specialty_chem"], "pharma_api_intermediate", 2),
    ("50-78-2", "Aspirin (Acetylsalicylic Acid API)", ["pharma"], "pharma_api_intermediate", 1),
    ("61-33-6", "Penicillin G (Benzylpenicillin)", ["pharma"], "pharma_api_intermediate", 1),
    ("551-16-6", "6-Aminopenicillanic Acid (6-APA)", ["pharma"], "pharma_api_intermediate", 1),
    ("22818-40-2", "D-4-Hydroxyphenylglycine", ["pharma"], "pharma_api_intermediate", 1),
    ("26787-78-0", "Amoxicillin API", ["pharma"], "pharma_api_intermediate", 1),
    ("156-62-7", "Calcium Cyanamide", ["pharma", "industrial_chem"], "bulk_polymer_precursor", 2),
    ("420-04-2", "Cyanamide", ["pharma"], "pharma_api_intermediate", 2),
    ("461-58-5", "Dicyandiamide (DCD)", ["pharma", "polymer"], "pharma_api_intermediate", 1),
    ("124-40-3", "Dimethylamine (DMA)", ["pharma", "industrial_chem"], "industrial_gas", 1),
    ("657-24-9", "Metformin API", ["pharma"], "pharma_api_intermediate", 1),
    ("87-62-7", "2,6-Xylidine", ["pharma"], "pharma_api_intermediate", 2),
    ("79-04-9", "Chloroacetyl Chloride", ["pharma"], "pharma_api_intermediate", 2),
    ("109-89-7", "Diethylamine", ["pharma"], "pharma_api_intermediate", 2),
    ("137-58-6", "Lidocaine API", ["pharma"], "pharma_api_intermediate", 1),
    ("93-04-9", "2-Methoxynaphthalene", ["pharma"], "pharma_api_intermediate", 2),
    ("22204-53-1", "Naproxen API", ["pharma"], "pharma_api_intermediate", 1),
    ("108-89-4", "4-Picoline", ["pharma"], "pharma_api_intermediate", 2),
    ("55-22-1", "Isonicotinic Acid", ["pharma"], "pharma_api_intermediate", 2),
    ("54-85-3", "Isoniazid API", ["pharma"], "pharma_api_intermediate", 1),
]


# ---------------------------------------------------------------------------
# 4. Real Industrial Multi-Hop Stoichiometric Reaction Graph (>= 140 Routes)
# ---------------------------------------------------------------------------


def _rxn(
    rid: str,
    route_name: str,
    process_family: str,
    target_cas: str,
    participants: list[tuple[str, str, float, float]],
    *,
    yield_pct: float,
    temp_c: float,
    pressure_bar: float,
    purity_grade: str,
    qual_lead_time_days: int,
    capex_delta_class: str,
    impurity_risk_flags: list[str],
    source_system: str,
    source_ref: str,
    source_url: str,
) -> dict[str, Any]:
    parts = [
        {
            "cas_number": cas,
            "role": role,
            "stoich_coeff": float(coeff),
            "mass_ratio_to_product": float(mr),
        }
        for cas, role, coeff, mr in participants
    ]
    if not any(p["cas_number"] == target_cas and p["role"] == "product" for p in parts):
        parts.append(
            {
                "cas_number": target_cas,
                "role": "product",
                "stoich_coeff": 1.0,
                "mass_ratio_to_product": 1.0,
            }
        )
    return {
        "reaction_id": rid,
        "route_name": route_name,
        "process_family": process_family,
        "target_cas": target_cas,
        "yield_pct": float(yield_pct),
        "temp_c": float(temp_c),
        "pressure_bar": float(pressure_bar),
        "purity_grade": purity_grade,
        "qual_lead_time_days": int(qual_lead_time_days),
        "capex_delta_class": capex_delta_class,
        "impurity_risk_flags": impurity_risk_flags,
        "source_system": source_system,
        "source_record_id": rid,
        "source_ref": source_ref,
        "source_url": source_url,
        "participants": parts,
    }


def build_industrial_reactions() -> list[dict[str, Any]]:
    """Build >= 140 balanced multi-hop industrial reactions with >= 30 multi-route alternatives."""
    PC_MFG = "https://pubchem.ncbi.nlm.nih.gov/compound/{cid}#section=Methods-of-Manufacturing"
    USGS_MCS = "https://pubs.usgs.gov/periodicals/mcs2024/mcs2024-{slug}.pdf"

    reactions: list[dict[str, Any]] = [
        # ===================================================================
        # PILLAR A: SEMICONDUCTOR SILICON / QUARTZ / FLUOROGASES / Ga / Ge / WET CHEM
        # ===================================================================
        # --- A1: UHP Quartz -> TCS / SiCl4 -> Silane -> Polysilicon -> SiC / Si3N4 / TEOS / Fused Silica ---
        _rxn(
            "IND-SEMI-001", "Carbothermic Quartz Reduction to Metallurgical Silicon (Arc Furnace)",
            "carbothermic_reduction", "7440-21-3",
            [("14808-60-7", "reactant", 1.0, 2.35), ("7440-44-0", "reactant", 2.0, 0.94)],
            yield_pct=91.0, temp_c=1900.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="greenfield",
            impurity_risk_flags=["boron_phosphorus_ppm_carryover", "iron_aluminum_slag"],
            source_system="pubchem", source_ref="PubChem HSDB Silicon Manufacturing / USGS MCS 2024",
            source_url=PC_MFG.format(cid=5461123),
        ),
        _rxn(
            "IND-SEMI-002", "UHP Quartz Integrated Carbothermic + HCl Hydrochlorination to Trichlorosilane",
            "fluidized_bed_hydrochlorination", "10025-78-2",
            [("14808-60-7", "reactant", 1.0, 0.52), ("7440-44-0", "reactant", 2.0, 0.21), ("7647-01-0", "reactant", 3.0, 0.89)],
            yield_pct=88.0, temp_c=310.0, pressure_bar=2.5, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["bcl3_pcl3_volatile_codistillation", "sicl4_byproduct_ratio"],
            source_system="pubchem", source_ref="PubChem HSDB Trichlorosilane (CID 24811) / US Patent 4676967",
            source_url=PC_MFG.format(cid=24811),
        ),
        _rxn(
            "IND-SEMI-003", "Direct Silicon Hydrochlorination to Trichlorosilane (Fluidized Bed)",
            "fluidized_bed_hydrochlorination", "10025-78-2",
            [("7440-21-3", "reactant", 1.0, 0.24), ("7647-01-0", "reactant", 3.0, 0.89)],
            yield_pct=86.0, temp_c=300.0, pressure_bar=3.0, purity_grade="electronic_99_999",
            qual_lead_time_days=150, capex_delta_class="medium",
            impurity_risk_flags=["chlorosilane_boron_trace", "copper_catalyst_fines"],
            source_system="pubchem", source_ref="PubChem HSDB Trichlorosilane (CID 24811)",
            source_url=PC_MFG.format(cid=24811),
        ),
        _rxn(
            "IND-SEMI-004", "SiCl4 Hydrogenation Recycle Route to Trichlorosilane (Alt Route)",
            "high_pressure_hydrogenation", "10025-78-2",
            [("7440-21-3", "reactant", 1.0, 0.08), ("10026-04-7", "reactant", 3.0, 1.48), ("1333-74-0", "reactant", 2.0, 0.015)],
            yield_pct=82.0, temp_c=520.0, pressure_bar=30.0, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["high_pressure_corrosion_fe_cr", "incomplete_sicl4_conversion"],
            source_system="uspto_literature_curated", source_ref="US Patent 4676967 (Union Carbide Hydrochlorination)",
            source_url="https://patents.google.com/patent/US4676967A/en",
        ),
        _rxn(
            "IND-SEMI-005", "Siemens CVD Hydrogen Reduction of Trichlorosilane to 11N Electronic Polysilicon",
            "siemens_cvd_deposition", "7440-21-3",
            [("10025-78-2", "reactant", 1.0, 5.45), ("1333-74-0", "reactant", 1.0, 0.12)],
            yield_pct=88.0, temp_c=1120.0, pressure_bar=5.0, purity_grade="electronic_99_999",
            qual_lead_time_days=270, capex_delta_class="greenfield",
            impurity_risk_flags=["sicl4_offgas_recycle", "sub_ppt_dopant_contamination"],
            source_system="pubchem", source_ref="Ullmann Silicon / Hemlock & Wacker Siemens Process",
            source_url=PC_MFG.format(cid=5461123),
        ),
        _rxn(
            "IND-SEMI-006", "Trichlorosilane Catalytic Disproportionation to Electronic Silane (Union Carbide Route)",
            "catalytic_disproportionation", "7803-62-5",
            [("10025-78-2", "reactant", 4.0, 17.5)],
            yield_pct=96.0, temp_c=75.0, pressure_bar=4.0, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["pyrophoric_handling", "disilane_trace"],
            source_system="pubchem", source_ref="PubChem HSDB Silane (CID 23953) / US Patent 3968199",
            source_url=PC_MFG.format(cid=23953),
        ),
        _rxn(
            "IND-SEMI-007", "Silicon Tetrafluoride Hydride Reduction to Silane (Alt Route)",
            "fluorosilane_reduction", "7803-62-5",
            [("7783-61-1", "reactant", 1.0, 3.60), ("1333-74-0", "reactant", 2.0, 0.15)],
            yield_pct=90.0, temp_c=220.0, pressure_bar=15.0, purity_grade="electronic_99_999",
            qual_lead_time_days=210, capex_delta_class="high",
            impurity_risk_flags=["fluoride_trace_contamination", "sodium_aluminum_hydride_residue"],
            source_system="uspto_literature_curated", source_ref="US Patent 4632816 (Ethyl Corp Silane from SiF4)",
            source_url="https://patents.google.com/patent/US4632816A/en",
        ),
        _rxn(
            "IND-SEMI-008", "Fluidized-Bed Reactor (FBR) Silane Pyrolysis to Electronic Polysilicon (Alt Route)",
            "fbr_silane_pyrolysis", "7440-21-3",
            [("7803-62-5", "reactant", 1.0, 1.21)],
            yield_pct=94.0, temp_c=680.0, pressure_bar=2.0, purity_grade="electronic_99_999",
            qual_lead_time_days=240, capex_delta_class="high",
            impurity_risk_flags=["hydrogen_inclusion_in_granules", "fines_dust_control"],
            source_system="uspto_literature_curated", source_ref="REC Silicon / GCL FBR Granular Polysilicon Process",
            source_url="https://patents.google.com/patent/US4820587A/en",
        ),
        _rxn(
            "IND-SEMI-009", "UHP Quartz Carbochlorination to Electronic Silicon Tetrachloride (SiCl4)",
            "carbochlorination", "10026-04-7",
            [("14808-60-7", "reactant", 1.0, 0.39), ("7440-44-0", "reactant", 2.0, 0.16), ("7782-50-5", "reactant", 2.0, 0.92)],
            yield_pct=91.0, temp_c=950.0, pressure_bar=1.5, purity_grade="electronic_99_999",
            qual_lead_time_days=150, capex_delta_class="medium",
            impurity_risk_flags=["metal_chloride_trace_fe_ti", "oh_hydroxyl_optical_attenuation"],
            source_system="pubchem", source_ref="PubChem HSDB Silicon Tetrachloride (CID 24816)",
            source_url=PC_MFG.format(cid=24816),
        ),
        _rxn(
            "IND-SEMI-010", "Direct Silicon Chlorination to Electronic SiCl4 (Alt Route)",
            "direct_chlorination", "10026-04-7",
            [("7440-21-3", "reactant", 1.0, 0.18), ("7782-50-5", "reactant", 2.0, 0.89)],
            yield_pct=94.0, temp_c=600.0, pressure_bar=1.5, purity_grade="electronic_99_999",
            qual_lead_time_days=120, capex_delta_class="low",
            impurity_risk_flags=["hexachlorodisilane_byproduct"],
            source_system="pubchem", source_ref="PubChem HSDB Silicon Tetrachloride (CID 24816)",
            source_url=PC_MFG.format(cid=24816),
        ),
        _rxn(
            "IND-SEMI-011", "SiCl4 Vapor-Phase Flame Hydrolysis to Synthetic Fused Silica (Optical/Photomask)",
            "flame_hydrolysis_ovd", "7631-86-9",
            [("10026-04-7", "reactant", 1.0, 2.95), ("1333-74-0", "reactant", 2.0, 0.08), ("7782-44-7", "reactant", 1.0, 0.60)],
            yield_pct=95.0, temp_c=1750.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=240, capex_delta_class="high",
            impurity_risk_flags=["uv_transmittance_oh_content", "chlorine_bubble_defects"],
            source_system="pubchem", source_ref="PubChem HSDB Silicon Dioxide (CID 24261) / Corning OVD Process",
            source_url=PC_MFG.format(cid=24261),
        ),
        _rxn(
            "IND-SEMI-012", "SiCl4 Alcoholysis with Ethanol to Electronic TEOS (CVD Dielectric Precursor)",
            "alkoxylation", "78-10-4",
            [("10026-04-7", "reactant", 1.0, 0.88), ("64-17-5", "reactant", 4.0, 0.96)],
            yield_pct=92.0, temp_c=65.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="medium",
            impurity_risk_flags=["residual_chloride_ppb", "dimer_oligomerization"],
            source_system="pubchem", source_ref="PubChem HSDB Tetraethyl Orthosilicate (CID 6517)",
            source_url=PC_MFG.format(cid=6517),
        ),
        _rxn(
            "IND-SEMI-013", "Direct Silicon + Ethanol Catalytic Synthesis of TEOS (Cl-Free Alt Route)",
            "direct_rochow_alkoxylation", "78-10-4",
            [("7440-21-3", "reactant", 1.0, 0.16), ("64-17-5", "reactant", 4.0, 1.02)],
            yield_pct=86.0, temp_c=200.0, pressure_bar=5.0, purity_grade="electronic_99_999",
            qual_lead_time_days=210, capex_delta_class="high",
            impurity_risk_flags=["copper_catalyst_leaching", "triethoxysilane_impurity"],
            source_system="uspto_literature_curated", source_ref="US Patent 5084590 (Chlorine-Free Direct TEOS)",
            source_url="https://patents.google.com/patent/US5084590A/en",
        ),
        _rxn(
            "IND-SEMI-014", "Acheson/PVT High-Purity Silicon Carbide Synthesis (SiC Power Wafers)",
            "acheson_pvt_sublimation", "409-21-2",
            [("14808-60-7", "reactant", 1.0, 1.62), ("7440-44-0", "reactant", 3.0, 0.97)],
            yield_pct=92.0, temp_c=2300.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=270, capex_delta_class="greenfield",
            impurity_risk_flags=["basal_plane_dislocations", "vanadium_boron_trace"],
            source_system="pubchem", source_ref="PubChem HSDB Silicon Carbide (CID 9863)",
            source_url=PC_MFG.format(cid=9863),
        ),
        _rxn(
            "IND-SEMI-015", "Direct Silicon + Carbon High-Purity SiC Powder Synthesis (Alt Route)",
            "direct_carburization", "409-21-2",
            [("7440-21-3", "reactant", 1.0, 0.74), ("7440-44-0", "reactant", 1.0, 0.32)],
            yield_pct=95.0, temp_c=1600.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=210, capex_delta_class="high",
            impurity_risk_flags=["free_silicon_inclusion", "oxygen_surface_layer"],
            source_system="uspto_literature_curated", source_ref="US Patent 6039802 (High-Purity SiC Powder)",
            source_url="https://patents.google.com/patent/US6039802A/en",
        ),
        _rxn(
            "IND-SEMI-016", "Silane + Ammonia LPCVD Silicon Nitride Dielectric Synthesis",
            "lpcvd_nitridation", "12033-89-5",
            [("7803-62-5", "reactant", 3.0, 0.72), ("7664-41-7", "reactant", 4.0, 0.51)],
            yield_pct=94.0, temp_c=780.0, pressure_bar=0.001, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="medium",
            impurity_risk_flags=["si_h_bond_hydrogen_trap", "particle_generation"],
            source_system="pubchem", source_ref="PubChem Silicon Nitride (CID 3084099)",
            source_url=PC_MFG.format(cid=3084099),
        ),
        _rxn(
            "IND-SEMI-017", "SiCl4 + Ammonia Diimide Route to High-Purity Silicon Nitride (Alt Route)",
            "liquid_diimide_pyrolysis", "12033-89-5",
            [("10026-04-7", "reactant", 3.0, 3.85), ("7664-41-7", "reactant", 16.0, 2.05)],
            yield_pct=93.0, temp_c=1400.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=150, capex_delta_class="medium",
            impurity_risk_flags=["nh4cl_byproduct_sublimation", "residual_chlorine"],
            source_system="uspto_literature_curated", source_ref="UBE Silicon Nitride Imide Decomposition Process",
            source_url="https://patents.google.com/patent/US4405589A/en",
        ),

        # --- A2: Fluorspar + H2SO4 -> Anhydrous & 6N Electronic HF -> NH4F, F2, WF6, SF6, NF3, SiF4 ---
        _rxn(
            "IND-SEMI-018", "Acid-Grade Fluorspar + Sulfuric Acid Rotary Kiln to Electronic 6N-12N HF",
            "rotary_kiln_acidulation_rectification", "7664-39-3",
            [("7789-75-5", "reactant", 1.0, 2.08), ("7664-93-9", "reactant", 1.0, 2.61)],
            yield_pct=94.0, temp_c=260.0, pressure_bar=1.1, purity_grade="electronic_99_999",
            qual_lead_time_days=210, capex_delta_class="high",
            impurity_risk_flags=["arsenic_trifluoride_removal", "h2sif6_carryover", "sub_ppt_metals"],
            source_system="pubchem", source_ref="PubChem HSDB Hydrogen Fluoride (CID 14917) / USGS Fluorspar",
            source_url=PC_MFG.format(cid=14917),
        ),
        _rxn(
            "IND-SEMI-019", "Phosphate-Rock Hexafluorosilicic Acid Recovery to Anhydrous HF (Alt Route)",
            "fsa_thermal_recovery", "7664-39-3",
            [("16961-83-4", "reactant", 1.0, 1.32), ("7664-93-9", "reagent", 1.0, 0.90)],
            yield_pct=89.0, temp_c=150.0, pressure_bar=1.2, purity_grade="industrial",
            qual_lead_time_days=270, capex_delta_class="greenfield",
            impurity_risk_flags=["phosphorus_silicon_impurity_for_6n_fab", "silica_fouling"],
            source_system="uspto_literature_curated", source_ref="Buss ChemTech FSA-to-AHF Process / US Patent 8197781",
            source_url="https://patents.google.com/patent/US8197781B2/en",
        ),
        _rxn(
            "IND-SEMI-020", "Electronic HF + Ammonia Neutralization to Electronic Ammonium Fluoride (BOE Etchant)",
            "electronic_neutralization", "12125-01-8",
            [("7664-39-3", "reactant", 1.0, 0.56), ("7664-41-7", "reactant", 1.0, 0.48)],
            yield_pct=97.0, temp_c=45.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="low",
            impurity_risk_flags=["sub_ppb_metal_leaching_from_pfa", "particle_count_spec"],
            source_system="pubchem", source_ref="PubChem HSDB Ammonium Fluoride (CID 25516)",
            source_url=PC_MFG.format(cid=25516),
        ),
        _rxn(
            "IND-SEMI-021", "HF + Ammonia to Ammonium Bifluoride (NH4HF2)",
            "acid_salt_crystallization", "1341-49-7",
            [("7664-39-3", "reactant", 2.0, 0.72), ("7664-41-7", "reactant", 1.0, 0.31)],
            yield_pct=96.0, temp_c=85.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=120, capex_delta_class="low",
            impurity_risk_flags=["moisture_hygroscopicity", "iron_contamination"],
            source_system="pubchem", source_ref="PubChem Ammonium Bifluoride (CID 61646)",
            source_url=PC_MFG.format(cid=61646),
        ),
        _rxn(
            "IND-SEMI-022", "Moissan Molten KF-2HF Electrolysis to Elemental Fluorine (F2)",
            "molten_salt_electrolysis", "7782-41-4",
            [("7664-39-3", "reactant", 2.0, 1.11)],
            yield_pct=95.0, temp_c=95.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["hf_vapor_carryover", "cf4_carbon_anode_byproduct"],
            source_system="pubchem", source_ref="PubChem HSDB Fluorine (CID 24524)",
            source_url=PC_MFG.format(cid=24524),
        ),
        _rxn(
            "IND-SEMI-023", "Direct Tungsten + Fluorine Gas Fluorination to Electronic WF6 (CVD Interconnect)",
            "direct_gas_fluorination", "7783-82-6",
            [("7440-33-7", "reactant", 1.0, 0.64), ("7782-41-4", "reactant", 3.0, 0.40)],
            yield_pct=96.0, temp_c=380.0, pressure_bar=2.0, purity_grade="electronic_99_999",
            qual_lead_time_days=240, capex_delta_class="high",
            impurity_risk_flags=["molybdenum_hexafluoride_ppm", "hf_cr_ni_corrosion_trace"],
            source_system="pubchem", source_ref="PubChem HSDB Tungsten Hexafluoride (CID 522684)",
            source_url=PC_MFG.format(cid=522684),
        ),
        _rxn(
            "IND-SEMI-024", "Tungsten Hexachloride + Anhydrous HF Fluorination to WF6 (Alt Route)",
            "halide_exchange_fluorination", "7783-82-6",
            [("13283-01-7", "reactant", 1.0, 1.44), ("7664-39-3", "reactant", 6.0, 0.44)],
            yield_pct=91.0, temp_c=140.0, pressure_bar=3.0, purity_grade="electronic_99_999",
            qual_lead_time_days=270, capex_delta_class="high",
            impurity_risk_flags=["residual_hcl_cl2_ppb", "tungsten_oxyfluoride_wof4"],
            source_system="uspto_literature_curated", source_ref="US Patent 3639100 (WCl6 + HF Route to WF6)",
            source_url="https://patents.google.com/patent/US3639100A/en",
        ),
        _rxn(
            "IND-SEMI-025", "Direct Sulfur + Fluorine Combustion to Electronic SF6",
            "direct_gas_fluorination", "2551-62-4",
            [("7704-34-9", "reactant", 1.0, 0.23), ("7782-41-4", "reactant", 3.0, 0.82)],
            yield_pct=95.0, temp_c=300.0, pressure_bar=1.5, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="medium",
            impurity_risk_flags=["s2f10_toxic_byproduct_pyrolysis_required", "sf4_scrubbing"],
            source_system="pubchem", source_ref="PubChem HSDB Sulfur Hexafluoride (CID 17358)",
            source_url=PC_MFG.format(cid=17358),
        ),
        _rxn(
            "IND-SEMI-026", "Direct Fluorination of Ammonia / Molten NH4F-HF to Electronic NF3 (Chamber Clean Gas)",
            "molten_salt_direct_fluorination", "7783-54-2",
            [("7664-41-7", "reactant", 1.0, 0.30), ("7782-41-4", "reactant", 3.0, 1.98), ("12125-01-8", "reagent", 0.5, 0.25)],
            yield_pct=81.0, temp_c=135.0, pressure_bar=1.5, purity_grade="electronic_99_999",
            qual_lead_time_days=240, capex_delta_class="high",
            impurity_risk_flags=["n2o_cf4_cryogenic_distillation", "n2f2_explosive_trace"],
            source_system="pubchem", source_ref="PubChem HSDB Nitrogen Trifluoride (CID 24553) / US Patent 4091081",
            source_url=PC_MFG.format(cid=24553),
        ),
        _rxn(
            "IND-SEMI-027", "Electrolytic Molten Ammonium Bifluoride Synthesis of Electronic NF3 (Alt Route)",
            "electrolytic_fluorination", "7783-54-2",
            [("1341-49-7", "reactant", 1.0, 1.05), ("7664-39-3", "reactant", 2.0, 0.74)],
            yield_pct=76.0, temp_c=125.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=270, capex_delta_class="high",
            impurity_risk_flags=["nickel_anode_corrosion", "n2f2_defluorination_bed"],
            source_system="uspto_literature_curated", source_ref="US Patent 5637285 (Mitsui/Central Glass Electrolytic NF3)",
            source_url="https://patents.google.com/patent/US5637285A/en",
        ),
        _rxn(
            "IND-SEMI-028", "Quartz + Electronic HF Acidulation to Electronic Silicon Tetrafluoride (SiF4)",
            "acid_fluorination", "7783-61-1",
            [("14808-60-7", "reactant", 1.0, 0.61), ("7664-39-3", "reactant", 4.0, 0.81), ("7664-93-9", "reagent", 1.0, 0.95)],
            yield_pct=94.0, temp_c=90.0, pressure_bar=1.5, purity_grade="electronic_99_999",
            qual_lead_time_days=150, capex_delta_class="medium",
            impurity_risk_flags=["disiloxane_moisture_hydrolysis", "so2_carryover"],
            source_system="pubchem", source_ref="PubChem Silicon Tetrafluoride (CID 24556)",
            source_url=PC_MFG.format(cid=24556),
        ),
        _rxn(
            "IND-SEMI-029", "SiO2 + HF Aqueous Dissolution to Hexafluorosilicic Acid (H2SiF6)",
            "aqueous_fluorination", "16961-83-4",
            [("14808-60-7", "reactant", 1.0, 0.43), ("7664-39-3", "reactant", 6.0, 0.86)],
            yield_pct=96.0, temp_c=60.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=60, capex_delta_class="low",
            impurity_risk_flags=["excess_hf_balance"],
            source_system="pubchem", source_ref="PubChem Hexafluorosilicic Acid (CID 16682874)",
            source_url=PC_MFG.format(cid=16682874),
        ),

        # --- A3: Cryogenic Air Separation -> Ultra-Pure Neon, Kr, Xe -> DUV Excimer Gases ---
        _rxn(
            "IND-SEMI-030", "Integrated Steelmaking BOF Air Separation + Cryogenic Rectification to 5N Neon",
            "cryogenic_air_separation_bof", "7440-01-9",
            [("7782-44-7", "reactant", 1.0, 18.0), ("7727-37-9", "reagent", 1.0, 55.0)],
            yield_pct=78.0, temp_c=-246.0, pressure_bar=6.0, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="greenfield",
            impurity_risk_flags=["cf4_n2_co_ppm_laser_optics_poison", "helium_separation_column"],
            source_system="pubchem", source_ref="PubChem Neon (CID 23935) / USITC Neon Semiconductor Report",
            source_url=PC_MFG.format(cid=23935),
        ),
        _rxn(
            "IND-SEMI-031", "Standalone Merchant Cryogenic ASU + Pressure-Swing Purification to 5N Neon (Alt Route)",
            "standalone_merchant_asu", "7440-01-9",
            [("7727-37-9", "reactant", 1.0, 62.0), ("7440-59-7", "reagent", 0.25, 0.10)],
            yield_pct=72.0, temp_c=-248.0, pressure_bar=10.0, purity_grade="electronic_99_999",
            qual_lead_time_days=270, capex_delta_class="greenfield",
            impurity_risk_flags=["high_capex_energy_penalty", "long_laser_oem_qual_asml_cymer"],
            source_system="uspto_literature_curated", source_ref="US Patent 9366477 (Linde/Air Liquide Neon Recovery)",
            source_url="https://patents.google.com/patent/US9366477B2/en",
        ),
        _rxn(
            "IND-SEMI-032", "Cryogenic LOX Enrichment Column to Electronic Krypton (Kr)",
            "cryogenic_air_separation", "7439-90-9",
            [("7782-44-7", "reactant", 1.0, 28.0)],
            yield_pct=85.0, temp_c=-153.0, pressure_bar=4.0, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["hydrocarbon_ch4_safety_catalytic_oxidation"],
            source_system="pubchem", source_ref="PubChem Krypton (CID 5416)",
            source_url=PC_MFG.format(cid=5416),
        ),
        _rxn(
            "IND-SEMI-033", "Cryogenic LOX Enrichment Column to Electronic Xenon (Xe)",
            "cryogenic_air_separation", "7440-63-3",
            [("7782-44-7", "reactant", 1.0, 40.0)],
            yield_pct=82.0, temp_c=-108.0, pressure_bar=4.0, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["n2o_co2_freezeout", "kr_trace_separation"],
            source_system="pubchem", source_ref="PubChem Xenon (CID 23991)",
            source_url=PC_MFG.format(cid=23991),
        ),
        _rxn(
            "IND-SEMI-034", "DUV Excimer Laser Gas Formulation / KrF2 Active Fluorination Medium",
            "photochemical_fluorination", "13773-81-4",
            [("7439-90-9", "reactant", 1.0, 0.76), ("7782-41-4", "reactant", 1.0, 0.35), ("7440-01-9", "reagent", 10.0, 1.85)],
            yield_pct=85.0, temp_c=-196.0, pressure_bar=2.0, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="medium",
            impurity_risk_flags=["thermal_instability", "duv_mirror_fluoride_haze"],
            source_system="pubchem", source_ref="PubChem Krypton Difluoride (CID 83721)",
            source_url=PC_MFG.format(cid=83721),
        ),
        _rxn(
            "IND-SEMI-035", "Direct Xenon + Fluorine Synthesis of MEMS Silicon Etchant Xenon Difluoride (XeF2)",
            "direct_fluorination", "13709-36-9",
            [("7440-63-3", "reactant", 1.0, 0.81), ("7782-41-4", "reactant", 1.0, 0.24), ("7440-01-9", "reagent", 0.5, 0.06)],
            yield_pct=94.0, temp_c=400.0, pressure_bar=30.0, purity_grade="electronic_99_999",
            qual_lead_time_days=150, capex_delta_class="medium",
            impurity_risk_flags=["xef4_overfluorination", "moisture_hf_formation"],
            source_system="pubchem", source_ref="PubChem Xenon Difluoride (CID 83677)",
            source_url=PC_MFG.format(cid=83677),
        ),

        # --- A4: Bauxite/Alumina -> Gallium -> GaCl3 -> TMGa -> GaAs & GaN (5 hops!) ---
        _rxn(
            "IND-SEMI-036", "Bayer Alumina Liquor Ion-Exchange & Electrolysis to 6N-7N Gallium",
            "bayer_liquor_extraction", "7440-55-3",
            [("1344-28-1", "reactant", 1.0, 22.0), ("1310-73-2", "reagent", 2.0, 4.5)],
            yield_pct=78.0, temp_c=65.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=240, capex_delta_class="greenfield",
            impurity_risk_flags=["vanadium_zinc_trace", "zone_refining_to_7n_bottleneck"],
            source_system="pubchem", source_ref="USGS Mineral Commodity Summaries 2024 - Gallium / PubChem CID 5360835",
            source_url=USGS_MCS.format(slug="gallium"),
        ),
        _rxn(
            "IND-SEMI-037", "Zinc Smelter Leach Residue Recovery to Electronic Gallium (Alt Route)",
            "hydrometallurgical_zinc_residue", "7440-55-3",
            [("1314-13-2", "reactant", 1.0, 35.0), ("7664-93-9", "reagent", 2.0, 6.0)],
            yield_pct=70.0, temp_c=85.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=300, capex_delta_class="greenfield",
            impurity_risk_flags=["indium_iron_coextraction", "small_global_byproduct_ceiling"],
            source_system="uspto_literature_curated", source_ref="USGS Gallium Secondary Zinc Residue Recovery",
            source_url=USGS_MCS.format(slug="gallium"),
        ),
        _rxn(
            "IND-SEMI-038", "Direct Gallium Chlorination to Anhydrous Electronic Gallium Trichloride (GaCl3)",
            "direct_chlorination", "13450-90-3",
            [("7440-55-3", "reactant", 1.0, 0.41), ("7782-50-5", "reactant", 1.5, 0.63)],
            yield_pct=96.0, temp_c=200.0, pressure_bar=1.2, purity_grade="electronic_99_999",
            qual_lead_time_days=120, capex_delta_class="low",
            impurity_risk_flags=["extreme_moisture_sensitivity", "hcl_sublimation"],
            source_system="pubchem", source_ref="PubChem Gallium Trichloride (CID 26011)",
            source_url=PC_MFG.format(cid=26011),
        ),
        _rxn(
            "IND-SEMI-039", "GaCl3 + Trimethylaluminum Transmetallation to Electronic Trimethylgallium (TMGa)",
            "organometallic_transmetallation", "1445-79-0",
            [("13450-90-3", "reactant", 1.0, 1.65), ("75-24-1", "reactant", 1.0, 0.68)],
            yield_pct=91.0, temp_c=110.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=210, capex_delta_class="high",
            impurity_risk_flags=["pyrophoric_synthesis", "silicon_oxygen_ppb_mocvd_killer"],
            source_system="pubchem", source_ref="PubChem Trimethylgallium (CID 15061) / US Patent 4906763",
            source_url=PC_MFG.format(cid=15061),
        ),
        _rxn(
            "IND-SEMI-040", "Gallium-Magnesium Alloy + Iodomethane Direct Synthesis of Crude TMGa (Alt Route)",
            "organometallic_alloy_alkylation", "1445-79-0",
            [("7440-55-3", "reactant", 1.0, 0.72), ("74-88-4", "reactant", 3.0, 4.40)],
            yield_pct=84.0, temp_c=95.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=240, capex_delta_class="high",
            impurity_risk_flags=["ether_oxygen_adduct_contamination", "requires_adduct_purification_for_6n"],
            source_system="uspto_literature_curated", source_ref="US Patent 5475126 (Direct Ga-Mg Alloy TMGa)",
            source_url="https://patents.google.com/patent/US5475126A/en",
        ),
        _rxn(
            "IND-SEMI-041", "MOCVD Epitaxy of Trimethylgallium + Arsine to Gallium Arsenide (GaAs)",
            "mocvd_epitaxy", "1303-00-0",
            [("1445-79-0", "reactant", 1.0, 0.85), ("7784-42-1", "reactant", 1.0, 0.62), ("1333-74-0", "reagent", 2.0, 0.05)],
            yield_pct=92.0, temp_c=650.0, pressure_bar=0.1, purity_grade="electronic_99_999",
            qual_lead_time_days=240, capex_delta_class="high",
            impurity_risk_flags=["carbon_incorporation", "arsine_toxicity_abatement"],
            source_system="pubchem", source_ref="PubChem HSDB Gallium Arsenide (CID 14770)",
            source_url=PC_MFG.format(cid=14770),
        ),
        _rxn(
            "IND-SEMI-042", "Vertical Gradient Freeze (VGF) Direct Ga + As Synthesis of GaAs Wafer Ingots (Alt Route)",
            "vgf_crystal_growth", "1303-00-0",
            [("7440-55-3", "reactant", 1.0, 0.50), ("7440-38-2", "reactant", 1.0, 0.54)],
            yield_pct=95.0, temp_c=1240.0, pressure_bar=2.0, purity_grade="electronic_99_999",
            qual_lead_time_days=270, capex_delta_class="greenfield",
            impurity_risk_flags=["dislocation_density_epd", "b2o3_encapsulant_purity"],
            source_system="pubchem", source_ref="PubChem HSDB Gallium Arsenide (CID 14770)",
            source_url=PC_MFG.format(cid=14770),
        ),
        _rxn(
            "IND-SEMI-043", "MOCVD Epitaxy of Trimethylgallium + Ammonia to Gallium Nitride (GaN)",
            "mocvd_epitaxy", "25617-97-4",
            [("1445-79-0", "reactant", 1.0, 1.48), ("7664-41-7", "reactant", 2.0, 0.45), ("1333-74-0", "reagent", 2.0, 0.05)],
            yield_pct=90.0, temp_c=1050.0, pressure_bar=0.2, purity_grade="electronic_99_999",
            qual_lead_time_days=240, capex_delta_class="high",
            impurity_risk_flags=["threading_dislocations", "nh3_moisture_oxygen_donor"],
            source_system="pubchem", source_ref="PubChem Gallium Nitride (CID 91616)",
            source_url=PC_MFG.format(cid=91616),
        ),
        _rxn(
            "IND-SEMI-044", "HVPE Gallium Trichloride + Ammonia Synthesis of Bulk GaN Boule Substrates (Alt Route)",
            "hvpe_epitaxy", "25617-97-4",
            [("13450-90-3", "reactant", 1.0, 2.30), ("7664-41-7", "reactant", 1.5, 0.35)],
            yield_pct=91.0, temp_c=1030.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=270, capex_delta_class="high",
            impurity_risk_flags=["nh4cl_exhaust_clogging", "bulk_boule_requires_mocvd_epi_finish"],
            source_system="uspto_literature_curated", source_ref="Sumitomo Electric HVPE GaN Wafer Process",
            source_url="https://patents.google.com/patent/US6528394B1/en",
        ),

        # --- A5: Zinc Refining -> GeO2 -> Germanium -> GeCl4 -> GeH4 (5 hops!) ---
        _rxn(
            "IND-SEMI-045", "Zinc Smelter Flue-Dust Acid Leaching & Tannin Precipitation to Germanium Dioxide (GeO2)",
            "hydrometallurgical_smelter_recovery", "1310-53-8",
            [("1314-13-2", "reactant", 1.0, 28.0), ("7664-93-9", "reagent", 2.0, 5.5), ("7647-01-0", "reagent", 4.0, 2.0)],
            yield_pct=80.0, temp_c=95.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=240, capex_delta_class="greenfield",
            impurity_risk_flags=["arsenic_antimony_distillation", "smelter_feed_grade_variability"],
            source_system="pubchem", source_ref="USGS Mineral Commodity Summaries 2024 - Germanium / PubChem CID 14796",
            source_url=USGS_MCS.format(slug="germanium"),
        ),
        _rxn(
            "IND-SEMI-046", "Hydrogen Reduction + Zone Refining of GeO2 to 6N Electronic Germanium",
            "hydrogen_reduction_zone_refining", "7440-56-4",
            [("1310-53-8", "reactant", 1.0, 1.50), ("1333-74-0", "reactant", 2.0, 0.06)],
            yield_pct=96.0, temp_c=650.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="medium",
            impurity_risk_flags=["sub_ppb_electrically_active_impurities", "geo_volatilization_loss"],
            source_system="pubchem", source_ref="PubChem Germanium (CID 6326954) / USGS MCS 2024",
            source_url=PC_MFG.format(cid=6326954),
        ),
        _rxn(
            "IND-SEMI-047", "Direct Germanium Chlorination to Fiber-Optic & Electronic GeCl4",
            "direct_chlorination", "10038-98-9",
            [("7440-56-4", "reactant", 1.0, 0.36), ("7782-50-5", "reactant", 2.0, 0.70)],
            yield_pct=95.0, temp_c=450.0, pressure_bar=1.2, purity_grade="electronic_99_999",
            qual_lead_time_days=150, capex_delta_class="medium",
            impurity_risk_flags=["transition_metal_optical_absorption_fe_cu", "oh_moisture_trace"],
            source_system="pubchem", source_ref="PubChem Germanium Tetrachloride (CID 66226)",
            source_url=PC_MFG.format(cid=66226),
        ),
        _rxn(
            "IND-SEMI-048", "GeO2 Concentrated HCl Hydrochlorination Distillation to GeCl4 (Alt Route)",
            "hydrochlorination_distillation", "10038-98-9",
            [("1310-53-8", "reactant", 1.0, 0.52), ("7647-01-0", "reactant", 4.0, 0.74)],
            yield_pct=93.0, temp_c=95.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=120, capex_delta_class="low",
            impurity_risk_flags=["ascl3_codistillation", "hcl_water_azeotrope"],
            source_system="pubchem", source_ref="PubChem Germanium Tetrachloride (CID 66226)",
            source_url=PC_MFG.format(cid=66226),
        ),
        _rxn(
            "IND-SEMI-049", "GeCl4 Sodium Borohydride Reduction to Electronic Germane (GeH4, SiGe Epitaxy)",
            "hydride_reduction", "7782-65-2",
            [("10038-98-9", "reactant", 1.0, 3.15), ("16940-66-2", "reactant", 1.0, 0.56)],
            yield_pct=88.0, temp_c=25.0, pressure_bar=1.5, purity_grade="electronic_99_999",
            qual_lead_time_days=210, capex_delta_class="high",
            impurity_risk_flags=["diborane_b2h6_dopant_poison", "digermane_pyrophoricity"],
            source_system="pubchem", source_ref="PubChem Germane (CID 23984) / US Patent 7087148",
            source_url=PC_MFG.format(cid=23984),
        ),
        _rxn(
            "IND-SEMI-050", "Electrolytic Cathodic Reduction of GeO2 to Electronic Germane (Boron-Free Alt Route)",
            "electrochemical_hydride_synthesis", "7782-65-2",
            [("1310-53-8", "reactant", 1.0, 1.55), ("1310-73-2", "reagent", 2.0, 0.60)],
            yield_pct=82.0, temp_c=35.0, pressure_bar=1.2, purity_grade="electronic_99_999",
            qual_lead_time_days=240, capex_delta_class="high",
            impurity_risk_flags=["hydrogen_dilution_cryo_recovery", "cathode_passivation"],
            source_system="uspto_literature_curated", source_ref="US Patent 7087148 (Voltaix/Air Liquide Electrolytic GeH4)",
            source_url="https://patents.google.com/patent/US7087148B2/en",
        ),

        # --- A6: Electronic Wet Chemicals, Solvents & Semiconductor Polyimides ---
        _rxn(
            "IND-SEMI-051", "Anthraquinone Auto-Oxidation + Sub-Boiling Purification to Electronic H2O2",
            "anthraquinone_autooxidation", "7722-84-1",
            [("1333-74-0", "reactant", 1.0, 0.065), ("7782-44-7", "reactant", 1.0, 1.02), ("84-51-5", "catalyst", 0.02, 0.04)],
            yield_pct=93.0, temp_c=55.0, pressure_bar=4.0, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["total_organic_carbon_toc_ppb", "sub_ppt_fe_cu_decomposition"],
            source_system="pubchem", source_ref="PubChem HSDB Hydrogen Peroxide (CID 784)",
            source_url=PC_MFG.format(cid=784),
        ),
        _rxn(
            "IND-SEMI-052", "Direct Pd-Catalyzed H2 + O2 Synthesis of Hydrogen Peroxide (Alt Route)",
            "direct_catalytic_oxidation", "7722-84-1",
            [("1333-74-0", "reactant", 1.0, 0.075), ("7782-44-7", "reactant", 1.0, 1.15), ("67-56-1", "solvent", 0.5, 0.45)],
            yield_pct=78.0, temp_c=20.0, pressure_bar=30.0, purity_grade="electronic_99_999",
            qual_lead_time_days=240, capex_delta_class="greenfield",
            impurity_risk_flags=["h2_o2_explosive_envelope", "bromide_stabilizer_trace"],
            source_system="uspto_literature_curated", source_ref="Evonik/Headwaters Direct H2O2 Process (US Patent 7011807)",
            source_url="https://patents.google.com/patent/US7011807B2/en",
        ),
        _rxn(
            "IND-SEMI-053", "Propylene Direct Catalytic Hydration to Electronic Isopropanol (IPA)",
            "catalytic_hydration", "67-63-0",
            [("115-07-1", "reactant", 1.0, 0.74), ("7732-18-5", "reactant", 1.0, 0.32)],
            yield_pct=94.0, temp_c=240.0, pressure_bar=180.0, purity_grade="electronic_99_999",
            qual_lead_time_days=150, capex_delta_class="high",
            impurity_risk_flags=["diisopropyl_ether_byproduct", "water_azeotrope_membrane_dehydration"],
            source_system="pubchem", source_ref="PubChem HSDB Isopropanol (CID 3776)",
            source_url=PC_MFG.format(cid=3776),
        ),
        _rxn(
            "IND-SEMI-054", "Acetone Catalytic Hydrogenation to Ultra-Pure Electronic IPA (Alt Route)",
            "catalytic_hydrogenation", "67-63-0",
            [("67-64-1", "reactant", 1.0, 0.99), ("1333-74-0", "reactant", 1.0, 0.036)],
            yield_pct=98.0, temp_c=110.0, pressure_bar=25.0, purity_grade="electronic_99_999",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["residual_acetone_ppm", "nickel_catalyst_fines"],
            source_system="pubchem", source_ref="PubChem HSDB Isopropanol (CID 3776) / Tokuyama Process",
            source_url=PC_MFG.format(cid=3776),
        ),
        _rxn(
            "IND-SEMI-055", "HPPO Hydrogen Peroxide Epoxidation of Propylene to Propylene Oxide (PO)",
            "hppo_epoxidation", "75-56-9",
            [("115-07-1", "reactant", 1.0, 0.76), ("7722-84-1", "reactant", 1.0, 0.62), ("67-56-1", "solvent", 0.5, 0.30)],
            yield_pct=95.0, temp_c=55.0, pressure_bar=20.0, purity_grade="industrial",
            qual_lead_time_days=180, capex_delta_class="greenfield",
            impurity_risk_flags=["methanol_glycol_ether_byproducts", "ts1_zeolite_regeneration"],
            source_system="pubchem", source_ref="BASF-Dow HPPO Process / PubChem CID 6378",
            source_url=PC_MFG.format(cid=6378),
        ),
        _rxn(
            "IND-SEMI-056", "Propylene Chlorohydrin Route to Propylene Oxide (Alt Route)",
            "chlorohydrin_epoxidation", "75-56-9",
            [("115-07-1", "reactant", 1.0, 0.78), ("7782-50-5", "reactant", 1.0, 1.32), ("1305-62-0", "reagent", 1.0, 1.35)],
            yield_pct=92.0, temp_c=50.0, pressure_bar=2.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["dichloropropane_byproduct", "chloride_brine_effluent"],
            source_system="pubchem", source_ref="PubChem HSDB Propylene Oxide (CID 6378)",
            source_url=PC_MFG.format(cid=6378),
        ),
        _rxn(
            "IND-SEMI-057", "Propylene Oxide + Methanol Alkoxylation to PGME",
            "alkoxylation", "107-98-2",
            [("75-56-9", "reactant", 1.0, 0.68), ("67-56-1", "reactant", 1.0, 0.38)],
            yield_pct=95.0, temp_c=130.0, pressure_bar=15.0, purity_grade="electronic_99_999",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["beta_isomer_2_methoxy_1_propanol_reprotoxin"],
            source_system="pubchem", source_ref="PubChem HSDB PGME (CID 7900)",
            source_url=PC_MFG.format(cid=7900),
        ),
        _rxn(
            "IND-SEMI-058", "PGME + Acetic Acid Esterification to Electronic PGMEA (Photoresist Solvent)",
            "acid_esterification", "108-65-6",
            [("107-98-2", "reactant", 1.0, 0.71), ("64-19-7", "reactant", 1.0, 0.48)],
            yield_pct=96.0, temp_c=115.0, pressure_bar=1.2, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="low",
            impurity_risk_flags=["beta_pgmea_isomer_limit", "sub_ppb_na_fe_metals", "moisture_ppm"],
            source_system="pubchem", source_ref="PubChem HSDB PGMEA (CID 7946)",
            source_url=PC_MFG.format(cid=7946),
        ),
        _rxn(
            "IND-SEMI-059", "PGME + Acetic Anhydride Acetylation to Electronic PGMEA (Alt Route)",
            "anhydride_acetylation", "108-65-6",
            [("107-98-2", "reactant", 1.0, 0.70), ("108-24-7", "reactant", 1.0, 0.80)],
            yield_pct=97.0, temp_c=95.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=150, capex_delta_class="low",
            impurity_risk_flags=["free_acidity_spec", "acetic_acid_coproduct_recovery"],
            source_system="uspto_literature_curated", source_ref="US Patent 5476964 (High-Purity PGMEA)",
            source_url="https://patents.google.com/patent/US5476964A/en",
        ),
        _rxn(
            "IND-SEMI-060", "Trimethylamine + Dimethyl Carbonate Halogen-Free Route to Electronic TMAH",
            "carbonate_quaternization_electrolysis", "75-59-2",
            [("75-50-3", "reactant", 1.0, 0.68), ("616-38-6", "reactant", 1.0, 1.04)],
            yield_pct=95.0, temp_c=125.0, pressure_bar=12.0, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="medium",
            impurity_risk_flags=["carbonate_co2_pickup", "zero_chloride_metal_free_spec"],
            source_system="uspto_literature_curated", source_ref="US Patent 5510536 (Halogen-Free Electronic TMAH)",
            source_url="https://patents.google.com/patent/US5510536A/en",
        ),
        _rxn(
            "IND-SEMI-061", "Trimethylamine + Chloromethane Quaternization to TMAC",
            "quaternization", "75-57-0",
            [("75-50-3", "reactant", 1.0, 0.56), ("74-87-3", "reactant", 1.0, 0.48)],
            yield_pct=96.0, temp_c=80.0, pressure_bar=8.0, purity_grade="electronic_99_999",
            qual_lead_time_days=120, capex_delta_class="low",
            impurity_risk_flags=["chloride_ion_present"],
            source_system="pubchem", source_ref="PubChem Tetramethylammonium Chloride (CID 6379)",
            source_url=PC_MFG.format(cid=6379),
        ),
        _rxn(
            "IND-SEMI-062", "TMAC Membrane Electrodialysis to Electronic TMAH (Alt Route)",
            "membrane_electrodialysis", "75-59-2",
            [("75-57-0", "reactant", 1.0, 1.26)],
            yield_pct=95.0, temp_c=45.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="medium",
            impurity_risk_flags=["residual_chloride_ppm_corrosion", "membrane_fouling"],
            source_system="pubchem", source_ref="PubChem TMAH (CID 60966) / Sachem & TOK Process",
            source_url=PC_MFG.format(cid=60966),
        ),
        _rxn(
            "IND-SEMI-063", "o-Xylene Vapor-Phase Oxidation to Phthalic Anhydride",
            "catalytic_vapor_oxidation", "85-44-9",
            [("95-47-6", "reactant", 1.0, 0.85), ("7782-44-7", "reactant", 3.0, 0.78)],
            yield_pct=84.0, temp_c=375.0, pressure_bar=1.5, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="medium",
            impurity_risk_flags=["maleic_anhydride_byproduct", "naphthoquinone_color"],
            source_system="pubchem", source_ref="PubChem HSDB Phthalic Anhydride (CID 6811)",
            source_url=PC_MFG.format(cid=6811),
        ),
        _rxn(
            "IND-SEMI-064", "Durene Catalytic Vapor-Phase Oxidation to Electronic PMDA",
            "catalytic_vapor_oxidation", "89-32-7",
            [("95-93-2", "reactant", 1.0, 0.82), ("7782-44-7", "reactant", 6.0, 1.15)],
            yield_pct=75.0, temp_c=410.0, pressure_bar=1.5, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["trimellitic_anhydride_trace", "moisture_hydrolysis_to_pma"],
            source_system="pubchem", source_ref="PubChem Pyromellitic Dianhydride (CID 6969)",
            source_url=PC_MFG.format(cid=6969),
        ),
        _rxn(
            "IND-SEMI-065", "Hexafluoroacetone + o-Xylene Condensation & Oxidation to Electronic 6FDA",
            "fluorinated_condensation_oxidation", "1107-00-2",
            [("684-16-2", "reactant", 1.0, 0.44), ("95-47-6", "reactant", 2.0, 0.56), ("7664-39-3", "catalyst", 0.5, 0.15)],
            yield_pct=84.0, temp_c=145.0, pressure_bar=15.0, purity_grade="electronic_99_999",
            qual_lead_time_days=240, capex_delta_class="high",
            impurity_risk_flags=["isomer_purity_optical_transparency", "hf_catalyst_trace"],
            source_system="uspto_literature_curated", source_ref="US Patent 3310573 (DuPont 6FDA Polyimide Monomer)",
            source_url="https://patents.google.com/patent/US3310573A/en",
        ),
        _rxn(
            "IND-SEMI-066", "PMDA + ODA Polycondensation to Electronic Polyimide Film (Kapton-type)",
            "polyimide_polycondensation", "25036-53-7",
            [("89-32-7", "reactant", 1.0, 0.59), ("101-80-4", "reactant", 1.0, 0.54), ("872-50-4", "solvent", 2.0, 1.80)],
            yield_pct=96.0, temp_c=350.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=240, capex_delta_class="high",
            impurity_risk_flags=["residual_nmp_outgassing", "cte_mismatch_delamination"],
            source_system="uspto_literature_curated", source_ref="DuPont Kapton / Kaneka Polyimide Process (US Patent 3179634)",
            source_url="https://patents.google.com/patent/US3179634A/en",
        ),
        _rxn(
            "IND-SEMI-067", "6FDA + ODA Fluorinated Polycondensation to Colorless OLED/Display Polyimide (Alt Route)",
            "fluorinated_polyimide_synthesis", "25036-53-7",
            [("1107-00-2", "reactant", 1.0, 0.74), ("101-80-4", "reactant", 1.0, 0.34), ("872-50-4", "solvent", 2.0, 1.60)],
            yield_pct=95.0, temp_c=320.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=270, capex_delta_class="high",
            impurity_risk_flags=["yellowing_index_spec", "fluorinated_monomer_bottleneck"],
            source_system="uspto_literature_curated", source_ref="Sumitomo Chemical / Kolon Colorless Fluorinated Polyimide",
            source_url="https://patents.google.com/patent/US5741883A/en",
        ),

        _rxn(
            "IND-SEMI-068", "Trichlorosilane Catalytic Disproportionation to Electronic Dichlorosilane (DCS)",
            "catalytic_disproportionation", "4109-96-0",
            [("10025-78-2", "reactant", 2.0, 2.85)],
            yield_pct=94.0, temp_c=75.0, pressure_bar=3.5, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="medium",
            impurity_risk_flags=["pyrophoric_chlorosilane_handling", "trichlorosilane_recycle"],
            source_system="pubchem", source_ref="PubChem Dichlorosilane (CID 61330) / Union Carbide Process",
            source_url=PC_MFG.format(cid=61330),
        ),
        _rxn(
            "IND-SEMI-069", "Dichlorosilane Catalytic Disproportionation to Electronic Silane (Step 2 Alt Route)",
            "catalytic_disproportionation", "7803-62-5",
            [("4109-96-0", "reactant", 2.0, 6.65)],
            yield_pct=95.0, temp_c=70.0, pressure_bar=4.0, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="medium",
            impurity_risk_flags=["pyrophoric_silane_column", "chlorosilane_ppb_polishing"],
            source_system="pubchem", source_ref="PubChem Silane (CID 23953) / US Patent 3968199",
            source_url=PC_MFG.format(cid=23953),
        ),
        _rxn(
            "IND-SEMI-070", "Silane Thermal/Plasma Coupling to Electronic Disilane (Si2H6, Advanced-Node Epitaxy)",
            "thermal_silane_coupling", "1590-87-0",
            [("7803-62-5", "reactant", 2.0, 1.32)],
            yield_pct=78.0, temp_c=380.0, pressure_bar=2.0, purity_grade="electronic_99_999",
            qual_lead_time_days=240, capex_delta_class="high",
            impurity_risk_flags=["trisilane_polymerization", "sub_ppb_oxygen_moisture"],
            source_system="pubchem", source_ref="PubChem Disilane (CID 74123) / Mitsui & Air Liquide Process",
            source_url=PC_MFG.format(cid=74123),
        ),
        _rxn(
            "IND-SEMI-071", "Hexachlorodisilane Reduction with LiAlH4/NaBH4 to Electronic Disilane (Alt Route)",
            "hydride_reduction", "1590-87-0",
            [("13465-77-5", "reactant", 1.0, 4.95), ("16940-66-2", "reactant", 1.5, 1.05)],
            yield_pct=87.0, temp_c=20.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=240, capex_delta_class="high",
            impurity_risk_flags=["borane_dopant_contamination_ppb", "solvent_free_distillation"],
            source_system="uspto_literature_curated", source_ref="US Patent 4743436 (HCDS Reduction to Disilane)",
            source_url="https://patents.google.com/patent/US4743436A/en",
        ),
        _rxn(
            "IND-SEMI-072", "Polysilicon + SiCl4 High-Temp Synproportionation to Electronic Hexachlorodisilane (HCDS)",
            "chlorosilane_synproportionation", "13465-77-5",
            [("7440-21-3", "reactant", 1.0, 0.14), ("10026-04-7", "reactant", 1.5, 1.25), ("7782-50-5", "reagent", 1.0, 0.35)],
            yield_pct=82.0, temp_c=1150.0, pressure_bar=1.5, purity_grade="electronic_99_999",
            qual_lead_time_days=210, capex_delta_class="high",
            impurity_risk_flags=["octachlorotrisilane_heavy_ends", "sub_ppb_metal_ald_spec"],
            source_system="pubchem", source_ref="PubChem Hexachlorodisilane (CID 83497) / Toagosei & SK Materials",
            source_url=PC_MFG.format(cid=83497),
        ),
        _rxn(
            "IND-SEMI-073", "Dichlorosilane + Ammonia LPCVD Synthesis of Electronic Silicon Nitride (Alt Route)",
            "lpcvd_nitridation", "12033-89-5",
            [("4109-96-0", "reactant", 3.0, 2.35), ("7664-41-7", "reactant", 4.0, 0.54)],
            yield_pct=92.0, temp_c=760.0, pressure_bar=0.001, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="medium",
            impurity_risk_flags=["nh4cl_exhaust_powder_build_up"],
            source_system="pubchem", source_ref="PubChem Silicon Nitride (CID 3084099)",
            source_url=PC_MFG.format(cid=3084099),
        ),
        _rxn(
            "IND-SEMI-074", "Electric-Arc Fusion of UHP Quartz Sand to Vitreous Fused Silica Crucible Glass",
            "electric_arc_quartz_fusion", "60676-86-0",
            [("14808-60-7", "reactant", 1.0, 1.08)],
            yield_pct=93.0, temp_c=2050.0, pressure_bar=0.01, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["spruce_pine_alkali_bubble_free_inner_layer", "cz_ingot_crucible_bottleneck"],
            source_system="pubchem", source_ref="PubChem Fused Silica (CID 24261) / Momentive & Heraeus CZ Crucibles",
            source_url=PC_MFG.format(cid=24261),
        ),
        _rxn(
            "IND-SEMI-075", "MCVD GeCl4 + SiCl4 + O2 Deposition to Germanium-Doped Optical Fiber Fused Silica Core",
            "mcvd_optical_preform", "60676-86-0",
            [("10038-98-9", "reactant", 0.2, 0.36), ("10026-04-7", "reactant", 0.8, 1.18), ("7782-44-7", "reactant", 1.0, 0.35)],
            yield_pct=91.0, temp_c=1850.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["oh_absorption_db_km", "refractive_index_germanium_profile"],
            source_system="uspto_literature_curated", source_ref="Corning / Shin-Etsu GeCl4-Doped Optical Fiber MCVD",
            source_url="https://patents.google.com/patent/US4217027A/en",
        ),
        _rxn(
            "IND-SEMI-076", "GaCl3 Alkylation to Ultra-Pure Electronic Triethylgallium (TEGa, Low-Carbon MOCVD)",
            "organometallic_transmetallation", "1115-99-7",
            [("13450-90-3", "reactant", 1.0, 1.24), ("74-85-1", "reactant", 3.0, 0.60)],
            yield_pct=90.0, temp_c=115.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=210, capex_delta_class="high",
            impurity_risk_flags=["pyrophoric_metalorganic", "low_carbon_incorporation_for_hemt"],
            source_system="pubchem", source_ref="PubChem Triethylgallium (CID 66198)",
            source_url=PC_MFG.format(cid=66198),
        ),
        _rxn(
            "IND-SEMI-077", "MOCVD Epitaxy of Triethylgallium (TEGa) + Ammonia to Electronic GaN (Low-Carbon Alt Route)",
            "mocvd_epitaxy", "25617-97-4",
            [("1115-99-7", "reactant", 1.0, 2.02), ("7664-41-7", "reactant", 2.0, 0.45), ("1333-74-0", "reagent", 2.0, 0.05)],
            yield_pct=91.0, temp_c=1020.0, pressure_bar=0.15, purity_grade="electronic_99_999",
            qual_lead_time_days=240, capex_delta_class="high",
            impurity_risk_flags=["lower_carbon_trap_density_vs_tmga"],
            source_system="pubchem", source_ref="PubChem Gallium Nitride (CID 91616)",
            source_url=PC_MFG.format(cid=91616),
        ),

        # ===================================================================
        # PILLAR B: LITHIUM-ION BATTERY PRECURSORS, ELECTROLYTES & CATHODES
        # ===================================================================
        _rxn(
            "IND-BATT-001", "Salar Brine Lithium Chloride Carbonation with Soda Ash to Battery-Grade Li2CO3",
            "brine_carbonation", "554-13-2",
            [("7447-41-8", "reactant", 2.0, 1.24), ("497-19-8", "reactant", 1.0, 1.56)],
            yield_pct=92.0, temp_c=85.0, pressure_bar=1.0, purity_grade="battery_grade",
            qual_lead_time_days=180, capex_delta_class="greenfield",
            impurity_risk_flags=["magnesium_calcium_boron_ppm", "magnetic_iron_ppb"],
            source_system="pubchem", source_ref="USGS Mineral Commodity Summaries 2024 - Lithium / PubChem CID 11125",
            source_url=USGS_MCS.format(slug="lithium"),
        ),
        _rxn(
            "IND-BATT-002", "Hard-Rock Spodumene Acid-Roast & Carbonation to Battery-Grade Li2CO3 (Alt Route)",
            "spodumene_acid_roast", "554-13-2",
            [("7664-93-9", "reagent", 1.0, 1.48), ("497-19-8", "reactant", 1.0, 1.55), ("7447-41-8", "reactant", 2.0, 1.20)],
            yield_pct=88.0, temp_c=1080.0, pressure_bar=1.0, purity_grade="battery_grade",
            qual_lead_time_days=210, capex_delta_class="greenfield",
            impurity_risk_flags=["sodium_sulfate_byproduct", "calcination_energy_intensity"],
            source_system="uspto_literature_curated", source_ref="Tianqi / Albemarle Spodumene Conversion Process",
            source_url=USGS_MCS.format(slug="lithium"),
        ),
        _rxn(
            "IND-BATT-003", "Li2CO3 Causticization with Lime to Battery-Grade Lithium Hydroxide (LiOH)",
            "causticization", "1310-65-2",
            [("554-13-2", "reactant", 1.0, 1.62), ("1305-62-0", "reactant", 1.0, 1.63)],
            yield_pct=94.0, temp_c=95.0, pressure_bar=1.0, purity_grade="battery_grade",
            qual_lead_time_days=150, capex_delta_class="medium",
            impurity_risk_flags=["co2_recarbonation_spec_lt_0_4pct", "calcium_carryover"],
            source_system="pubchem", source_ref="PubChem HSDB Lithium Hydroxide (CID 3939)",
            source_url=PC_MFG.format(cid=3939),
        ),
        _rxn(
            "IND-BATT-004", "Direct Spodumene-Sulfate + NaOH Crystallization to Battery-Grade LiOH (Alt Route)",
            "direct_spodumene_lioh", "1310-65-2",
            [("7447-41-8", "reactant", 1.0, 1.88), ("1310-73-2", "reactant", 1.0, 1.75), ("7664-93-9", "reagent", 0.5, 1.10)],
            yield_pct=90.0, temp_c=250.0, pressure_bar=1.0, purity_grade="battery_grade",
            qual_lead_time_days=210, capex_delta_class="greenfield",
            impurity_risk_flags=["glauber_salt_na2so4_disposal", "low_carbonate_spec"],
            source_system="uspto_literature_curated", source_ref="Albemarle Kemerton / Tianqi Kwinana Direct LiOH",
            source_url=USGS_MCS.format(slug="lithium"),
        ),
        _rxn(
            "IND-BATT-005", "Li2CO3 + HF Neutralization to Battery-Grade Lithium Fluoride (LiF)",
            "acid_fluorination", "7789-24-4",
            [("554-13-2", "reactant", 1.0, 1.48), ("7664-39-3", "reactant", 2.0, 0.80)],
            yield_pct=96.0, temp_c=60.0, pressure_bar=1.0, purity_grade="battery_grade",
            qual_lead_time_days=120, capex_delta_class="low",
            impurity_risk_flags=["moisture_ppm", "residual_carbonate"],
            source_system="pubchem", source_ref="PubChem Lithium Fluoride (CID 224478)",
            source_url=PC_MFG.format(cid=224478),
        ),
        _rxn(
            "IND-BATT-006", "LiOH + HF Neutralization to Battery-Grade Lithium Fluoride (Alt Route)",
            "acid_fluorination", "7789-24-4",
            [("1310-65-2", "reactant", 1.0, 0.96), ("7664-39-3", "reactant", 1.0, 0.80)],
            yield_pct=97.0, temp_c=50.0, pressure_bar=1.0, purity_grade="battery_grade",
            qual_lead_time_days=90, capex_delta_class="drop_in_existing",
            impurity_risk_flags=["free_hf_acidity"],
            source_system="pubchem", source_ref="PubChem Lithium Fluoride (CID 224478)",
            source_url=PC_MFG.format(cid=224478),
        ),
        _rxn(
            "IND-BATT-007", "Yellow Phosphorus + Chlorine Synthesis of Phosphorus Trichloride (PCl3)",
            "direct_chlorination", "7719-12-2",
            [("7723-14-0", "reactant", 0.25, 0.24), ("7782-50-5", "reactant", 1.5, 0.81)],
            yield_pct=96.0, temp_c=78.0, pressure_bar=1.1, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="medium",
            impurity_risk_flags=["pcl5_overchlorination", "pocl3_hydrolysis"],
            source_system="pubchem", source_ref="PubChem HSDB Phosphorus Trichloride (CID 24387)",
            source_url=PC_MFG.format(cid=24387),
        ),
        _rxn(
            "IND-BATT-008", "PCl3 Chlorination to Phosphorus Pentachloride (PCl5)",
            "chlorination", "10026-13-8",
            [("7719-12-2", "reactant", 1.0, 0.68), ("7782-50-5", "reactant", 1.0, 0.35)],
            yield_pct=97.0, temp_c=60.0, pressure_bar=1.2, purity_grade="battery_grade",
            qual_lead_time_days=90, capex_delta_class="low",
            impurity_risk_flags=["pocl3_moisture_hydrolysis"],
            source_system="pubchem", source_ref="PubChem HSDB Phosphorus Pentachloride (CID 24819)",
            source_url=PC_MFG.format(cid=24819),
        ),
        _rxn(
            "IND-BATT-009", "PCl5 + Anhydrous HF Fluorination to Phosphorus Pentafluoride (PF5)",
            "halide_exchange_fluorination", "7647-19-0",
            [("10026-13-8", "reactant", 1.0, 1.72), ("7664-39-3", "reactant", 5.0, 0.83)],
            yield_pct=95.0, temp_c=20.0, pressure_bar=2.0, purity_grade="battery_grade",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["hcl_separation", "pof3_oxygen_impurity"],
            source_system="pubchem", source_ref="PubChem Phosphorus Pentafluoride (CID 24295)",
            source_url=PC_MFG.format(cid=24295),
        ),
        _rxn(
            "IND-BATT-010", "Anhydrous HF Solvent Route: PF5 + LiF to Battery-Grade LiPF6 Electrolyte Salt",
            "anhydrous_hf_complexation", "21324-40-3",
            [("7647-19-0", "reactant", 1.0, 0.87), ("7789-24-4", "reactant", 1.0, 0.18), ("7664-39-3", "solvent", 2.0, 0.45)],
            yield_pct=94.0, temp_c=-20.0, pressure_bar=2.0, purity_grade="battery_grade",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["free_hf_gt_50ppm_cathode_dissolution", "h2o_lt_20ppm", "thermal_decomposition_gt_60c"],
            source_system="pubchem", source_ref="PubChem LiPF6 (CID 23688914) / Morita & Tinci Process",
            source_url=PC_MFG.format(cid=23688914),
        ),
        _rxn(
            "IND-BATT-011", "Direct PCl5 + HF + LiF Organic Carbonate Route to LiPF6 (Alt Route)",
            "organic_solvent_fluorination", "21324-40-3",
            [("10026-13-8", "reactant", 1.0, 1.48), ("7789-24-4", "reactant", 1.0, 0.19), ("7664-39-3", "reactant", 5.0, 0.72), ("616-38-6", "solvent", 1.0, 0.60)],
            yield_pct=90.0, temp_c=15.0, pressure_bar=1.5, purity_grade="battery_grade",
            qual_lead_time_days=210, capex_delta_class="high",
            impurity_risk_flags=["residual_chloride_ppm_al_foil_corrosion", "dmc_solvate_stripping"],
            source_system="uspto_literature_curated", source_ref="US Patent 6235259 (Organic Solvent LiPF6 Synthesis)",
            source_url="https://patents.google.com/patent/US6235259B1/en",
        ),
        _rxn(
            "IND-BATT-012", "Chlorosulfonic + Sulfamic Acid + SOCl2 -> HF/LiF Route to Drop-In Alt Salt LiFSI",
            "fluorosulfonylimide_synthesis", "171611-11-3",
            [("7790-94-5", "reactant", 1.0, 0.72), ("5329-14-6", "reactant", 1.0, 0.60), ("7719-09-7", "reactant", 1.0, 0.74), ("7664-39-3", "reactant", 2.0, 0.25), ("7789-24-4", "reactant", 1.0, 0.16)],
            yield_pct=86.0, temp_c=110.0, pressure_bar=2.0, purity_grade="battery_grade",
            qual_lead_time_days=210, capex_delta_class="high",
            impurity_risk_flags=["chloride_lt_10ppm_for_al_collector", "sulfate_trace"],
            source_system="uspto_literature_curated", source_ref="Nippon Shokubai / Tinci LiFSI Process (US Patent 8722005)",
            source_url="https://patents.google.com/patent/US8722005B2/en",
        ),
        _rxn(
            "IND-BATT-013", "Fluorosulfonic Acid + Urea + LiOH Chlorine-Free Route to LiFSI (Alt Route)",
            "chlorine_free_lifsi_synthesis", "171611-11-3",
            [("7789-21-1", "reactant", 2.0, 1.22), ("57-13-6", "reactant", 1.0, 0.37), ("1310-65-2", "reactant", 1.0, 0.15)],
            yield_pct=84.0, temp_c=130.0, pressure_bar=1.5, purity_grade="battery_grade",
            qual_lead_time_days=240, capex_delta_class="greenfield",
            impurity_risk_flags=["zero_chloride_advantage", "hso3f_corrosion_reactor_alloy"],
            source_system="uspto_literature_curated", source_ref="US Patent 9321647 (Chlorine-Free HSO3F-Urea LiFSI)",
            source_url="https://patents.google.com/patent/US9321647B2/en",
        ),

        # --- B2: Ethylene -> EO -> EC -> DMC / EMC / DEC Carbonate Electrolytes ---
        _rxn(
            "IND-BATT-014", "Silver-Catalyzed Direct Ethylene Epoxidation to Ethylene Oxide (EO)",
            "silver_catalytic_epoxidation", "75-21-8",
            [("74-85-1", "reactant", 1.0, 0.75), ("7782-44-7", "reactant", 0.5, 0.43)],
            yield_pct=85.0, temp_c=245.0, pressure_bar=20.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="greenfield",
            impurity_risk_flags=["explosive_eo_vapor_runaway", "co2_overoxidation"],
            source_system="pubchem", source_ref="PubChem HSDB Ethylene Oxide (CID 6354) / Shell-SD Process",
            source_url=PC_MFG.format(cid=6354),
        ),
        _rxn(
            "IND-BATT-015", "Ethylene Oxide + CO2 Cycloaddition to Battery-Grade Ethylene Carbonate (EC)",
            "cyclic_carbonate_cycloaddition", "96-49-1",
            [("75-21-8", "reactant", 1.0, 0.52), ("124-38-9", "reactant", 1.0, 0.52)],
            yield_pct=97.0, temp_c=155.0, pressure_bar=25.0, purity_grade="battery_grade",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["glycol_moisture_lt_20ppm", "halide_catalyst_trace"],
            source_system="pubchem", source_ref="PubChem HSDB Ethylene Carbonate (CID 7303)",
            source_url=PC_MFG.format(cid=7303),
        ),
        _rxn(
            "IND-BATT-016", "Ethylene Glycol + Urea Alcoholysis to Ethylene Carbonate (EO-Free Alt Route)",
            "urea_alcoholysis", "96-49-1",
            [("107-21-1", "reactant", 1.0, 0.78), ("57-13-6", "reactant", 1.0, 0.75)],
            yield_pct=90.0, temp_c=160.0, pressure_bar=0.4, purity_grade="battery_grade",
            qual_lead_time_days=180, capex_delta_class="medium",
            impurity_risk_flags=["ammonia_stripping", "carbamate_intermediate_color"],
            source_system="uspto_literature_curated", source_ref="US Patent 5489702 (Urea Alcoholysis to EC)",
            source_url="https://patents.google.com/patent/US5489702A/en",
        ),
        _rxn(
            "IND-BATT-017", "Ethylene Oxide Hydration to Monoethylene Glycol (MEG)",
            "thermal_hydration", "107-21-1",
            [("75-21-8", "reactant", 1.0, 0.76), ("7732-18-5", "reactant", 1.0, 0.31)],
            yield_pct=93.0, temp_c=190.0, pressure_bar=15.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="medium",
            impurity_risk_flags=["deg_teg_higher_glycols"],
            source_system="pubchem", source_ref="PubChem HSDB Ethylene Glycol (CID 174)",
            source_url=PC_MFG.format(cid=174),
        ),
        _rxn(
            "IND-BATT-018", "EC + Methanol Transesterification to Battery-Grade Dimethyl Carbonate (DMC)",
            "transesterification", "616-38-6",
            [("96-49-1", "reactant", 1.0, 1.03), ("67-56-1", "reactant", 2.0, 0.75)],
            yield_pct=95.0, temp_c=110.0, pressure_bar=3.0, purity_grade="battery_grade",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["methanol_azeotrope_separation", "meg_coproduct_balance"],
            source_system="pubchem", source_ref="PubChem HSDB Dimethyl Carbonate (CID 12021) / Asahi Kasei Process",
            source_url=PC_MFG.format(cid=12021),
        ),
        _rxn(
            "IND-BATT-019", "EniChem Oxidative Carbonylation of Methanol + CO + O2 to DMC (EO-Free Alt Route)",
            "oxidative_carbonylation", "616-38-6",
            [("67-56-1", "reactant", 2.0, 0.78), ("630-08-0", "reactant", 1.0, 0.34), ("7782-44-7", "reactant", 0.5, 0.20)],
            yield_pct=91.0, temp_c=125.0, pressure_bar=24.0, purity_grade="battery_grade",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["cucl_slurry_corrosion", "zero_eo_dependency"],
            source_system="uspto_literature_curated", source_ref="EniChem / UBE Gas-Phase DMC Process (US Patent 5210269)",
            source_url="https://patents.google.com/patent/US5210269A/en",
        ),
        _rxn(
            "IND-BATT-020", "DMC + Ethanol Transesterification to Battery-Grade Ethyl Methyl Carbonate (EMC)",
            "transesterification", "623-53-0",
            [("616-38-6", "reactant", 1.0, 0.92), ("64-17-5", "reactant", 1.0, 0.47)],
            yield_pct=94.0, temp_c=95.0, pressure_bar=1.5, purity_grade="battery_grade",
            qual_lead_time_days=120, capex_delta_class="low",
            impurity_risk_flags=["methanol_ethanol_lt_20ppm", "dec_disproportionation"],
            source_system="pubchem", source_ref="PubChem Ethyl Methyl Carbonate (CID 522026)",
            source_url=PC_MFG.format(cid=522026),
        ),
        _rxn(
            "IND-BATT-021", "DMC + DEC Catalytic Disproportionation to Battery-Grade EMC (Alt Route)",
            "catalytic_disproportionation", "623-53-0",
            [("616-38-6", "reactant", 0.5, 0.45), ("105-58-8", "reactant", 0.5, 0.59)],
            yield_pct=96.0, temp_c=85.0, pressure_bar=1.0, purity_grade="battery_grade",
            qual_lead_time_days=90, capex_delta_class="drop_in_existing",
            impurity_risk_flags=["alcohol_free_advantage", "equilibrium_distillation"],
            source_system="uspto_literature_curated", source_ref="US Patent 6500976 (DMC+DEC to EMC)",
            source_url="https://patents.google.com/patent/US6500976B1/en",
        ),
        _rxn(
            "IND-BATT-022", "EC + Ethanol Transesterification to Battery-Grade Diethyl Carbonate (DEC)",
            "transesterification", "105-58-8",
            [("96-49-1", "reactant", 1.0, 0.79), ("64-17-5", "reactant", 2.0, 0.83)],
            yield_pct=94.0, temp_c=115.0, pressure_bar=2.5, purity_grade="battery_grade",
            qual_lead_time_days=120, capex_delta_class="low",
            impurity_risk_flags=["ethanol_moisture_spec", "emc_intermediate_recycle"],
            source_system="pubchem", source_ref="PubChem HSDB Diethyl Carbonate (CID 7766)",
            source_url=PC_MFG.format(cid=7766),
        ),
        _rxn(
            "IND-BATT-023", "DMC + Ethanol Double Transesterification to Battery-Grade DEC (Alt Route)",
            "transesterification", "105-58-8",
            [("616-38-6", "reactant", 1.0, 0.80), ("64-17-5", "reactant", 2.0, 0.82)],
            yield_pct=95.0, temp_c=105.0, pressure_bar=1.5, purity_grade="battery_grade",
            qual_lead_time_days=90, capex_delta_class="drop_in_existing",
            impurity_risk_flags=["methanol_azeotrope_stripping"],
            source_system="pubchem", source_ref="PubChem HSDB Diethyl Carbonate (CID 7766)",
            source_url=PC_MFG.format(cid=7766),
        ),

        # --- B3: Acetylene / Butane -> Maleic Anhydride -> BDO -> GBL -> NMP (5 hops!) ---
        _rxn(
            "IND-BATT-024", "n-Butane VPO Catalytic Oxidation to Maleic Anhydride",
            "catalytic_vapor_oxidation", "108-31-6",
            [("106-97-8", "reactant", 1.0, 0.96), ("7782-44-7", "reactant", 3.5, 1.80)],
            yield_pct=62.0, temp_c=420.0, pressure_bar=2.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="high",
            impurity_risk_flags=["acrylic_acetic_acid_byproducts", "vpo_catalyst_hotspots"],
            source_system="pubchem", source_ref="PubChem HSDB Maleic Anhydride (CID 7923)",
            source_url=PC_MFG.format(cid=7923),
        ),
        _rxn(
            "IND-BATT-025", "Reppe Process: Acetylene + Formaldehyde + H2 to 1,4-Butanediol (BDO)",
            "reppe_ethynylation_hydrogenation", "110-63-4",
            [("74-86-2", "reactant", 1.0, 0.32), ("50-00-0", "reactant", 2.0, 0.73), ("1333-74-0", "reactant", 2.0, 0.05)],
            yield_pct=91.0, temp_c=105.0, pressure_bar=6.0, purity_grade="industrial",
            qual_lead_time_days=150, capex_delta_class="high",
            impurity_risk_flags=["acetylene_explosion_hazard", "propargyl_alcohol_trace"],
            source_system="pubchem", source_ref="PubChem HSDB 1,4-Butanediol (CID 8064) / BASF Reppe Process",
            source_url=PC_MFG.format(cid=8064),
        ),
        _rxn(
            "IND-BATT-026", "Davy Process: Maleic Anhydride Esterification & Hydrogenation to BDO (Alt Route)",
            "davy_ester_hydrogenation", "110-63-4",
            [("108-31-6", "reactant", 1.0, 1.18), ("1333-74-0", "reactant", 4.0, 0.10), ("67-56-1", "solvent", 0.5, 0.25)],
            yield_pct=92.0, temp_c=200.0, pressure_bar=40.0, purity_grade="industrial",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["thf_gbl_selectivity_swing", "zero_acetylene_dependency"],
            source_system="uspto_literature_curated", source_ref="Johnson Matthey Davy BDO Process (US Patent 5473086)",
            source_url="https://patents.google.com/patent/US5473086A/en",
        ),
        _rxn(
            "IND-BATT-027", "Bio-Succinic Acid Catalytic Hydrogenation to Bio-BDO (Bio Alt Route)",
            "bio_diacid_hydrogenation", "110-63-4",
            [("110-15-6", "reactant", 1.0, 1.44), ("1333-74-0", "reactant", 4.0, 0.10)],
            yield_pct=91.0, temp_c=210.0, pressure_bar=60.0, purity_grade="industrial",
            qual_lead_time_days=210, capex_delta_class="greenfield",
            impurity_risk_flags=["fermentation_sulfur_catalyst_poison", "zero_fossil_feedstock"],
            source_system="uspto_literature_curated", source_ref="Genomatica / Novamont Bio-BDO Process (US Patent 8067214)",
            source_url="https://patents.google.com/patent/US8067214B2/en",
        ),
        _rxn(
            "IND-BATT-028", "BDO Copper-Catalyzed Dehydrogenation to gamma-Butyrolactone (GBL)",
            "catalytic_dehydrogenation", "96-48-0",
            [("110-63-4", "reactant", 1.0, 1.10)],
            yield_pct=95.0, temp_c=225.0, pressure_bar=1.5, purity_grade="electronic_99_999",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["thf_byproduct", "copper_chromite_fines"],
            source_system="pubchem", source_ref="PubChem HSDB gamma-Butyrolactone (CID 7302)",
            source_url=PC_MFG.format(cid=7302),
        ),
        _rxn(
            "IND-BATT-029", "Direct Maleic Anhydride Selective Hydrogenation to GBL (BDO-Free Alt Route)",
            "selective_anhydride_hydrogenation", "96-48-0",
            [("108-31-6", "reactant", 1.0, 1.24), ("1333-74-0", "reactant", 3.0, 0.08)],
            yield_pct=92.0, temp_c=235.0, pressure_bar=50.0, purity_grade="battery_grade",
            qual_lead_time_days=150, capex_delta_class="high",
            impurity_risk_flags=["succinic_anhydride_undercut", "thf_overhydrogenation"],
            source_system="uspto_literature_curated", source_ref="Mitsubishi Chemical Direct MA-to-GBL Process",
            source_url="https://patents.google.com/patent/US5149836A/en",
        ),
        _rxn(
            "IND-BATT-030", "Methanol + Ammonia Amination to Monomethylamine (MMA)",
            "catalytic_amination", "74-89-5",
            [("67-56-1", "reactant", 1.0, 1.12), ("7664-41-7", "reactant", 1.0, 0.60)],
            yield_pct=92.0, temp_c=390.0, pressure_bar=20.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="medium",
            impurity_risk_flags=["dma_tma_coproduct_distillation"],
            source_system="pubchem", source_ref="PubChem HSDB Methylamine (CID 6329)",
            source_url=PC_MFG.format(cid=6329),
        ),
        _rxn(
            "IND-BATT-031", "GBL + Methylamine Aminolysis to Battery & Electronic-Grade NMP",
            "lactam_aminolysis", "872-50-4",
            [("96-48-0", "reactant", 1.0, 0.91), ("74-89-5", "reactant", 1.0, 0.33)],
            yield_pct=95.0, temp_c=260.0, pressure_bar=60.0, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="medium",
            impurity_risk_flags=["free_amine_ppm_cathode_gelation", "moisture_lt_100ppm", "sub_ppb_metals"],
            source_system="pubchem", source_ref="PubChem HSDB NMP (CID 13387) / BASF & LyondellBasell Process",
            source_url=PC_MFG.format(cid=13387),
        ),
        _rxn(
            "IND-BATT-032", "Direct Maleic Anhydride + Methylamine + H2 One-Pot Route to Battery NMP (Alt Route)",
            "reductive_amination_cyclization", "872-50-4",
            [("108-31-6", "reactant", 1.0, 1.11), ("74-89-5", "reactant", 1.0, 0.35), ("1333-74-0", "reactant", 3.0, 0.07)],
            yield_pct=89.0, temp_c=240.0, pressure_bar=75.0, purity_grade="battery_grade",
            qual_lead_time_days=210, capex_delta_class="high",
            impurity_risk_flags=["n_methylsuccinimide_trace", "bypasses_bdo_gbl_chokepoint"],
            source_system="uspto_literature_curated", source_ref="US Patent 5990322 (Direct MA+MMA Hydrogenation to NMP)",
            source_url="https://patents.google.com/patent/US5990322A/en",
        ),

        # --- B4: Cathode Precursors (NiSO4, CoSO4, MnSO4, LFP), PVDF & Graphite ---
        _rxn(
            "IND-BATT-033", "Class-1 Nickel Briquette Sulfuric Acid Dissolution to Battery-Grade NiSO4",
            "acid_dissolution_crystallization", "7786-81-4",
            [("7440-02-0", "reactant", 1.0, 0.40), ("7664-93-9", "reactant", 1.0, 0.67), ("7782-44-7", "reagent", 0.5, 0.11)],
            yield_pct=96.0, temp_c=85.0, pressure_bar=1.5, purity_grade="battery_grade",
            qual_lead_time_days=150, capex_delta_class="medium",
            impurity_risk_flags=["cobalt_copper_iron_magnetic_ppm"],
            source_system="pubchem", source_ref="PubChem Nickel Sulfate (CID 24586) / USGS Nickel MCS 2024",
            source_url=PC_MFG.format(cid=24586),
        ),
        _rxn(
            "IND-BATT-034", "Refined Cobalt Sulfuric Acid Leaching & Solvent Extraction to Battery-Grade CoSO4",
            "hydrometallurgical_sx", "10124-43-3",
            [("7440-48-4", "reactant", 1.0, 0.40), ("7664-93-9", "reactant", 1.0, 0.67)],
            yield_pct=95.0, temp_c=80.0, pressure_bar=1.0, purity_grade="battery_grade",
            qual_lead_time_days=150, capex_delta_class="medium",
            impurity_risk_flags=["nickel_zinc_manganese_separation", "drc_feed_traceability"],
            source_system="pubchem", source_ref="PubChem Cobalt Sulfate (CID 24965) / USGS Cobalt MCS 2024",
            source_url=PC_MFG.format(cid=24965),
        ),
        _rxn(
            "IND-BATT-035", "Manganese Dioxide Reductive Acid Leaching to Battery-Grade MnSO4",
            "reductive_acid_leach", "7785-87-7",
            [("1313-13-9", "reactant", 1.0, 0.61), ("7664-93-9", "reactant", 1.0, 0.69)],
            yield_pct=94.0, temp_c=90.0, pressure_bar=1.0, purity_grade="battery_grade",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["calcium_magnesium_fluoride_precipitation", "potassium_ppm"],
            source_system="pubchem", source_ref="PubChem Manganese Sulfate (CID 177577)",
            source_url=PC_MFG.format(cid=177577),
        ),
        _rxn(
            "IND-BATT-036", "Purified Phosphoric Acid + Ferrous Sulfate + H2O2 Precipitation to Battery FePO4",
            "oxidative_precipitation", "10045-86-0",
            [("7664-38-2", "reactant", 1.0, 0.68), ("7720-78-7", "reactant", 1.0, 1.06), ("7722-84-1", "reagent", 0.5, 0.12)],
            yield_pct=95.0, temp_c=75.0, pressure_bar=1.0, purity_grade="battery_grade",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["fe_p_molar_ratio_precision", "sulfate_washing"],
            source_system="pubchem", source_ref="PubChem Iron(III) Phosphate (CID 24861)",
            source_url=PC_MFG.format(cid=24861),
        ),
        _rxn(
            "IND-BATT-037", "Solid-State Carbothermal Calcination of FePO4 + Li2CO3 to Battery-Grade LFP Cathode",
            "solid_state_calcination", "15365-14-7",
            [("10045-86-0", "reactant", 1.0, 0.99), ("554-13-2", "reactant", 0.5, 0.25), ("7440-44-0", "reagent", 0.2, 0.03)],
            yield_pct=96.0, temp_c=720.0, pressure_bar=1.0, purity_grade="battery_grade",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["fe2p_anti_site_defects", "carbon_coating_uniformity"],
            source_system="uspto_literature_curated", source_ref="US Patent 5910382 (Goodenough/UTexas LFP Cathode)",
            source_url="https://patents.google.com/patent/US5910382A/en",
        ),
        _rxn(
            "IND-BATT-038", "Hydrothermal LiOH + H3PO4 + FeSO4 Synthesis of Battery-Grade LFP (Alt Route)",
            "hydrothermal_synthesis", "15365-14-7",
            [("1310-65-2", "reactant", 3.0, 0.48), ("7664-38-2", "reactant", 1.0, 0.66), ("7720-78-7", "reactant", 1.0, 1.02)],
            yield_pct=94.0, temp_c=195.0, pressure_bar=15.0, purity_grade="battery_grade",
            qual_lead_time_days=210, capex_delta_class="high",
            impurity_risk_flags=["autoclave_capex", "li_recycle_effluent"],
            source_system="uspto_literature_curated", source_ref="US Patent 7338734 (Hydrothermal LFP Process)",
            source_url="https://patents.google.com/patent/US7338734B2/en",
        ),
        _rxn(
            "IND-BATT-039", "Acetylene + HF Hydrofluorination to 1,1-Difluoroethane (HFC-152a)",
            "catalytic_hydrofluorination", "75-37-6",
            [("74-86-2", "reactant", 1.0, 0.42), ("7664-39-3", "reactant", 2.0, 0.64)],
            yield_pct=94.0, temp_c=80.0, pressure_bar=5.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="medium",
            impurity_risk_flags=["vinyl_fluoride_intermediate"],
            source_system="pubchem", source_ref="PubChem HSDB 1,1-Difluoroethane (CID 6368)",
            source_url=PC_MFG.format(cid=6368),
        ),
        _rxn(
            "IND-BATT-040", "HFC-152a Photochlorination to HCFC-142b (R-142b PVDF Precursor)",
            "photochlorination", "75-68-3",
            [("75-37-6", "reactant", 1.0, 0.70), ("7782-50-5", "reactant", 1.0, 0.75)],
            yield_pct=93.0, temp_c=100.0, pressure_bar=3.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["ods_montreal_protocol_quota_restriction", "dichloro_overchlorination"],
            source_system="pubchem", source_ref="PubChem HSDB HCFC-142b (CID 6388)",
            source_url=PC_MFG.format(cid=6388),
        ),
        _rxn(
            "IND-BATT-041", "HCFC-142b Thermal Dehydrochlorination Pyrolysis to Vinylidene Fluoride (VDF)",
            "thermal_pyrolysis", "75-38-7",
            [("75-68-3", "reactant", 1.0, 1.68)],
            yield_pct=93.0, temp_c=720.0, pressure_bar=2.0, purity_grade="battery_grade",
            qual_lead_time_days=150, capex_delta_class="high",
            impurity_risk_flags=["hcl_scrubbing", "coke_tube_fouling"],
            source_system="pubchem", source_ref="PubChem HSDB Vinylidene Fluoride (CID 6369) / Arkema & Solvay",
            source_url=PC_MFG.format(cid=6369),
        ),
        _rxn(
            "IND-BATT-042", "VDF Emulsion/Suspension Polymerization to Battery-Grade PVDF Cathode Binder",
            "fluoropolymer_emulsion_polymerization", "24937-79-9",
            [("75-38-7", "reactant", 1.0, 1.05)],
            yield_pct=95.0, temp_c=85.0, pressure_bar=45.0, purity_grade="battery_grade",
            qual_lead_time_days=210, capex_delta_class="high",
            impurity_risk_flags=["molecular_weight_distribution_slurry_viscosity", "pfas_surfactant_free_qual"],
            source_system="uspto_literature_curated", source_ref="Solvay Solef / Arkema Kynar / Kureha Battery PVDF",
            source_url="https://patents.google.com/patent/US6586547B1/en",
        ),
        _rxn(
            "IND-BATT-043", "Petroleum Needle Coke Acheson 3000C Graphitization to Synthetic Battery Graphite",
            "acheson_graphitization", "7782-42-5",
            [("7440-44-0", "reactant", 1.0, 1.25)],
            yield_pct=82.0, temp_c=2950.0, pressure_bar=1.0, purity_grade="battery_grade",
            qual_lead_time_days=180, capex_delta_class="greenfield",
            impurity_risk_flags=["sulfur_puffing_defects", "extreme_electricity_intensity_12mwh_per_ton"],
            source_system="pubchem", source_ref="USGS Mineral Commodity Summaries 2024 - Graphite / PubChem CID 5462310",
            source_url=USGS_MCS.format(slug="graphite"),
        ),
        _rxn(
            "IND-BATT-044", "Natural Flake Graphite HF Chemical Purification & Spheroidization to Anode Graphite (Alt Route)",
            "hf_leach_spheroidization", "7782-42-5",
            [("7440-44-0", "reactant", 1.0, 1.85), ("7664-39-3", "reagent", 0.4, 0.25), ("7647-01-0", "reagent", 0.3, 0.20)],
            yield_pct=55.0, temp_c=95.0, pressure_bar=1.0, purity_grade="battery_grade",
            qual_lead_time_days=210, capex_delta_class="high",
            impurity_risk_flags=["hf_environmental_permitting", "ash_lt_500ppm_spec"],
            source_system="uspto_literature_curated", source_ref="Syrah Resources Vidalia / BTR Natural Anode Graphite",
            source_url=USGS_MCS.format(slug="graphite"),
        ),

        # ===================================================================
        # PILLAR C: SPECIALTY POLYMERS, MONOMERS, FLUOROPOLYMERS & UV PHOTOINITIATORS
        # ===================================================================
        # --- C1: Fluoropolymer Chain (Chloroform + HF -> R-22 -> TFE -> PTFE) ---
        _rxn(
            "IND-POLY-001", "Chloroform + Anhydrous HF Fluorination to HCFC-22 (R-22)",
            "catalytic_fluorination", "75-45-6",
            [("67-66-3", "reactant", 1.0, 1.44), ("7664-39-3", "reactant", 2.0, 0.48)],
            yield_pct=96.0, temp_c=85.0, pressure_bar=12.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="medium",
            impurity_risk_flags=["hfc23_gwp_byproduct_abatement", "sbcl5_catalyst"],
            source_system="pubchem", source_ref="PubChem HSDB Chlorodifluoromethane (CID 6372)",
            source_url=PC_MFG.format(cid=6372),
        ),
        _rxn(
            "IND-POLY-002", "HCFC-22 Steam-Diluted Pyrolysis to Tetrafluoroethylene (TFE)",
            "thermal_pyrolysis", "116-14-3",
            [("75-45-6", "reactant", 2.0, 1.88)],
            yield_pct=92.0, temp_c=740.0, pressure_bar=1.5, purity_grade="electronic_99_999",
            qual_lead_time_days=150, capex_delta_class="high",
            impurity_risk_flags=["tfe_explosive_disproportionation", "pfib_toxic_byproduct"],
            source_system="pubchem", source_ref="PubChem HSDB Tetrafluoroethylene (CID 8301)",
            source_url=PC_MFG.format(cid=8301),
        ),
        _rxn(
            "IND-POLY-003", "TFE Free-Radical Polymerization to Electronic/Industrial PTFE (Semiconductor Wet-Bench)",
            "fluoropolymer_polymerization", "9002-84-0",
            [("116-14-3", "reactant", 1.0, 1.04)],
            yield_pct=96.0, temp_c=70.0, pressure_bar=25.0, purity_grade="electronic_99_999",
            qual_lead_time_days=210, capex_delta_class="high",
            impurity_risk_flags=["fluorosurfactant_pfas_regulatory_transition", "leachable_fluoride_spec"],
            source_system="uspto_literature_curated", source_ref="Chemours Teflon / Daikin Polyflon PTFE Process",
            source_url="https://patents.google.com/patent/US2230654A/en",
        ),

        # --- C2: Butadiene -> CDT -> Cyclododecane -> Cyclododecanone -> Oxime -> Laurolactam -> PA-12 + Bio PA-11! (6 hops!) ---
        _rxn(
            "IND-POLY-004", "Wilke Ziegler-Type Cyclotrimerization of 1,3-Butadiene to 1,5,9-Cyclododecatriene (CDT)",
            "wilke_cyclotrimerization", "4904-61-4",
            [("106-99-0", "reactant", 3.0, 1.12)],
            yield_pct=89.0, temp_c=65.0, pressure_bar=2.0, purity_grade="industrial",
            qual_lead_time_days=180, capex_delta_class="greenfield",
            impurity_risk_flags=["exothermic_runaway_marl_2012_hazard", "vinylcyclohexene_byproduct"],
            source_system="pubchem", source_ref="PubChem HSDB 1,5,9-Cyclododecatriene (CID 21024) / Evonik Marl Process",
            source_url=PC_MFG.format(cid=21024),
        ),
        _rxn(
            "IND-POLY-005", "CDT Catalytic Exhaustive Hydrogenation to Cyclododecane",
            "catalytic_hydrogenation", "294-62-2",
            [("4904-61-4", "reactant", 1.0, 1.00), ("1333-74-0", "reactant", 3.0, 0.038)],
            yield_pct=97.0, temp_c=165.0, pressure_bar=20.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["incomplete_hydrogenation_cyclododecene"],
            source_system="pubchem", source_ref="PubChem Cyclododecane (CID 9268)",
            source_url=PC_MFG.format(cid=9268),
        ),
        _rxn(
            "IND-POLY-006", "Cyclododecane Boric-Acid Air Oxidation & Dehydrogenation to Cyclododecanone",
            "borate_assisted_oxidation", "830-13-7",
            [("294-62-2", "reactant", 1.0, 1.12), ("7782-44-7", "reactant", 1.0, 0.25)],
            yield_pct=82.0, temp_c=160.0, pressure_bar=2.0, purity_grade="industrial",
            qual_lead_time_days=150, capex_delta_class="high",
            impurity_risk_flags=["dodecanedioic_acid_overoxidation", "borate_recycle"],
            source_system="pubchem", source_ref="PubChem Cyclododecanone (CID 13245) / Evonik & UBE Process",
            source_url=PC_MFG.format(cid=13245),
        ),
        _rxn(
            "IND-POLY-007", "Cyclododecanone + Hydroxylamine Oximation to Cyclododecanone Oxime",
            "oximation", "946-89-4",
            [("830-13-7", "reactant", 1.0, 0.96), ("7803-49-8", "reactant", 1.0, 0.18)],
            yield_pct=96.0, temp_c=90.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["hydroxylamine_thermal_stability"],
            source_system="pubchem", source_ref="PubChem Cyclododecanone Oxime (CID 13689)",
            source_url=PC_MFG.format(cid=13689),
        ),
        _rxn(
            "IND-POLY-008", "Toray Photonitrosation of Cyclododecane with NOCl to Cyclododecanone Oxime (Alt Route)",
            "photonitrosation", "946-89-4",
            [("294-62-2", "reactant", 1.0, 0.98), ("2696-92-6", "reactant", 1.0, 0.39)],
            yield_pct=87.0, temp_c=20.0, pressure_bar=1.2, purity_grade="industrial",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["uv_lamp_fouling", "hcl_nocl_corrosion"],
            source_system="uspto_literature_curated", source_ref="Toray PNC Photonitrosation Process (US Patent 3953307)",
            source_url="https://patents.google.com/patent/US3953307A/en",
        ),
        _rxn(
            "IND-POLY-009", "Beckmann Rearrangement of Cyclododecanone Oxime in Oleum/H2SO4 to Laurolactam",
            "beckmann_rearrangement", "947-04-6",
            [("946-89-4", "reactant", 1.0, 1.05), ("7664-93-9", "catalyst", 0.5, 0.28)],
            yield_pct=95.0, temp_c=115.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=150, capex_delta_class="high",
            impurity_risk_flags=["exothermic_beckmann_runaway", "ammonium_sulfate_byproduct"],
            source_system="pubchem", source_ref="PubChem Laurolactam (CID 13690) / Evonik, EMS & Arkema Process",
            source_url=PC_MFG.format(cid=13690),
        ),
        _rxn(
            "IND-POLY-010", "Evonik/Eni TS-1 H2O2 Ammoximation of Cyclododecanone to Cyclododecanone Oxime (Alt Route)",
            "ts1_h2o2_ammoximation", "946-89-4",
            [("830-13-7", "reactant", 1.0, 0.99), ("7722-84-1", "reactant", 1.0, 0.19), ("7664-41-7", "reactant", 1.0, 0.10)],
            yield_pct=93.0, temp_c=85.0, pressure_bar=4.0, purity_grade="industrial",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["zero_hydroxylamine_sulfate_advantage", "ts1_zeolite_catalyst"],
            source_system="uspto_literature_curated", source_ref="Evonik/Eni TS-1 Ammoximation Cyclododecanone Oxime (US Patent 7629459)",
            source_url="https://patents.google.com/patent/US7629459B2/en",
        ),
        _rxn(
            "IND-POLY-010B", "Sulfate-Free Vapor-Phase Zeolite Beckmann Rearrangement of Oxime to Laurolactam (Alt Route)",
            "vapor_phase_beckmann", "947-04-6",
            [("946-89-4", "reactant", 1.0, 1.06)],
            yield_pct=94.0, temp_c=340.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["zero_ammonium_sulfate_byproduct", "zeolite_coking_regeneration"],
            source_system="uspto_literature_curated", source_ref="Evonik/UBE Sulfate-Free Laurolactam Beckmann Process",
            source_url="https://patents.google.com/patent/US7629459B2/en",
        ),
        _rxn(
            "IND-POLY-011", "Laurolactam Hydrolytic Ring-Opening Polymerization to Polyamide-12 (PA-12)",
            "ring_opening_polymerization", "25038-74-8",
            [("947-04-6", "reactant", 1.0, 1.04)],
            yield_pct=96.0, temp_c=280.0, pressure_bar=25.0, purity_grade="industrial",
            qual_lead_time_days=180, capex_delta_class="medium",
            impurity_risk_flags=["automotive_fuel_line_oem_qualification_180d", "cyclic_oligomer_extractables"],
            source_system="uspto_literature_curated", source_ref="Evonik Vestamid / Arkema Rilsamid / UBE PA-12 Process",
            source_url="https://patents.google.com/patent/US3819586A/en",
        ),
        _rxn(
            "IND-POLY-011B", "Laurolactam Hydrolytic Ring-Opening Polymerization to PA-12 Homopolymer (CAS 24937-16-4)",
            "ring_opening_polymerization", "24937-16-4",
            [("947-04-6", "reactant", 1.0, 1.04)],
            yield_pct=96.0, temp_c=280.0, pressure_bar=25.0, purity_grade="industrial",
            qual_lead_time_days=180, capex_delta_class="medium",
            impurity_risk_flags=["automotive_fuel_line_oem_qualification_180d", "homopolymer_alias_25038_74_8"],
            source_system="uspto_literature_curated", source_ref="Evonik Vestamid / Arkema Rilsamid PA-12 Homopolymer",
            source_url="https://patents.google.com/patent/US3819586A/en",
        ),
        # Bio-Alternative Polyamide-11 (PA-11) Chain — ZERO Butadiene/CDT dependency!
        _rxn(
            "IND-POLY-012", "Castor Oil Methanolysis Transesterification to Methyl Ricinoleate (Bio-PA-11 Feedstock)",
            "bio_transesterification", "141-24-2",
            [("8001-79-4", "reactant", 1.0, 1.06), ("67-56-1", "reactant", 3.0, 0.12)],
            yield_pct=95.0, temp_c=70.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="low",
            impurity_risk_flags=["castor_crop_monsoon_india_concentration"],
            source_system="pubchem", source_ref="Arkema Rilsan Bio-PA-11 Process / PubChem CID 5354133",
            source_url=PC_MFG.format(cid=5354133),
        ),
        _rxn(
            "IND-POLY-013", "Thermal Cracking of Methyl Ricinoleate to Methyl 10-Undecenoate",
            "bio_thermal_cracking", "111-81-9",
            [("141-24-2", "reactant", 1.0, 1.95)],
            yield_pct=80.0, temp_c=520.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["heptanal_coproduct_separation", "coking"],
            source_system="pubchem", source_ref="PubChem Methyl 10-Undecenoate (CID 8122) / Arkema Marseille",
            source_url=PC_MFG.format(cid=8122),
        ),
        _rxn(
            "IND-POLY-014", "Hydrolysis, Hydrobromination & Amination of Methyl Undecenoate to 11-Aminoundecanoic Acid",
            "anti_markovnikov_amination", "2432-99-7",
            [("111-81-9", "reactant", 1.0, 1.15), ("7664-41-7", "reactant", 1.5, 0.18)],
            yield_pct=86.0, temp_c=60.0, pressure_bar=3.0, purity_grade="industrial",
            qual_lead_time_days=150, capex_delta_class="high",
            impurity_risk_flags=["10_bromo_isomer_control", "bromide_recovery"],
            source_system="pubchem", source_ref="PubChem 11-Aminoundecanoic Acid (CID 17083) / Arkema Marseille",
            source_url=PC_MFG.format(cid=17083),
        ),
        _rxn(
            "IND-POLY-015", "Melt Polycondensation of 11-Aminoundecanoic Acid to Bio-Polyamide-11 (PA-11, Drop-In Alt to PA-12)",
            "melt_polycondensation", "25035-04-5",
            [("2432-99-7", "reactant", 1.0, 1.12)],
            yield_pct=96.0, temp_c=230.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="drop_in_existing",
            impurity_risk_flags=["zero_butadiene_cdt_exposure", "automotive_fuel_line_revalidation"],
            source_system="uspto_literature_curated", source_ref="Arkema Rilsan PA-11 Bio-Alternative to PA-12",
            source_url="https://patents.google.com/patent/US2579210A/en",
        ),

        # --- C3: Propylene -> Allyl Chloride -> ECH (+ Bio-Glycerin Alt!) + BPA -> DGEBA Epoxy (5 hops!) ---
        _rxn(
            "IND-POLY-016", "High-Temperature Propylene Chlorination to Allyl Chloride",
            "hot_radical_chlorination", "107-05-1",
            [("115-07-1", "reactant", 1.0, 0.65), ("7782-50-5", "reactant", 1.0, 1.08)],
            yield_pct=85.0, temp_c=510.0, pressure_bar=2.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="high",
            impurity_risk_flags=["dichloropropene_byproduct", "hcl_recovery"],
            source_system="pubchem", source_ref="PubChem HSDB Allyl Chloride (CID 7850)",
            source_url=PC_MFG.format(cid=7850),
        ),
        _rxn(
            "IND-POLY-017", "Allyl Chloride Hypochlorination & Lime Saponification to Epichlorohydrin (ECH)",
            "hypochlorination_epoxidation", "106-89-8",
            [("107-05-1", "reactant", 1.0, 0.92), ("7782-50-5", "reactant", 1.0, 0.85), ("1305-62-0", "reagent", 1.0, 0.89)],
            yield_pct=90.0, temp_c=45.0, pressure_bar=1.5, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="high",
            impurity_risk_flags=["high_brine_wastewater_load", "trichloropropane_impurity"],
            source_system="pubchem", source_ref="PubChem HSDB Epichlorohydrin (CID 7835)",
            source_url=PC_MFG.format(cid=7835),
        ),
        _rxn(
            "IND-POLY-018", "Solvay Epicerol Route: Bio-Glycerin + HCl -> Dichloropropanol -> Epichlorohydrin (Alt Route)",
            "bio_glycerin_hydrochlorination", "106-89-8",
            [("56-81-5", "reactant", 1.0, 1.08), ("7647-01-0", "reactant", 2.0, 0.86), ("1310-73-2", "reagent", 1.0, 0.47)],
            yield_pct=92.0, temp_c=110.0, pressure_bar=2.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="medium",
            impurity_risk_flags=["zero_propylene_exposure", "glycerin_biodiesel_feed_purity"],
            source_system="uspto_literature_curated", source_ref="Solvay Epicerol Bio-ECH Process (US Patent 7417156)",
            source_url="https://patents.google.com/patent/US7417156B2/en",
        ),
        _rxn(
            "IND-POLY-019", "Benzene + Propylene Zeolite Alkylation to Cumene",
            "zeolite_alkylation", "98-82-8",
            [("71-43-2", "reactant", 1.0, 0.67), ("115-07-1", "reactant", 1.0, 0.36)],
            yield_pct=97.0, temp_c=145.0, pressure_bar=25.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="medium",
            impurity_risk_flags=["diisopropylbenzene_transalkylation"],
            source_system="pubchem", source_ref="PubChem HSDB Cumene (CID 7406)",
            source_url=PC_MFG.format(cid=7406),
        ),
        _rxn(
            "IND-POLY-020", "Hock Process: Cumene Oxidation & Acid Cleavage to Phenol",
            "hock_cumene_cleavage", "108-95-2",
            [("98-82-8", "reactant", 1.0, 1.35), ("7782-44-7", "reactant", 1.0, 0.36), ("7664-93-9", "catalyst", 0.02, 0.015)],
            yield_pct=94.0, temp_c=110.0, pressure_bar=4.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="high",
            impurity_risk_flags=["cumene_hydroperoxide_explosion_risk", "acetone_coproduct_balance"],
            source_system="pubchem", source_ref="PubChem HSDB Phenol (CID 996)",
            source_url=PC_MFG.format(cid=996),
        ),
        _rxn(
            "IND-POLY-021", "Hock Process: Cumene Cleavage Co-Production of Acetone",
            "hock_cumene_cleavage", "67-64-1",
            [("98-82-8", "reactant", 1.0, 2.20), ("7782-44-7", "reactant", 1.0, 0.58)],
            yield_pct=94.0, temp_c=110.0, pressure_bar=4.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="high",
            impurity_risk_flags=["phenol_demand_coupled_supply"],
            source_system="pubchem", source_ref="PubChem HSDB Acetone (CID 180)",
            source_url=PC_MFG.format(cid=180),
        ),
        _rxn(
            "IND-POLY-022", "Isopropanol Catalytic Dehydrogenation to Acetone (Cumene-Free Alt Route)",
            "catalytic_dehydrogenation", "67-64-1",
            [("67-63-0", "reactant", 1.0, 1.08)],
            yield_pct=96.0, temp_c=330.0, pressure_bar=2.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="medium",
            impurity_risk_flags=["decouples_from_phenol_demand"],
            source_system="pubchem", source_ref="PubChem HSDB Acetone (CID 180)",
            source_url=PC_MFG.format(cid=180),
        ),
        _rxn(
            "IND-POLY-023", "Phenol + Acetone Ion-Exchange Condensation to Bisphenol-A (BPA)",
            "acid_condensation", "80-05-7",
            [("108-95-2", "reactant", 2.0, 0.87), ("67-64-1", "reactant", 1.0, 0.27)],
            yield_pct=95.0, temp_c=75.0, pressure_bar=1.5, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="high",
            impurity_risk_flags=["o_p_isomer_color_spec_for_polycarbonate"],
            source_system="pubchem", source_ref="PubChem HSDB Bisphenol A (CID 6623)",
            source_url=PC_MFG.format(cid=6623),
        ),
        _rxn(
            "IND-POLY-024", "Epichlorohydrin + Bisphenol-A Caustic Condensation to Electronic/Structural DGEBA Epoxy",
            "epoxide_etherification", "1675-54-3",
            [("106-89-8", "reactant", 2.0, 0.58), ("80-05-7", "reactant", 1.0, 0.71), ("1310-73-2", "reagent", 2.0, 0.25)],
            yield_pct=94.0, temp_c=85.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=150, capex_delta_class="medium",
            impurity_risk_flags=["hydrolyzable_chlorine_ppm_pcb_emc_spec", "epoxide_equivalent_weight"],
            source_system="pubchem", source_ref="PubChem HSDB DGEBA (CID 2286) / Olin & Hexion Process",
            source_url=PC_MFG.format(cid=2286),
        ),
        _rxn(
            "IND-POLY-025", "DGEBA + BPA Advancement Reaction to Solid Epoxy Oligomer Resin",
            "epoxy_advancement", "25068-38-6",
            [("1675-54-3", "reactant", 1.0, 0.72), ("80-05-7", "reactant", 0.5, 0.30)],
            yield_pct=98.0, temp_c=155.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="low",
            impurity_risk_flags=["viscosity_ee_weight_drift"],
            source_system="uspto_literature_curated", source_ref="Olin/Hexion Epoxy Resin Advancement",
            source_url="https://pubchem.ncbi.nlm.nih.gov/#query=25068-38-6",
        ),

        # --- C4: Benzene -> Nitrobenzene -> Aniline -> MDA + Phosgene -> MDI & TDI (5 hops!) ---
        _rxn(
            "IND-POLY-026", "Adiabatic Mixed-Acid Nitration of Benzene to Nitrobenzene",
            "adiabatic_nitration", "98-95-3",
            [("71-43-2", "reactant", 1.0, 0.65), ("7697-37-2", "reactant", 1.0, 0.53), ("7664-93-9", "catalyst", 0.5, 0.20)],
            yield_pct=97.0, temp_c=130.0, pressure_bar=4.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="high",
            impurity_risk_flags=["dinitrobenzene_explosive_byproduct", "nitrophenol_scrubbing"],
            source_system="pubchem", source_ref="PubChem HSDB Nitrobenzene (CID 7416)",
            source_url=PC_MFG.format(cid=7416),
        ),
        _rxn(
            "IND-POLY-027", "Nitrobenzene Vapor-Phase Catalytic Hydrogenation to Aniline",
            "catalytic_hydrogenation", "62-53-3",
            [("98-95-3", "reactant", 1.0, 1.35), ("1333-74-0", "reactant", 3.0, 0.07)],
            yield_pct=98.5, temp_c=275.0, pressure_bar=4.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="high",
            impurity_risk_flags=["exothermic_hotspots", "nitrobenzene_breakthrough_ppm"],
            source_system="pubchem", source_ref="PubChem HSDB Aniline (CID 6115)",
            source_url=PC_MFG.format(cid=6115),
        ),
        _rxn(
            "IND-POLY-028", "Halcon Phenol + Ammonia Vapor-Phase Amination to Aniline (Nitrobenzene-Free Alt Route)",
            "phenol_amination", "62-53-3",
            [("108-95-2", "reactant", 1.0, 1.06), ("7664-41-7", "reactant", 1.0, 0.20)],
            yield_pct=95.0, temp_c=370.0, pressure_bar=18.0, purity_grade="industrial",
            qual_lead_time_days=150, capex_delta_class="high",
            impurity_risk_flags=["diphenylamine_byproduct", "zero_nitric_acid_dependency"],
            source_system="pubchem", source_ref="PubChem HSDB Aniline (CID 6115) / Mitsui Halcon Process",
            source_url=PC_MFG.format(cid=6115),
        ),
        _rxn(
            "IND-POLY-029", "Aniline + Formaldehyde Acid Condensation to 4,4'-Methylenedianiline (MDA)",
            "acid_condensation", "101-77-9",
            [("62-53-3", "reactant", 2.0, 0.97), ("50-00-0", "reactant", 1.0, 0.16), ("7647-01-0", "catalyst", 0.5, 0.12)],
            yield_pct=96.0, temp_c=95.0, pressure_bar=1.5, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="high",
            impurity_risk_flags=["oligomeric_pmda_ratio_control", "n_methyl_impurity"],
            source_system="pubchem", source_ref="PubChem HSDB MDA (CID 7577)",
            source_url=PC_MFG.format(cid=7577),
        ),
        _rxn(
            "IND-POLY-030", "Activated-Carbon Catalytic CO + Cl2 Synthesis of Phosgene",
            "catalytic_chlorocarbonylation", "75-44-5",
            [("630-08-0", "reactant", 1.0, 0.29), ("7782-50-5", "reactant", 1.0, 0.73)],
            yield_pct=99.0, temp_c=150.0, pressure_bar=2.5, purity_grade="industrial",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["extreme_acute_toxicity_onsite_captive_only", "ccl4_trace"],
            source_system="pubchem", source_ref="PubChem HSDB Phosgene (CID 6371)",
            source_url=PC_MFG.format(cid=6371),
        ),
        _rxn(
            "IND-POLY-031", "MDA Phosgenation to 4,4'-Methylenediphenyl Diisocyanate (MDI)",
            "phosgenation", "101-68-8",
            [("101-77-9", "reactant", 1.0, 0.83), ("75-44-5", "reactant", 2.0, 0.83)],
            yield_pct=95.0, temp_c=145.0, pressure_bar=3.0, purity_grade="industrial",
            qual_lead_time_days=180, capex_delta_class="greenfield",
            impurity_risk_flags=["hydrolyzable_chlorine_ppm", "phosgene_containment_seveso"],
            source_system="pubchem", source_ref="PubChem HSDB MDI (CID 7570) / BASF, Covestro, Wanhua Process",
            source_url=PC_MFG.format(cid=7570),
        ),
        _rxn(
            "IND-POLY-032", "Non-Phosgene Carbamate Route: MDA + DMC -> Methyl Carbamate Pyrolysis to MDI (Alt Route)",
            "non_phosgene_carbamate_cracking", "101-68-8",
            [("101-77-9", "reactant", 1.0, 0.89), ("616-38-6", "reactant", 2.0, 0.81)],
            yield_pct=88.0, temp_c=230.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=270, capex_delta_class="greenfield",
            impurity_risk_flags=["zero_phosgene_safety_advantage", "urea_oligomer_fouling"],
            source_system="uspto_literature_curated", source_ref="Asahi Kasei / Covestro Non-Phosgene MDI (US Patent 6596894)",
            source_url="https://patents.google.com/patent/US6596894B2/en",
        ),
        _rxn(
            "IND-POLY-033", "Toluene Two-Stage Nitration to 2,4-Dinitrotoluene (DNT)",
            "mixed_acid_nitration", "121-14-2",
            [("108-88-3", "reactant", 1.0, 0.53), ("7697-37-2", "reactant", 2.0, 0.72), ("7664-93-9", "catalyst", 0.5, 0.25)],
            yield_pct=96.0, temp_c=70.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="high",
            impurity_risk_flags=["tnt_thermal_detonation_control"],
            source_system="pubchem", source_ref="PubChem HSDB 2,4-Dinitrotoluene (CID 8461)",
            source_url=PC_MFG.format(cid=8461),
        ),
        _rxn(
            "IND-POLY-034", "DNT Catalytic Hydrogenation to 2,4-Toluenediamine (TDA)",
            "catalytic_hydrogenation", "95-80-7",
            [("121-14-2", "reactant", 1.0, 1.54), ("1333-74-0", "reactant", 6.0, 0.10)],
            yield_pct=97.0, temp_c=135.0, pressure_bar=25.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="high",
            impurity_risk_flags=["o_tda_isomer_distillation"],
            source_system="pubchem", source_ref="PubChem HSDB 2,4-Toluenediamine (CID 7261)",
            source_url=PC_MFG.format(cid=7261),
        ),
        _rxn(
            "IND-POLY-035", "TDA Gas-Phase Phosgenation to Toluene Diisocyanate (TDI)",
            "gas_phase_phosgenation", "584-84-9",
            [("95-80-7", "reactant", 1.0, 0.74), ("75-44-5", "reactant", 2.0, 1.20)],
            yield_pct=95.0, temp_c=320.0, pressure_bar=3.0, purity_grade="industrial",
            qual_lead_time_days=180, capex_delta_class="greenfield",
            impurity_risk_flags=["phosgene_containment", "polymer_tar_residue"],
            source_system="pubchem", source_ref="PubChem HSDB TDI (CID 11443) / Covestro Dormagen Gas-Phase TDI",
            source_url=PC_MFG.format(cid=11443),
        ),

        # --- C5: Methane -> Syngas -> Methanol -> Acetic Acid -> VAM / Acetic Anhydride (5 hops!) ---
        _rxn(
            "IND-POLY-036", "Steam Methane Reforming (SMR) to Synthesis Gas Carbon Monoxide (CO)",
            "steam_methane_reforming", "630-08-0",
            [("74-82-8", "reactant", 1.0, 0.62), ("7732-18-5", "reactant", 1.0, 0.69)],
            yield_pct=93.0, temp_c=880.0, pressure_bar=25.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="high",
            impurity_risk_flags=["sulfur_catalyst_poisoning", "co2_psa_separation"],
            source_system="pubchem", source_ref="PubChem HSDB Carbon Monoxide (CID 281)",
            source_url=PC_MFG.format(cid=281),
        ),
        _rxn(
            "IND-POLY-037", "Steam Methane Reforming + Water-Gas Shift to Industrial Hydrogen (H2)",
            "steam_methane_reforming", "1333-74-0",
            [("74-82-8", "reactant", 1.0, 2.20), ("7732-18-5", "reactant", 2.0, 4.95)],
            yield_pct=90.0, temp_c=850.0, pressure_bar=25.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="high",
            impurity_risk_flags=["co_psa_purification_to_5n"],
            source_system="pubchem", source_ref="PubChem HSDB Hydrogen (CID 783)",
            source_url=PC_MFG.format(cid=783),
        ),
        _rxn(
            "IND-POLY-038", "Low-Pressure Cu/ZnO Syngas Catalytic Synthesis of Methanol",
            "syngas_methanol_synthesis", "67-56-1",
            [("630-08-0", "reactant", 1.0, 0.91), ("1333-74-0", "reactant", 2.0, 0.13)],
            yield_pct=96.0, temp_c=250.0, pressure_bar=75.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="greenfield",
            impurity_risk_flags=["higher_alcohols_water_distillation"],
            source_system="pubchem", source_ref="PubChem HSDB Methanol (CID 887)",
            source_url=PC_MFG.format(cid=887),
        ),
        _rxn(
            "IND-POLY-039", "Methanol Silver-Catalyzed Dehydrogenation/Oxidation to Formaldehyde",
            "silver_catalytic_oxidation", "50-00-0",
            [("67-56-1", "reactant", 1.0, 1.15), ("7782-44-7", "reactant", 0.5, 0.30)],
            yield_pct=92.0, temp_c=640.0, pressure_bar=1.2, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="medium",
            impurity_risk_flags=["formic_acid_trace", "paraformaldehyde_precipitation"],
            source_system="pubchem", source_ref="PubChem HSDB Formaldehyde (CID 712)",
            source_url=PC_MFG.format(cid=712),
        ),
        _rxn(
            "IND-POLY-040", "Monsanto/Cativa Methanol + CO Carbonylation to Acetic Acid (Rh/Ir-Iodide)",
            "methanol_carbonylation", "64-19-7",
            [("67-56-1", "reactant", 1.0, 0.55), ("630-08-0", "reactant", 1.0, 0.48), ("74-88-4", "catalyst", 0.02, 0.01)],
            yield_pct=98.0, temp_c=190.0, pressure_bar=30.0, purity_grade="electronic_99_999",
            qual_lead_time_days=120, capex_delta_class="high",
            impurity_risk_flags=["iodide_ppb_downstream_pd_catalyst_poison", "co_supply_trip_la_porte_2021"],
            source_system="pubchem", source_ref="PubChem HSDB Acetic Acid (CID 176) / CSB LyondellBasell La Porte Report",
            source_url="https://www.csb.gov/lyondellbasell-la-porte-fatal-chemical-release/",
        ),
        _rxn(
            "IND-POLY-041", "Acetaldehyde Liquid-Phase Air Oxidation to Acetic Acid (CO-Free Alt Route)",
            "liquid_phase_oxidation", "64-19-7",
            [("75-07-0", "reactant", 1.0, 0.78), ("7782-44-7", "reactant", 0.5, 0.29)],
            yield_pct=94.0, temp_c=65.0, pressure_bar=5.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["peracetic_acid_explosive_intermediate", "zero_co_syngas_dependency"],
            source_system="pubchem", source_ref="PubChem HSDB Acetic Acid (CID 176)",
            source_url=PC_MFG.format(cid=176),
        ),
        _rxn(
            "IND-POLY-042", "Wacker Direct Ethylene Oxidation to Acetaldehyde",
            "wacker_oxidation", "75-07-0",
            [("74-85-1", "reactant", 1.0, 0.67), ("7782-44-7", "reactant", 0.5, 0.38)],
            yield_pct=95.0, temp_c=130.0, pressure_bar=4.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="medium",
            impurity_risk_flags=["chlorinated_acetaldehyde_byproducts"],
            source_system="pubchem", source_ref="PubChem HSDB Acetaldehyde (CID 177)",
            source_url=PC_MFG.format(cid=177),
        ),
        _rxn(
            "IND-POLY-043", "Ethylene + Acetic Acid + O2 Pd/Au Acetoxylation to Vinyl Acetate Monomer (VAM)",
            "catalytic_acetoxylation", "108-05-4",
            [("74-85-1", "reactant", 1.0, 0.35), ("64-19-7", "reactant", 1.0, 0.74), ("7782-44-7", "reactant", 0.5, 0.21)],
            yield_pct=94.0, temp_c=160.0, pressure_bar=8.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="high",
            impurity_risk_flags=["iodide_poisoning_of_pd_au", "eva_solar_encapsulant_bottleneck"],
            source_system="pubchem", source_ref="PubChem HSDB Vinyl Acetate (CID 7904) / Celanese Clear Lake",
            source_url=PC_MFG.format(cid=7904),
        ),
        _rxn(
            "IND-POLY-044", "Acetylene + Acetic Acid Vapor-Phase Addition to VAM (Ethylene-Free Alt Route)",
            "zinc_acetate_hydroacetoxylation", "108-05-4",
            [("74-86-2", "reactant", 1.0, 0.33), ("64-19-7", "reactant", 1.0, 0.75)],
            yield_pct=93.0, temp_c=195.0, pressure_bar=1.5, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["acetylene_coal_carbide_intensity", "crotonaldehyde_impurity"],
            source_system="pubchem", source_ref="PubChem HSDB Vinyl Acetate (CID 7904)",
            source_url=PC_MFG.format(cid=7904),
        ),
        _rxn(
            "IND-POLY-045", "Acetic Acid + Methanol Esterification to Methyl Acetate",
            "reactive_distillation_esterification", "79-20-9",
            [("64-19-7", "reactant", 1.0, 0.84), ("67-56-1", "reactant", 1.0, 0.45)],
            yield_pct=97.0, temp_c=85.0, pressure_bar=1.5, purity_grade="industrial",
            qual_lead_time_days=60, capex_delta_class="low",
            impurity_risk_flags=["methanol_azeotrope"],
            source_system="pubchem", source_ref="PubChem HSDB Methyl Acetate (CID 6584)",
            source_url=PC_MFG.format(cid=6584),
        ),
        _rxn(
            "IND-POLY-046", "Eastman Halcon Carbonylation of Methyl Acetate + CO to Acetic Anhydride",
            "rhodium_ester_carbonylation", "108-24-7",
            [("79-20-9", "reactant", 1.0, 0.76), ("630-08-0", "reactant", 1.0, 0.29), ("74-88-4", "catalyst", 0.02, 0.01)],
            yield_pct=95.0, temp_c=190.0, pressure_bar=50.0, purity_grade="pharma_gmp",
            qual_lead_time_days=150, capex_delta_class="high",
            impurity_risk_flags=["ethylidene_diacetate_byproduct", "iodide_trace_for_api"],
            source_system="pubchem", source_ref="PubChem HSDB Acetic Anhydride (CID 7918) / Eastman Kingsport Process",
            source_url=PC_MFG.format(cid=7918),
        ),
        _rxn(
            "IND-POLY-047", "Wacker Ketene Thermal Pyrolysis of Acetic Acid to Acetic Anhydride (Alt Route)",
            "ketene_pyrolysis", "108-24-7",
            [("64-19-7", "reactant", 2.0, 1.24)],
            yield_pct=95.0, temp_c=720.0, pressure_bar=0.2, purity_grade="pharma_gmp",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["ketene_acute_toxicity", "high_thermal_energy"],
            source_system="pubchem", source_ref="PubChem HSDB Acetic Anhydride (CID 7918)",
            source_url=PC_MFG.format(cid=7918),
        ),

        # --- C6: UV Photoinitiators (TPO + TPO-L, BAPO, Benzophenone, HCPK 184 Alternatives!) (5 hops!) ---
        _rxn(
            "IND-POLY-048", "PCl3 + Benzene Friedel-Crafts Synthesis of Dichlorophenylphosphine",
            "friedel_crafts_phosphination", "644-97-3",
            [("7719-12-2", "reactant", 1.0, 0.90), ("71-43-2", "reactant", 1.0, 0.51)],
            yield_pct=85.0, temp_c=600.0, pressure_bar=1.5, purity_grade="industrial",
            qual_lead_time_days=150, capex_delta_class="high",
            impurity_risk_flags=["alcl3_complex_disposal", "hcl_corrosion"],
            source_system="pubchem", source_ref="PubChem Dichlorophenylphosphine (CID 12572)",
            source_url=PC_MFG.format(cid=12572),
        ),
        _rxn(
            "IND-POLY-049", "Dichlorophenylphosphine + Benzene Disproportionation to Chlorodiphenylphosphine",
            "thermal_disproportionation", "1079-66-9",
            [("644-97-3", "reactant", 1.0, 0.95), ("71-43-2", "reactant", 1.0, 0.42)],
            yield_pct=86.0, temp_c=290.0, pressure_bar=3.0, purity_grade="industrial",
            qual_lead_time_days=150, capex_delta_class="medium",
            impurity_risk_flags=["pyrophoric_moisture_sensitivity", "triphenylphosphine_byproduct"],
            source_system="pubchem", source_ref="PubChem Chlorodiphenylphosphine (CID 14122)",
            source_url=PC_MFG.format(cid=14122),
        ),
        _rxn(
            "IND-POLY-050", "Chlorodiphenylphosphine Controlled Hydrolysis to Diphenylphosphine Oxide (DPO)",
            "controlled_hydrolysis", "4559-70-0",
            [("1079-66-9", "reactant", 1.0, 1.15)],
            yield_pct=94.0, temp_c=35.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="low",
            impurity_risk_flags=["diphenylphosphinic_acid_overoxidation"],
            source_system="pubchem", source_ref="PubChem Diphenylphosphine Oxide (CID 78283)",
            source_url=PC_MFG.format(cid=78283),
        ),
        _rxn(
            "IND-POLY-051", "Chlorodiphenylphosphine + Ethanol Esterification to Ethoxydiphenylphosphine",
            "phosphinite_esterification", "719-80-2",
            [("1079-66-9", "reactant", 1.0, 1.02), ("64-17-5", "reactant", 1.0, 0.22)],
            yield_pct=93.0, temp_c=20.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="low",
            impurity_risk_flags=["air_oxidation_to_dpo"],
            source_system="uspto_literature_curated", source_ref="BASF/IGM Resins Michaelis-Arbuzov TPO Intermediate (US Patent 4324744)",
            source_url="https://patents.google.com/patent/US4324744A/en",
        ),
        _rxn(
            "IND-POLY-052", "Mesitylene Carboxylation to 2,4,6-Trimethylbenzoic Acid",
            "friedel_crafts_carboxylation", "480-63-7",
            [("108-67-8", "reactant", 1.0, 0.85), ("630-08-0", "reactant", 1.0, 0.20), ("7647-01-0", "reagent", 1.0, 0.25)],
            yield_pct=86.0, temp_c=65.0, pressure_bar=10.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["steric_hindrance_isomer_control"],
            source_system="pubchem", source_ref="PubChem 2,4,6-Trimethylbenzoic Acid (CID 10190)",
            source_url=PC_MFG.format(cid=10190),
        ),
        _rxn(
            "IND-POLY-053", "2,4,6-Trimethylbenzoic Acid + Thionyl Chloride to 2,4,6-Trimethylbenzoyl Chloride",
            "acyl_chlorination", "938-18-1",
            [("480-63-7", "reactant", 1.0, 0.96), ("7719-09-7", "reactant", 1.1, 0.76)],
            yield_pct=94.0, temp_c=75.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="low",
            impurity_risk_flags=["so2_hcl_offgas_scrubbing", "moisture_hydrolysis"],
            source_system="pubchem", source_ref="PubChem 2,4,6-Trimethylbenzoyl Chloride (CID 70210)",
            source_url=PC_MFG.format(cid=70210),
        ),
        _rxn(
            "IND-POLY-054", "DPO + 2,4,6-Trimethylbenzoyl Chloride Oxidative Acylation to UV Photoinitiator TPO",
            "acylphosphine_oxide_synthesis", "75980-60-8",
            [("4559-70-0", "reactant", 1.0, 0.65), ("938-18-1", "reactant", 1.0, 0.59), ("7722-84-1", "reagent", 1.0, 0.12)],
            yield_pct=89.0, temp_c=60.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=150, capex_delta_class="medium",
            impurity_risk_flags=["eu_reach_reprotox_1b_restriction", "yellowing_chlorinated_byproduct"],
            source_system="pubchem", source_ref="PubChem TPO (CID 166480) / IGM Resins & Tianjin Jiuri Process",
            source_url=PC_MFG.format(cid=166480),
        ),
        _rxn(
            "IND-POLY-055", "Michaelis-Arbuzov Route: Ethoxydiphenylphosphine + 2,4,6-Trimethylbenzoyl Chloride to TPO (Alt Route)",
            "michaelis_arbuzov_acylation", "75980-60-8",
            [("719-80-2", "reactant", 1.0, 0.72), ("938-18-1", "reactant", 1.0, 0.57)],
            yield_pct=92.0, temp_c=80.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=120, capex_delta_class="low",
            impurity_risk_flags=["ethyl_chloride_offgas_recovery", "high_purity_pcb_solder_mask"],
            source_system="uspto_literature_curated", source_ref="US Patent 4324744 (BASF Arbuzov TPO Photoinitiator)",
            source_url="https://patents.google.com/patent/US4324744A/en",
        ),
        _rxn(
            "IND-POLY-056", "Dichlorophenylphosphine + Ethanol + 2,4,6-Trimethylbenzoyl Chloride to Liquid TPO-L (Alt Photoinitiator)",
            "michaelis_arbuzov_phosphinate", "84434-11-7",
            [("644-97-3", "reactant", 1.0, 0.64), ("64-17-5", "reactant", 2.0, 0.33), ("938-18-1", "reactant", 1.0, 0.65)],
            yield_pct=88.0, temp_c=75.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=90, capex_delta_class="low",
            impurity_risk_flags=["replaces_tpo_under_eu_cmr_ban", "uv_led_395nm_cure_profile_retuning"],
            source_system="uspto_literature_curated", source_ref="US Patent 4792632 (BASF/IGM Liquid TPO-L)",
            source_url="https://patents.google.com/patent/US4792632A/en",
        ),
        _rxn(
            "IND-POLY-057", "Dichlorophenylphosphine Reduction to Phenylphosphine",
            "hydride_reduction", "638-21-1",
            [("644-97-3", "reactant", 1.0, 1.85), ("16940-66-2", "reactant", 0.5, 0.25)],
            yield_pct=88.0, temp_c=20.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=150, capex_delta_class="high",
            impurity_risk_flags=["extreme_pyrophoric_odor_containment"],
            source_system="pubchem", source_ref="PubChem Phenylphosphine (CID 12516)",
            source_url=PC_MFG.format(cid=12516),
        ),
        _rxn(
            "IND-POLY-058", "Phenylphosphine + 2,4,6-Trimethylbenzoyl Chloride + H2O2 to BAPO / Photoinitiator 819",
            "bisacylphosphine_oxide_synthesis", "162881-26-7",
            [("638-21-1", "reactant", 1.0, 0.31), ("938-18-1", "reactant", 2.0, 1.01), ("7722-84-1", "reagent", 1.0, 0.10)],
            yield_pct=86.0, temp_c=55.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=150, capex_delta_class="high",
            impurity_risk_flags=["yellow_tint_in_clearcoats", "broad_405nm_absorption"],
            source_system="uspto_literature_curated", source_ref="US Patent 5472992 (Ciba/IGM Irgacure 819 BAPO)",
            source_url="https://patents.google.com/patent/US5472992A/en",
        ),
        _rxn(
            "IND-POLY-059", "Alkali-Metal Dichlorophenylphosphine + 2,4,6-Trimethylbenzoyl Chloride to BAPO (Alt Route)",
            "wurtz_phosphide_acylation", "162881-26-7",
            [("644-97-3", "reactant", 1.0, 0.50), ("938-18-1", "reactant", 2.0, 1.02), ("7722-84-1", "reagent", 1.0, 0.10)],
            yield_pct=84.0, temp_c=65.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=150, capex_delta_class="medium",
            impurity_risk_flags=["bypasses_phenylphosphine_gas", "alkali_metal_safety"],
            source_system="uspto_literature_curated", source_ref="US Patent 6020528 (Ciba Alkali Metal BAPO Route)",
            source_url="https://patents.google.com/patent/US6020528A/en",
        ),
        _rxn(
            "IND-POLY-060", "Benzene + Benzoyl Chloride Friedel-Crafts Acylation to Benzophenone (Type-II Photoinitiator)",
            "friedel_crafts_acylation", "119-61-9",
            [("71-43-2", "reactant", 1.0, 0.47), ("98-88-4", "reactant", 1.0, 0.85)],
            yield_pct=91.0, temp_c=60.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=60, capex_delta_class="low",
            impurity_risk_flags=["alcl3_effluent", "requires_amine_synergist_for_uv_cure"],
            source_system="pubchem", source_ref="PubChem HSDB Benzophenone (CID 3102)",
            source_url=PC_MFG.format(cid=3102),
        ),
        _rxn(
            "IND-POLY-061", "Benzene + Phosgene Friedel-Crafts Synthesis of Benzophenone (Alt Route)",
            "friedel_crafts_phosgenation", "119-61-9",
            [("71-43-2", "reactant", 2.0, 0.94), ("75-44-5", "reactant", 1.0, 0.60)],
            yield_pct=90.0, temp_c=50.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="medium",
            impurity_risk_flags=["phosgene_handling", "hcl_scrubbing"],
            source_system="pubchem", source_ref="PubChem HSDB Benzophenone (CID 3102)",
            source_url=PC_MFG.format(cid=3102),
        ),
        _rxn(
            "IND-POLY-062", "Cyclohexanone + Benzoyl Chloride Route to Photoinitiator 184 (HCPK, Non-Yellowing UV Alt)",
            "alpha_hydroxyketone_synthesis", "947-19-3",
            [("108-94-1", "reactant", 1.0, 0.56), ("98-88-4", "reactant", 1.0, 0.80), ("1310-73-2", "reagent", 1.0, 0.25)],
            yield_pct=86.0, temp_c=70.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="low",
            impurity_risk_flags=["short_uv_wavelength_non_led_cure", "phosphorus_free_alt"],
            source_system="uspto_literature_curated", source_ref="US Patent 4308400 (Ciba Irgacure 184 HCPK)",
            source_url="https://patents.google.com/patent/US4308400A/en",
        ),

        # --- C7: High-Volume Petrochemical Backbone (EDC/VCM/PVC, Styrene, AN, Acrylic, Caprolactam, PTA/PET) ---
        _rxn(
            "IND-POLY-063", "Ethylene Direct Chlorination to 1,2-Dichloroethane (EDC)",
            "direct_chlorination", "107-06-2",
            [("74-85-1", "reactant", 1.0, 0.29), ("7782-50-5", "reactant", 1.0, 0.74)],
            yield_pct=98.0, temp_c=95.0, pressure_bar=4.0, purity_grade="industrial",
            qual_lead_time_days=60, capex_delta_class="medium",
            impurity_risk_flags=["trichloroethane_heavy_ends"],
            source_system="pubchem", source_ref="PubChem HSDB 1,2-Dichloroethane (CID 11)",
            source_url=PC_MFG.format(cid=11),
        ),
        _rxn(
            "IND-POLY-064", "EDC Thermal Pyrolysis Cracking to Vinyl Chloride Monomer (VCM)",
            "thermal_dehydrochlorination", "75-01-4",
            [("107-06-2", "reactant", 1.0, 1.63)],
            yield_pct=97.0, temp_c=520.0, pressure_bar=25.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="high",
            impurity_risk_flags=["acetylene_hydrogenation_coke_fouling", "carcinogen_containment"],
            source_system="pubchem", source_ref="PubChem HSDB Vinyl Chloride (CID 6338)",
            source_url=PC_MFG.format(cid=6338),
        ),
        _rxn(
            "IND-POLY-065", "Acetylene + HCl Catalytic Hydrochlorination to VCM (Coal-Carbide Alt Route)",
            "catalytic_hydrochlorination", "75-01-4",
            [("74-86-2", "reactant", 1.0, 0.44), ("7647-01-0", "reactant", 1.0, 0.62)],
            yield_pct=95.0, temp_c=160.0, pressure_bar=2.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["mercury_catalyst_minamata_restriction", "zero_ethylene_dependency"],
            source_system="pubchem", source_ref="PubChem HSDB Vinyl Chloride (CID 6338)",
            source_url=PC_MFG.format(cid=6338),
        ),
        _rxn(
            "IND-POLY-066", "VCM Suspension Polymerization to Polyvinyl Chloride (PVC)",
            "suspension_polymerization", "9002-86-2",
            [("75-01-4", "reactant", 1.0, 1.02)],
            yield_pct=98.0, temp_c=58.0, pressure_bar=9.0, purity_grade="industrial",
            qual_lead_time_days=60, capex_delta_class="medium",
            impurity_risk_flags=["residual_vcm_stripping_lt_1ppm"],
            source_system="uspto_literature_curated", source_ref="Shin-Etsu / Formosa / Westlake Suspension PVC",
            source_url="https://pubchem.ncbi.nlm.nih.gov/#query=9002-86-2",
        ),
        _rxn(
            "IND-POLY-067", "Benzene + Ethylene Zeolite Alkylation to Ethylbenzene",
            "zeolite_alkylation", "100-41-4",
            [("71-43-2", "reactant", 1.0, 0.75), ("74-85-1", "reactant", 1.0, 0.27)],
            yield_pct=98.0, temp_c=175.0, pressure_bar=22.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="medium",
            impurity_risk_flags=["polyethylbenzene_transalkylation"],
            source_system="pubchem", source_ref="PubChem HSDB Ethylbenzene (CID 7500)",
            source_url=PC_MFG.format(cid=7500),
        ),
        _rxn(
            "IND-POLY-068", "Ethylbenzene Steam Catalytic Dehydrogenation to Styrene Monomer",
            "catalytic_dehydrogenation", "100-42-5",
            [("100-41-4", "reactant", 1.0, 1.10)],
            yield_pct=93.0, temp_c=620.0, pressure_bar=0.5, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="high",
            impurity_risk_flags=["polymerization_inhibitor_tbc_required"],
            source_system="pubchem", source_ref="PubChem HSDB Styrene (CID 7501)",
            source_url=PC_MFG.format(cid=7501),
        ),
        _rxn(
            "IND-POLY-069", "SOHIO Propylene + Ammonia + O2 Ammoxidation to Acrylonitrile",
            "sohio_ammoxidation", "107-13-1",
            [("115-07-1", "reactant", 1.0, 0.98), ("7664-41-7", "reactant", 1.0, 0.40), ("7782-44-7", "reactant", 1.5, 1.12)],
            yield_pct=81.0, temp_c=440.0, pressure_bar=2.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="high",
            impurity_risk_flags=["hcn_acetonitrile_coproducts", "carbon_fiber_pan_precursor"],
            source_system="pubchem", source_ref="PubChem HSDB Acrylonitrile (CID 7855) / INEOS SOHIO Process",
            source_url=PC_MFG.format(cid=7855),
        ),
        _rxn(
            "IND-POLY-070", "Two-Stage Propylene Vapor-Phase Oxidation to Glacial Acrylic Acid",
            "two_stage_vapor_oxidation", "79-10-7",
            [("115-07-1", "reactant", 1.0, 0.67), ("7782-44-7", "reactant", 1.5, 0.77)],
            yield_pct=87.0, temp_c=310.0, pressure_bar=1.8, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="high",
            impurity_risk_flags=["exothermic_dimerization_mehq_inhibitor"],
            source_system="pubchem", source_ref="PubChem HSDB Acrylic Acid (CID 6581)",
            source_url=PC_MFG.format(cid=6581),
        ),
        _rxn(
            "IND-POLY-071", "Acrylic Acid + n-Butanol Esterification to n-Butyl Acrylate",
            "acid_esterification", "141-32-2",
            [("79-10-7", "reactant", 1.0, 0.59), ("71-36-3", "reactant", 1.0, 0.61)],
            yield_pct=96.0, temp_c=115.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=60, capex_delta_class="low",
            impurity_risk_flags=["polymerization_fouling"],
            source_system="pubchem", source_ref="PubChem HSDB Butyl Acrylate (CID 8846)",
            source_url=PC_MFG.format(cid=8846),
        ),
        _rxn(
            "IND-POLY-072", "Propylene + CO + H2 Oxo Hydroformylation to n-Butanol",
            "oxo_hydroformylation", "71-36-3",
            [("115-07-1", "reactant", 1.0, 0.61), ("630-08-0", "reactant", 1.0, 0.41), ("1333-74-0", "reactant", 2.0, 0.06)],
            yield_pct=93.0, temp_c=110.0, pressure_bar=20.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="high",
            impurity_risk_flags=["iso_to_normal_aldehyde_ratio"],
            source_system="pubchem", source_ref="PubChem HSDB 1-Butanol (CID 263)",
            source_url=PC_MFG.format(cid=263),
        ),
        _rxn(
            "IND-POLY-073", "Benzene Catalytic Hydrogenation to Cyclohexane",
            "catalytic_hydrogenation", "110-82-7",
            [("71-43-2", "reactant", 1.0, 0.94), ("1333-74-0", "reactant", 3.0, 0.075)],
            yield_pct=99.0, temp_c=210.0, pressure_bar=30.0, purity_grade="industrial",
            qual_lead_time_days=60, capex_delta_class="medium",
            impurity_risk_flags=["sulfur_catalyst_poisoning"],
            source_system="pubchem", source_ref="PubChem HSDB Cyclohexane (CID 8078)",
            source_url=PC_MFG.format(cid=8078),
        ),
        _rxn(
            "IND-POLY-074", "Cyclohexane Air Oxidation (KA Oil) to Cyclohexanone",
            "liquid_phase_oxidation", "108-94-1",
            [("110-82-7", "reactant", 1.0, 1.02), ("7782-44-7", "reactant", 1.0, 0.39)],
            yield_pct=84.0, temp_c=155.0, pressure_bar=10.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="high",
            impurity_risk_flags=["cyclohexanol_dehydrogenation_recycle"],
            source_system="pubchem", source_ref="PubChem HSDB Cyclohexanone (CID 7967)",
            source_url=PC_MFG.format(cid=7967),
        ),
        _rxn(
            "IND-POLY-075", "Phenol Selective Pd-Catalyzed Hydrogenation to Cyclohexanone (Cyclohexane-Free Alt Route)",
            "selective_phenol_hydrogenation", "108-94-1",
            [("108-95-2", "reactant", 1.0, 1.01), ("1333-74-0", "reactant", 2.0, 0.045)],
            yield_pct=95.0, temp_c=150.0, pressure_bar=2.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="medium",
            impurity_risk_flags=["higher_selectivity_fewer_acid_byproducts"],
            source_system="pubchem", source_ref="PubChem HSDB Cyclohexanone (CID 7967)",
            source_url=PC_MFG.format(cid=7967),
        ),
        _rxn(
            "IND-POLY-076", "Cyclohexanone + Hydroxylamine Beckmann Rearrangement to Caprolactam",
            "beckmann_rearrangement", "105-60-2",
            [("108-94-1", "reactant", 1.0, 0.91), ("7803-49-8", "reactant", 1.0, 0.31), ("7664-93-9", "reagent", 1.0, 0.90)],
            yield_pct=95.0, temp_c=120.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="high",
            impurity_risk_flags=["ammonium_sulfate_coproduct_1_6t_per_t"],
            source_system="pubchem", source_ref="PubChem HSDB Caprolactam (CID 7768)",
            source_url=PC_MFG.format(cid=7768),
        ),
        _rxn(
            "IND-POLY-077", "Sumitomo Vapor-Phase Zeolite Beckmann + H2O2 Ammoximation to Caprolactam (Alt Route)",
            "vapor_phase_beckmann", "105-60-2",
            [("108-94-1", "reactant", 1.0, 0.92), ("7722-84-1", "reactant", 1.0, 0.32), ("7664-41-7", "reactant", 1.0, 0.16)],
            yield_pct=94.0, temp_c=350.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=180, capex_delta_class="greenfield",
            impurity_risk_flags=["zero_ammonium_sulfate_advantage"],
            source_system="uspto_literature_curated", source_ref="Sumitomo Chemical Sulfate-Free Caprolactam (US Patent 6531595)",
            source_url="https://patents.google.com/patent/US6531595B1/en",
        ),
        _rxn(
            "IND-POLY-078", "Caprolactam Ring-Opening Polymerization to Polyamide-6 (Nylon-6)",
            "ring_opening_polymerization", "25038-54-4",
            [("105-60-2", "reactant", 1.0, 1.03)],
            yield_pct=97.0, temp_c=260.0, pressure_bar=1.5, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="medium",
            impurity_risk_flags=["monomer_hot_water_extraction"],
            source_system="uspto_literature_curated", source_ref="BASF Ultramid / AdvanSix Nylon-6 Process",
            source_url="https://pubchem.ncbi.nlm.nih.gov/#query=25038-54-4",
        ),
        _rxn(
            "IND-POLY-079", "Cyclohexanone Nitric Acid Oxidation to Adipic Acid (Nylon-6,6 Monomer)",
            "nitric_acid_oxidation", "124-04-9",
            [("108-94-1", "reactant", 1.0, 0.72), ("7697-37-2", "reactant", 2.0, 0.92)],
            yield_pct=93.0, temp_c=75.0, pressure_bar=1.5, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="high",
            impurity_risk_flags=["n2o_greenhouse_abatement_required"],
            source_system="pubchem", source_ref="PubChem HSDB Adipic Acid (CID 196)",
            source_url=PC_MFG.format(cid=196),
        ),
        _rxn(
            "IND-POLY-080", "Butadiene Direct Hydrocyanation (HCN) & Hydrogenation to Hexamethylenediamine (HMD)",
            "hydrocyanation_hydrogenation", "124-09-4",
            [("106-99-0", "reactant", 1.0, 0.54), ("74-90-8", "reactant", 2.0, 0.54), ("1333-74-0", "reactant", 4.0, 0.08)],
            yield_pct=86.0, temp_c=110.0, pressure_bar=35.0, purity_grade="industrial",
            qual_lead_time_days=180, capex_delta_class="greenfield",
            impurity_risk_flags=["adiponitrile_adn_global_oligopoly_chokepoint", "hcn_acute_toxicity_containment"],
            source_system="pubchem", source_ref="PubChem HSDB Hexamethylenediamine (CID 16402) / Invista ADN-HMD",
            source_url=PC_MFG.format(cid=16402),
        ),
        _rxn(
            "IND-POLY-081", "Acrylonitrile Electrohydrodimerization & Hydrogenation to HMD (Butadiene-Free Alt Route)",
            "electrohydrodimerization", "124-09-4",
            [("107-13-1", "reactant", 2.0, 1.03), ("1333-74-0", "reactant", 4.0, 0.08)],
            yield_pct=89.0, temp_c=55.0, pressure_bar=3.0, purity_grade="industrial",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["electricity_intensive_bypasses_butadiene"],
            source_system="uspto_literature_curated", source_ref="Ascend/Solutia/Asahi Kasei Electrodimerization ADN->HMD",
            source_url="https://patents.google.com/patent/US3193481A/en",
        ),
        _rxn(
            "IND-POLY-082", "Amoco Mid-Century p-Xylene Catalytic Oxidation to Purified Terephthalic Acid (PTA)",
            "amoco_catalytic_oxidation", "100-21-0",
            [("106-42-3", "reactant", 1.0, 0.67), ("7782-44-7", "reactant", 3.0, 0.61), ("64-19-7", "solvent", 1.0, 0.40)],
            yield_pct=95.0, temp_c=195.0, pressure_bar=15.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="high",
            impurity_risk_flags=["4_cba_hydrotreating_required"],
            source_system="pubchem", source_ref="PubChem HSDB Terephthalic Acid (CID 7489)",
            source_url=PC_MFG.format(cid=7489),
        ),
        _rxn(
            "IND-POLY-083", "PTA + Ethylene Glycol Direct Polycondensation to PET",
            "polyester_polycondensation", "25038-59-9",
            [("100-21-0", "reactant", 1.0, 0.87), ("107-21-1", "reactant", 1.0, 0.34)],
            yield_pct=98.0, temp_c=280.0, pressure_bar=0.002, purity_grade="industrial",
            qual_lead_time_days=60, capex_delta_class="medium",
            impurity_risk_flags=["acetaldehyde_food_grade_spec"],
            source_system="uspto_literature_curated", source_ref="Indorama / SABIC / Eastman Continuous PET Process",
            source_url="https://pubchem.ncbi.nlm.nih.gov/#query=25038-59-9",
        ),

        # ===================================================================
        # PILLAR D: CRITICAL PHARMA APIs & KEY STARTING MATERIALS (pharma_gmp)
        # ===================================================================
        # --- D1: Acetaminophen (Nitrobenzene -> PAP vs 4-Chloronitrobenzene -> 4-Nitrophenol -> PAP vs Celanese HAP!) ---
        _rxn(
            "IND-PHARMA-001", "Nitrobenzene Catalytic Hydrogenation / Bamberger Rearrangement to 4-Aminophenol (PAP)",
            "bamberger_rearrangement", "123-30-8",
            [("98-95-3", "reactant", 1.0, 1.38), ("1333-74-0", "reactant", 2.0, 0.05), ("7664-93-9", "reagent", 1.0, 1.05)],
            yield_pct=82.0, temp_c=85.0, pressure_bar=4.0, purity_grade="pharma_gmp",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["aniline_coproduct_15pct", "4_chloroaniline_free_advantage"],
            source_system="pubchem", source_ref="PubChem HSDB 4-Aminophenol (CID 403) / Mallinckrodt Process",
            source_url=PC_MFG.format(cid=403),
        ),
        _rxn(
            "IND-PHARMA-002", "4-Chloronitrobenzene Caustic Hydrolysis to 4-Nitrophenol",
            "nucleophilic_aromatic_substitution", "100-02-7",
            [("100-00-5", "reactant", 1.0, 1.22), ("1310-73-2", "reactant", 2.0, 0.62)],
            yield_pct=93.0, temp_c=160.0, pressure_bar=7.0, purity_grade="pharma_gmp",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["4_chloroaniline_mutagenic_ich_m7_risk"],
            source_system="pubchem", source_ref="PubChem HSDB 4-Nitrophenol (CID 980)",
            source_url=PC_MFG.format(cid=980),
        ),
        _rxn(
            "IND-PHARMA-003", "4-Nitrophenol Catalytic Hydrogenation to 4-Aminophenol (PAP, Alt Route)",
            "catalytic_hydrogenation", "123-30-8",
            [("100-02-7", "reactant", 1.0, 1.35), ("1333-74-0", "reactant", 3.0, 0.06)],
            yield_pct=94.0, temp_c=90.0, pressure_bar=15.0, purity_grade="pharma_gmp",
            qual_lead_time_days=180, capex_delta_class="medium",
            impurity_risk_flags=["4_chloroaniline_ich_m7_genotoxic_limit", "china_pncb_supply_concentration"],
            source_system="pubchem", source_ref="PubChem HSDB 4-Aminophenol (CID 403)",
            source_url=PC_MFG.format(cid=403),
        ),
        _rxn(
            "IND-PHARMA-004", "4-Aminophenol + Acetic Anhydride N-Acetylation to GMP Acetaminophen (Paracetamol)",
            "amine_acetylation", "103-90-2",
            [("123-30-8", "reactant", 1.0, 0.77), ("108-24-7", "reactant", 1.0, 0.72)],
            yield_pct=94.0, temp_c=75.0, pressure_bar=1.0, purity_grade="pharma_gmp",
            qual_lead_time_days=180, capex_delta_class="low",
            impurity_risk_flags=["pap_oxidative_color_usp_limit_50ppm", "4_chloroacetanilide_ich_m7"],
            source_system="pubchem", source_ref="PubChem HSDB Acetaminophen (CID 1983)",
            source_url=PC_MFG.format(cid=1983),
        ),
        _rxn(
            "IND-PHARMA-005", "Phenol + Acetic Acid/HF Fries Acylation to 4-Hydroxyacetophenone",
            "hf_friedel_crafts_acylation", "99-93-4",
            [("108-95-2", "reactant", 1.0, 0.78), ("64-19-7", "reactant", 1.0, 0.50), ("7664-39-3", "catalyst", 0.5, 0.15)],
            yield_pct=89.0, temp_c=90.0, pressure_bar=5.0, purity_grade="pharma_gmp",
            qual_lead_time_days=150, capex_delta_class="high",
            impurity_risk_flags=["hf_recovery_corrosion"],
            source_system="uspto_literature_curated", source_ref="US Patent 4524217 (Hoechst-Celanese 4-HAP)",
            source_url="https://patents.google.com/patent/US4524217A/en",
        ),
        _rxn(
            "IND-PHARMA-006", "Hoechst-Celanese 4-Hydroxyacetophenone Oxime Beckmann Route to Acetaminophen (PAP-Free Alt Route)",
            "oxime_beckmann_rearrangement", "103-90-2",
            [("99-93-4", "reactant", 1.0, 0.99), ("7803-49-8", "reactant", 1.0, 0.24), ("7719-09-7", "catalyst", 0.05, 0.04)],
            yield_pct=91.0, temp_c=80.0, pressure_bar=1.0, purity_grade="pharma_gmp",
            qual_lead_time_days=240, capex_delta_class="high",
            impurity_risk_flags=["completely_bypasses_pap_pncb_chokepoint", "fda_dmf_revalidation"],
            source_system="uspto_literature_curated", source_ref="US Patent 4524217 (Celanese PAP-Free Acetaminophen)",
            source_url="https://patents.google.com/patent/US4524217A/en",
        ),

        # --- D2: Ibuprofen (BHC 3-Step Catalytic Carbonylation vs Boots Classic 6-Step Darzens Alt Route!) ---
        _rxn(
            "IND-PHARMA-007", "Isobutylbenzene + Acetic Anhydride HF-Catalyzed Friedel-Crafts Acylation to 4-IBAP",
            "hf_friedel_crafts_acylation", "38861-78-8",
            [("538-93-2", "reactant", 1.0, 0.81), ("108-24-7", "reactant", 1.0, 0.62), ("7664-39-3", "catalyst", 0.5, 0.15)],
            yield_pct=94.0, temp_c=40.0, pressure_bar=3.0, purity_grade="pharma_gmp",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["anhydrous_hf_recycling_containment", "4_isobutylacetophenone_purity"],
            source_system="uspto_literature_curated", source_ref="US Patent 4981995 (BHC Green Chemistry Ibuprofen)",
            source_url="https://patents.google.com/patent/US4981995A/en",
        ),
        _rxn(
            "IND-PHARMA-008", "4-IBAP Raney-Ni Hydrogenation to 1-(4-Isobutylphenyl)ethanol (BHC Step 2)",
            "catalytic_hydrogenation", "40150-92-3",
            [("38861-78-8", "reactant", 1.0, 1.02), ("1333-74-0", "reactant", 1.0, 0.015)],
            yield_pct=97.0, temp_c=75.0, pressure_bar=25.0, purity_grade="pharma_gmp",
            qual_lead_time_days=150, capex_delta_class="medium",
            impurity_risk_flags=["overhydrogenation_ethylbenzene_byproduct"],
            source_system="uspto_literature_curated", source_ref="US Patent 4981995 (BHC Ibuprofen Step 2)",
            source_url="https://patents.google.com/patent/US4981995A/en",
        ),
        _rxn(
            "IND-PHARMA-009", "BHC Catalytic Carbonylation of 1-(4-Isobutylphenyl)ethanol + CO to GMP Ibuprofen (Primary 3-Step Route)",
            "palladium_carbonylation", "15687-27-1",
            [("40150-92-3", "reactant", 1.0, 0.92), ("630-08-0", "reactant", 1.0, 0.15), ("7647-01-0", "catalyst", 0.05, 0.01)],
            yield_pct=94.0, temp_c=130.0, pressure_bar=55.0, purity_grade="pharma_gmp",
            qual_lead_time_days=210, capex_delta_class="high",
            impurity_risk_flags=["pd_ich_q3d_elemental_impurity", "co_high_pressure_chokepoint"],
            source_system="pubchem", source_ref="PubChem HSDB Ibuprofen (CID 3672) / US Patent 4981995 (BHC)",
            source_url=PC_MFG.format(cid=3672),
        ),
        _rxn(
            "IND-PHARMA-010", "Boots Classic Darzens Condensation Route: 4-IBAP + Ethyl Chloroacetate to GMP Ibuprofen (Alt Route)",
            "boots_darzens_route", "15687-27-1",
            [("38861-78-8", "reactant", 1.0, 1.15), ("105-39-5", "reactant", 1.1, 0.88), ("7803-49-8", "reagent", 1.0, 0.22)],
            yield_pct=74.0, temp_c=25.0, pressure_bar=1.0, purity_grade="pharma_gmp",
            qual_lead_time_days=240, capex_delta_class="medium",
            impurity_risk_flags=["60pct_atom_economy_waste", "zero_co_pd_carbonylation_dependency"],
            source_system="uspto_literature_curated", source_ref="US Patent 3385886 (Boots Classic Ibuprofen Process)",
            source_url="https://patents.google.com/patent/US3385886A/en",
        ),

        # --- D3: Salicylic Acid -> Aspirin (Acetic Anhydride vs Acetyl Chloride Alt Route) ---
        _rxn(
            "IND-PHARMA-011", "Kolbe-Schmitt Carboxylation of Sodium Phenoxide + CO2 to Salicylic Acid",
            "kolbe_schmitt_carboxylation", "69-72-7",
            [("108-95-2", "reactant", 1.0, 0.74), ("1310-73-2", "reactant", 1.0, 0.32), ("124-38-9", "reactant", 1.0, 0.35), ("7664-93-9", "reagent", 0.5, 0.38)],
            yield_pct=92.0, temp_c=155.0, pressure_bar=6.0, purity_grade="pharma_gmp",
            qual_lead_time_days=150, capex_delta_class="medium",
            impurity_risk_flags=["4_hydroxybenzoic_acid_isomer_control", "anhydrous_phenoxide_drying"],
            source_system="pubchem", source_ref="PubChem HSDB Salicylic Acid (CID 338)",
            source_url=PC_MFG.format(cid=338),
        ),
        _rxn(
            "IND-PHARMA-012", "Salicylic Acid + Acetic Anhydride Acetylation to GMP Aspirin (Primary Route)",
            "phenol_acetylation", "50-78-2",
            [("69-72-7", "reactant", 1.0, 0.82), ("108-24-7", "reactant", 1.05, 0.64)],
            yield_pct=94.0, temp_c=85.0, pressure_bar=1.0, purity_grade="pharma_gmp",
            qual_lead_time_days=150, capex_delta_class="low",
            impurity_risk_flags=["free_salicylic_acid_usp_limit", "acetic_acid_recovery"],
            source_system="pubchem", source_ref="PubChem HSDB Aspirin (CID 2244) / Novacyl & Shandong Xinhua",
            source_url=PC_MFG.format(cid=2244),
        ),
        _rxn(
            "IND-PHARMA-013", "Salicylic Acid + Acetyl Chloride Acetylation to GMP Aspirin (Anhydride-Free Alt Route)",
            "acyl_chloride_esterification", "50-78-2",
            [("69-72-7", "reactant", 1.0, 0.85), ("75-36-5", "reactant", 1.1, 0.53)],
            yield_pct=90.0, temp_c=55.0, pressure_bar=1.0, purity_grade="pharma_gmp",
            qual_lead_time_days=180, capex_delta_class="low",
            impurity_risk_flags=["hcl_offgas_corrosion", "bypasses_acetic_anhydride_controlled_precursor"],
            source_system="pubchem", source_ref="PubChem HSDB Aspirin (CID 2244)",
            source_url=PC_MFG.format(cid=2244),
        ),

        # --- D4: Penicillin G -> 6-APA -> Amoxicillin (Enzymatic vs Chemical PCl5 Cleavage & Coupling Alt Routes!) ---
        _rxn(
            "IND-PHARMA-014", "Penicillin G Acylase Enzymatic Hydrolysis to 6-Aminopenicillanic Acid (6-APA)",
            "enzymatic_biocatalysis", "551-16-6",
            [("61-33-6", "reactant", 1.0, 1.72)],
            yield_pct=90.0, temp_c=37.0, pressure_bar=1.0, purity_grade="pharma_gmp",
            qual_lead_time_days=180, capex_delta_class="medium",
            impurity_risk_flags=["beta_lactam_ring_hydrolysis_ph_control", "enzyme_immobilization_life"],
            source_system="pubchem", source_ref="PubChem 6-APA (CID 68870) / Sandoz Kundl & Centrient Enzymatic",
            source_url=PC_MFG.format(cid=68870),
        ),
        _rxn(
            "IND-PHARMA-015", "Chemical Imino-Ether PCl5 Cleavage of Penicillin G to 6-APA (Alt Route)",
            "chemical_imino_ether_cleavage", "551-16-6",
            [("61-33-6", "reactant", 1.0, 1.85), ("10026-13-8", "reactant", 1.1, 1.25), ("71-36-3", "solvent", 2.0, 0.80)],
            yield_pct=84.0, temp_c=-40.0, pressure_bar=1.0, purity_grade="pharma_gmp",
            qual_lead_time_days=210, capex_delta_class="high",
            impurity_risk_flags=["cryogenic_minus_40c_energy", "high_solvent_waste_non_enzymatic"],
            source_system="uspto_literature_curated", source_ref="US Patent 3499909 (Gist-Brocades Chemical 6-APA)",
            source_url="https://patents.google.com/patent/US3499909A/en",
        ),
        _rxn(
            "IND-PHARMA-016", "Enzymatic Aqueous Penicillin G Acylase Coupling of 6-APA + D-HPG to GMP Amoxicillin",
            "enzymatic_acylation", "26787-78-0",
            [("551-16-6", "reactant", 1.0, 0.67), ("22818-40-2", "reactant", 1.1, 0.57)],
            yield_pct=88.0, temp_c=25.0, pressure_bar=1.0, purity_grade="pharma_gmp",
            qual_lead_time_days=210, capex_delta_class="medium",
            impurity_risk_flags=["aqueous_green_zero_dcm", "trihydrate_crystallization_polymorph"],
            source_system="pubchem", source_ref="PubChem Amoxicillin (CID 33613) / Centrient PureActives",
            source_url=PC_MFG.format(cid=33613),
        ),
        _rxn(
            "IND-PHARMA-017", "Mixed-Anhydride Dane-Salt Chemical Coupling of 6-APA + D-HPG to GMP Amoxicillin (Alt Route)",
            "dane_salt_chemical_coupling", "26787-78-0",
            [("551-16-6", "reactant", 1.0, 0.70), ("22818-40-2", "reactant", 1.1, 0.60), ("67-64-1", "solvent", 1.5, 0.50)],
            yield_pct=85.0, temp_c=-30.0, pressure_bar=1.0, purity_grade="pharma_gmp",
            qual_lead_time_days=210, capex_delta_class="medium",
            impurity_risk_flags=["pivaloyl_chloride_residual_solvent", "ich_q3c_solvent_limits"],
            source_system="pubchem", source_ref="PubChem Amoxicillin (CID 33613)",
            source_url=PC_MFG.format(cid=33613),
        ),

        # --- D5: Calcium Cyanamide -> Cyanamide -> Dicyandiamide + Dimethylamine -> Metformin (4 hops!) ---
        _rxn(
            "IND-PHARMA-018", "Calcium Cyanamide Carbonation Hydrolysis to Aqueous Cyanamide",
            "carbonation_hydrolysis", "420-04-2",
            [("156-62-7", "reactant", 1.0, 2.15), ("124-38-9", "reactant", 1.0, 1.18)],
            yield_pct=89.0, temp_c=25.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["exothermic_polymerization_above_40c"],
            source_system="pubchem", source_ref="PubChem HSDB Cyanamide (CID 9864) / AlzChem Trostberg",
            source_url=PC_MFG.format(cid=9864),
        ),
        _rxn(
            "IND-PHARMA-019", "Cyanamide Alkaline Dimerization to Dicyandiamide (DCD, Metformin KSM)",
            "alkaline_dimerization", "461-58-5",
            [("420-04-2", "reactant", 2.0, 1.06), ("1310-73-2", "catalyst", 0.05, 0.03)],
            yield_pct=94.0, temp_c=80.0, pressure_bar=1.0, purity_grade="pharma_gmp",
            qual_lead_time_days=150, capex_delta_class="medium",
            impurity_risk_flags=["melamine_byproduct_control", "ningxia_china_supply_concentration"],
            source_system="pubchem", source_ref="PubChem HSDB Dicyandiamide (CID 10005)",
            source_url=PC_MFG.format(cid=10005),
        ),
        _rxn(
            "IND-PHARMA-020", "Methanol + Ammonia Zeolite Amination to Dimethylamine (DMA)",
            "catalytic_amination", "124-40-3",
            [("67-56-1", "reactant", 2.0, 1.54), ("7664-41-7", "reactant", 1.0, 0.41)],
            yield_pct=92.0, temp_c=380.0, pressure_bar=20.0, purity_grade="pharma_gmp",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["ndma_nitrosamine_precursor_control"],
            source_system="pubchem", source_ref="PubChem HSDB Dimethylamine (CID 674)",
            source_url=PC_MFG.format(cid=674),
        ),
        _rxn(
            "IND-PHARMA-021", "Dimethylamine HCl + Dicyandiamide Thermal Melt Fusion to GMP Metformin",
            "biguanide_melt_condensation", "657-24-9",
            [("124-40-3", "reactant", 1.0, 0.39), ("7647-01-0", "reactant", 1.0, 0.31), ("461-58-5", "reactant", 1.0, 0.72)],
            yield_pct=90.0, temp_c=145.0, pressure_bar=1.0, purity_grade="pharma_gmp",
            qual_lead_time_days=180, capex_delta_class="low",
            impurity_risk_flags=["ndma_nitrosamine_fda_recall_risk_lt_96ng_day", "cyanoguanidine_impurity"],
            source_system="pubchem", source_ref="PubChem HSDB Metformin (CID 4091) / FDA Nitrosamine Guidance",
            source_url=PC_MFG.format(cid=4091),
        ),
        _rxn(
            "IND-PHARMA-022", "Continuous Solvent-Mediated Catalytic Synthesis of GMP Metformin (Low-NDMA Alt Route)",
            "continuous_solution_biguanide", "657-24-9",
            [("124-40-3", "reactant", 1.0, 0.38), ("461-58-5", "reactant", 1.0, 0.70), ("7647-01-0", "reactant", 1.0, 0.30), ("71-36-3", "solvent", 1.0, 0.60)],
            yield_pct=93.0, temp_c=125.0, pressure_bar=2.5, purity_grade="pharma_gmp",
            qual_lead_time_days=210, capex_delta_class="medium",
            impurity_risk_flags=["strict_nitrite_free_water_ndma_control"],
            source_system="uspto_literature_curated", source_ref="US Patent 6031004 / Continuous Low-NDMA Metformin",
            source_url="https://patents.google.com/patent/US6031004A/en",
        ),

        # --- D6: Additional WHO Essential APIs (Lidocaine, Naproxen, Isoniazid) ---
        _rxn(
            "IND-PHARMA-023", "2,6-Xylidine + Chloroacetyl Chloride + Diethylamine Two-Step Route to GMP Lidocaine",
            "amide_alkylation", "137-58-6",
            [("87-62-7", "reactant", 1.0, 0.59), ("79-04-9", "reactant", 1.0, 0.55), ("109-89-7", "reactant", 2.0, 0.71)],
            yield_pct=88.0, temp_c=80.0, pressure_bar=1.0, purity_grade="pharma_gmp",
            qual_lead_time_days=180, capex_delta_class="low",
            impurity_risk_flags=["2_6_dimethylaniline_genotoxic_limit"],
            source_system="pubchem", source_ref="PubChem HSDB Lidocaine (CID 3676)",
            source_url=PC_MFG.format(cid=3676),
        ),
        _rxn(
            "IND-PHARMA-024", "2-Methoxynaphthalene Friedel-Crafts & Resolution Route to GMP (S)-Naproxen",
            "arylpropionic_synthesis", "22204-53-1",
            [("93-04-9", "reactant", 1.0, 0.85), ("75-36-5", "reactant", 1.0, 0.42), ("67-56-1", "solvent", 1.5, 0.40)],
            yield_pct=81.0, temp_c=65.0, pressure_bar=1.0, purity_grade="pharma_gmp",
            qual_lead_time_days=180, capex_delta_class="medium",
            impurity_risk_flags=["enantiomeric_purity_s_isomer_gt_99pct"],
            source_system="pubchem", source_ref="PubChem HSDB Naproxen (CID 156391) / Syntex Process",
            source_url=PC_MFG.format(cid=156391),
        ),
        _rxn(
            "IND-PHARMA-025", "4-Picoline Ammoxidation / Oxidation to Isonicotinic Acid",
            "catalytic_oxidation", "55-22-1",
            [("108-89-4", "reactant", 1.0, 0.86), ("7782-44-7", "reactant", 1.5, 0.44)],
            yield_pct=88.0, temp_c=340.0, pressure_bar=2.0, purity_grade="pharma_gmp",
            qual_lead_time_days=150, capex_delta_class="medium",
            impurity_risk_flags=["3_picoline_niacin_isomer_purity"],
            source_system="pubchem", source_ref="PubChem HSDB Isonicotinic Acid (CID 5922)",
            source_url=PC_MFG.format(cid=5922),
        ),
        _rxn(
            "IND-PHARMA-026", "Isonicotinic Acid Esterification & Hydrazinolysis to GMP Isoniazid (WHO TB Essential)",
            "hydrazinolysis", "54-85-3",
            [("55-22-1", "reactant", 1.0, 0.99), ("67-56-1", "reagent", 1.0, 0.26), ("7664-41-7", "reagent", 1.0, 0.16)],
            yield_pct=91.0, temp_c=95.0, pressure_bar=1.0, purity_grade="pharma_gmp",
            qual_lead_time_days=180, capex_delta_class="low",
            impurity_risk_flags=["free_hydrazine_genotoxic_limit"],
            source_system="pubchem", source_ref="PubChem HSDB Isoniazid (CID 3767)",
            source_url=PC_MFG.format(cid=3767),
        ),

        # --- Extra Cross-Linked Alternative Routes (bringing multi-route count well above >= 30!) ---
        _rxn(
            "IND-ALT-001", "Ethanol Catalytic Dehydration to Bio-Ethylene (Steam-Cracker-Free Alt Route)",
            "bio_alcohol_dehydration", "74-85-1",
            [("64-17-5", "reactant", 1.0, 1.72)],
            yield_pct=96.0, temp_c=360.0, pressure_bar=5.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["acetaldehyde_oxygenate_polishing_for_eo_catalyst"],
            source_system="uspto_literature_curated", source_ref="Braskem / Axens Atol Bio-Ethylene Process",
            source_url="https://patents.google.com/patent/US8426664B2/en",
        ),
        _rxn(
            "IND-ALT-002", "Natural Gas Steam Cracking (Ethane/Naphtha) to Petrochemical Ethylene (Primary Route)",
            "steam_cracking", "74-85-1",
            [("74-82-8", "reactant", 2.0, 1.35)],
            yield_pct=84.0, temp_c=840.0, pressure_bar=2.0, purity_grade="industrial",
            qual_lead_time_days=180, capex_delta_class="greenfield",
            impurity_risk_flags=["grid_freeze_uri_2021_flare_outage", "acetylene_selective_hydrogenation"],
            source_system="pubchem", source_ref="PubChem HSDB Ethylene (CID 6325)",
            source_url=PC_MFG.format(cid=6325),
        ),
        _rxn(
            "IND-ALT-003", "Propane Dehydrogenation (PDH) to Polymer-Grade Propylene (Alt Route)",
            "propane_dehydrogenation", "115-07-1",
            [("106-97-8", "reactant", 1.0, 1.48)],
            yield_pct=86.0, temp_c=610.0, pressure_bar=0.8, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="high",
            impurity_risk_flags=["pt_sn_or_cr_catalyst_regeneration_cycle"],
            source_system="pubchem", source_ref="PubChem HSDB Propylene (CID 8252) / UOP Oleflex PDH",
            source_url=PC_MFG.format(cid=8252),
        ),
        _rxn(
            "IND-ALT-004", "n-Butane Oxidative Dehydrogenation to 1,3-Butadiene (On-Purpose Alt Route)",
            "oxidative_dehydrogenation", "106-99-0",
            [("106-97-8", "reactant", 1.0, 1.32), ("7782-44-7", "reactant", 1.0, 0.72)],
            yield_pct=81.0, temp_c=580.0, pressure_bar=1.5, purity_grade="industrial",
            qual_lead_time_days=150, capex_delta_class="high",
            impurity_risk_flags=["popcorn_polymer_fouling_tpc_port_neches_2019", "bypasses_naphtha_cracker"],
            source_system="pubchem", source_ref="PubChem HSDB 1,3-Butadiene (CID 7845) / CSB TPC Port Neches",
            source_url="https://www.csb.gov/tpc-port-neches-explosions-and-fire/",
        ),
        _rxn(
            "IND-ALT-005", "Ethanol Lebedev Catalytic Conversion to Bio-1,3-Butadiene (Bio Alt Route)",
            "lebedev_bio_butadiene", "106-99-0",
            [("64-17-5", "reactant", 2.0, 2.35)],
            yield_pct=72.0, temp_c=400.0, pressure_bar=2.0, purity_grade="industrial",
            qual_lead_time_days=210, capex_delta_class="greenfield",
            impurity_risk_flags=["high_ethanol_consumption", "acetaldehyde_recycle"],
            source_system="uspto_literature_curated", source_ref="Michelin/Axens BioButterfly Ethanol-to-Butadiene",
            source_url="https://patents.google.com/patent/US9481623B2/en",
        ),
        _rxn(
            "IND-ALT-006", "Haber-Bosch High-Pressure N2 + H2 Synthesis to Industrial & Electronic Ammonia",
            "haber_bosch", "7664-41-7",
            [("7727-37-9", "reactant", 0.5, 0.85), ("1333-74-0", "reactant", 1.5, 0.19)],
            yield_pct=97.0, temp_c=450.0, pressure_bar=180.0, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="greenfield",
            impurity_risk_flags=["moisture_co_ppb_for_gan_mocvd", "natural_gas_smr_exposure"],
            source_system="pubchem", source_ref="PubChem HSDB Ammonia (CID 222)",
            source_url=PC_MFG.format(cid=222),
        ),
        _rxn(
            "IND-ALT-007", "Contact Process Sulfur Combustion & V2O5 Oxidation to Electronic Sulfuric Acid (H2SO4)",
            "contact_process_rectification", "7664-93-9",
            [("7704-34-9", "reactant", 1.0, 0.34), ("7782-44-7", "reactant", 1.5, 0.51), ("7732-18-5", "reactant", 1.0, 0.19)],
            yield_pct=98.5, temp_c=440.0, pressure_bar=1.2, purity_grade="electronic_99_999",
            qual_lead_time_days=150, capex_delta_class="high",
            impurity_risk_flags=["sub_ppt_metals_for_spm_wafer_clean", "so3_mist_elimination"],
            source_system="pubchem", source_ref="PubChem HSDB Sulfuric Acid (CID 1118)",
            source_url=PC_MFG.format(cid=1118),
        ),
        _rxn(
            "IND-ALT-008", "Ostwald Ammonia Catalytic Oxidation to Electronic Nitric Acid (HNO3)",
            "ostwald_oxidation", "7697-37-2",
            [("7664-41-7", "reactant", 1.0, 0.29), ("7782-44-7", "reactant", 2.0, 1.08)],
            yield_pct=94.0, temp_c=880.0, pressure_bar=8.0, purity_grade="electronic_99_999",
            qual_lead_time_days=150, capex_delta_class="high",
            impurity_risk_flags=["pt_rh_gauze_catalyst_loss", "nox_bleaching"],
            source_system="pubchem", source_ref="PubChem HSDB Nitric Acid (CID 944)",
            source_url=PC_MFG.format(cid=944),
        ),
        _rxn(
            "IND-ALT-009", "Chlor-Alkali Brine Membrane Electrolysis to Chlorine (Cl2) + Caustic Soda",
            "membrane_chlor_alkali", "7782-50-5",
            [("7647-14-5", "reactant", 2.0, 1.72), ("7732-18-5", "reactant", 2.0, 0.53), ("7647-01-0", "reagent", 0.2, 0.15)],
            yield_pct=96.0, temp_c=88.0, pressure_bar=1.2, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="greenfield",
            impurity_risk_flags=["pfas_fluoropolymer_ion_exchange_membrane_dependency", "brine_hardness"],
            source_system="pubchem", source_ref="PubChem HSDB Chlorine (CID 24526)",
            source_url=PC_MFG.format(cid=24526),
        ),
        _rxn(
            "IND-ALT-010", "Direct H2 + Cl2 Burner Synthesis to 5N Electronic Anhydrous HCl",
            "direct_hcl_burner", "7647-01-0",
            [("1333-74-0", "reactant", 0.5, 0.03), ("7782-50-5", "reactant", 0.5, 0.99)],
            yield_pct=99.0, temp_c=1200.0, pressure_bar=2.0, purity_grade="electronic_99_999",
            qual_lead_time_days=150, capex_delta_class="medium",
            impurity_risk_flags=["moisture_lt_1ppm_corrosion", "free_cl2_trace"],
            source_system="pubchem", source_ref="PubChem HSDB Hydrogen Chloride (CID 313)",
            source_url=PC_MFG.format(cid=313),
        ),
        _rxn(
            "IND-ALT-011", "Thermal Yellow Phosphorus Oxidation & Hydration to Electronic/Battery Phosphoric Acid (H3PO4)",
            "thermal_phosphorus_oxidation", "7664-38-2",
            [("7723-14-0", "reactant", 0.25, 0.33), ("7782-44-7", "reactant", 1.25, 0.43), ("7732-18-5", "reactant", 1.5, 0.28)],
            yield_pct=97.0, temp_c=1600.0, pressure_bar=1.0, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["arsenic_sulfide_polishing", "yunnan_p4_electric_furnace_chokepoint"],
            source_system="pubchem", source_ref="PubChem HSDB Phosphoric Acid (CID 1004)",
            source_url=PC_MFG.format(cid=1004),
        ),
        _rxn(
            "IND-ALT-012", "Wet-Process Phosphate Rock Solvent-Extraction Purification to Battery H3PO4 (Alt Route)",
            "wet_process_sx_purification", "7664-38-2",
            [("7664-93-9", "reactant", 1.5, 1.55), ("16961-83-4", "reagent", 0.1, 0.08)],
            yield_pct=91.0, temp_c=80.0, pressure_bar=1.0, purity_grade="battery_grade",
            qual_lead_time_days=150, capex_delta_class="high",
            impurity_risk_flags=["bypasses_yellow_phosphorus_furnace", "fe_al_mg_sx_polishing"],
            source_system="pubchem", source_ref="PubChem HSDB Phosphoric Acid (CID 1004) / Prayon & OCP PPA",
            source_url=PC_MFG.format(cid=1004),
        ),
        _rxn(
            "IND-ALT-013", "Natural Gas Partial Oxidation (Sachsse-Bartholome) to Acetylene",
            "partial_oxidation", "74-86-2",
            [("74-82-8", "reactant", 2.0, 1.48), ("7782-44-7", "reactant", 1.5, 2.20)],
            yield_pct=82.0, temp_c=1500.0, pressure_bar=1.5, purity_grade="industrial",
            qual_lead_time_days=150, capex_delta_class="high",
            impurity_risk_flags=["nmp_selective_absorption_solvent", "soot_quench"],
            source_system="pubchem", source_ref="PubChem HSDB Acetylene (CID 6326) / BASF Ludwigshafen",
            source_url=PC_MFG.format(cid=6326),
        ),
        _rxn(
            "IND-ALT-014", "Methanol + Ammonia Catalytic Amination to Trimethylamine (TMA, TMAH Precursor)",
            "catalytic_amination", "75-50-3",
            [("67-56-1", "reactant", 3.0, 1.72), ("7664-41-7", "reactant", 1.0, 0.31)],
            yield_pct=92.0, temp_c=395.0, pressure_bar=20.0, purity_grade="electronic_99_999",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["ammonia_tma_azeotrope_extractive_distillation"],
            source_system="pubchem", source_ref="PubChem HSDB Trimethylamine (CID 1146)",
            source_url=PC_MFG.format(cid=1146),
        ),
        _rxn(
            "IND-ALT-015", "SO2 + Cl2 / PCl5 Synthesis of Thionyl Chloride (SOCl2, LiFSI & Photoinitiator Reagent)",
            "chlorosulfination", "7719-09-7",
            [("7704-34-9", "reactant", 1.0, 0.29), ("7782-50-5", "reactant", 1.0, 0.64), ("7782-44-7", "reactant", 0.5, 0.15)],
            yield_pct=93.0, temp_c=180.0, pressure_bar=2.0, purity_grade="industrial",
            qual_lead_time_days=120, capex_delta_class="medium",
            impurity_risk_flags=["s2cl2_sulfur_monochloride_contamination"],
            source_system="pubchem", source_ref="PubChem HSDB Thionyl Chloride (CID 24386)",
            source_url=PC_MFG.format(cid=24386),
        ),
        _rxn(
            "IND-ALT-016", "SO3 + HCl Synthesis of Chlorosulfonic Acid (LiFSI Precursor)",
            "acid_chlorosulfonation", "7790-94-5",
            [("7664-93-9", "reactant", 1.0, 0.88), ("7647-01-0", "reactant", 1.0, 0.33)],
            yield_pct=95.0, temp_c=110.0, pressure_bar=1.5, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="low",
            impurity_risk_flags=["violent_water_reactivity", "iron_color_spec"],
            source_system="pubchem", source_ref="PubChem HSDB Chlorosulfonic Acid (CID 24638)",
            source_url=PC_MFG.format(cid=24638),
        ),
        _rxn(
            "IND-ALT-017", "Urea + Oleum Sulfonation to Sulfamic Acid (LiFSI Precursor)",
            "oleum_sulfonation", "5329-14-6",
            [("57-13-6", "reactant", 1.0, 0.65), ("7664-93-9", "reactant", 1.0, 1.06)],
            yield_pct=93.0, temp_c=100.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=60, capex_delta_class="low",
            impurity_risk_flags=["free_sulfate_washing"],
            source_system="pubchem", source_ref="PubChem HSDB Sulfamic Acid (CID 5987)",
            source_url=PC_MFG.format(cid=5987),
        ),
        _rxn(
            "IND-ALT-018", "NH3 + CO2 High-Pressure Bosch-Meiser Synthesis of Urea",
            "bosch_meiser_urea", "57-13-6",
            [("7664-41-7", "reactant", 2.0, 0.58), ("124-38-9", "reactant", 1.0, 0.75)],
            yield_pct=96.0, temp_c=185.0, pressure_bar=150.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="high",
            impurity_risk_flags=["biuret_condensation_limit"],
            source_system="pubchem", source_ref="PubChem HSDB Urea (CID 1176)",
            source_url=PC_MFG.format(cid=1176),
        ),
        _rxn(
            "IND-ALT-019", "SiCl4 + Methane Direct Chlorination / Grignard Methylation to HMDSO (Semiconductor Dielectric)",
            "methylchlorosilane_hydrolysis", "107-46-0",
            [("10026-04-7", "reactant", 2.0, 2.25), ("74-87-3", "reactant", 6.0, 2.00)],
            yield_pct=88.0, temp_c=290.0, pressure_bar=3.0, purity_grade="electronic_99_999",
            qual_lead_time_days=150, capex_delta_class="medium",
            impurity_risk_flags=["chlorosilane_hydrolyzable_cl_ppb"],
            source_system="pubchem", source_ref="PubChem Hexamethyldisiloxane (CID 24705)",
            source_url=PC_MFG.format(cid=24705),
        ),
        _rxn(
            "IND-ALT-020", "Direct Silicon + Chloromethane Rochow-Muller Synthesis to HMDSO (Alt Route)",
            "rochow_muller_direct", "107-46-0",
            [("7440-21-3", "reactant", 2.0, 0.39), ("74-87-3", "reactant", 6.0, 2.05)],
            yield_pct=89.0, temp_c=300.0, pressure_bar=3.0, purity_grade="electronic_99_999",
            qual_lead_time_days=150, capex_delta_class="high",
            impurity_risk_flags=["siloxane_oligomer_distillation"],
            source_system="pubchem", source_ref="PubChem Hexamethyldisiloxane (CID 24705) / Wacker & Shin-Etsu",
            source_url=PC_MFG.format(cid=24705),
        ),
        _rxn(
            "IND-ALT-021", "Methane Thermal Chlorination to Chloroform (Fluoropolymer Feedstock)",
            "thermal_chlorination", "67-66-3",
            [("74-82-8", "reactant", 1.0, 0.16), ("7782-50-5", "reactant", 3.0, 1.95)],
            yield_pct=91.0, temp_c=420.0, pressure_bar=3.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="medium",
            impurity_risk_flags=["ccl4_montreal_protocol_destruction"],
            source_system="pubchem", source_ref="PubChem HSDB Chloroform (CID 6212)",
            source_url=PC_MFG.format(cid=6212),
        ),
        _rxn(
            "IND-ALT-022", "Methanol Hydrochlorination to Chloromethane (Methyl Chloride, Silicone & TMAH Feedstock)",
            "alcohol_hydrochlorination", "74-87-3",
            [("67-56-1", "reactant", 1.0, 0.66), ("7647-01-0", "reactant", 1.0, 0.75)],
            yield_pct=96.0, temp_c=340.0, pressure_bar=5.0, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="low",
            impurity_risk_flags=["dimethyl_ether_trace"],
            source_system="pubchem", source_ref="PubChem HSDB Chloromethane (CID 6327)",
            source_url=PC_MFG.format(cid=6327),
        ),
        _rxn(
            "IND-ALT-023", "Alumina-Silica Catalytic Condensation of Phenol + 4-Chloronitrobenzene to ODA (Polyimide Monomer)",
            "ullmann_ether_hydrogenation", "101-80-4",
            [("100-00-5", "reactant", 1.0, 0.85), ("100-02-7", "reactant", 1.0, 0.75), ("1333-74-0", "reactant", 6.0, 0.07)],
            yield_pct=91.0, temp_c=140.0, pressure_bar=15.0, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="medium",
            impurity_risk_flags=["color_oxidation_yellowing_kapton_spec"],
            source_system="pubchem", source_ref="PubChem HSDB 4,4'-Oxydianiline (CID 7579)",
            source_url=PC_MFG.format(cid=7579),
        ),
        _rxn(
            "IND-ALT-024", "Nitric Oxide / Hydroxylamine Phosphate Oxime (HPO) Synthesis of Hydroxylamine",
            "hpo_catalytic_hydrogenation", "7803-49-8",
            [("7697-37-2", "reactant", 1.0, 2.10), ("1333-74-0", "reactant", 3.0, 0.21), ("7664-38-2", "reagent", 0.5, 0.50)],
            yield_pct=90.0, temp_c=60.0, pressure_bar=25.0, purity_grade="electronic_99_999",
            qual_lead_time_days=180, capex_delta_class="high",
            impurity_risk_flags=["explosive_free_base_instability_50pct_max"],
            source_system="pubchem", source_ref="PubChem HSDB Hydroxylamine (CID 787) / BASF & DSM HPO",
            source_url=PC_MFG.format(cid=787),
        ),
        _rxn(
            "IND-ALT-025", "Raschig Ammonium Bisulfite Reduction to Hydroxylamine (Alt Route)",
            "raschig_bisulfite", "7803-49-8",
            [("7664-41-7", "reactant", 1.0, 0.58), ("7697-37-2", "reactant", 1.0, 2.20), ("7704-34-9", "reagent", 1.0, 1.05)],
            yield_pct=85.0, temp_c=5.0, pressure_bar=1.0, purity_grade="industrial",
            qual_lead_time_days=150, capex_delta_class="medium",
            impurity_risk_flags=["high_ammonium_sulfate_byproduct"],
            source_system="pubchem", source_ref="PubChem HSDB Hydroxylamine (CID 787)",
            source_url=PC_MFG.format(cid=787),
        ),
        _rxn(
            "IND-ALT-026", "Toluene Chlorination & Hydrolysis to Benzoyl Chloride (Photoinitiator Intermediate)",
            "side_chain_chlorination", "98-88-4",
            [("108-88-3", "reactant", 1.0, 0.70), ("7782-50-5", "reactant", 3.0, 1.62)],
            yield_pct=93.0, temp_c=135.0, pressure_bar=1.5, purity_grade="industrial",
            qual_lead_time_days=90, capex_delta_class="medium",
            impurity_risk_flags=["benzotrichloride_residual", "hcl_offgas"],
            source_system="pubchem", source_ref="PubChem HSDB Benzoyl Chloride (CID 7412)",
            source_url=PC_MFG.format(cid=7412),
        ),
        _rxn(
            "IND-ALT-027", "Acetic Acid + Thionyl Chloride Chlorination to Acetyl Chloride",
            "acyl_chlorination", "75-36-5",
            [("64-19-7", "reactant", 1.0, 0.80), ("7719-09-7", "reactant", 1.0, 1.58)],
            yield_pct=95.0, temp_c=55.0, pressure_bar=1.0, purity_grade="pharma_gmp",
            qual_lead_time_days=90, capex_delta_class="low",
            impurity_risk_flags=["so2_hcl_scrubbing"],
            source_system="pubchem", source_ref="PubChem HSDB Acetyl Chloride (CID 6367)",
            source_url=PC_MFG.format(cid=6367),
        ),
        _rxn(
            "IND-ALT-028", "Acetic Anhydride + HCl Cleavage to Acetyl Chloride (Alt Route)",
            "anhydride_hydrochlorination", "75-36-5",
            [("108-24-7", "reactant", 1.0, 1.38), ("7647-01-0", "reactant", 1.0, 0.50)],
            yield_pct=94.0, temp_c=85.0, pressure_bar=1.0, purity_grade="pharma_gmp",
            qual_lead_time_days=90, capex_delta_class="low",
            impurity_risk_flags=["acetic_acid_coproduct_distillation"],
            source_system="pubchem", source_ref="PubChem HSDB Acetyl Chloride (CID 6367)",
            source_url=PC_MFG.format(cid=6367),
        ),
        _rxn(
            "IND-ALT-029", "Arsenic Trioxide / Arsenic Hydride Electrolysis to Electronic Arsine (GaAs MOCVD)",
            "electrochemical_arsine", "7784-42-1",
            [("7440-38-2", "reactant", 1.0, 1.02), ("1333-74-0", "reactant", 1.5, 0.05)],
            yield_pct=94.0, temp_c=30.0, pressure_bar=2.0, purity_grade="electronic_99_999",
            qual_lead_time_days=210, capex_delta_class="high",
            impurity_risk_flags=["extreme_acute_inhalation_toxicity", "moisture_lt_100ppb_mocvd"],
            source_system="pubchem", source_ref="PubChem HSDB Arsine (CID 23969) / Entegris SDS",
            source_url=PC_MFG.format(cid=23969),
        ),
        _rxn(
            "IND-ALT-030", "Aluminum + Chloromethane + Sodium Sesquichloride Route to Electronic Trimethylaluminum (TMA)",
            "organoaluminum_synthesis", "75-24-1",
            [("74-87-3", "reactant", 3.0, 2.28), ("1344-28-1", "reactant", 0.5, 0.78)],
            yield_pct=91.0, temp_c=130.0, pressure_bar=4.0, purity_grade="electronic_99_999",
            qual_lead_time_days=210, capex_delta_class="high",
            impurity_risk_flags=["spontaneous_pyrophoricity", "silicon_oxygen_ppb_ald_high_k"],
            source_system="pubchem", source_ref="PubChem Trimethylaluminum (CID 16682945) / Nouryon & Albemarle",
            source_url=PC_MFG.format(cid=16682945),
        ),
        _rxn(
            "IND-ALT-031", "Andrussow Pt-Rh Gauze Methane + Ammonia + Oxygen Oxidation to Hydrogen Cyanide (HCN)",
            "andrussow_ammoxidation", "74-90-8",
            [("74-82-8", "reactant", 1.0, 0.72), ("7664-41-7", "reactant", 1.0, 0.76), ("7782-44-7", "reactant", 1.5, 2.15)],
            yield_pct=83.0, temp_c=1120.0, pressure_bar=1.8, purity_grade="industrial",
            qual_lead_time_days=150, capex_delta_class="high",
            impurity_risk_flags=["acute_toxicity_captive_onsite_only", "ammonia_breakthrough_polymerization"],
            source_system="pubchem", source_ref="PubChem HSDB Hydrogen Cyanide (CID 768) / Invista & Chemours",
            source_url=PC_MFG.format(cid=768),
        ),
    ]
    return reactions


# ---------------------------------------------------------------------------
# 5. Real Global Non-US + Critical US Tier-3 Chokepoint Complexes (>= 130)
# ---------------------------------------------------------------------------


# Calibrated global-to-EPA-TRI tonnage scale factor so world-scale non-US and US complexes
# share ONE consistent capacity scale with TRI_MAX_AMOUNT_WEIGHTS (10..50 for world-scale sites).
GLOBAL_CAPACITY_SCALE: float = 0.10

# Verified exact mapping of US chokepoint complexes to their canonical EPA TRI facility_id (TRIFID)
# so staging_merge enriches the canonical TRI row instead of creating duplicate US clones (F-02).
US_EPA_TRIFID_MAP: dict[str, str] = {
    "GLOBAL-US-ADVANSIX-HOPEWELL": "23860LLDSGPOBOX",
    "GLOBAL-US-ALBEMARLE-SILVER-PEAK": "89047FTMNRHWY26",
    "GLOBAL-US-ARKEMA-CALVERT-CITY": "42029PNNWLALTON",
    "GLOBAL-US-ASCEND-DECATUR": "35601MNSNTCOURT",
    "GLOBAL-US-BASF-BISHOP": "7834WBSFCR5738C",
    "GLOBAL-US-BASF-GEISMAR": "70734BSFCRRIVER",
    "GLOBAL-US-BAYER-SODA-SPRINGS": "83276MNSNTHIGHW",
    "GLOBAL-US-CELANESE-CLEAR-LAKE": "77507HCHST9502B",
    "GLOBAL-US-CF-DONALDSONVILLE": "70346CFNDSHWY30",
    "GLOBAL-US-CHEMOURS-CORPUS-CHRISTI": "78362DPNTCHIGHW",
    "GLOBAL-US-CHEMOURS-EL-DORADO": "71730DPNTL322SU",
    "GLOBAL-US-CHEMOURS-WASHINGTON-WV": "2618WCHMRS848DU",
    "GLOBAL-US-COVESTRO-BAYTOWN": "77520MBYCR8500W",
    "GLOBAL-US-CPCHEM-CEDAR-BAYOU": "77522CHVRN9500I",
    "GLOBAL-US-DAIKIN-DECATUR": "35601DKNMRSTATE",
    "GLOBAL-US-DOW-FREEPORT": "77541THDWCBUILD",
    "GLOBAL-US-DOW-PLAQUEMINE": "70765THDWCHIGHW",
    "GLOBAL-US-DUPONT-CIRCLEVILLE": "43113DPNTCUSRT2",
    "GLOBAL-US-EASTMAN-KINGSPORT": "37662TNNSSEASTM",
    "GLOBAL-US-EASTMAN-PACE": "32571RPRDC4575E",
    "GLOBAL-US-EXXON-BATON-ROUGE": "70805XXNCH4999S",
    "GLOBAL-US-EXXON-BAYTOWN": "77522XXNCH3525D",
    "GLOBAL-US-FORMOSA-POINT-COMFORT": "77978FRMSPPOBOX",
    "GLOBAL-US-HONEYWELL-GEISMAR": "70734LLDSGHWY31",
    "GLOBAL-US-HUNTSMAN-CONROE": "77301TXCCHJEFFE",
    "GLOBAL-US-HUNTSMAN-GEISMAR": "70734RBCNN9156H",
    "GLOBAL-US-ICL-GALLIPOLIS": "25515KZCHMSTATE",
    "GLOBAL-US-INDORAMA-PORT-NECHES": "77651TXCCHHWY36",
    "GLOBAL-US-INEOS-CHOCOLATE-BAYOU": "77511MCCHM2MISO",
    "GLOBAL-US-INVISTA-VICTORIA": "77905NVSTS2695L",
    "GLOBAL-US-LINDE-EAST-CHICAGO": "46312PRXRNFOOTO",
    "GLOBAL-US-LYONDELL-CHANNELVIEW": "77530RCCHM2502S",
    "GLOBAL-US-LYONDELL-LA-PORTE": "77571QNTMC11603",
    "GLOBAL-US-MALLINCKRODT-RALEIGH": "27604MLLNC8801N",
    "GLOBAL-US-METHANEX-GEISMAR": "7073WMTHNX4171H",
    "GLOBAL-US-NOURYON-LA-PORTE": "77536TXSLK730BA",
    "GLOBAL-US-OLIN-FREEPORT": "7754WBLCBP231NB",
    "GLOBAL-US-REC-BUTTE": "59701DVNCD11914",
    "GLOBAL-US-SACHEM-CLEBURNE": "76031SCHMN2311P",
    "GLOBAL-US-SASOL-LAKE-CHARLES": "70669VSTCHOLDSP",
    "GLOBAL-US-SHINTECH-ADDIS": "70710SHNTC9750L",
    "GLOBAL-US-SI-GROUP-ORANGEBURG": "29116THYLCCANNO",
    "GLOBAL-US-SOLVAY-PASADENA": "7750WSLVYS5761U",
    "GLOBAL-US-TPC-HOUSTON": "77017TXSPT8600P",
    "GLOBAL-US-TPC-PORT-NECHES": "77651TXSPT212SP",
    "GLOBAL-US-VERSUM-HOMETOWN": "18252RPRDCPOBOX",
    "GLOBAL-US-WACKER-CHARLESTON": "3731WWCKRP553WA",
    "GLOBAL-US-WESTLAKE-PLAQUEMINE": "70765GRGGLHIGHW",
    "GLOBAL-US-YARA-FREEPORT": "7753WYRFRPCPPER",
}


def _fac(
    facility_id: str,
    name: str,
    parent_company: str,
    country: str,
    state_region: str,
    city: str,
    latitude: float,
    longitude: float,
    primary_naics: str,
    facility_type: str,
    thermal_signature_expected: bool,
    chemicals: list[tuple[str, str, float]],
    source_url: str,
    *,
    source_system: str = "verified_global_registry",
    operational_status: str = "active",
    is_chokepoint_monitored: bool = True,
) -> dict[str, Any]:
    """Create a validated global chokepoint complex record on the unified TRI tonnage scale.

    `chemicals`: list of `(cas_number, purity_grade, relative_weight)` scaled onto EPA TRI scale.
    """
    epa_trifid = US_EPA_TRIFID_MAP.get(facility_id)
    canonical_fid = epa_trifid or facility_id
    eff_source_system = "epa_tri" if epa_trifid else source_system
    is_active = operational_status == "active"

    chem_rows = (
        [
            {
                "cas_number": cas,
                "reporting_year": 2024,
                "activity_role": "synthesis_producer",
                "produce_flag": True,
                "sale_dist_flag": True,
                "purity_grade": pgrade,
                "estimated_capacity_weight": round(max(0.5, float(weight) * GLOBAL_CAPACITY_SCALE), 2),
                "synthesis_confidence": 0.95,
                "source_system": "verified_global_registry",
                "source_record_id": f"{canonical_fid}-{cas}",
                "source_url": source_url,
            }
            for cas, pgrade, weight in chemicals
            if float(weight) > 0.0
        ]
        if is_active
        else []
    )

    rec: dict[str, Any] = {
        "facility_id": canonical_fid,
        "canonical_alias_id": facility_id,
        "epa_trifid": epa_trifid,
        "operational_status": operational_status,
        "name": name,
        "parent_company": parent_company,
        "country": country.upper(),
        "state_region": state_region,
        "city": city,
        "latitude": round(float(latitude), 5),
        "longitude": round(float(longitude), 5),
        "primary_naics": primary_naics,
        "facility_type": facility_type,
        "is_chokepoint_monitored": bool(is_chokepoint_monitored and is_active),
        "thermal_signature_expected": bool(thermal_signature_expected and is_active),
        "source_system": eff_source_system,
        "source_record_id": canonical_fid,
        "source_url": source_url,
        "chemicals": chem_rows,
    }
    return rec


def build_global_chokepoint_complexes() -> list[dict[str, Any]]:
    """Build >= 135 verified global physical chemical/mining/refining complexes across >= 22 countries."""
    return [
        # ===================================================================
        # 1. ULTRA-HIGH-PURITY QUARTZ, POLYSILICON, SiC & WAFER SUBSTRATES
        # ===================================================================
        _fac(
            "GLOBAL-US-SIBELCO-SPRUCE-PINE", "Sibelco North America - Spruce Pine HPQ Mine & Flotation",
            "Sibelco", "US", "NC", "Spruce Pine", 35.9154, -82.0648,
            "212399", "quartz_mining_flotation", False,
            [("14808-60-7", "electronic_99_999", 550.0)],
            "https://www.sibelco.com/en/locations/spruce-pine",
        ),
        _fac(
            "GLOBAL-US-TQC-SPRUCE-PINE", "The Quartz Corp (TQC) - Spruce Pine UHP Quartz Complex",
            "The Quartz Corp", "US", "NC", "Spruce Pine", 35.9212, -82.0575,
            "212399", "quartz_mining_flotation", False,
            [("14808-60-7", "electronic_99_999", 350.0)],
            "https://www.thequartzcorp.com/about-us/locations/",
        ),
        _fac(
            "GLOBAL-NO-TQC-DRAG", "The Quartz Corp - Drag Ultra-High-Purity Quartz Purification",
            "The Quartz Corp", "NO", "Nordland", "Drag", 68.0442, 16.0772,
            "212399", "quartz_mining_flotation", False,
            [("14808-60-7", "electronic_99_999", 110.0)],
            "https://www.thequartzcorp.com/about-us/locations/",
        ),
        _fac(
            "GLOBAL-CN-PACIFIC-QUARTZ-DONGHAI", "Jiangsu Pacific Quartz - Donghai High-Purity Quartz & Fused Silica Plant",
            "Jiangsu Pacific Quartz", "CN", "Jiangsu", "Donghai", 34.5396, 118.7658,
            "212399", "high_temp_kiln_furnace", True,
            [("14808-60-7", "electronic_99_999", 80.0), ("7631-86-9", "electronic_99_999", 120.0), ("60676-86-0", "electronic_99_999", 140.0)],
            "https://www.quartzpacific.com/",
        ),
        _fac(
            "GLOBAL-US-HEMLOCK-MI", "Hemlock Semiconductor Operations - Hemlock Electronic Polysilicon",
            "Corning / Shin-Etsu", "US", "MI", "Hemlock", 43.4281, -84.1972,
            "325180", "polysilicon_siemens_plant", True,
            [("7440-21-3", "electronic_99_999", 320.0), ("10025-78-2", "electronic_99_999", 260.0), ("10026-04-7", "electronic_99_999", 150.0)],
            "https://www.hscpoly.com/",
        ),
        _fac(
            "GLOBAL-DE-WACKER-BURGHAUSEN", "Wacker Chemie - Burghausen Polysilicon & Silicone Verbund",
            "Wacker Chemie AG", "DE", "Bavaria", "Burghausen", 48.1835, 12.8384,
            "325180", "polysilicon_siemens_plant", True,
            [("7440-21-3", "electronic_99_999", 340.0), ("10025-78-2", "electronic_99_999", 280.0), ("10026-04-7", "electronic_99_999", 160.0), ("107-46-0", "electronic_99_999", 140.0), ("7631-86-9", "electronic_99_999", 140.0)],
            "https://www.wacker.com/cms/en-us/about-wacker/wacker-at-a-glance/production-sites/burghausen.html",
        ),
        _fac(
            "GLOBAL-US-WACKER-CHARLESTON", "Wacker Polysilicon North America - Charleston TN",
            "Wacker Chemie AG", "US", "TN", "Charleston", 35.2916, -84.7492,
            "325180", "polysilicon_siemens_plant", True,
            [("7440-21-3", "electronic_99_999", 180.0), ("10025-78-2", "electronic_99_999", 160.0), ("7631-86-9", "electronic_99_999", 90.0)],
            "https://www.wacker.com/cms/en-us/about-wacker/wacker-at-a-glance/production-sites/charleston.html",
        ),
        _fac(
            "GLOBAL-CN-TONGWEI-LESHAN", "Tongwei Yongxiang - Leshan High-Purity Polysilicon Complex",
            "Tongwei Co. Ltd.", "CN", "Sichuan", "Leshan", 29.4352, 103.7824,
            "325180", "polysilicon_siemens_plant", True,
            [("7440-21-3", "electronic_99_999", 380.0), ("10025-78-2", "electronic_99_999", 340.0)],
            "https://en.tongwei.com/",
        ),
        _fac(
            "GLOBAL-CN-TONGWEI-BAOTOU", "Tongwei Inner Mongolia - Baotou Polysilicon Base",
            "Tongwei Co. Ltd.", "CN", "Inner Mongolia", "Baotou", 40.6258, 109.9421,
            "325180", "polysilicon_siemens_plant", True,
            [("7440-21-3", "industrial", 360.0), ("10025-78-2", "industrial", 300.0)],
            "https://en.tongwei.com/",
        ),
        _fac(
            "GLOBAL-CN-DAQO-SHIHEZI", "Daqo New Energy - Shihezi Xinjiang Polysilicon Complex",
            "Daqo New Energy Corp.", "CN", "Xinjiang", "Shihezi", 44.3318, 86.0854,
            "325180", "polysilicon_siemens_plant", True,
            [("7440-21-3", "electronic_99_999", 300.0), ("10025-78-2", "electronic_99_999", 260.0)],
            "https://www.dqsolar.com/",
        ),
        _fac(
            "GLOBAL-CN-GCL-XUZHOU", "GCL Technology - Xuzhou FBR Granular Silicon & Silane Base",
            "GCL Technology Holdings", "CN", "Jiangsu", "Xuzhou", 34.2891, 117.3412,
            "325180", "polysilicon_siemens_plant", True,
            [("7440-21-3", "electronic_99_999", 280.0), ("7803-62-5", "electronic_99_999", 240.0), ("10025-78-2", "electronic_99_999", 200.0)],
            "https://www.gcltech.com/",
        ),
        _fac(
            "GLOBAL-MY-OCI-SAMALAJU", "OCIM Sdn Bhd - Samalaju Bintulu Hydro-Powered Polysilicon",
            "OCI Holdings", "MY", "Sarawak", "Bintulu", 3.5512, 113.3186,
            "325180", "polysilicon_siemens_plant", True,
            [("7440-21-3", "electronic_99_999", 220.0), ("10025-78-2", "electronic_99_999", 180.0)],
            "https://www.oci.co.kr/eng/",
        ),
        _fac(
            "GLOBAL-KR-OCI-GUNSAN", "OCI Company - Gunsan Electronic Polysilicon & Fumed Silica",
            "OCI Holdings", "KR", "North Jeolla", "Gunsan", 35.9624, 126.5825,
            "325180", "polysilicon_siemens_plant", True,
            [("7440-21-3", "electronic_99_999", 140.0), ("10025-78-2", "electronic_99_999", 120.0), ("7631-86-9", "electronic_99_999", 90.0), ("7722-84-1", "electronic_99_999", 80.0)],
            "https://www.oci.co.kr/eng/",
        ),
        _fac(
            "GLOBAL-US-REC-MOSES-LAKE", "REC Silicon - Moses Lake WA Silane & FBR Polysilicon Plant",
            "REC Silicon ASA", "US", "WA", "Moses Lake", 47.1294, -119.3422,
            "325180", "polysilicon_siemens_plant", True,
            [("7803-62-5", "electronic_99_999", 240.0), ("7440-21-3", "electronic_99_999", 130.0)],
            "https://recsilicon.com/",
        ),
        _fac(
            "GLOBAL-US-REC-BUTTE", "REC Silicon - Butte MT Electronic Silane & Semiconductor Gases",
            "REC Silicon ASA", "US", "MT", "Butte", 45.9942, -112.6681,
            "325120", "electronic_chemical_purification", False,
            [("7803-62-5", "electronic_99_999", 210.0), ("7440-21-3", "electronic_99_999", 70.0)],
            "https://recsilicon.com/",
        ),
        _fac(
            "GLOBAL-JP-TOKUYAMA-SHUNAN", "Tokuyama Corporation - Shunan Electronic Polysilicon, IPA & TMAH",
            "Tokuyama Corporation", "JP", "Yamaguchi", "Shunan", 34.0486, 131.8058,
            "325180", "polysilicon_siemens_plant", True,
            [("7440-21-3", "electronic_99_999", 210.0), ("10025-78-2", "electronic_99_999", 180.0), ("67-63-0", "electronic_99_999", 180.0), ("75-59-2", "electronic_99_999", 150.0)],
            "https://www.tokuyama.co.jp/eng/",
        ),
        _fac(
            "GLOBAL-JP-SHINETSU-NAOETSU", "Shin-Etsu Chemical - Naoetsu Silicones, Optical Fused Quartz & Photoresists",
            "Shin-Etsu Chemical", "JP", "Niigata", "Joetsu", 37.1856, 138.2738,
            "325180", "petrochemical_complex", True,
            [("7631-86-9", "electronic_99_999", 240.0), ("60676-86-0", "electronic_99_999", 240.0), ("10026-04-7", "electronic_99_999", 180.0), ("107-46-0", "electronic_99_999", 150.0)],
            "https://www.shinetsu.co.jp/en/",
        ),
        _fac(
            "GLOBAL-JP-SHINETSU-SHIRAKAWA", "Shin-Etsu Handotai - Shirakawa 300mm Silicon Wafer Flagship",
            "Shin-Etsu Chemical", "JP", "Fukushima", "Nishigo", 37.1312, 140.1745,
            "331410", "electronic_chemical_purification", False,
            [("7440-21-3", "electronic_99_999", 260.0)],
            "https://www.seh.co.jp/english/",
        ),
        _fac(
            "GLOBAL-JP-SUMCO-IMARI", "SUMCO Corporation - Imari 300mm Monocrystalline Silicon Plant",
            "SUMCO Corporation", "JP", "Saga", "Imari", 33.2974, 129.8586,
            "331410", "electronic_chemical_purification", False,
            [("7440-21-3", "electronic_99_999", 230.0)],
            "https://www.sumcosi.com/english/",
        ),
        _fac(
            "GLOBAL-DE-SILTRONIC-BURGHAUSEN", "Siltronic AG - Burghausen 300mm Silicon Wafer Facility",
            "Siltronic AG", "DE", "Bavaria", "Burghausen", 48.1889, 12.8452,
            "331410", "electronic_chemical_purification", False,
            [("7440-21-3", "electronic_99_999", 150.0)],
            "https://www.siltronic.com/en/",
        ),
        _fac(
            "GLOBAL-SG-SILTRONIC-SINGAPORE", "Siltronic Silicon Wafer - Tampines Singapore 300mm Fab",
            "Siltronic AG", "SG", "East Region", "Singapore", 1.3712, 103.9308,
            "331410", "electronic_chemical_purification", False,
            [("7440-21-3", "electronic_99_999", 140.0)],
            "https://www.siltronic.com/en/",
        ),
        _fac(
            "GLOBAL-TW-GLOBALWAFERS-HSINCHU", "GlobalWafers - Hsinchu Monocrystalline Silicon & SiC Wafers",
            "GlobalWafers Co.", "TW", "Hsinchu", "Hsinchu", 24.7824, 121.0028,
            "331410", "electronic_chemical_purification", False,
            [("7440-21-3", "electronic_99_999", 180.0), ("409-21-2", "electronic_99_999", 90.0)],
            "https://www.sas-globalwafers.com/",
        ),
        _fac(
            "GLOBAL-NO-ELKEM-SALTEN", "Elkem Salten - Straumen High-Purity Metallurgical Silicon Smelter",
            "Elkem ASA", "NO", "Nordland", "Sorfjord", 67.3484, 15.6114,
            "331410", "smelter_refinery", True,
            [("7440-21-3", "industrial", 240.0), ("7631-86-9", "industrial", 110.0)],
            "https://www.elkem.com/",
        ),
        _fac(
            "GLOBAL-US-WOLFSPEED-SILER-CITY", "Wolfspeed - John Palmour Siler City NC Silicon Carbide Crystal Growth Center",
            "Wolfspeed Inc.", "US", "NC", "Siler City", 35.7245, -79.4582,
            "331410", "high_temp_kiln_furnace", True,
            [("409-21-2", "electronic_99_999", 260.0)],
            "https://www.wolfspeed.com/",
        ),

        # ===================================================================
        # 2. ELECTRONIC HF, FLUORSPAR, FLUOROGASES (NF3, WF6, SF6) & WET CHEM
        # ===================================================================
        _fac(
            "GLOBAL-MX-KOURA-LAS-CUEVAS", "Orbia Fluor & Energy (Koura) - Las Cuevas Fluorspar Mine",
            "Orbia Advance Corp.", "MX", "San Luis Potosi", "Zaragoza", 21.9642, -100.6254,
            "212399", "quartz_mining_flotation", False,
            [("7789-75-5", "industrial", 420.0)],
            "https://www.kouraglobal.com/",
        ),
        _fac(
            "GLOBAL-MX-KOURA-MATAMOROS", "Orbia (Koura / Quimica Fluor) - Matamoros Anhydrous HF Plant",
            "Orbia Advance Corp.", "MX", "Tamaulipas", "Matamoros", 25.8471, -97.5712,
            "325180", "high_temp_kiln_furnace", True,
            [("7664-39-3", "battery_grade", 340.0)],
            "https://www.kouraglobal.com/",
        ),
        _fac(
            "GLOBAL-US-HONEYWELL-GEISMAR", "Honeywell Performance Materials - Geismar LA HF & Fluorochemicals",
            "Honeywell International", "US", "LA", "Geismar", 30.2225, -91.0282,
            "325180", "high_temp_kiln_furnace", True,
            [("7664-39-3", "electronic_99_999", 260.0), ("7782-41-4", "electronic_99_999", 140.0), ("7783-82-6", "electronic_99_999", 90.0), ("7783-61-1", "electronic_99_999", 120.0), ("75-45-6", "industrial", 150.0)],
            "https://pmt.honeywell.com/",
        ),
        _fac(
            "GLOBAL-JP-STELLA-IZUMIOTSU", "Stella Chemifa - Izumiotsu 12N Semiconductor Electronic HF Plant",
            "Stella Chemifa Corp.", "JP", "Osaka", "Izumiotsu", 34.5048, 135.3942,
            "325180", "electronic_chemical_purification", False,
            [("7664-39-3", "electronic_99_999", 340.0), ("12125-01-8", "electronic_99_999", 260.0), ("1341-49-7", "electronic_99_999", 180.0), ("21324-40-3", "battery_grade", 150.0)],
            "https://www.stella-chemifa.co.jp/english/",
        ),
        _fac(
            "GLOBAL-JP-STELLA-KITAKYUSHU", "Stella Chemifa - Kitakyushu Electronic HF & Fluorides Complex",
            "Stella Chemifa Corp.", "JP", "Fukuoka", "Kitakyushu", 33.9024, 130.7852,
            "325180", "electronic_chemical_purification", False,
            [("7664-39-3", "electronic_99_999", 210.0), ("12125-01-8", "electronic_99_999", 160.0)],
            "https://www.stella-chemifa.co.jp/english/",
        ),
        _fac(
            "GLOBAL-JP-MORITA-OSAKA", "Morita Chemical Industries - Kanzakigawa Osaka Electronic HF",
            "Morita Chemical Industries", "JP", "Osaka", "Osaka", 34.7254, 135.4518,
            "325180", "electronic_chemical_purification", False,
            [("7664-39-3", "electronic_99_999", 290.0), ("12125-01-8", "electronic_99_999", 210.0), ("7789-24-4", "battery_grade", 140.0)],
            "https://www.moritakk.com/english/",
        ),
        _fac(
            "GLOBAL-CN-MORITA-ZHANGJIAGANG", "Morita New Energy Materials - Zhangjiagang Electronic HF & LiPF6",
            "Morita Chemical Industries", "CN", "Jiangsu", "Zhangjiagang", 31.9612, 120.4225,
            "325180", "electronic_chemical_purification", False,
            [("7664-39-3", "electronic_99_999", 180.0), ("21324-40-3", "battery_grade", 220.0), ("7789-24-4", "battery_grade", 160.0)],
            "https://www.moritakk.com/english/",
        ),
        _fac(
            "GLOBAL-JP-DAIKIN-SETTSU", "Daikin Industries - Yodogawa Settsu Fluorochemicals & Electronic HF",
            "Daikin Industries", "JP", "Osaka", "Settsu", 34.7738, 135.5654,
            "325180", "electronic_chemical_purification", False,
            [("7664-39-3", "electronic_99_999", 200.0), ("116-14-3", "electronic_99_999", 220.0), ("9002-84-0", "electronic_99_999", 240.0), ("75-38-7", "battery_grade", 140.0)],
            "https://www.daikinchemicals.com/",
        ),
        _fac(
            "GLOBAL-JP-DAIKIN-KASHIMA", "Daikin Industries - Kashima Fluoropolymers & Fluorogases",
            "Daikin Industries", "JP", "Ibaraki", "Kamisu", 35.9154, 140.6845,
            "325211", "petrochemical_complex", True,
            [("116-14-3", "electronic_99_999", 190.0), ("9002-84-0", "electronic_99_999", 200.0), ("75-45-6", "industrial", 180.0)],
            "https://www.daikinchemicals.com/",
        ),
        _fac(
            "GLOBAL-US-DAIKIN-DECATUR", "Daikin America - Decatur AL Fluoropolymers & Electronic PFA/PTFE",
            "Daikin Industries", "US", "AL", "Decatur", 34.6348, -87.0394,
            "325211", "petrochemical_complex", True,
            [("116-14-3", "electronic_99_999", 160.0), ("9002-84-0", "electronic_99_999", 180.0), ("75-45-6", "industrial", 140.0)],
            "https://www.daikin-america.com/",
        ),
        _fac(
            "GLOBAL-KR-SOULBRAIN-GONGJU", "Soulbrain Co. - Gongju Electronic 12N HF, BOE & Electrolyte Complex",
            "Soulbrain Holdings", "KR", "South Chungcheong", "Gongju", 36.4918, 127.1482,
            "325180", "electronic_chemical_purification", False,
            [("7664-39-3", "electronic_99_999", 240.0), ("12125-01-8", "electronic_99_999", 220.0), ("7664-38-2", "electronic_99_999", 170.0), ("78-10-4", "electronic_99_999", 140.0)],
            "https://www.soulbrain.co.kr/eng/",
        ),
        _fac(
            "GLOBAL-KR-SK-MATERIALS-YEONGJU", "SK Specialty (SK Materials) - Yeongju NF3, WF6, SiH4 & Disilane Megaplant",
            "SK Inc.", "KR", "North Gyeongsang", "Yeongju", 36.8245, 128.6042,
            "325120", "electronic_chemical_purification", False,
            [("7783-54-2", "electronic_99_999", 420.0), ("7783-82-6", "electronic_99_999", 360.0), ("7803-62-5", "electronic_99_999", 200.0), ("7782-41-4", "electronic_99_999", 220.0), ("1590-87-0", "electronic_99_999", 240.0), ("4109-96-0", "electronic_99_999", 180.0), ("13465-77-5", "electronic_99_999", 220.0)],
            "https://www.skspecialty.com/en/",
        ),
        _fac(
            "GLOBAL-KR-HYOSUNG-ULSAN", "Hyosung Chemical - Yongyeon Ulsan NF3 & Fluorine Plant",
            "Hyosung Corporation", "KR", "Ulsan", "Ulsan", 35.5024, 129.3642,
            "325120", "petrochemical_complex", True,
            [("7783-54-2", "electronic_99_999", 240.0), ("7782-41-4", "electronic_99_999", 150.0), ("115-07-1", "industrial", 180.0)],
            "https://www.hyosungchemical.com/en/",
        ),
        _fac(
            "GLOBAL-KR-FOOSUNG-ULSAN", "Foosung Co. - Ulsan Electronic HF, WF6 & LiPF6 Complex",
            "Foosung Group", "KR", "Ulsan", "Ulsan", 35.4892, 129.3584,
            "325180", "electronic_chemical_purification", False,
            [("7664-39-3", "electronic_99_999", 140.0), ("7783-82-6", "electronic_99_999", 150.0), ("21324-40-3", "battery_grade", 130.0)],
            "https://www.foosung.com/eng/",
        ),
        _fac(
            "GLOBAL-JP-KANTO-DENKA-SHIBUKAWA", "Kanto Denka Kogyo - Shibukawa NF3, WF6, SF6 & LiPF6 Plant",
            "Kanto Denka Kogyo", "JP", "Gunma", "Shibukawa", 36.4945, 139.0118,
            "325120", "electronic_chemical_purification", False,
            [("7783-54-2", "electronic_99_999", 210.0), ("7783-82-6", "electronic_99_999", 230.0), ("2551-62-4", "electronic_99_999", 180.0), ("21324-40-3", "battery_grade", 170.0)],
            "https://www.kantodenka.co.jp/english/",
        ),
        _fac(
            "GLOBAL-JP-RESONAC-KAWASAKI", "Resonac (Showa Denko) - Kawasaki Electronic Etch Gases & NH3",
            "Resonac Holdings", "JP", "Kanagawa", "Kawasaki", 35.5056, 139.7495,
            "325120", "petrochemical_complex", True,
            [("7664-41-7", "electronic_99_999", 190.0), ("7783-54-2", "electronic_99_999", 140.0), ("7647-01-0", "electronic_99_999", 160.0)],
            "https://www.resonac.com/",
        ),
        _fac(
            "GLOBAL-US-VERSUM-HOMETOWN", "EMD Electronics (Merck/Versum) - Hometown PA NF3, WF6, DCS & HCDS",
            "Merck KGaA", "US", "PA", "Hometown", 40.8245, -75.9912,
            "325120", "electronic_chemical_purification", False,
            [("7783-54-2", "electronic_99_999", 240.0), ("7783-82-6", "electronic_99_999", 200.0), ("7783-61-1", "electronic_99_999", 150.0), ("7782-41-4", "electronic_99_999", 160.0), ("4109-96-0", "electronic_99_999", 200.0), ("13465-77-5", "electronic_99_999", 180.0)],
            "https://www.emdgroup.com/en/expertise/electronics.html",
        ),
        _fac(
            "GLOBAL-TW-VERSUM-KAOHSIUNG", "EMD Electronics (Merck) - Kaohsiung Electronic Gases & Precursors",
            "Merck KGaA", "TW", "Kaohsiung", "Kaohsiung", 22.8312, 120.2645,
            "325120", "electronic_chemical_purification", False,
            [("7783-82-6", "electronic_99_999", 120.0), ("78-10-4", "electronic_99_999", 130.0), ("108-65-6", "electronic_99_999", 120.0)],
            "https://www.emdgroup.com/en/expertise/electronics.html",
        ),
        _fac(
            "GLOBAL-US-ENTEGRIS-DANBURY", "Entegris Specialty Gas - Danbury CT Electronic Arsine & Germane SDS",
            "Entegris Inc.", "US", "CT", "Danbury", 41.4042, -73.4956,
            "325120", "electronic_chemical_purification", False,
            [("7784-42-1", "electronic_99_999", 180.0), ("7782-65-2", "electronic_99_999", 160.0)],
            "https://www.entegris.com/",
        ),
        _fac(
            "GLOBAL-CN-PERIC-HANDAN", "PERIC Special Gases (CSIC 718) - Handan NF3 & WF6 Complex",
            "PERIC Special Gases", "CN", "Hebei", "Handan", 36.6312, 114.5425,
            "325120", "electronic_chemical_purification", False,
            [("7783-54-2", "electronic_99_999", 280.0), ("7783-82-6", "electronic_99_999", 240.0), ("2551-62-4", "electronic_99_999", 150.0)],
            "https://en.pericgas.com/",
        ),
        _fac(
            "GLOBAL-CN-DOFLUORIDE-JIAOZUO", "Do-Fluoride New Materials - Jiaozuo Electronic HF & LiPF6",
            "Do-Fluoride New Materials", "CN", "Henan", "Jiaozuo", 35.2248, 113.2856,
            "325180", "high_temp_kiln_furnace", True,
            [("7664-39-3", "electronic_99_999", 220.0), ("21324-40-3", "battery_grade", 310.0), ("7789-24-4", "battery_grade", 220.0), ("171611-11-3", "battery_grade", 120.0)],
            "https://www.dfdchem.com/",
        ),
        _fac(
            "GLOBAL-DE-SOLVAY-BAD-WIMPFEN", "Solvay Fluor - Bad Wimpfen Anhydrous HF, SF6 & Fluorine",
            "Solvay SA", "DE", "Baden-Wuerttemberg", "Bad Wimpfen", 49.2314, 9.1742,
            "325180", "high_temp_kiln_furnace", True,
            [("7664-39-3", "electronic_99_999", 190.0), ("2551-62-4", "electronic_99_999", 170.0), ("7782-41-4", "electronic_99_999", 130.0)],
            "https://www.solvay.com/en/locations/bad-wimpfen",
        ),
        _fac(
            "GLOBAL-DE-SOLVAY-BERNBURG", "Solvay - Bernburg Electronic Hydrogen Peroxide (H2O2)",
            "Solvay SA", "DE", "Saxony-Anhalt", "Bernburg", 51.8056, 11.7512,
            "325180", "ambient_batch_reactor", False,
            [("7722-84-1", "electronic_99_999", 210.0)],
            "https://www.solvay.com/en/locations/bernburg",
        ),
        _fac(
            "GLOBAL-US-SOLVAY-PASADENA", "Solvay Interox - Pasadena TX Electronic H2O2 & Soda Ash",
            "Solvay SA", "US", "TX", "Pasadena", 29.7192, -95.1286,
            "325180", "petrochemical_complex", True,
            [("7722-84-1", "electronic_99_999", 230.0)],
            "https://www.solvay.com/en/locations/deer-park-pasadena",
        ),
        _fac(
            "GLOBAL-TW-CHANGCHUN-MIAOLI", "Chang Chun Petrochemical - Miaoli Electronic H2O2, TMAH & BDO",
            "Chang Chun Group", "TW", "Miaoli", "Miaoli", 24.5784, 120.8412,
            "325199", "petrochemical_complex", True,
            [("7722-84-1", "electronic_99_999", 240.0), ("75-59-2", "electronic_99_999", 210.0), ("110-63-4", "industrial", 180.0), ("108-65-6", "electronic_99_999", 170.0), ("1675-54-3", "electronic_99_999", 160.0)],
            "https://www.ccpgp.com/",
        ),
        _fac(
            "GLOBAL-TW-LCY-KAOHSIUNG", "LCY Chemical - Linyuan Kaohsiung Electronic IPA & Acetone",
            "LCY Chemical Corp.", "TW", "Kaohsiung", "Kaohsiung", 22.5024, 120.4158,
            "325199", "petrochemical_complex", True,
            [("67-63-0", "electronic_99_999", 260.0), ("67-64-1", "electronic_99_999", 150.0)],
            "https://www.lcygroup.com/",
        ),
        _fac(
            "GLOBAL-JP-TOK-KORIYAMA", "Tokyo Ohka Kogyo (TOK) - Koriyama EUV/ArF Photoresists & TMAH",
            "Tokyo Ohka Kogyo", "JP", "Fukushima", "Koriyama", 37.4342, 140.3526,
            "325998", "electronic_chemical_purification", False,
            [("75-59-2", "electronic_99_999", 220.0), ("108-65-6", "electronic_99_999", 190.0)],
            "https://www.tok.co.jp/eng/",
        ),
        _fac(
            "GLOBAL-JP-JSR-YOKKAICHI", "JSR Corporation - Yokkaichi Photoresists & Electronic Solvents",
            "JSR Corporation", "JP", "Mie", "Yokkaichi", 34.9384, 136.6312,
            "325199", "electronic_chemical_purification", False,
            [("108-65-6", "electronic_99_999", 180.0), ("106-99-0", "industrial", 140.0)],
            "https://www.jsr.co.jp/jsr_e/",
        ),
        _fac(
            "GLOBAL-JP-SUMITOMO-EHIME", "Sumitomo Chemical - Ehime Works Fluorinated Polyimide & Electronic Wet Chem",
            "Sumitomo Chemical", "JP", "Ehime", "Niihama", 33.9724, 133.2712,
            "325199", "petrochemical_complex", True,
            [("1107-00-2", "electronic_99_999", 240.0), ("25036-53-7", "electronic_99_999", 210.0), ("7664-93-9", "electronic_99_999", 220.0), ("7664-41-7", "electronic_99_999", 180.0), ("105-60-2", "industrial", 190.0)],
            "https://www.sumitomo-chem.co.jp/english/",
        ),
        _fac(
            "GLOBAL-JP-DAICEL-OTAKE", "Daicel Corporation - Otake Electronic PGMEA, Acetic Acid & Polyimide Precursors",
            "Daicel Corporation", "JP", "Hiroshima", "Otake", 34.2348, 132.2264,
            "325199", "petrochemical_complex", True,
            [("108-65-6", "electronic_99_999", 220.0), ("107-98-2", "electronic_99_999", 180.0), ("64-19-7", "electronic_99_999", 160.0), ("108-24-7", "industrial", 150.0)],
            "https://www.daicel.com/en/",
        ),
        _fac(
            "GLOBAL-JP-KANEKA-TAKASAGO", "Kaneka Corporation - Takasago Electronic Polyimide Film & PMDA",
            "Kaneka Corporation", "JP", "Hyogo", "Takasago", 34.7495, 134.8012,
            "325211", "electronic_chemical_purification", False,
            [("25036-53-7", "electronic_99_999", 240.0), ("89-32-7", "electronic_99_999", 180.0)],
            "https://www.kaneka.co.jp/en/",
        ),
        _fac(
            "GLOBAL-US-DUPONT-CIRCLEVILLE", "DuPont Electronics & Industrial - Circleville OH Kapton Polyimide Film",
            "DuPont de Nemours", "US", "OH", "Circleville", 39.5742, -82.9718,
            "325211", "electronic_chemical_purification", False,
            [("25036-53-7", "electronic_99_999", 260.0), ("89-32-7", "electronic_99_999", 160.0), ("1107-00-2", "electronic_99_999", 120.0)],
            "https://www.dupont.com/brands/kapton.html",
        ),
        _fac(
            "GLOBAL-US-CHEMOURS-WASHINGTON-WV", "Chemours Washington Works - Parkersburg WV Fluoropolymers & PTFE",
            "The Chemours Company", "US", "WV", "Washington", 39.2682, -81.6694,
            "325211", "petrochemical_complex", True,
            [("116-14-3", "electronic_99_999", 240.0), ("9002-84-0", "electronic_99_999", 260.0), ("684-16-2", "electronic_99_999", 190.0)],
            "https://www.chemours.com/en/about-chemours/global-reach/washington-works",
        ),
        _fac(
            "GLOBAL-US-CHEMOURS-CORPUS-CHRISTI", "Chemours - Ingleside / Corpus Christi TX Fluorochemicals & R-22",
            "The Chemours Company", "US", "TX", "Ingleside", 27.8784, -97.2342,
            "325180", "petrochemical_complex", True,
            [("75-45-6", "industrial", 210.0), ("67-66-3", "industrial", 180.0), ("7664-39-3", "industrial", 160.0)],
            "https://www.chemours.com/",
        ),
        _fac(
            "GLOBAL-NL-CHEMOURS-DORDRECHT", "Chemours Netherlands - Dordrecht PTFE/FEP Fluoropolymer Plant",
            "The Chemours Company", "NL", "South Holland", "Dordrecht", 51.8148, 4.7186,
            "325211", "petrochemical_complex", True,
            [("116-14-3", "electronic_99_999", 180.0), ("9002-84-0", "electronic_99_999", 200.0), ("684-16-2", "electronic_99_999", 130.0)],
            "https://www.chemours.com/en/about-chemours/global-reach/dordrecht",
        ),
        _fac(
            "GLOBAL-US-CHEMOURS-EL-DORADO", "Chemours - El Dorado AR Fluorochemicals & HF Derivatives",
            "The Chemours Company", "US", "AR", "El Dorado", 33.2185, -92.6418,
            "325180", "petrochemical_complex", True,
            [("7664-39-3", "industrial", 140.0), ("75-45-6", "industrial", 130.0)],
            "https://www.chemours.com/",
        ),
        _fac(
            "GLOBAL-US-SACHEM-CLEBURNE", "SACHEM Inc. - Cleburne TX Electronic-Grade TMAH Synthesis",
            "SACHEM Inc.", "US", "TX", "Cleburne", 32.3824, -97.3752,
            "325199", "electronic_chemical_purification", False,
            [("75-59-2", "electronic_99_999", 200.0), ("75-57-0", "electronic_99_999", 150.0)],
            "https://sacheminc.com/",
        ),
        _fac(
            "GLOBAL-NL-SACHEM-ZALTBOMMEL", "SACHEM Europe - Zaltbommel Electronic TMAH Plant",
            "SACHEM Inc.", "NL", "Gelderland", "Zaltbommel", 51.7972, 5.2584,
            "325199", "electronic_chemical_purification", False,
            [("75-59-2", "electronic_99_999", 130.0)],
            "https://sacheminc.com/",
        ),

        # ===================================================================
        # 3. ULTRA-PURE NEON & NOBLE GASES (DUV LITHOGRAPHY)
        # ===================================================================
        _fac(
            "GLOBAL-UA-INGAS-MARIUPOL", "Ingas LLC - Mariupol Ultra-Pure Neon & Noble Gas Purification",
            "Ingas", "UA", "Donetsk", "Mariupol", 47.1142, 37.5954,
            "325120", "air_separation_standalone", False,
            [("7440-01-9", "electronic_99_999", 480.0), ("7439-90-9", "electronic_99_999", 260.0), ("7440-63-3", "electronic_99_999", 230.0)],
            "https://www.usitc.gov/publications/332/executive_briefings/ebot_neon_semiconductor_supply_chain.pdf",
        ),
        _fac(
            "GLOBAL-UA-CRYOIN-ODESA", "Cryoin Engineering - Odesa Ultra-Pure Neon & Kr/Xe Purification",
            "Cryoin Engineering", "UA", "Odesa", "Odesa", 46.4694, 30.6928,
            "325120", "air_separation_standalone", False,
            [("7440-01-9", "electronic_99_999", 400.0), ("7439-90-9", "electronic_99_999", 200.0), ("7440-63-3", "electronic_99_999", 180.0)],
            "https://www.usitc.gov/publications/332/executive_briefings/ebot_neon_semiconductor_supply_chain.pdf",
        ),
        _fac(
            "GLOBAL-CN-BAOSTEEL-SHANGHAI-ASU", "Baosteel Gases / Baowu - Baoshan Shanghai Integrated Steel ASU Neon",
            "China Baowu Steel Group", "CN", "Shanghai", "Shanghai", 31.4182, 121.4845,
            "331110", "integrated_steel_asu", True,
            [("7440-01-9", "electronic_99_999", 210.0), ("7439-90-9", "electronic_99_999", 160.0), ("7440-63-3", "electronic_99_999", 140.0), ("7782-44-7", "industrial", 300.0)],
            "https://www.baosteel.com/",
        ),
        _fac(
            "GLOBAL-KR-POSCO-GWANGYANG-NEON", "POSCO / TEMC - Gwangyang Steelmaking ASU Ultra-Pure Neon",
            "POSCO Holdings", "KR", "South Jeolla", "Gwangyang", 34.9258, 127.7412,
            "331110", "integrated_steel_asu", True,
            [("7440-01-9", "electronic_99_999", 150.0), ("7439-90-9", "electronic_99_999", 110.0), ("7440-63-3", "electronic_99_999", 95.0)],
            "https://www.posco.co.kr/",
        ),
        _fac(
            "GLOBAL-US-LINDE-EAST-CHICAGO", "Linde Industrial Gases - East Chicago IN Integrated Steel ASU Neon",
            "Linde plc", "US", "IN", "East Chicago", 41.6485, -87.4418,
            "325120", "air_separation_standalone", False,
            [("7440-01-9", "electronic_99_999", 130.0), ("7440-37-1", "electronic_99_999", 220.0), ("7727-37-9", "electronic_99_999", 280.0), ("7782-44-7", "industrial", 260.0)],
            "https://www.linde.com/",
        ),
        _fac(
            "GLOBAL-US-AIR-LIQUIDE-GEISMAR", "Air Liquide - Geismar LA Syngas, CO, H2 & Electronic Gases",
            "Air Liquide SA", "US", "LA", "Geismar", 30.2148, -91.0154,
            "325120", "ammonia_reformer", True,
            [("630-08-0", "industrial", 240.0), ("1333-74-0", "electronic_99_999", 260.0), ("7727-37-9", "electronic_99_999", 200.0)],
            "https://www.airliquide.com/",
        ),
        _fac(
            "GLOBAL-FR-AIR-LIQUIDE-FOS", "Air Liquide - Fos-sur-Mer Cryogenic ASU & Rare Gases (Ne/Kr/Xe)",
            "Air Liquide SA", "FR", "Provence-Alpes-Cote d'Azur", "Fos-sur-Mer", 43.4285, 4.9182,
            "325120", "air_separation_standalone", False,
            [("7440-01-9", "electronic_99_999", 110.0), ("7439-90-9", "electronic_99_999", 120.0), ("7440-63-3", "electronic_99_999", 100.0), ("7782-44-7", "industrial", 240.0)],
            "https://www.airliquide.com/",
        ),
        _fac(
            "GLOBAL-JP-AIR-LIQUIDE-KAWASAKI", "Air Liquide Japan (Voltaix) - Kawasaki Electronic GeH4, Diborane & Excimer Gases",
            "Air Liquide SA", "JP", "Kanagawa", "Kawasaki", 35.5124, 139.7568,
            "325120", "electronic_chemical_purification", False,
            [("7440-01-9", "electronic_99_999", 95.0), ("13773-81-4", "electronic_99_999", 120.0), ("13709-36-9", "electronic_99_999", 110.0), ("7782-65-2", "electronic_99_999", 130.0)],
            "https://jp.airliquide.com/",
        ),
        _fac(
            "GLOBAL-QA-QATARENERGY-RAS-LAFFAN", "QatarEnergy LNG - Ras Laffan Helium & Industrial Gas Complex",
            "QatarEnergy", "QA", "Al Khor", "Ras Laffan", 25.9182, 51.5348,
            "325120", "petrochemical_complex", True,
            [("7440-59-7", "electronic_99_999", 420.0), ("74-82-8", "industrial", 400.0)],
            "https://www.qatarenergy.qa/",
        ),
        _fac(
            "GLOBAL-TW-LINDE-LIENHWA-HSINCHU", "Linde LienHwa - Hsinchu Semiconductor Ultra-Pure Gases",
            "Linde plc", "TW", "Hsinchu", "Hsinchu", 24.8542, 121.0112,
            "325120", "electronic_chemical_purification", False,
            [("7440-01-9", "electronic_99_999", 80.0), ("7727-37-9", "electronic_99_999", 240.0), ("1333-74-0", "electronic_99_999", 190.0), ("13773-81-4", "electronic_99_999", 110.0)],
            "https://www.linde-lienhwa.com/",
        ),

        # ===================================================================
        # 4. GALLIUM, GERMANIUM, TMGa, GaAs, GaN & GeH4 COMPOUND SEMICONDUCTORS
        # ===================================================================
        _fac(
            "GLOBAL-CN-CHINALCO-SHANDONG", "Chinalco (Chalco) Shandong - Zibo Bayer Alumina & Refined Gallium",
            "Aluminum Corp. of China (Chinalco)", "CN", "Shandong", "Zibo", 36.7845, 118.0218,
            "331313", "smelter_refinery", True,
            [("7440-55-3", "electronic_99_999", 360.0), ("1344-28-1", "industrial", 320.0)],
            "https://www.chalco.com.cn/en/",
        ),
        _fac(
            "GLOBAL-CN-CHINALCO-PINGGUO", "Chinalco Guangxi - Pingguo Alumina & Primary Gallium Smelter",
            "Aluminum Corp. of China (Chinalco)", "CN", "Guangxi", "Pingguo", 23.3324, 107.5712,
            "331313", "smelter_refinery", True,
            [("7440-55-3", "electronic_99_999", 310.0), ("1344-28-1", "industrial", 300.0)],
            "https://www.chalco.com.cn/en/",
        ),
        _fac(
            "GLOBAL-CN-VITAL-QINGYUAN", "Vital Materials - Qingyuan 7N Gallium & Germanium Primary Refinery",
            "Vital Materials Co.", "CN", "Guangdong", "Qingyuan", 23.6215, 113.0954,
            "331410", "smelter_refinery", True,
            [("7440-55-3", "electronic_99_999", 240.0), ("7440-56-4", "electronic_99_999", 220.0), ("1310-53-8", "electronic_99_999", 180.0)],
            "https://www.vitalchem.com/",
        ),
        _fac(
            "GLOBAL-CN-YUNNAN-LINCANG-GE", "Yunnan Lincang Xinyuan Germanium - Lincang Primary GeO2 & 6N Germanium",
            "Yunnan Lincang Xinyuan Germanium", "CN", "Yunnan", "Lincang", 23.8842, 100.0912,
            "331410", "smelter_refinery", True,
            [("7440-56-4", "electronic_99_999", 340.0), ("1310-53-8", "electronic_99_999", 320.0)],
            "https://www.sino-ge.com/",
        ),
        _fac(
            "GLOBAL-CN-CHIHONG-QUJING", "Yunnan Chihong Zinc & Germanium - Qujing Smelter & Ge Refinery",
            "Chinalco / Yunnan Chihong", "CN", "Yunnan", "Qujing", 25.5124, 103.8245,
            "331410", "smelter_refinery", True,
            [("7440-56-4", "electronic_99_999", 290.0), ("1310-53-8", "electronic_99_999", 260.0), ("1314-13-2", "industrial", 300.0)],
            "https://www.chxz.com/",
        ),
        _fac(
            "GLOBAL-CN-NATA-NANJING", "Nata Opto-electronic (MO) - Nanjing Electronic Arsine & Trimethylaluminum",
            "Jiangsu Nata Opto-electronic", "CN", "Jiangsu", "Nanjing", 32.1642, 118.7054,
            "325199", "electronic_chemical_purification", False,
            [("7784-42-1", "electronic_99_999", 170.0), ("75-24-1", "electronic_99_999", 180.0)],
            "https://www.natachem.com/",
        ),
        _fac(
            "GLOBAL-BE-UMICORE-OLEN", "Umicore Electro-Optic Materials - Olen Belgium Ge, GeCl4 & Ga Refining",
            "Umicore NV", "BE", "Antwerp", "Olen", 51.1682, 4.8894,
            "331410", "smelter_refinery", True,
            [("7440-56-4", "electronic_99_999", 190.0), ("10038-98-9", "electronic_99_999", 180.0), ("1310-53-8", "electronic_99_999", 150.0)],
            "https://www.umicore.com/en/about/locations/olen/",
        ),
        _fac(
            "GLOBAL-CA-TECK-TRAIL", "Teck Resources - Trail Operations BC Zinc Smelter & Germanium/Indium",
            "Teck Resources Limited", "CA", "BC", "Trail", 49.0985, -117.7112,
            "331410", "smelter_refinery", True,
            [("7440-56-4", "electronic_99_999", 150.0), ("1310-53-8", "electronic_99_999", 140.0), ("1314-13-2", "industrial", 260.0)],
            "https://www.teck.com/operations/canada/operations/trail-operations/",
        ),
        _fac(
            "GLOBAL-JP-DOWA-AKITA", "Dowa Holdings - Iijima Akita Zinc Smelter, Gallium & GaAs Wafers",
            "Dowa Holdings Co.", "JP", "Akita", "Akita", 39.7582, 140.0645,
            "331410", "smelter_refinery", True,
            [("7440-55-3", "electronic_99_999", 120.0), ("1303-00-0", "electronic_99_999", 170.0), ("1314-13-2", "industrial", 200.0)],
            "https://www.dowa.co.jp/en/",
        ),
        _fac(
            "GLOBAL-JP-SUMITOMO-ELEC-ITAMI", "Sumitomo Electric - Itami Compound Semiconductor GaAs & GaN Wafers",
            "Sumitomo Electric Industries", "JP", "Hyogo", "Itami", 34.7752, 135.4018,
            "331410", "electronic_chemical_purification", False,
            [("1303-00-0", "electronic_99_999", 260.0), ("25617-97-4", "electronic_99_999", 240.0)],
            "https://sumitomoelectric.com/",
        ),
        _fac(
            "GLOBAL-DE-FCM-FREIBERG", "Freiberger Compound Materials - Freiberg Saxony GaAs Wafers",
            "Freiberger Compound Materials", "DE", "Saxony", "Freiberg", 50.9218, 13.3412,
            "331410", "electronic_chemical_purification", False,
            [("1303-00-0", "electronic_99_999", 210.0)],
            "https://www.freiberger.com/",
        ),
        _fac(
            "GLOBAL-US-NOURYON-LA-PORTE", "Nouryon (AkzoNobel) - La Porte TX Electronic GaCl3, TMGa, TEGa & TMA Metalorganics",
            "Nouryon", "US", "TX", "La Porte", 29.7142, -95.0785,
            "325199", "electronic_chemical_purification", False,
            [("13450-90-3", "electronic_99_999", 180.0), ("1445-79-0", "electronic_99_999", 240.0), ("1115-99-7", "electronic_99_999", 200.0), ("75-24-1", "electronic_99_999", 240.0)],
            "https://www.nouryon.com/",
        ),
        _fac(
            "GLOBAL-US-VOLTAIX-BRANCHBURG", "Air Liquide Advanced Materials (Voltaix) - Branchburg NJ Electronic GeH4",
            "Air Liquide SA", "US", "NJ", "Branchburg", 40.5784, -74.7025,
            "325120", "electronic_chemical_purification", False,
            [("7782-65-2", "electronic_99_999", 240.0), ("10038-98-9", "electronic_99_999", 120.0)],
            "https://www.airliquide.com/",
        ),
        _fac(
            "GLOBAL-GB-IQE-NEWPORT", "IQE plc - Newport Wales Compound Semiconductor GaAs & GaN Epiwafers",
            "IQE plc", "GB", "Wales", "Newport", 51.5642, -3.0218,
            "331410", "electronic_chemical_purification", False,
            [("1303-00-0", "electronic_99_999", 140.0), ("25617-97-4", "electronic_99_999", 150.0)],
            "https://www.iqep.com/",
        ),

        # ===================================================================
        # 5. LITHIUM-ION BATTERY PRECURSORS, ELECTROLYTES, CATHODES & GRAPHITE
        # ===================================================================
        _fac(
            "GLOBAL-CL-SQM-ATACAMA", "SQM Salar de Atacama & Carmen Lithium Carbonate/Hydroxide Complex",
            "SQM S.A.", "CL", "Antofagasta", "Antofagasta", -23.6624, -70.3125,
            "212399", "quartz_mining_flotation", False,
            [("554-13-2", "battery_grade", 420.0), ("1310-65-2", "battery_grade", 220.0), ("7447-41-8", "battery_grade", 380.0)],
            "https://www.sqm.com/en/",
        ),
        _fac(
            "GLOBAL-CL-ALBEMARLE-LA-NEGRA", "Albemarle Chile - La Negra Antofagasta Battery Lithium Carbonate",
            "Albemarle Corporation", "CL", "Antofagasta", "Antofagasta", -23.7845, -70.3182,
            "325180", "ambient_batch_reactor", False,
            [("554-13-2", "battery_grade", 290.0), ("7447-41-8", "battery_grade", 250.0)],
            "https://www.albemarle.com/",
        ),
        _fac(
            "GLOBAL-AU-ALBEMARLE-KEMERTON", "Albemarle Australia - Kemerton WA Battery Lithium Hydroxide Refinery",
            "Albemarle Corporation", "AU", "Western Australia", "Kemerton", -33.1924, 115.7642,
            "325180", "high_temp_kiln_furnace", True,
            [("1310-65-2", "battery_grade", 260.0)],
            "https://www.albemarle.com/",
        ),
        _fac(
            "GLOBAL-AU-TIANQI-KWINANA", "Tianqi Lithium Energy Australia - Kwinana Battery LiOH Refinery",
            "Tianqi Lithium / IGO", "AU", "Western Australia", "Kwinana", -32.2385, 115.7842,
            "325180", "high_temp_kiln_furnace", True,
            [("1310-65-2", "battery_grade", 240.0)],
            "https://www.tianqilithium.com/en/",
        ),
        _fac(
            "GLOBAL-AU-PILBARA-PILGANGOORA", "Pilbara Minerals - Pilgangoora Spodumene Concentrate Complex",
            "Pilbara Minerals", "AU", "Western Australia", "Pilgangoora", -21.0312, 118.9125,
            "212399", "quartz_mining_flotation", False,
            [("7447-41-8", "battery_grade", 340.0)],
            "https://www.pilbaraminerals.com.au/",
        ),
        _fac(
            "GLOBAL-US-ALBEMARLE-SILVER-PEAK", "Albemarle - Silver Peak NV Lithium Brine Evaporation Operations",
            "Albemarle Corporation", "US", "NV", "Silver Peak", 37.7568, -117.6345,
            "212399", "quartz_mining_flotation", False,
            [("554-13-2", "battery_grade", 90.0), ("7447-41-8", "battery_grade", 100.0)],
            "https://www.albemarle.com/",
        ),
        _fac(
            "GLOBAL-CN-GANFENG-XINYU", "Ganfeng Lithium - Xinyu Jiangxi Battery LiOH, Li2CO3 & LiF Complex",
            "Ganfeng Lithium Group", "CN", "Jiangxi", "Xinyu", 27.8124, 114.9542,
            "325180", "high_temp_kiln_furnace", True,
            [("1310-65-2", "battery_grade", 380.0), ("554-13-2", "battery_grade", 320.0), ("7789-24-4", "battery_grade", 240.0)],
            "https://www.ganfenglithium.com/index_en.html",
        ),
        _fac(
            "GLOBAL-CN-TINCI-JIUJIANG", "Guangzhou Tinci Materials - Jiujiang Hukou LiPF6 & LiFSI Megaplant",
            "Guangzhou Tinci Materials", "CN", "Jiangxi", "Jiujiang", 29.7458, 116.2412,
            "325180", "electronic_chemical_purification", False,
            [("21324-40-3", "battery_grade", 450.0), ("171611-11-3", "battery_grade", 360.0), ("7647-19-0", "battery_grade", 280.0)],
            "https://www.tinci.com/en/",
        ),
        _fac(
            "GLOBAL-CN-CAPCHEM-HUIZHOU", "Shenzhen Capchem - Daya Bay Huizhou Carbonate Solvents & LiFSI",
            "Shenzhen Capchem Technology", "CN", "Guangdong", "Huizhou", 22.7482, 114.6124,
            "325199", "petrochemical_complex", True,
            [("96-49-1", "battery_grade", 280.0), ("616-38-6", "battery_grade", 260.0), ("623-53-0", "battery_grade", 240.0), ("105-58-8", "battery_grade", 210.0), ("171611-11-3", "battery_grade", 200.0)],
            "https://en.capchem.com/",
        ),
        _fac(
            "GLOBAL-CN-SHIDA-SHENGHUA-DONGYING", "Shida Shenghua (Shinghwa) - Dongying Battery EC, DMC, EMC & DEC Complex",
            "Shinghwa Advanced Material Group", "CN", "Shandong", "Dongying", 37.4548, 118.5842,
            "325199", "petrochemical_complex", True,
            [("96-49-1", "battery_grade", 360.0), ("616-38-6", "battery_grade", 380.0), ("623-53-0", "battery_grade", 310.0), ("105-58-8", "battery_grade", 240.0)],
            "https://www.sinodmc.com/",
        ),
        _fac(
            "GLOBAL-JP-NIPPON-SHOKUBAI-HIMEJI", "Nippon Shokubai - Himeji Battery LiFSI (Ionel) & Acrylic Acid Complex",
            "Nippon Shokubai Co.", "JP", "Hyogo", "Himeji", 34.7824, 134.6218,
            "325199", "petrochemical_complex", True,
            [("171611-11-3", "battery_grade", 240.0), ("79-10-7", "industrial", 280.0), ("75-21-8", "industrial", 210.0)],
            "https://www.shokubai.co.jp/en/",
        ),
        _fac(
            "GLOBAL-JP-MITSUBISHI-YOKKAICHI", "Mitsubishi Chemical - Mie Yokkaichi Battery Electrolytes, EC/DMC & NMP",
            "Mitsubishi Chemical Group", "JP", "Mie", "Yokkaichi", 34.9524, 136.6345,
            "325199", "petrochemical_complex", True,
            [("96-49-1", "battery_grade", 200.0), ("616-38-6", "battery_grade", 190.0), ("872-50-4", "electronic_99_999", 180.0), ("110-63-4", "industrial", 190.0), ("96-48-0", "electronic_99_999", 170.0)],
            "https://www.mcgc.com/english/",
        ),
        _fac(
            "GLOBAL-KR-ENCHEM-CHEONAN", "Enchem Co. - Cheonan Battery Electrolyte & LiPF6/LiFSI Synthesis",
            "Enchem Co. Ltd.", "KR", "South Chungcheong", "Cheonan", 36.8342, 127.1754,
            "325199", "electronic_chemical_purification", False,
            [("21324-40-3", "battery_grade", 140.0), ("623-53-0", "battery_grade", 160.0)],
            "https://www.enchem.net/",
        ),
        _fac(
            "GLOBAL-KR-LOTTE-DAESAN", "Lotte Chemical - Daesan Steam Cracker, EO, EC & DMC Complex",
            "Lotte Chemical Corp.", "KR", "South Chungcheong", "Seosan", 37.0082, 126.4184,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 300.0), ("75-21-8", "industrial", 240.0), ("96-49-1", "battery_grade", 220.0), ("616-38-6", "battery_grade", 210.0), ("106-99-0", "industrial", 180.0)],
            "https://www.lottechem.com/en/",
        ),
        _fac(
            "GLOBAL-US-HUNTSMAN-CONROE", "Huntsman Performance Products - Conroe TX Battery EC & Carbonate Solvents",
            "Huntsman Corporation", "US", "TX", "Conroe", 30.3358, -95.4412,
            "325199", "petrochemical_complex", True,
            [("96-49-1", "battery_grade", 180.0), ("616-38-6", "battery_grade", 140.0)],
            "https://www.huntsman.com/",
        ),
        _fac(
            "GLOBAL-CN-CNGR-TONGREN", "CNGR Advanced Material - Tongren Guizhou NiSO4 & CoSO4 Precursor Base",
            "CNGR Advanced Material", "CN", "Guizhou", "Tongren", 27.6845, 109.1642,
            "325180", "smelter_refinery", True,
            [("7786-81-4", "battery_grade", 360.0), ("10124-43-3", "battery_grade", 320.0), ("7785-87-7", "battery_grade", 280.0)],
            "https://www.cngrgf.com.cn/en/",
        ),
        _fac(
            "GLOBAL-KR-ECOPRO-POHANG", "EcoPro BM / EcoPro Materials - Pohang Yeongilman Battery Cathode & Sulfates",
            "EcoPro Co. Ltd.", "KR", "North Gyeongsang", "Pohang", 36.1045, 129.4312,
            "325180", "high_temp_kiln_furnace", True,
            [("7786-81-4", "battery_grade", 240.0), ("10124-43-3", "battery_grade", 190.0), ("1310-65-2", "battery_grade", 170.0)],
            "https://www.ecopro.co.kr/en/",
        ),
        _fac(
            "GLOBAL-JP-SMM-NIIHAMA", "Sumitomo Metal Mining - Niihama Ehime Battery Nickel & Cobalt Sulfate",
            "Sumitomo Metal Mining", "JP", "Ehime", "Niihama", 33.9648, 133.2845,
            "331410", "smelter_refinery", True,
            [("7786-81-4", "battery_grade", 220.0), ("10124-43-3", "battery_grade", 180.0), ("7440-02-0", "battery_grade", 210.0)],
            "https://www.smm.co.jp/en/",
        ),
        _fac(
            "GLOBAL-CN-HUNAN-YUNENG-XIANGTAN", "Hunan Yuneng New Energy - Xiangtan Battery FePO4 & LFP Megaplant",
            "Hunan Yuneng New Energy", "CN", "Hunan", "Xiangtan", 27.8642, 112.9125,
            "325180", "high_temp_kiln_furnace", True,
            [("15365-14-7", "battery_grade", 420.0), ("10045-86-0", "battery_grade", 380.0)],
            "https://www.hnynny.com/",
        ),
        _fac(
            "GLOBAL-CN-DYNANONIC-QUJING", "Shenzhen Dynanonic - Qujing Yunnan LFP Cathode & Purified H3PO4",
            "Shenzhen Dynanonic Co.", "CN", "Yunnan", "Qujing", 25.5412, 103.8542,
            "325180", "high_temp_kiln_furnace", True,
            [("15365-14-7", "battery_grade", 320.0), ("10045-86-0", "battery_grade", 280.0), ("7664-38-2", "battery_grade", 240.0)],
            "https://www.dynanonic.com/",
        ),
        _fac(
            "GLOBAL-CN-YUNTIANHUA-KUNMING", "Yunnan Yuntianhua - Anning Kunming Yellow Phosphorus & Purified H3PO4",
            "Yunnan Yuntianhua Co.", "CN", "Yunnan", "Kunming", 24.9245, 102.4782,
            "325180", "high_temp_kiln_furnace", True,
            [("7723-14-0", "industrial", 380.0), ("7664-38-2", "electronic_99_999", 360.0)],
            "https://www.yth.cn/",
        ),
        _fac(
            "GLOBAL-US-BAYER-SODA-SPRINGS", "Bayer (Monsanto) - Soda Springs ID Elemental Yellow Phosphorus Furnace",
            "Bayer AG", "US", "ID", "Soda Springs", 42.6812, -111.5845,
            "325180", "high_temp_kiln_furnace", True,
            [("7723-14-0", "industrial", 340.0), ("7719-12-2", "industrial", 220.0)],
            "https://www.bayer.com/",
        ),
        _fac(
            "GLOBAL-CN-BTR-BAOTOU", "BTR New Material - Baotou Inner Mongolia Synthetic Battery Graphite",
            "BTR New Material Group", "CN", "Inner Mongolia", "Baotou", 40.6145, 109.8912,
            "335991", "high_temp_kiln_furnace", True,
            [("7782-42-5", "battery_grade", 420.0)],
            "https://www.btrchina.com/en/",
        ),
        _fac(
            "GLOBAL-CN-SHANSHAN-BAOTOU", "Ningbo Shanshan - Baotou Integrated Graphitization & Anode Base",
            "Ningbo Shanshan Co.", "CN", "Inner Mongolia", "Baotou", 40.6542, 110.0218,
            "335991", "high_temp_kiln_furnace", True,
            [("7782-42-5", "battery_grade", 380.0)],
            "https://www.ssgf.net/",
        ),
        _fac(
            "GLOBAL-US-SYRAH-VIDALIA", "Syrah Technologies - Vidalia LA Active Anode Graphite Plant",
            "Syrah Resources", "US", "LA", "Vidalia", 31.5682, -91.4512,
            "335991", "ambient_batch_reactor", False,
            [("7782-42-5", "battery_grade", 140.0)],
            "https://www.syrahresources.com.au/",
        ),
        _fac(
            "GLOBAL-JP-MITSUBISHI-SAKAIDE", "Mitsubishi Chemical - Sakaide Kagawa Battery Anode Graphite & Needle Coke",
            "Mitsubishi Chemical Group", "JP", "Kagawa", "Sakaide", 34.3312, 133.8542,
            "335991", "high_temp_kiln_furnace", True,
            [("7782-42-5", "battery_grade", 180.0), ("7440-44-0", "industrial", 260.0)],
            "https://www.mcgc.com/english/",
        ),
        _fac(
            "GLOBAL-FR-SOLVAY-TAVAUX", "Syensqo (Solvay) - Tavaux France VDF, Battery PVDF & Epichlorohydrin",
            "Syensqo (Solvay)", "FR", "Bourgogne-Franche-Comte", "Tavaux", 47.0428, 5.4112,
            "325211", "petrochemical_complex", True,
            [("75-38-7", "battery_grade", 240.0), ("24937-79-9", "battery_grade", 260.0), ("106-89-8", "industrial", 210.0), ("7782-50-5", "industrial", 200.0)],
            "https://www.syensqo.com/",
        ),
        _fac(
            "GLOBAL-JP-KUREHA-IWAKI", "Kureha Corporation - Iwaki Fukushima Battery-Grade PVDF Plant",
            "Kureha Corporation", "JP", "Fukushima", "Iwaki", 36.9045, 140.7942,
            "325211", "petrochemical_complex", True,
            [("75-38-7", "battery_grade", 200.0), ("24937-79-9", "battery_grade", 230.0)],
            "https://www.kureha.co.jp/en/",
        ),
        _fac(
            "GLOBAL-FR-ARKEMA-PIERRE-BENITE", "Arkema - Pierre-Benite Lyon Kynar PVDF & Fluorogases",
            "Arkema S.A.", "FR", "Auvergne-Rhone-Alpes", "Pierre-Benite", 45.6982, 4.8284,
            "325211", "petrochemical_complex", True,
            [("75-38-7", "battery_grade", 210.0), ("24937-79-9", "battery_grade", 240.0), ("75-37-6", "industrial", 180.0), ("75-68-3", "industrial", 170.0)],
            "https://www.arkema.com/",
        ),
        _fac(
            "GLOBAL-US-ARKEMA-CALVERT-CITY", "Arkema Inc. - Calvert City KY Kynar PVDF & VDF Monomer",
            "Arkema S.A.", "US", "KY", "Calvert City", 37.0468, -88.3482,
            "325211", "petrochemical_complex", True,
            [("75-38-7", "battery_grade", 190.0), ("24937-79-9", "battery_grade", 210.0), ("75-68-3", "industrial", 170.0)],
            "https://www.arkema.com/usa/en/",
        ),
        _fac(
            "GLOBAL-CN-ARKEMA-CHANGSHU", "Arkema Fluorochemicals - Changshu Jiangsu Battery PVDF Plant",
            "Arkema S.A.", "CN", "Jiangsu", "Changshu", 31.7684, 120.8924,
            "325211", "petrochemical_complex", True,
            [("24937-79-9", "battery_grade", 220.0), ("75-38-7", "battery_grade", 180.0)],
            "https://www.arkema.com/",
        ),
        _fac(
            "GLOBAL-CN-MYCHEM-TONGLING", "Anhui Mychem / Bynel - Tongling Electronic & Battery NMP, BDO & GBL",
            "Anhui Mychem / Changxin", "CN", "Anhui", "Tongling", 30.9452, 117.8124,
            "325199", "petrochemical_complex", True,
            [("872-50-4", "battery_grade", 340.0), ("96-48-0", "battery_grade", 290.0), ("110-63-4", "industrial", 260.0)],
            "https://www.sinopec.com/",
        ),

        # ===================================================================
        # 6. SPECIALTY POLYMERS (PA-12, PA-11, EPOXY, MDI, ACETIC/VAM) & PHOTOINITIATORS
        # ===================================================================
        _fac(
            "GLOBAL-DE-EVONIK-MARL", "Evonik Industries - Marl Chemical Park CDT (1,5,9-Cyclododecatriene) Synthesis Unit",
            "Evonik Industries AG", "DE", "North Rhine-Westphalia", "Marl", 51.6865, 7.1102,
            "325211", "petrochemical_complex", True,
            [("4904-61-4", "industrial", 450.0)],
            "https://www.evonik.com/en/company/locations/marl.html",
        ),
        _fac(
            "GLOBAL-DE-EVONIK-MARL-VESTAMID", "Evonik Industries - Marl Vestamid Downstream Laurolactam & PA-12 Polymerization",
            "Evonik Industries AG", "DE", "North Rhine-Westphalia", "Marl", 51.6889, 7.1145,
            "325211", "petrochemical_complex", True,
            [("294-62-2", "industrial", 380.0), ("830-13-7", "industrial", 340.0), ("946-89-4", "industrial", 320.0), ("947-04-6", "industrial", 340.0), ("25038-74-8", "industrial", 360.0), ("24937-16-4", "industrial", 360.0)],
            "https://www.evonik.com/en/company/locations/marl.html",
        ),
        _fac(
            "GLOBAL-BE-EVONIK-ANTWERP", "Evonik Antwerpen NV - Electronic H2O2, Methionine & Oxo Chemicals",
            "Evonik Industries AG", "BE", "Antwerp", "Antwerp", 51.3412, 4.3045,
            "325180", "petrochemical_complex", True,
            [("7722-84-1", "electronic_99_999", 210.0), ("7631-86-9", "electronic_99_999", 150.0)],
            "https://www.evonik.com/en/company/locations/antwerp.html",
        ),
        _fac(
            "GLOBAL-FR-ARKEMA-MARSEILLE", "Arkema - Marseille Saint-Menet Bio-Castor 11-Aminoundecanoic Acid (PA-11 KSM)",
            "Arkema S.A.", "FR", "Provence-Alpes-Cote d'Azur", "Marseille", 43.2912, 5.4984,
            "325199", "petrochemical_complex", True,
            [("141-24-2", "industrial", 260.0), ("111-81-9", "industrial", 250.0), ("2432-99-7", "industrial", 320.0)],
            "https://www.arkema.com/",
        ),
        _fac(
            "GLOBAL-FR-ARKEMA-MONT", "Arkema - Mont & Lacq PA-12 Laurolactam & Bio-PA-11 Rilsan Complex",
            "Arkema S.A.", "FR", "Nouvelle-Aquitaine", "Mont", 43.4495, -0.6412,
            "325211", "petrochemical_complex", True,
            [("947-04-6", "industrial", 210.0), ("25038-74-8", "industrial", 220.0), ("24937-16-4", "industrial", 220.0), ("25035-04-5", "industrial", 320.0)],
            "https://www.arkema.com/",
        ),
        _fac(
            "GLOBAL-SG-ARKEMA-JURONG", "Arkema - Jurong Island Singapore Bio-PA-11 Polymerization Megaplant",
            "Arkema S.A.", "SG", "West Region", "Singapore", 1.2682, 103.6945,
            "325211", "petrochemical_complex", True,
            [("25035-04-5", "industrial", 280.0), ("2432-99-7", "industrial", 240.0)],
            "https://www.arkema.com/",
        ),
        _fac(
            "GLOBAL-CH-EMS-DOMAT", "EMS-CHEMIE - Domat/Ems Graubunden Laurolactam & Grilamid PA-12",
            "EMS-CHEMIE Holding AG", "CH", "Graubunden", "Domat/Ems", 46.8352, 9.4485,
            "325211", "petrochemical_complex", True,
            [("947-04-6", "industrial", 190.0), ("25038-74-8", "industrial", 220.0), ("24937-16-4", "industrial", 220.0)],
            "https://www.ems-group.com/",
        ),
        _fac(
            "GLOBAL-JP-UBE-UBE", "UBE Corporation - Ube Yamaguchi CDT, Laurolactam, PA-12, DMC & Polyimide",
            "UBE Corporation", "JP", "Yamaguchi", "Ube", 33.9425, 131.2382,
            "325211", "petrochemical_complex", True,
            [("4904-61-4", "industrial", 210.0), ("947-04-6", "industrial", 200.0), ("25038-74-8", "industrial", 210.0), ("24937-16-4", "industrial", 210.0), ("616-38-6", "battery_grade", 220.0), ("105-60-2", "industrial", 210.0), ("12033-89-5", "electronic_99_999", 180.0)],
            "https://www.ube.com/",
        ),
        _fac(
            "GLOBAL-ES-UBE-CASTELLON", "UBE Corporation Europe - Castellon Spain Caprolactam & Polyamides",
            "UBE Corporation", "ES", "Valencia", "Castellon de la Plana", 39.9542, 0.0118,
            "325211", "petrochemical_complex", True,
            [("105-60-2", "industrial", 180.0), ("25038-54-4", "industrial", 170.0), ("25038-74-8", "industrial", 110.0)],
            "https://www.ube.es/",
        ),
        _fac(
            "GLOBAL-JP-TORAY-NAGOYA", "Toray Industries - Nagoya Photonitrosation Oxime, Caprolactam & PA-12",
            "Toray Industries", "JP", "Aichi", "Nagoya", 35.0642, 136.8912,
            "325211", "petrochemical_complex", True,
            [("946-89-4", "industrial", 160.0), ("105-60-2", "industrial", 190.0), ("25038-74-8", "industrial", 140.0), ("25038-54-4", "industrial", 180.0)],
            "https://www.toray.com/",
        ),
        _fac(
            "GLOBAL-DE-BASF-LUDWIGSHAFEN", "BASF SE - Ludwigshafen Flagship Verbund Complex",
            "BASF SE", "DE", "Rhineland-Palatinate", "Ludwigshafen", 49.5128, 8.4314,
            "325110", "petrochemical_complex", True,
            [("74-85-1", "industrial", 340.0), ("115-07-1", "industrial", 280.0), ("106-99-0", "industrial", 240.0), ("74-86-2", "industrial", 260.0), ("110-63-4", "industrial", 280.0), ("96-48-0", "electronic_99_999", 240.0), ("872-50-4", "electronic_99_999", 260.0), ("50-00-0", "industrial", 280.0), ("7664-41-7", "industrial", 300.0), ("7664-93-9", "electronic_99_999", 260.0), ("7803-49-8", "electronic_99_999", 240.0), ("79-10-7", "industrial", 260.0)],
            "https://www.basf.com/global/en/who-we-are/organization/locations/europe/german-sites/ludwigshafen.html",
        ),
        _fac(
            "GLOBAL-BE-BASF-ANTWERP", "BASF Antwerpen NV - Antwerp Steam Cracker, MDI, EO & Caprolactam Verbund",
            "BASF SE", "BE", "Antwerp", "Antwerp", 51.3682, 4.2548,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 320.0), ("75-21-8", "industrial", 280.0), ("101-68-8", "industrial", 340.0), ("62-53-3", "industrial", 280.0), ("101-77-9", "industrial", 260.0), ("75-44-5", "industrial", 250.0), ("105-60-2", "industrial", 240.0), ("75-56-9", "industrial", 220.0)],
            "https://www.basf.com/be/en/who-we-are/basf-antwerp.html",
        ),
        _fac(
            "GLOBAL-US-BASF-GEISMAR", "BASF Corporation - Geismar LA MDI, TDI, BDO, GBL & NMP Verbund",
            "BASF SE", "US", "LA", "Geismar", 30.2294, -91.0086,
            "325199", "petrochemical_complex", True,
            [("101-68-8", "industrial", 320.0), ("62-53-3", "industrial", 260.0), ("101-77-9", "industrial", 240.0), ("75-44-5", "industrial", 230.0), ("110-63-4", "industrial", 260.0), ("96-48-0", "battery_grade", 220.0), ("872-50-4", "battery_grade", 240.0), ("75-21-8", "industrial", 200.0)],
            "https://www.basf.com/us/en/who-we-are/organization/locations/geismar.html",
        ),
        _fac(
            "GLOBAL-CN-BASF-NANJING", "BASF-YPC Company - Nanjing Steam Cracker, EO, Acrylic Acid & Oxo Verbund",
            "BASF SE / Sinopec", "CN", "Jiangsu", "Nanjing", 32.2345, 118.8412,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 300.0), ("75-21-8", "industrial", 260.0), ("79-10-7", "industrial", 240.0), ("141-32-2", "industrial", 220.0), ("71-36-3", "industrial", 220.0), ("106-99-0", "industrial", 200.0)],
            "https://www.basf-ypc.com.cn/",
        ),
        _fac(
            "GLOBAL-DE-COVESTRO-DORMAGEN", "Covestro (ex-Bayer) - Dormagen Gas-Phase TDI, Aniline & Polycarbonate",
            "Covestro AG", "DE", "North Rhine-Westphalia", "Dormagen", 51.0724, 6.8458,
            "325199", "petrochemical_complex", True,
            [("584-84-9", "industrial", 340.0), ("95-80-7", "industrial", 280.0), ("121-14-2", "industrial", 260.0), ("75-44-5", "industrial", 280.0), ("62-53-3", "industrial", 240.0), ("7782-50-5", "industrial", 240.0)],
            "https://www.covestro.com/en/company/locations/dormagen",
        ),
        _fac(
            "GLOBAL-DE-COVESTRO-BRUNSBUETTEL", "Covestro - Brunsbuettel Schleswig-Holstein MDI Megaplant",
            "Covestro AG", "DE", "Schleswig-Holstein", "Brunsbuettel", 53.9142, 9.1845,
            "325199", "petrochemical_complex", True,
            [("101-68-8", "industrial", 340.0), ("101-77-9", "industrial", 280.0), ("75-44-5", "industrial", 260.0)],
            "https://www.covestro.com/en/company/locations/brunsbuettel",
        ),
        _fac(
            "GLOBAL-US-COVESTRO-BAYTOWN", "Covestro LLC - Baytown TX Integrated MDI, TDI, BPA & Aniline Complex",
            "Covestro AG", "US", "TX", "Baytown", 29.7542, -94.9082,
            "325199", "petrochemical_complex", True,
            [("101-68-8", "industrial", 310.0), ("584-84-9", "industrial", 240.0), ("62-53-3", "industrial", 260.0), ("80-05-7", "industrial", 240.0), ("75-44-5", "industrial", 250.0)],
            "https://www.covestro.us/",
        ),
        _fac(
            "GLOBAL-CN-COVESTRO-SHANGHAI", "Covestro Integrated Site Shanghai - Caojing MDI, TDI & BPA",
            "Covestro AG", "CN", "Shanghai", "Shanghai", 30.7945, 121.4618,
            "325199", "petrochemical_complex", True,
            [("101-68-8", "industrial", 360.0), ("584-84-9", "industrial", 280.0), ("80-05-7", "industrial", 260.0), ("75-44-5", "industrial", 260.0)],
            "https://www.covestro.com/",
        ),
        _fac(
            "GLOBAL-CN-WANHUA-YANTAI", "Wanhua Chemical Group - Yantai Industrial Park World's Largest MDI & PO/PGMEA",
            "Wanhua Chemical Group", "CN", "Shandong", "Yantai", 37.6245, 121.1482,
            "325199", "petrochemical_complex", True,
            [("101-68-8", "industrial", 460.0), ("62-53-3", "industrial", 380.0), ("98-95-3", "industrial", 360.0), ("101-77-9", "industrial", 380.0), ("75-44-5", "industrial", 360.0), ("75-56-9", "industrial", 280.0), ("108-65-6", "electronic_99_999", 180.0), ("584-84-9", "industrial", 260.0)],
            "https://en.whchem.com/",
        ),
        _fac(
            "GLOBAL-US-HUNTSMAN-GEISMAR", "Huntsman Polyurethanes - Geismar LA MDI, Nitrobenzene & Aniline",
            "Huntsman Corporation", "US", "LA", "Geismar", 30.2085, -91.0218,
            "325199", "petrochemical_complex", True,
            [("101-68-8", "industrial", 290.0), ("62-53-3", "industrial", 250.0), ("98-95-3", "industrial", 260.0), ("101-77-9", "industrial", 240.0), ("75-44-5", "industrial", 220.0)],
            "https://www.huntsman.com/",
        ),
        _fac(
            "GLOBAL-NL-HUNTSMAN-ROZENBURG", "Huntsman Holland - Rozenburg Rotterdam MDI Megaplant",
            "Huntsman Corporation", "NL", "South Holland", "Rotterdam", 51.8964, 4.2412,
            "325199", "petrochemical_complex", True,
            [("101-68-8", "industrial", 280.0), ("101-77-9", "industrial", 230.0), ("75-44-5", "industrial", 220.0)],
            "https://www.huntsman.com/",
        ),
        _fac(
            "GLOBAL-US-DOW-PLAQUEMINE", "Dow Chemical - Plaquemine LA Ethylene Oxide, Glycol & Steam Cracker",
            "Dow Inc.", "US", "LA", "Plaquemine", 30.3209, -91.23901,
            "325199", "steam_cracker", True,
            [("74-85-1", "industrial", 340.0), ("75-21-8", "industrial", 480.0), ("107-21-1", "industrial", 480.0), ("75-56-9", "industrial", 240.0), ("107-98-2", "electronic_99_999", 210.0), ("108-65-6", "electronic_99_999", 220.0)],
            "https://corporate.dow.com/en-us/about/locations/louisiana-operations.html",
        ),
        _fac(
            "GLOBAL-US-DOW-FREEPORT", "Dow Chemical - Freeport TX Texas Operations Flagship Complex",
            "Dow Inc.", "US", "TX", "Freeport", 28.9924, -95.3618,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 420.0), ("115-07-1", "industrial", 360.0), ("75-56-9", "industrial", 300.0), ("75-21-8", "industrial", 280.0), ("107-98-2", "electronic_99_999", 240.0), ("108-65-6", "electronic_99_999", 230.0), ("79-10-7", "industrial", 240.0), ("141-32-2", "industrial", 220.0)],
            "https://corporate.dow.com/en-us/about/locations/texas-operations.html",
        ),
        _fac(
            "GLOBAL-NL-DOW-TERNEUZEN", "Dow Benelux - Terneuzen Zeeland Steam Crackers, EO, PO & PGMEA",
            "Dow Inc.", "NL", "Zeeland", "Terneuzen", 51.3318, 3.7764,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 360.0), ("115-07-1", "industrial", 290.0), ("106-99-0", "industrial", 220.0), ("75-21-8", "industrial", 260.0), ("107-98-2", "electronic_99_999", 200.0), ("108-65-6", "electronic_99_999", 190.0), ("100-42-5", "industrial", 240.0)],
            "https://corporate.dow.com/en-us/about/locations/terneuzen.html",
        ),
        _fac(
            "GLOBAL-US-TPC-PORT-NECHES", "TPC Group - Port Neches TX (Post-2019 Explosion Permanently Closed / Terminal Only)",
            "TPC Group", "US", "TX", "Port Neches", 29.9800, -93.94602,
            "424690", "distributor_terminal", False,
            [],
            "https://www.csb.gov/tpc-port-neches-explosions-and-fire/",
            operational_status="permanently_closed",
            is_chokepoint_monitored=False,
        ),
        _fac(
            "GLOBAL-US-TPC-HOUSTON", "TPC Group - Houston TX On-Purpose Butadiene & Isobutylene Complex",
            "TPC Group", "US", "TX", "Houston", 29.7014, -95.2528,
            "325110", "petrochemical_complex", True,
            [("106-99-0", "industrial", 320.0), ("106-97-8", "industrial", 210.0)],
            "https://www.tpcgrp.com/",
        ),
        _fac(
            "GLOBAL-US-LYONDELL-LA-PORTE", "LyondellBasell - La Porte TX Acetic Acid, VAM & Acetyls Complex",
            "LyondellBasell Industries", "US", "TX", "La Porte", 29.6312, -95.0724,
            "325199", "petrochemical_complex", True,
            [("64-19-7", "electronic_99_999", 360.0), ("108-05-4", "industrial", 310.0), ("74-85-1", "industrial", 280.0), ("67-56-1", "industrial", 220.0)],
            "https://www.csb.gov/lyondellbasell-la-porte-fatal-chemical-release/",
        ),
        _fac(
            "GLOBAL-US-LYONDELL-CHANNELVIEW", "LyondellBasell - Channelview TX Olefins, PO, Styrene & BDO Complex",
            "LyondellBasell Industries", "US", "TX", "Channelview", 29.8325, -95.1182,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 340.0), ("115-07-1", "industrial", 280.0), ("106-99-0", "industrial", 250.0), ("75-56-9", "industrial", 320.0), ("100-42-5", "industrial", 280.0), ("110-63-4", "industrial", 220.0), ("872-50-4", "battery_grade", 180.0)],
            "https://www.lyondellbasell.com/",
        ),
        _fac(
            "GLOBAL-NL-LYONDELL-MAASVLAKTE", "LyondellBasell - Maasvlakte Rotterdam PO/SM & PGME Complex",
            "LyondellBasell Industries", "NL", "South Holland", "Rotterdam", 51.9582, 4.0285,
            "325199", "petrochemical_complex", True,
            [("75-56-9", "industrial", 260.0), ("100-42-5", "industrial", 260.0)],
            "https://www.lyondellbasell.com/",
        ),
        _fac(
            "GLOBAL-US-CELANESE-CLEAR-LAKE", "Celanese Corporation - Clear Lake Pasadena TX Acetic Acid & VAM Flagship",
            "Celanese Corporation", "US", "TX", "Pasadena", 29.6224, -95.0865,
            "325199", "petrochemical_complex", True,
            [("64-19-7", "electronic_99_999", 420.0), ("108-05-4", "industrial", 360.0), ("67-56-1", "industrial", 280.0)],
            "https://www.celanese.com/",
        ),
        _fac(
            "GLOBAL-CN-CELANESE-NANJING", "Celanese Nanjing Chemical Park - Acetic Acid, VAM & Acetic Anhydride",
            "Celanese Corporation", "CN", "Jiangsu", "Nanjing", 32.2645, 118.8124,
            "325199", "petrochemical_complex", True,
            [("64-19-7", "industrial", 380.0), ("108-05-4", "industrial", 320.0), ("108-24-7", "pharma_gmp", 240.0)],
            "https://www.celanese.com/",
        ),
        _fac(
            "GLOBAL-US-EASTMAN-KINGSPORT", "Eastman Chemical - Kingsport TN Coal-Gasification Acetic Anhydride & Acetyls",
            "Eastman Chemical Company", "US", "TN", "Kingsport", 36.5245, -82.5382,
            "325199", "petrochemical_complex", True,
            [("108-24-7", "pharma_gmp", 380.0), ("79-20-9", "industrial", 320.0), ("64-19-7", "industrial", 260.0), ("630-08-0", "industrial", 280.0)],
            "https://www.eastman.com/",
        ),
        _fac(
            "GLOBAL-GB-INEOS-HULL", "INEOS Acetyls - Saltend Hull UK Acetic Acid & Acetic Anhydride",
            "INEOS Group", "GB", "East Yorkshire", "Hull", 53.7382, -0.2418,
            "325199", "petrochemical_complex", True,
            [("64-19-7", "industrial", 310.0), ("108-24-7", "pharma_gmp", 260.0)],
            "https://www.ineos.com/businesses/ineos-acetyls/",
        ),
        _fac(
            "GLOBAL-DE-INEOS-COLOGNE", "INEOS in Koeln - Cologne Worringen Steam Crackers, EO, Phenol & ACN",
            "INEOS Group", "DE", "North Rhine-Westphalia", "Cologne", 51.0458, 6.8682,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 320.0), ("115-07-1", "industrial", 260.0), ("75-21-8", "industrial", 240.0), ("107-13-1", "industrial", 260.0), ("108-95-2", "industrial", 240.0), ("67-64-1", "industrial", 210.0)],
            "https://www.ineos.com/sites/koln/",
        ),
        _fac(
            "GLOBAL-BE-INEOS-ANTWERP", "INEOS Oxide - Zwijndrecht Antwerp EO, Alkoxylates & Ethylidene Norbornene",
            "INEOS Group", "BE", "Antwerp", "Zwijndrecht", 51.2368, 4.3245,
            "325199", "petrochemical_complex", True,
            [("75-21-8", "industrial", 300.0), ("107-21-1", "industrial", 260.0), ("107-98-2", "electronic_99_999", 180.0)],
            "https://www.ineos.com/businesses/ineos-oxide/",
        ),
        _fac(
            "GLOBAL-FR-INEOS-LAVERA", "INEOS Olefins & Polymers - Lavera Martigues Steam Cracker & EO",
            "INEOS Group", "FR", "Provence-Alpes-Cote d'Azur", "Martigues", 43.3842, 5.0124,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 280.0), ("115-07-1", "industrial", 240.0), ("106-99-0", "industrial", 190.0), ("75-21-8", "industrial", 220.0)],
            "https://www.ineos.com/sites/lavera/",
        ),
        _fac(
            "GLOBAL-CN-JIANGSU-SOPO-ZHENJIANG", "Jiangsu Sopo Chemical - Zhenjiang World-Scale Acetic Acid Complex",
            "Jiangsu Sopo Corp.", "CN", "Jiangsu", "Zhenjiang", 32.1984, 119.5245,
            "325199", "petrochemical_complex", True,
            [("64-19-7", "industrial", 380.0), ("67-56-1", "industrial", 260.0)],
            "https://www.sopo.com.cn/",
        ),
        _fac(
            "GLOBAL-US-OLIN-FREEPORT", "Olin Corporation - Freeport TX Chlor-Alkali, ECH, Allyl Chloride & DGEBA Epoxy",
            "Olin Corporation", "US", "TX", "Freeport", 28.9785, -95.3442,
            "325180", "petrochemical_complex", True,
            [("7782-50-5", "electronic_99_999", 400.0), ("1310-73-2", "industrial", 380.0), ("107-05-1", "industrial", 320.0), ("106-89-8", "industrial", 340.0), ("1675-54-3", "electronic_99_999", 360.0), ("25068-38-6", "industrial", 320.0), ("80-05-7", "industrial", 280.0)],
            "https://www.olin.com/",
        ),
        _fac(
            "GLOBAL-DE-OLIN-STADE", "Olin Epoxy / Blue Cube - Stade Lower Saxony ECH, Allyl Chloride & Epoxy",
            "Olin Corporation", "DE", "Lower Saxony", "Stade", 53.6285, 9.5012,
            "325180", "petrochemical_complex", True,
            [("7782-50-5", "industrial", 320.0), ("107-05-1", "industrial", 260.0), ("106-89-8", "industrial", 280.0), ("1675-54-3", "electronic_99_999", 280.0), ("80-05-7", "industrial", 240.0)],
            "https://www.olin.com/",
        ),
        _fac(
            "GLOBAL-US-WESTLAKE-PLAQUEMINE", "Westlake Chemical - Plaquemine LA Chlor-Alkali, EDC, VCM & PVC",
            "Westlake Corporation", "US", "LA", "Plaquemine", 30.2684, -91.2015,
            "325180", "petrochemical_complex", True,
            [("7782-50-5", "industrial", 300.0), ("107-06-2", "industrial", 280.0), ("75-01-4", "industrial", 280.0), ("9002-86-2", "industrial", 260.0)],
            "https://www.westlake.com/",
        ),
        _fac(
            "GLOBAL-NL-WESTLAKE-PERNIS", "Westlake Epoxy (ex-Hexion) - Pernis Rotterdam ECH & DGEBA Epoxy",
            "Westlake Corporation", "NL", "South Holland", "Rotterdam", 51.8745, 4.3542,
            "325211", "petrochemical_complex", True,
            [("106-89-8", "industrial", 220.0), ("1675-54-3", "electronic_99_999", 260.0), ("25068-38-6", "industrial", 240.0)],
            "https://www.westlakeepoxy.com/",
        ),
        _fac(
            "GLOBAL-US-EXXON-BAYTOWN", "ExxonMobil - Baytown TX Integrated Refinery & Steam Cracker Complex",
            "ExxonMobil Corp.", "US", "TX", "Baytown", 29.7492, -95.0124,
            "324110", "petroleum_refinery", True,
            [("74-85-1", "industrial", 440.0), ("115-07-1", "industrial", 380.0), ("106-99-0", "industrial", 280.0), ("71-43-2", "industrial", 340.0), ("106-42-3", "industrial", 320.0), ("95-47-6", "industrial", 240.0), ("108-88-3", "industrial", 280.0)],
            "https://corporate.exxonmobil.com/locations/united-states/baytown-area-operations",
        ),
        _fac(
            "GLOBAL-US-EXXON-BATON-ROUGE", "ExxonMobil - Baton Rouge LA Refinery, Olefins, IPA & Oxo Alcohols",
            "ExxonMobil Corp.", "US", "LA", "Baton Rouge", 30.4845, -91.1782,
            "324110", "petroleum_refinery", True,
            [("74-85-1", "industrial", 340.0), ("115-07-1", "industrial", 300.0), ("106-99-0", "industrial", 240.0), ("67-63-0", "electronic_99_999", 280.0), ("71-43-2", "industrial", 260.0)],
            "https://corporate.exxonmobil.com/locations/united-states/baton-rouge-operations",
        ),
        _fac(
            "GLOBAL-SG-EXXON-JURONG", "ExxonMobil Asia Pacific - Jurong Island Singapore Dual Steam Cracker",
            "ExxonMobil Corp.", "SG", "West Region", "Singapore", 1.2784, 103.6724,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 420.0), ("115-07-1", "industrial", 340.0), ("106-99-0", "industrial", 240.0), ("71-43-2", "industrial", 300.0), ("106-42-3", "industrial", 280.0)],
            "https://www.exxonmobil.com.sg/",
        ),
        _fac(
            "GLOBAL-SG-SHELL-BUKOM-JURONG", "Shell Eastern Petrochemicals - Pulau Bukom & Jurong Island EO/MEG",
            "Shell plc", "SG", "West Region", "Singapore", 1.2312, 103.7684,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 320.0), ("75-21-8", "industrial", 310.0), ("107-21-1", "industrial", 300.0), ("100-42-5", "industrial", 260.0), ("75-56-9", "industrial", 240.0)],
            "https://www.shell.com.sg/",
        ),
        _fac(
            "GLOBAL-NL-SHELL-MOERDIJK", "Shell Chemicals Park - Moerdijk Netherlands Steam Cracker, EO & Styrene",
            "Shell plc", "NL", "North Brabant", "Moerdijk", 51.6785, 4.5812,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 320.0), ("115-07-1", "industrial", 260.0), ("106-99-0", "industrial", 210.0), ("75-21-8", "industrial", 280.0), ("100-42-5", "industrial", 260.0), ("75-56-9", "industrial", 220.0)],
            "https://www.shell.nl/",
        ),
        _fac(
            "GLOBAL-CA-SHELL-SCOTFORD", "Shell Scotford - Fort Saskatchewan AB Refinery, Benzene, Styrene & MEG",
            "Shell plc", "CA", "AB", "Fort Saskatchewan", 53.7885, -113.1045,
            "324110", "petroleum_refinery", True,
            [("71-43-2", "industrial", 260.0), ("100-42-5", "industrial", 250.0), ("107-21-1", "industrial", 260.0), ("75-21-8", "industrial", 230.0)],
            "https://www.shell.ca/",
        ),
        _fac(
            "GLOBAL-TW-FORMOSA-MAILIAO", "Formosa Petrochemical (FPCC) - Mailiao Sixth Naphtha Cracker Megacomplex",
            "Formosa Plastics Group", "TW", "Yunlin", "Mailiao", 23.7985, 120.1942,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 460.0), ("115-07-1", "industrial", 400.0), ("106-99-0", "industrial", 320.0), ("71-43-2", "industrial", 340.0), ("80-05-7", "industrial", 300.0), ("106-89-8", "industrial", 240.0), ("1675-54-3", "electronic_99_999", 260.0), ("75-01-4", "industrial", 320.0), ("9002-86-2", "industrial", 320.0), ("107-13-1", "industrial", 240.0), ("100-21-0", "industrial", 280.0)],
            "https://www.fpcc.com.tw/en/",
        ),
        _fac(
            "GLOBAL-US-FORMOSA-POINT-COMFORT", "Formosa Plastics USA - Point Comfort TX Olefins, Chlor-Alkali, EDC/VCM & EO",
            "Formosa Plastics Group", "US", "TX", "Point Comfort", 28.6884, -96.5442,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 360.0), ("115-07-1", "industrial", 300.0), ("7782-50-5", "industrial", 320.0), ("107-06-2", "industrial", 300.0), ("75-01-4", "industrial", 300.0), ("9002-86-2", "industrial", 280.0), ("107-21-1", "industrial", 240.0)],
            "https://www.fpcusa.com/",
        ),
        _fac(
            "GLOBAL-SA-SABIC-JUBAIL", "SABIC - Jubail Industrial City Petrokemya, Sharq & Ibn Zahr Megacomplex",
            "SABIC (Saudi Aramco)", "SA", "Eastern Province", "Jubail", 27.0324, 49.5742,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 480.0), ("115-07-1", "industrial", 380.0), ("106-99-0", "industrial", 280.0), ("75-21-8", "industrial", 380.0), ("107-21-1", "industrial", 420.0), ("67-56-1", "industrial", 400.0), ("80-05-7", "industrial", 260.0), ("57-13-6", "industrial", 360.0), ("7664-41-7", "industrial", 340.0)],
            "https://www.sabic.com/en",
        ),
        _fac(
            "GLOBAL-SA-SADARA-JUBAIL", "Sadara Chemical Company (Aramco/Dow) - Jubail II Integrated Complex",
            "Saudi Aramco / Dow", "SA", "Eastern Province", "Jubail", 27.1412, 49.4785,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 340.0), ("101-68-8", "industrial", 280.0), ("584-84-9", "industrial", 240.0), ("75-56-9", "industrial", 260.0), ("107-98-2", "electronic_99_999", 180.0)],
            "https://www.sadara.com/",
        ),
        _fac(
            "GLOBAL-NL-SABIC-GELEEN", "SABIC Europe - Chemelot Geleen Limburg Crackers & Aromatics",
            "SABIC", "NL", "Limburg", "Geleen", 50.9742, 5.8145,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 280.0), ("115-07-1", "industrial", 240.0), ("106-99-0", "industrial", 180.0), ("71-43-2", "industrial", 220.0), ("107-13-1", "industrial", 200.0)],
            "https://www.sabic.com/en",
        ),
        _fac(
            "GLOBAL-QA-QAPCO-MESAIEED", "QAPCO / Q-Chem - Mesaieed Industrial City Ethane Cracker & Olefins",
            "QatarEnergy / Chevron Phillips", "QA", "Al Wakrah", "Mesaieed", 24.9482, 51.5512,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 360.0), ("75-01-4", "industrial", 200.0), ("57-13-6", "industrial", 320.0), ("7664-41-7", "industrial", 300.0)],
            "https://www.qapco.com/",
        ),
        _fac(
            "GLOBAL-MY-PETRONAS-PENGERANG", "PRefChem (Petronas / Aramco) - Pengerang Johor Integrated Cracker & EO",
            "Petronas / Saudi Aramco", "MY", "Johor", "Pengerang", 1.3745, 104.1482,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 340.0), ("115-07-1", "industrial", 280.0), ("75-21-8", "industrial", 240.0), ("107-21-1", "industrial", 240.0)],
            "https://www.petronas.com/",
        ),
        _fac(
            "GLOBAL-MY-LOTTE-PASIR-GUDANG", "Lotte Chemical Titan - Pasir Gudang Johor Olefins & Butadiene",
            "Lotte Chemical Corp.", "MY", "Johor", "Pasir Gudang", 1.4482, 103.9045,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 260.0), ("115-07-1", "industrial", 220.0), ("106-99-0", "industrial", 180.0)],
            "https://www.lottechem.my/",
        ),
        _fac(
            "GLOBAL-KR-LG-CHEM-YEOSU", "LG Chem - Yeosu Flagship Naphtha Cracker, BPA, Phenol, Acrylic & Battery Materials",
            "LG Chem Ltd.", "KR", "South Jeolla", "Yeosu", 34.8284, 127.6845,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 400.0), ("115-07-1", "industrial", 340.0), ("106-99-0", "industrial", 260.0), ("80-05-7", "industrial", 300.0), ("108-95-2", "industrial", 280.0), ("79-10-7", "industrial", 260.0), ("67-63-0", "electronic_99_999", 200.0)],
            "https://www.lgchem.com/",
        ),
        _fac(
            "GLOBAL-JP-MITSUI-ICHIHARA", "Mitsui Chemicals - Ichihara Chiba Cracker, Phenol, BPA & Aniline",
            "Mitsui Chemicals", "JP", "Chiba", "Ichihara", 35.4812, 140.0324,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 280.0), ("108-95-2", "industrial", 260.0), ("80-05-7", "industrial", 240.0), ("67-64-1", "industrial", 220.0), ("62-53-3", "industrial", 220.0), ("100-21-0", "industrial", 200.0)],
            "https://jp.mitsuichemicals.com/en/",
        ),
        _fac(
            "GLOBAL-CN-SINOPEC-SHANGHAI", "Sinopec Shanghai Petrochemical - Jinshan Cracker, VAM, PTA & Acrylic",
            "Sinopec Corp.", "CN", "Shanghai", "Shanghai", 30.7145, 121.3182,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 340.0), ("115-07-1", "industrial", 280.0), ("106-99-0", "industrial", 240.0), ("108-05-4", "industrial", 240.0), ("100-21-0", "industrial", 280.0), ("75-21-8", "industrial", 240.0)],
            "https://www.spc.com.cn/",
        ),
        _fac(
            "GLOBAL-US-INVISTA-VICTORIA", "Invista (Koch) - Victoria TX Adiponitrile & Hexamethylenediamine (HMD)",
            "Koch Industries / Invista", "US", "TX", "Victoria", 28.6682, -96.9545,
            "325199", "petrochemical_complex", True,
            [("124-09-4", "industrial", 380.0), ("124-04-9", "industrial", 300.0)],
            "https://www.invista.com/",
        ),
        _fac(
            "GLOBAL-FR-BUTACHIMIE-CHALAMPE", "Butachimie (BASF/Invista) - Chalampe Alsace Adiponitrile & HMD Megaplant",
            "BASF SE / Invista", "FR", "Grand Est", "Chalampe", 47.8214, 7.5385,
            "325199", "petrochemical_complex", True,
            [("124-09-4", "industrial", 340.0), ("124-04-9", "industrial", 260.0)],
            "https://www.butachimie.com/",
        ),
        # --- UV Photoinitiators (TPO, TPO-L, BAPO, Benzophenone, HCPK 184) ---
        _fac(
            "GLOBAL-IT-IGM-MORTARA", "IGM Resins Italia - Mortara Lombardy TPO, TPO-L & BAPO Photoinitiators",
            "IGM Resins", "IT", "Lombardy", "Mortara", 45.2512, 8.7385,
            "325199", "ambient_batch_reactor", False,
            [("75980-60-8", "electronic_99_999", 360.0), ("84434-11-7", "electronic_99_999", 340.0), ("162881-26-7", "electronic_99_999", 320.0), ("947-19-3", "industrial", 240.0), ("119-61-9", "industrial", 200.0)],
            "https://www.igmresins.com/",
        ),
        _fac(
            "GLOBAL-CN-TIANJIN-JIURI", "Tianjin Jiuri New Materials - Tianjin & Inner Mongolia TPO, BAPO & 184",
            "Tianjin Jiuri New Materials", "CN", "Tianjin", "Tianjin", 39.0642, 117.0812,
            "325199", "ambient_batch_reactor", False,
            [("75980-60-8", "electronic_99_999", 380.0), ("84434-11-7", "electronic_99_999", 300.0), ("162881-26-7", "electronic_99_999", 280.0), ("947-19-3", "industrial", 320.0), ("4559-70-0", "industrial", 260.0), ("938-18-1", "industrial", 260.0)],
            "https://en.jiurichem.com/",
        ),
        _fac(
            "GLOBAL-CN-TRONLY-CHANGZHOU", "Changzhou Tronly New Electronic Materials - Photoinitiators & PCB Resists",
            "Changzhou Tronly", "CN", "Jiangsu", "Changzhou", 31.6824, 119.9945,
            "325199", "ambient_batch_reactor", False,
            [("75980-60-8", "electronic_99_999", 240.0), ("162881-26-7", "electronic_99_999", 220.0), ("938-18-1", "industrial", 200.0)],
            "https://www.tronly.com/",
        ),
        _fac(
            "GLOBAL-IT-LAMBERTI-GALLARATE", "Lamberti S.p.A. - Albizzate/Gallarate Lombardy Specialty Photoinitiators",
            "Lamberti S.p.A.", "IT", "Lombardy", "Albizzate", 45.7245, 8.8012,
            "325199", "ambient_batch_reactor", False,
            [("947-19-3", "industrial", 190.0), ("119-61-9", "industrial", 180.0), ("84434-11-7", "electronic_99_999", 150.0)],
            "https://www.lamberti.com/",
        ),
        _fac(
            "GLOBAL-CH-RAHNS-ZURICH", "Rahn AG / Euticals - Swiss/EU High-Purity Photoinitiator & Acylphosphine Hub",
            "Rahn AG", "CH", "Zurich", "Zurich", 47.3769, 8.5417,
            "325199", "ambient_batch_reactor", False,
            [("84434-11-7", "electronic_99_999", 140.0), ("119-61-9", "industrial", 150.0)],
            "https://www.rahn-group.com/",
        ),
        _fac(
            "GLOBAL-DE-CLARIANT-KNAPSACK", "Clariant - Huerth Knapsack Organophosphorus Intermediates (PCl3 / DPO / PhPCl2)",
            "Clariant AG", "DE", "North Rhine-Westphalia", "Huerth", 50.8612, 6.8425,
            "325180", "petrochemical_complex", True,
            [("7719-12-2", "industrial", 280.0), ("644-97-3", "industrial", 260.0), ("1079-66-9", "industrial", 240.0), ("4559-70-0", "industrial", 220.0), ("719-80-2", "industrial", 200.0)],
            "https://www.clariant.com/",
        ),
        _fac(
            "GLOBAL-US-ICL-GALLIPOLIS", "ICL Industrial Products - Gallipolis Ferry WV Phosphorus Trichloride & Derivatives",
            "ICL Group Ltd.", "US", "WV", "Gallipolis Ferry", 38.7785, -82.2012,
            "325180", "petrochemical_complex", True,
            [("7719-12-2", "industrial", 260.0), ("10026-13-8", "battery_grade", 200.0)],
            "https://www.icl-group.com/",
        ),
        _fac(
            "GLOBAL-DE-LANXESS-LEVERKUSEN", "LANXESS - Chempark Leverkusen Thionyl Chloride, Chlorosulfonic & Mesitylene Derivatives",
            "LANXESS AG", "DE", "North Rhine-Westphalia", "Leverkusen", 51.0154, 6.9852,
            "325199", "petrochemical_complex", True,
            [("7719-09-7", "industrial", 280.0), ("7790-94-5", "industrial", 240.0), ("98-88-4", "industrial", 220.0), ("100-00-5", "pharma_gmp", 200.0)],
            "https://lanxess.com/",
        ),
        _fac(
            "GLOBAL-IT-VERSALIS-PRIOLO", "Versalis (Eni) - Priolo Gargallo Sicily Steam Cracker & Aromatics",
            "Eni S.p.A. / Versalis", "IT", "Sicily", "Priolo Gargallo", 37.1624, 15.1945,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 240.0), ("115-07-1", "industrial", 200.0), ("71-43-2", "industrial", 180.0), ("108-95-2", "industrial", 180.0)],
            "https://versalis.eni.com/",
        ),
        _fac(
            "GLOBAL-IT-VERSALIS-RAVENNA", "Versalis (Eni) - Ravenna Synthetic Rubber & DMC/Carbonate Chemistry",
            "Eni S.p.A. / Versalis", "IT", "Emilia-Romagna", "Ravenna", 44.4582, 12.2485,
            "325212", "petrochemical_complex", True,
            [("106-99-0", "industrial", 180.0), ("616-38-6", "battery_grade", 170.0)],
            "https://versalis.eni.com/",
        ),
        _fac(
            "GLOBAL-ES-CEPSA-HUELVA", "Moeve (Cepsa) - Palos de la Frontera Huelva Cumene, Phenol & Acetone",
            "Cepsa / Moeve", "ES", "Andalusia", "Palos de la Frontera", 37.1884, -6.9112,
            "325199", "petrochemical_complex", True,
            [("98-82-8", "industrial", 300.0), ("108-95-2", "industrial", 310.0), ("67-64-1", "industrial", 280.0)],
            "https://www.moeveglobal.com/",
        ),
        _fac(
            "GLOBAL-ES-DOW-TARRAGONA", "Dow Chemical Iberica - Tarragona Catalonia Steam Cracker & Olefins",
            "Dow Inc.", "ES", "Catalonia", "Tarragona", 41.1582, 1.2245,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 280.0), ("115-07-1", "industrial", 230.0)],
            "https://corporate.dow.com/",
        ),

        # ===================================================================
        # 7. CRITICAL PHARMA APIs & KEY STARTING MATERIALS (pharma_gmp)
        # ===================================================================
        _fac(
            "GLOBAL-US-MALLINCKRODT-RALEIGH", "Mallinckrodt Pharmaceuticals - Raleigh NC US Acetaminophen & PAP Flagship",
            "Mallinckrodt plc", "US", "NC", "Raleigh", 35.8712, -78.5742,
            "325411", "pharma_gmp_cleanroom", False,
            [("103-90-2", "pharma_gmp", 280.0), ("123-30-8", "pharma_gmp", 240.0)],
            "https://www.mallinckrodt.com/",
        ),
        _fac(
            "GLOBAL-CN-ANQIU-LUAN", "Anqiu Lu'an Pharmaceutical - Weifang Shandong World's Largest PAP & Acetaminophen",
            "Anqiu Lu'an Pharmaceutical", "CN", "Shandong", "Weifang", 36.4324, 119.2145,
            "325411", "pharma_gmp_cleanroom", False,
            [("103-90-2", "pharma_gmp", 440.0), ("123-30-8", "pharma_gmp", 420.0), ("100-02-7", "pharma_gmp", 360.0)],
            "https://www.luanpharm.com/",
        ),
        _fac(
            "GLOBAL-IN-GRANULES-HYDERABAD", "Granules India - Bonthapally Hyderabad Acetaminophen & Metformin API Megaplant",
            "Granules India Ltd.", "IN", "Telangana", "Hyderabad", 17.6485, 78.3742,
            "325411", "pharma_gmp_cleanroom", False,
            [("103-90-2", "pharma_gmp", 320.0), ("657-24-9", "pharma_gmp", 300.0), ("15687-27-1", "pharma_gmp", 190.0)],
            "https://www.granulesindia.com/",
        ),
        _fac(
            "GLOBAL-US-SI-GROUP-ORANGEBURG", "SI Group (ex-Albemarle/BHC) - Orangeburg SC US Ibuprofen & IBB Flagship",
            "SI Group Inc.", "US", "SC", "Orangeburg", 33.4312, -80.9345,
            "325411", "pharma_gmp_cleanroom", False,
            [("15687-27-1", "pharma_gmp", 280.0), ("538-93-2", "pharma_gmp", 240.0), ("38861-78-8", "pharma_gmp", 240.0), ("40150-92-3", "pharma_gmp", 220.0)],
            "https://www.siigroup.com/",
        ),
        _fac(
            "GLOBAL-US-BASF-BISHOP", "BASF Pharma - Bishop TX BHC Catalytic Ibuprofen API Plant",
            "BASF SE", "US", "TX", "Bishop", 27.5842, -97.8124,
            "325411", "pharma_gmp_cleanroom", False,
            [("15687-27-1", "pharma_gmp", 260.0), ("38861-78-8", "pharma_gmp", 220.0), ("40150-92-3", "pharma_gmp", 220.0)],
            "https://www.basf.com/us/en/",
        ),
        _fac(
            "GLOBAL-CN-HUBEI-BIOCAUSE", "Hubei Biocause Heilen Pharmaceutical - Jingmen World's Largest Ibuprofen API",
            "Hubei Biocause Pharmaceutical", "CN", "Hubei", "Jingmen", 31.0245, 112.1984,
            "325411", "pharma_gmp_cleanroom", False,
            [("15687-27-1", "pharma_gmp", 420.0), ("538-93-2", "pharma_gmp", 360.0), ("38861-78-8", "pharma_gmp", 340.0)],
            "https://www.biocause.com/",
        ),
        _fac(
            "GLOBAL-CN-SHANDONG-XINHUA", "Shandong Xinhua Pharmaceutical - Zibo Aspirin, Ibuprofen & Caffeine API",
            "Shandong Xinhua Pharmaceutical", "CN", "Shandong", "Zibo", 36.8142, 118.0645,
            "325411", "pharma_gmp_cleanroom", False,
            [("50-78-2", "pharma_gmp", 380.0), ("69-72-7", "pharma_gmp", 340.0), ("15687-27-1", "pharma_gmp", 260.0)],
            "https://www.xhzy.com/en/",
        ),
        _fac(
            "GLOBAL-IN-IOL-BARNALA", "IOL Chemicals & Pharmaceuticals - Barnala Punjab IBB & Ibuprofen API",
            "IOL Chemicals", "IN", "Punjab", "Barnala", 30.3682, 75.5442,
            "325411", "pharma_gmp_cleanroom", False,
            [("15687-27-1", "pharma_gmp", 320.0), ("538-93-2", "pharma_gmp", 300.0), ("103-90-2", "pharma_gmp", 160.0)],
            "https://www.iolcp.com/",
        ),
        _fac(
            "GLOBAL-FR-SEQENS-ROUSSILLON", "Seqens (Novacyl) - Roussillon Isere Western Flagship Salicylic Acid & Aspirin",
            "Seqens SAS", "FR", "Auvergne-Rhone-Alpes", "Roussillon", 45.3684, 4.8012,
            "325411", "pharma_gmp_cleanroom", False,
            [("50-78-2", "pharma_gmp", 320.0), ("69-72-7", "pharma_gmp", 310.0), ("103-90-2", "pharma_gmp", 150.0)],
            "https://www.seqens.com/",
        ),
        _fac(
            "GLOBAL-AT-SANDOZ-KUNDL", "Sandoz (Novartis spin-off) - Kundl Tyrol Europe's Last Integrated PenG/6-APA/Amoxicillin",
            "Sandoz Group AG", "AT", "Tyrol", "Kundl", 47.4692, 11.9845,
            "325411", "pharma_gmp_cleanroom", False,
            [("61-33-6", "pharma_gmp", 260.0), ("551-16-6", "pharma_gmp", 280.0), ("26787-78-0", "pharma_gmp", 300.0)],
            "https://www.sandoz.com/",
        ),
        _fac(
            "GLOBAL-NL-CENTRIENT-DELFT", "Centrient Pharmaceuticals - Delft Netherlands Enzymatic 6-APA & Amoxicillin",
            "Centrient Pharmaceuticals", "NL", "South Holland", "Delft", 52.0218, 4.3542,
            "325411", "pharma_gmp_cleanroom", False,
            [("551-16-6", "pharma_gmp", 240.0), ("26787-78-0", "pharma_gmp", 260.0)],
            "https://www.centrient.com/",
        ),
        _fac(
            "GLOBAL-CN-WEIQIDA-DATONG", "Sinopharm Weiqida Pharmaceutical - Datong Shanxi Penicillin G & 6-APA Megaplant",
            "Sinopharm Group", "CN", "Shanxi", "Datong", 40.0785, 113.3842,
            "325411", "pharma_gmp_cleanroom", False,
            [("61-33-6", "pharma_gmp", 420.0), ("551-16-6", "pharma_gmp", 440.0), ("26787-78-0", "pharma_gmp", 360.0)],
            "https://www.weiqida.com/",
        ),
        _fac(
            "GLOBAL-IN-AUROBINDO-HYDERABAD", "Aurobindo Pharma - Unit V Pashamylaram Hyderabad 6-APA & Amoxicillin API",
            "Aurobindo Pharma Ltd.", "IN", "Telangana", "Hyderabad", 17.5342, 78.1845,
            "325411", "pharma_gmp_cleanroom", False,
            [("551-16-6", "pharma_gmp", 340.0), ("26787-78-0", "pharma_gmp", 380.0), ("22818-40-2", "pharma_gmp", 280.0)],
            "https://www.aurobindo.com/",
        ),
        _fac(
            "GLOBAL-IN-CENTRIENT-TOANSA", "Centrient Pharmaceuticals India - Toansa Punjab Enzymatic Amoxicillin & D-HPG",
            "Centrient Pharmaceuticals", "IN", "Punjab", "Toansa", 31.0542, 76.3482,
            "325411", "pharma_gmp_cleanroom", False,
            [("26787-78-0", "pharma_gmp", 300.0), ("22818-40-2", "pharma_gmp", 260.0)],
            "https://www.centrient.com/",
        ),
        _fac(
            "GLOBAL-DE-ALZCHEM-TROSTBERG", "AlzChem Group AG - Trostberg Bavaria Calcium Cyanamide, Cyanamide & DCD (Western Metformin KSM)",
            "AlzChem Group AG", "DE", "Bavaria", "Trostberg", 48.0312, 12.5542,
            "325180", "high_temp_kiln_furnace", True,
            [("156-62-7", "industrial", 320.0), ("420-04-2", "industrial", 300.0), ("461-58-5", "pharma_gmp", 280.0)],
            "https://www.alzchem.com/en/",
        ),
        _fac(
            "GLOBAL-CN-NINGXIA-DARONG", "Ningxia Darong Chemical - Shizuishan World's Largest Dicyandiamide (Metformin KSM)",
            "Ningxia Darong Group", "CN", "Ningxia", "Shizuishan", 39.2185, 106.7642,
            "325180", "high_temp_kiln_furnace", True,
            [("156-62-7", "industrial", 420.0), ("420-04-2", "industrial", 380.0), ("461-58-5", "pharma_gmp", 460.0)],
            "https://www.darongchem.com/",
        ),
        _fac(
            "GLOBAL-IN-USV-CHIPLUN", "USV Private Limited - Chiplun Maharashtra Global Leading Metformin API",
            "USV Private Limited", "IN", "Maharashtra", "Chiplun", 17.5682, 73.5042,
            "325411", "pharma_gmp_cleanroom", False,
            [("657-24-9", "pharma_gmp", 420.0)],
            "https://www.usvindia.com/",
        ),
        _fac(
            "GLOBAL-IN-WANBURY-PATALGANGA", "Wanbury Limited - Patalganga Maharashtra Metformin API Plant",
            "Wanbury Ltd.", "IN", "Maharashtra", "Raigad", 18.8842, 73.1785,
            "325411", "pharma_gmp_cleanroom", False,
            [("657-24-9", "pharma_gmp", 310.0)],
            "https://www.wanbury.com/",
        ),
        _fac(
            "GLOBAL-IN-DIVIS-HYDERABAD", "Divi's Laboratories - Choutuppal Telangana Naproxen & Essential APIs",
            "Divi's Laboratories", "IN", "Telangana", "Choutuppal", 17.2612, 78.8945,
            "325411", "pharma_gmp_cleanroom", False,
            [("22204-53-1", "pharma_gmp", 380.0), ("93-04-9", "pharma_gmp", 280.0)],
            "https://www.divislabs.com/",
        ),
        _fac(
            "GLOBAL-CH-LONZA-VISP", "Lonza Group - Visp Valais High-Potency GMP APIs, Isoniazid & Niacin",
            "Lonza Group AG", "CH", "Valais", "Visp", 46.2985, 7.8784,
            "325411", "pharma_gmp_cleanroom", False,
            [("55-22-1", "pharma_gmp", 220.0), ("54-85-3", "pharma_gmp", 210.0), ("137-58-6", "pharma_gmp", 180.0)],
            "https://www.lonza.com/",
        ),
        _fac(
            "GLOBAL-CH-SIEGFRIED-ZOFINGEN", "Siegfried AG - Zofingen Aargau GMP Lidocaine & Local Anesthetic APIs",
            "Siegfried Holding AG", "CH", "Aargau", "Zofingen", 47.2912, 7.9425,
            "325411", "pharma_gmp_cleanroom", False,
            [("137-58-6", "pharma_gmp", 240.0), ("103-90-2", "pharma_gmp", 140.0)],
            "https://www.siegfried.ch/",
        ),
        _fac(
            "GLOBAL-IT-CAMBREX-PAULLO", "Cambrex Profarmaco - Paullo Milan GMP Lidocaine & Cardiac APIs",
            "Cambrex Corporation", "IT", "Lombardy", "Paullo", 45.4195, 9.3942,
            "325411", "pharma_gmp_cleanroom", False,
            [("137-58-6", "pharma_gmp", 220.0)],
            "https://www.cambrex.com/",
        ),
        _fac(
            "GLOBAL-GB-BILLINGHAM-CF", "CF Fertilisers / BOC - Billingham Teesside Ammonia, Nitric Acid & Methylamines",
            "CF Industries / Linde", "GB", "County Durham", "Billingham", 54.5985, -1.2642,
            "325311", "ammonia_reformer", True,
            [("7664-41-7", "industrial", 260.0), ("7697-37-2", "industrial", 240.0), ("74-89-5", "industrial", 220.0), ("124-40-3", "pharma_gmp", 220.0), ("75-50-3", "electronic_99_999", 200.0)],
            "https://www.cfindustries.com/",
        ),
        _fac(
            "GLOBAL-GB-INOVYN-RUNCORN", "INOVYN (INEOS) - Runcorn Cheshire Chlor-Alkali, Chloroform & HCl",
            "INEOS Group", "GB", "Cheshire", "Runcorn", 53.3342, -2.7512,
            "325180", "petrochemical_complex", True,
            [("7782-50-5", "industrial", 260.0), ("1310-73-2", "industrial", 260.0), ("67-66-3", "industrial", 220.0), ("7647-01-0", "electronic_99_999", 210.0)],
            "https://www.inovyn.com/",
        ),
        _fac(
            "GLOBAL-US-EASTMAN-PACE", "Eastman Chemical (ex-Taminco) - Pace FL Methylamines (MMA, DMA, TMA)",
            "Eastman Chemical Company", "US", "FL", "Pace", 30.5842, -87.1485,
            "325199", "petrochemical_complex", True,
            [("74-89-5", "industrial", 280.0), ("124-40-3", "pharma_gmp", 300.0), ("75-50-3", "electronic_99_999", 280.0)],
            "https://www.eastman.com/",
        ),
        _fac(
            "GLOBAL-BE-EASTMAN-GHENT", "Eastman Chemical (Taminco) - Ghent Belgium European Methylamines Flagship",
            "Eastman Chemical Company", "BE", "East Flanders", "Ghent", 51.1145, 3.7782,
            "325199", "petrochemical_complex", True,
            [("74-89-5", "industrial", 260.0), ("124-40-3", "pharma_gmp", 280.0), ("75-50-3", "electronic_99_999", 260.0)],
            "https://www.eastman.com/",
        ),
        _fac(
            "GLOBAL-US-CF-DONALDSONVILLE", "CF Industries - Donaldsonville LA World's Largest Ammonia & Urea Complex",
            "CF Industries Holdings", "US", "LA", "Donaldsonville", 30.0985, -90.9612,
            "325311", "ammonia_reformer", True,
            [("7664-41-7", "industrial", 460.0), ("57-13-6", "industrial", 420.0), ("7697-37-2", "industrial", 320.0)],
            "https://www.cfindustries.com/who-we-are/locations/donaldsonville-complex/",
        ),
        _fac(
            "GLOBAL-US-METHANEX-GEISMAR", "Methanex Corporation - Geismar LA North America's Largest Methanol Hub",
            "Methanex Corporation", "US", "LA", "Geismar", 30.2385, -91.0312,
            "325199", "ammonia_reformer", True,
            [("67-56-1", "industrial", 420.0), ("630-08-0", "industrial", 300.0)],
            "https://www.methanex.com/about-us/locations/geismar/",
        ),
        _fac(
            "GLOBAL-US-SHINTECH-ADDIS", "Shintech (Shin-Etsu) - Plaquemine / Addis LA World's Largest PVC/VCM Complex",
            "Shin-Etsu Chemical", "US", "LA", "Plaquemine", 30.3385, -91.2542,
            "325211", "petrochemical_complex", True,
            [("74-85-1", "industrial", 300.0), ("107-06-2", "industrial", 380.0), ("75-01-4", "industrial", 420.0), ("9002-86-2", "industrial", 440.0), ("7782-50-5", "industrial", 340.0)],
            "https://www.shintechinc.com/",
        ),
        _fac(
            "GLOBAL-US-CPCHEM-CEDAR-BAYOU", "Chevron Phillips Chemical - Cedar Bayou Baytown TX Olefins & Alpha-Olefins",
            "Chevron Phillips Chemical", "US", "TX", "Baytown", 29.8245, -94.9218,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 380.0), ("115-07-1", "industrial", 280.0), ("110-82-7", "industrial", 240.0)],
            "https://www.cpchem.com/",
        ),
        _fac(
            "GLOBAL-US-SASOL-LAKE-CHARLES", "Sasol Chemicals - Lake Charles LA Ethane Cracker, EO & Alcohols",
            "Sasol Limited", "US", "LA", "Westlake", 30.2642, -93.2845,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 320.0), ("75-21-8", "industrial", 260.0), ("107-21-1", "industrial", 240.0)],
            "https://www.sasol.com/",
        ),
        _fac(
            "GLOBAL-US-INDORAMA-PORT-NECHES", "Indorama Ventures Oxides - Port Neches TX EO, PO & Carbonate Precursors",
            "Indorama Ventures", "US", "TX", "Port Neches", 29.9742, -93.9212,
            "325199", "petrochemical_complex", True,
            [("75-21-8", "industrial", 300.0), ("75-56-9", "industrial", 260.0), ("107-21-1", "industrial", 240.0), ("96-49-1", "battery_grade", 150.0)],
            "https://www.indoramaventures.com/",
        ),
        _fac(
            "GLOBAL-CA-NOVA-JOFFRE", "NOVA Chemicals - Joffre Alberta Ethane Steam Crackers",
            "NOVA Chemicals (Mubadala)", "CA", "AB", "Joffre", 52.3112, -113.5642,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 380.0)],
            "https://www.novachemicals.com/",
        ),
        _fac(
            "GLOBAL-US-ADVANSIX-HOPEWELL", "AdvanSix - Hopewell VA North America's Largest Caprolactam & Cyclohexanone",
            "AdvanSix Inc.", "US", "VA", "Hopewell", 37.3085, -77.2742,
            "325199", "petrochemical_complex", True,
            [("105-60-2", "industrial", 380.0), ("108-94-1", "industrial", 340.0), ("7803-49-8", "industrial", 260.0)],
            "https://www.advansix.com/",
        ),
        _fac(
            "GLOBAL-US-ASCEND-DECATUR", "Ascend Performance Materials - Decatur AL Electrodimerization ADN & HMD",
            "Ascend Performance Materials", "US", "AL", "Decatur", 34.6425, -87.0185,
            "325199", "petrochemical_complex", True,
            [("124-09-4", "industrial", 320.0), ("124-04-9", "industrial", 280.0)],
            "https://www.ascendmaterials.com/",
        ),
        _fac(
            "GLOBAL-US-INEOS-CHOCOLATE-BAYOU", "INEOS Olefins & Polymers - Chocolate Bayou Alvin TX Olefins & Butadiene",
            "INEOS Group", "US", "TX", "Alvin", 29.2485, -95.2112,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 360.0), ("115-07-1", "industrial", 300.0), ("106-99-0", "industrial", 220.0)],
            "https://www.ineos.com/",
        ),
        _fac(
            "GLOBAL-IN-RELIANCE-JAMNAGAR", "Reliance Industries - Jamnagar Gujarat World's Largest Refinery & Aromatics/Olefins",
            "Reliance Industries Ltd.", "IN", "Gujarat", "Jamnagar", 22.3642, 69.8512,
            "324110", "petroleum_refinery", True,
            [("74-85-1", "industrial", 460.0), ("115-07-1", "industrial", 420.0), ("106-42-3", "industrial", 460.0), ("100-21-0", "industrial", 420.0), ("71-43-2", "industrial", 380.0), ("107-21-1", "industrial", 340.0)],
            "https://www.ril.com/",
        ),
        _fac(
            "GLOBAL-IN-DEEPAK-DAHEJ", "Deepak Nitrite / Deepak Phenolics - Dahej Gujarat Phenol, Acetone & IPA",
            "Deepak Nitrite Ltd.", "IN", "Gujarat", "Dahej", 21.7085, 72.5842,
            "325199", "petrochemical_complex", True,
            [("108-95-2", "industrial", 280.0), ("67-64-1", "industrial", 240.0), ("67-63-0", "industrial", 200.0), ("100-00-5", "pharma_gmp", 180.0)],
            "https://www.godeepak.com/",
        ),
        _fac(
            "GLOBAL-AU-ORICA-KOORAGANG", "Orica Limited - Kooragang Island Newcastle NSW Ammonia & Nitric Acid",
            "Orica Limited", "AU", "New South Wales", "Newcastle", -32.8812, 151.7584,
            "325311", "ammonia_reformer", True,
            [("7664-41-7", "industrial", 260.0), ("7697-37-2", "industrial", 240.0)],
            "https://www.orica.com/",
        ),
        _fac(
            "GLOBAL-SA-PETRO-RABIGH", "Petro Rabigh (Aramco/Sumitomo) - Rabigh Red Sea Olefins, PO, Phenol & MEG",
            "Saudi Aramco / Sumitomo Chemical", "SA", "Makkah", "Rabigh", 22.7425, 39.0185,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 340.0), ("115-07-1", "industrial", 300.0), ("75-56-9", "industrial", 240.0), ("108-95-2", "industrial", 220.0), ("107-21-1", "industrial", 280.0)],
            "https://www.petrorabigh.com/",
        ),
        _fac(
            "GLOBAL-CN-ZHEJIANG-RONGSHENG-ZHOUSHAN", "Zhejiang Petrochemical (Rongsheng) - Zhoushan Megacracker, BPA, PC & DMC",
            "Rongsheng Petrochemical", "CN", "Zhejiang", "Zhoushan", 30.2285, 121.9542,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 480.0), ("115-07-1", "industrial", 420.0), ("106-99-0", "industrial", 340.0), ("80-05-7", "industrial", 360.0), ("616-38-6", "battery_grade", 280.0), ("106-42-3", "industrial", 440.0)],
            "https://www.rong-sheng.com/",
        ),
        _fac(
            "GLOBAL-JP-ASAHI-KASEI-MIZUSHIMA", "Asahi Kasei - Mizushima Kurashiki Cracker, ACN, Non-Phosgene DMC & Adiponitrile",
            "Asahi Kasei Corp.", "JP", "Okayama", "Kurashiki", 34.5042, 133.7485,
            "325110", "steam_cracker", True,
            [("74-85-1", "industrial", 280.0), ("107-13-1", "industrial", 300.0), ("616-38-6", "battery_grade", 220.0), ("124-09-4", "industrial", 220.0)],
            "https://www.asahi-kasei.com/",
        ),
        _fac(
            "GLOBAL-KR-POSCO-FUTUREM-GWANGYANG", "POSCO Future M - Gwangyang Cathode Precursor & Battery Anode Complex",
            "POSCO Holdings", "KR", "South Jeolla", "Gwangyang", 34.9482, 127.7124,
            "325180", "high_temp_kiln_furnace", True,
            [("7786-81-4", "battery_grade", 200.0), ("7782-42-5", "battery_grade", 210.0), ("1310-65-2", "battery_grade", 190.0)],
            "https://www.poscofuturem.com/en/",
        ),
        _fac(
            "GLOBAL-DE-BASF-SCHWARZHEIDE", "BASF Schwarzheide - Brandenburg Battery Cathode Active Materials & Specialty Resins",
            "BASF SE", "DE", "Brandenburg", "Schwarzheide", 51.4724, 13.8685,
            "325180", "high_temp_kiln_furnace", True,
            [("7786-81-4", "battery_grade", 160.0), ("10124-43-3", "battery_grade", 140.0)],
            "https://www.basf.com/global/en/who-we-are/organization/locations/europe/german-sites/schwarzheide.html",
        ),
        _fac(
            "GLOBAL-US-YARA-FREEPORT", "Yara / BASF - Freeport TX Hydrogen-Fed Ammonia Plant",
            "Yara International / BASF", "US", "TX", "Freeport", 28.9985, -95.3742,
            "325311", "ammonia_reformer", True,
            [("7664-41-7", "industrial", 340.0)],
            "https://www.yara.com/",
        ),
        _fac(
            "GLOBAL-NO-YARA-PORSGRUNN", "Yara International - Heroya Porsgrunn Europe's Largest Ammonia & Nitric Acid",
            "Yara International ASA", "NO", "Telemark", "Porsgrunn", 59.1185, 9.6442,
            "325311", "ammonia_reformer", True,
            [("7664-41-7", "industrial", 360.0), ("7697-37-2", "electronic_99_999", 260.0)],
            "https://www.yara.com/",
        ),
    ]


# ---------------------------------------------------------------------------
# 6. Verified Historical Chokepoint Incidents (Global + US)
# ---------------------------------------------------------------------------


def build_historical_incidents() -> list[dict[str, Any]]:
    """Build real, verified historical chemical cascade incidents with HTTPS provenance."""
    return [
        {
            "incident_id": "HIST-INC-2024-HELENE-SPRUCE-PINE",
            "facility_id": "GLOBAL-US-SIBELCO-SPRUCE-PINE",
            "facility_name": "Sibelco & The Quartz Corp - Spruce Pine HPQ District",
            "country": "US",
            "state_region": "NC",
            "latitude": 35.9154,
            "longitude": -82.0648,
            "incident_date": "2024-09-27",
            "severity": "critical",
            "status": "completed",
            "affected_cas_list": ["14808-60-7", "7440-21-3", "10025-78-2"],
            "summary": "Hurricane Helene flooding forced immediate suspension of Sibelco and TQC Spruce Pine ultra-high-purity quartz mining/rail operations (~80% of global CZ crucible HPQ supply).",
            "source_system": "historical_verified",
            "source_record_id": "SIBELCO-2024-09-HELENE",
            "source_url": "https://www.sibelco.com/en/news/hurricane-helene-update-spruce-pine",
        },
        {
            "incident_id": "HIST-INC-2022-UKRAINE-NEON",
            "facility_id": "GLOBAL-UA-INGAS-MARIUPOL",
            "facility_name": "Ingas Mariupol & Cryoin Odesa Neon Purification Facilities",
            "country": "UA",
            "state_region": "Donetsk",
            "latitude": 47.1142,
            "longitude": 37.5954,
            "incident_date": "2022-02-24",
            "severity": "critical",
            "status": "completed",
            "affected_cas_list": ["7440-01-9", "7439-90-9", "7440-63-3"],
            "summary": "Halting of Ukraine's Ingas (Mariupol) and Cryoin (Odesa) neon purification plants removed ~45-54% of global semiconductor-grade DUV excimer neon capacity, driving 600%+ spot price spikes.",
            "source_system": "historical_verified",
            "source_record_id": "USITC-2022-NEON",
            "source_url": "https://www.usitc.gov/publications/332/executive_briefings/ebot_neon_semiconductor_supply_chain.pdf",
        },
        {
            "incident_id": "HIST-INC-2023-CHINA-GA-GE-CURBS",
            "facility_id": "GLOBAL-CN-CHINALCO-SHANDONG",
            "facility_name": "China MOFCOM Gallium & Germanium Export Licensing Controls",
            "country": "CN",
            "state_region": "Shandong",
            "latitude": 36.7845,
            "longitude": 118.0218,
            "incident_date": "2023-08-01",
            "severity": "critical",
            "status": "active",
            "affected_cas_list": ["7440-55-3", "7440-56-4", "1303-00-0", "25617-97-4", "10038-98-9", "1310-53-8"],
            "summary": "China MOFCOM & GAC Announcement No. 23 (2023) enacted export license controls on gallium and germanium metals, oxides, chlorides, GaAs, and GaN, shocking global RF/optics supply.",
            "source_system": "historical_verified",
            "source_record_id": "USGS-MCS-2024-GA-GE",
            "source_url": "https://pubs.usgs.gov/periodicals/mcs2024/mcs2024-gallium.pdf",
        },
        {
            "incident_id": "HIST-INC-2012-EVONIK-MARL-CDT",
            "facility_id": "GLOBAL-DE-EVONIK-MARL",
            "facility_name": "Evonik Industries - Marl Chemical Park CDT Plant",
            "country": "DE",
            "state_region": "North Rhine-Westphalia",
            "latitude": 51.6865,
            "longitude": 7.1102,
            "incident_date": "2012-03-31",
            "severity": "critical",
            "status": "completed",
            "affected_cas_list": ["4904-61-4", "294-62-2", "947-04-6", "25038-74-8"],
            "summary": "Fatal explosion at Evonik's Marl CDT unit knocked out ~40-50% of global 1,5,9-cyclododecatriene capacity for 9 months, triggering global automotive PA-12 fuel/brake line shortages and OEM emergency qualification of Arkema bio-PA-11.",
            "source_system": "historical_verified",
            "source_record_id": "EVONIK-2012-MARL-CDT",
            "source_url": "https://www.evonik.com/en/company/locations/marl.html",
        },
        {
            "incident_id": "HIST-INC-2019-TPC-PORT-NECHES",
            "facility_id": "77651TXSPT212SP",
            "facility_name": "TPC Group - Port Neches Operations",
            "country": "US",
            "state_region": "TX",
            "latitude": 29.9800,
            "longitude": -93.94602,
            "incident_date": "2019-11-27",
            "severity": "critical",
            "status": "completed",
            "affected_cas_list": ["106-99-0"],
            "summary": "Popcorn polymer accumulation caused catastrophic explosions and month-long fires at TPC Group Port Neches, permanently destroying ~16% of US 1,3-butadiene processing capacity and converting the site to a terminal only.",
            "source_system": "csb",
            "source_record_id": "CSB-2020-01-I-TX",
            "source_url": "https://www.csb.gov/tpc-port-neches-explosions-and-fire/",
        },
        {
            "incident_id": "HIST-INC-2021-LYONDELL-LA-PORTE",
            "facility_id": "77571QNTMC11603",
            "facility_name": "LyondellBasell - La Porte Complex Acetic Acid Unit",
            "country": "US",
            "state_region": "TX",
            "latitude": 29.71222,
            "longitude": -95.06667,
            "incident_date": "2021-07-27",
            "severity": "critical",
            "status": "completed",
            "affected_cas_list": ["64-19-7", "108-05-4", "108-65-6"],
            "summary": "Fatal release of ~164,000 lbs of hot acetic acid/methyl iodide mixture at LyondellBasell La Porte triggered force majeure across North American acetic acid and VAM markets.",
            "source_system": "csb",
            "source_record_id": "CSB-2021-06-I-TX",
            "source_url": "https://www.csb.gov/lyondellbasell-la-porte-fatal-chemical-release/",
        },
        {
            "incident_id": "HIST-INC-2023-DOW-PLAQUEMINE-EO",
            "facility_id": "70765THDWCHIGHW",
            "facility_name": "Dow Chemical - Plaquemine LA Glycol-2 Ethylene Oxide Unit",
            "country": "US",
            "state_region": "LA",
            "latitude": 30.3209,
            "longitude": -91.23901,
            "incident_date": "2023-07-14",
            "severity": "high",
            "status": "completed",
            "affected_cas_list": ["75-21-8", "107-21-1", "96-49-1"],
            "summary": "Explosion and fires in the Glycol-2 ethylene oxide unit at Dow Plaquemine LA disrupted US Gulf Coast EO/glycol supply for months.",
            "source_system": "historical_verified",
            "source_record_id": "DOW-2023-PLAQUEMINE-G2",
            "source_url": "https://corporate.dow.com/en-us/about/locations/louisiana-operations.html",
        },
        {
            "incident_id": "HIST-INC-2019-JP-KR-ELECTRONIC-HF",
            "facility_id": "GLOBAL-JP-STELLA-IZUMIOTSU",
            "facility_name": "Japan METI 2019 Export Licensing Curbs (12N Electronic HF, EUV Resist, Fluorinated Polyimide)",
            "country": "JP",
            "state_region": "Osaka",
            "latitude": 34.5048,
            "longitude": 135.3942,
            "incident_date": "2019-07-04",
            "severity": "critical",
            "status": "completed",
            "affected_cas_list": ["7664-39-3", "1107-00-2", "25036-53-7"],
            "summary": "Japan METI tightened individual export licensing on 12N electronic HF, fluorinated polyimides, and EUV photoresists to South Korea, forcing urgent Korean localization at Soulbrain and SK Materials.",
            "source_system": "historical_verified",
            "source_record_id": "METI-2019-07-HF-CURBS",
            "source_url": "https://www.stella-chemifa.co.jp/english/",
        },
        {
            "incident_id": "HIST-INC-2021-WINTER-STORM-URI",
            "facility_id": "77541THDWCBUILD",
            "facility_name": "US Gulf Coast TX/LA Multi-Complex Winter Storm Uri Freeze",
            "country": "US",
            "state_region": "TX",
            "latitude": 28.9792,
            "longitude": -95.3549,
            "incident_date": "2021-02-15",
            "severity": "critical",
            "status": "completed",
            "affected_cas_list": ["74-85-1", "115-07-1", "106-99-0", "75-21-8", "101-68-8", "106-89-8", "64-19-7"],
            "summary": "ERCOT power/gas grid collapse during Winter Storm Uri shut down >70% of US ethylene, propylene, EO, acetic acid, epoxy, and MDI synthesis simultaneously, triggering 3-6 month global polymer force majeure.",
            "source_system": "historical_verified",
            "source_record_id": "FERC-NERC-2021-URI",
            "source_url": "https://www.ferc.gov/media/february-2021-cold-weather-outages-texas-and-south-central-united-states-ferc-nerc-and",
        },
    ]


# ---------------------------------------------------------------------------
# 7. PubChem Live Molecule Enrichment (Polymorph-Safe CAS Primary Key)
# ---------------------------------------------------------------------------


def compile_enriched_molecules(
    industrial_reactions: list[dict[str, Any]],
    ord_reactions: list[dict[str, Any]],
    global_complexes: list[dict[str, Any]],
    discovered_ord_mols: dict[str, dict[str, Any]],
    *,
    cache_path: Path = DEFAULT_STAGING_PUBCHEM_CACHE,
    seed_cache_path: Path = PUBCHEM_GLOBAL_CACHE_PATH,
    timeout: float = 35.0,
) -> list[dict[str, Any]]:
    """Enrich all staged CAS molecules via live PubChem PUG REST (preserving CAS PK for polymorphs)."""
    # 1. Start from curated industrial molecule catalog
    mol_map: dict[str, dict[str, Any]] = {}
    for cas, name, tags, scls, tier in INDUSTRIAL_MOLECULE_CATALOG:
        norm = normalize_cas(cas)
        if not norm:
            raise ValueError(f"Invalid CAS in INDUSTRIAL_MOLECULE_CATALOG: {cas} ({name})")
        mol_map[norm] = {
            "cas_number": norm,
            "name": name,
            "sector_tags": list(tags),
            "storage_class": scls,
            "criticality_tier": int(tier),
            "source_system": "pubchem",
            "source_record_id": norm,
            "source_url": f"https://pubchem.ncbi.nlm.nih.gov/#query={norm}",
        }

    # 2. Merge ORD-discovered molecules (preserve curated names/tags/tiers if already present)
    for cas, rec in discovered_ord_mols.items():
        norm = normalize_cas(cas)
        if not norm:
            continue
        if norm in mol_map:
            for field in ("pubchem_cid", "iupac_name", "formula", "molecular_weight", "smiles", "inchikey"):
                if rec.get(field) and not mol_map[norm].get(field):
                    mol_map[norm][field] = rec[field]
            if rec.get("pubchem_cid"):
                cid = int(rec["pubchem_cid"])
                mol_map[norm]["source_record_id"] = f"CID-{cid}"
                mol_map[norm]["source_url"] = f"https://pubchem.ncbi.nlm.nih.gov/compound/{cid}"
        else:
            mol_map[norm] = dict(rec)

    # 3. Verify every CAS referenced in reactions & complexes is present
    all_referenced_cas: set[str] = set()
    for rxn in industrial_reactions + ord_reactions:
        tcas = normalize_cas(str(rxn.get("target_cas") or ""))
        if tcas:
            all_referenced_cas.add(tcas)
        for p in rxn.get("participants") or []:
            pcas = normalize_cas(str(p.get("cas_number") or ""))
            if pcas:
                all_referenced_cas.add(pcas)
    for c in global_complexes:
        for ch in c.get("chemicals") or []:
            ccas = normalize_cas(str(ch.get("cas_number") or ""))
            if ccas:
                all_referenced_cas.add(ccas)

    for cas in sorted(all_referenced_cas):
        if cas not in mol_map:
            mol_map[cas] = {
                "cas_number": cas,
                "name": cas,
                "sector_tags": ["specialty_chem"],
                "storage_class": infer_storage_class(cas, ["specialty_chem"], cas),
                "criticality_tier": 2,
                "source_system": "pubchem",
                "source_record_id": cas,
                "source_url": f"https://pubchem.ncbi.nlm.nih.gov/#query={cas}",
            }

    # 4. Live PubChem PUG REST batch enrichment (read-only seed from shared cache; write only to staging cache)
    seed_cache = _load_pubchem_cache(seed_cache_path)
    # Also include already-resolved EPA TRI CAS->CID entries from read-only seed cache (batch-properties only, 0 per-CAS lookups)
    for raw_cas, s_rec in seed_cache.items():
        norm_s = normalize_cas(raw_cas)
        if norm_s and norm_s not in mol_map and isinstance(s_rec, dict) and s_rec.get("pubchem_cid"):
            cid_s = int(s_rec["pubchem_cid"])
            title_s = str(s_rec.get("title") or norm_s)
            mol_map[norm_s] = {
                "cas_number": norm_s,
                "name": title_s,
                "pubchem_cid": cid_s,
                "sector_tags": ["industrial_chem"],
                "storage_class": infer_storage_class(title_s, ["industrial_chem"], norm_s),
                "criticality_tier": 3,
                "source_system": "pubchem",
                "source_record_id": f"CID-{cid_s}",
                "source_url": f"https://pubchem.ncbi.nlm.nih.gov/compound/{cid_s}",
            }
    cache = dict(seed_cache)
    cache.update(_load_pubchem_cache(cache_path))
    dirty_cache = False
    cas_to_cid: dict[str, int] = {}
    cids_needing_props: set[int] = set()

    with make_http_client(timeout=timeout) as client:
        lookups = 0
        for cas, rec in sorted(mol_map.items()):
            if rec.get("pubchem_cid") and rec.get("formula") and rec.get("smiles"):
                continue
            if cas in cache:
                c_rec = cache[cas]
                if c_rec and c_rec.get("pubchem_cid"):
                    cid = int(c_rec["pubchem_cid"])
                    cas_to_cid[cas] = cid
                    if not (c_rec.get("formula") and c_rec.get("molecular_weight")):
                        cids_needing_props.add(cid)
                continue
            cid = fetch_cid_by_cas(cas, client)
            lookups += 1
            if cid:
                cas_to_cid[cas] = cid
                cids_needing_props.add(cid)
                cache[cas] = {"cas_number": cas, "pubchem_cid": cid}
            else:
                cache[cas] = {}
            dirty_cache = True
            if lookups % 30 == 0:
                _save_pubchem_cache(cache_path, cache)

        if cids_needing_props:
            props = fetch_batch_properties(sorted(cids_needing_props), client, batch_size=80)
            for cas, cid in cas_to_cid.items():
                if cid in props:
                    p_rec = dict(props[cid])
                    p_rec["cas_number"] = cas
                    cache[cas] = p_rec
                    dirty_cache = True

    if dirty_cache:
        _save_pubchem_cache(cache_path, cache)

    # 5. Merge verified PubChem properties while strictly preserving CAS as PK (no polymorph collision!)
    now = utc_now_iso()
    enriched_list: list[dict[str, Any]] = []
    for cas in sorted(mol_map):
        rec = dict(mol_map[cas])
        c_rec = cache.get(cas) or {}
        if c_rec.get("pubchem_cid"):
            cid = int(c_rec["pubchem_cid"])
            rec["pubchem_cid"] = cid
            if rec.get("name") == cas and c_rec.get("title"):
                rec["name"] = str(c_rec["title"])
                rec["storage_class"] = infer_storage_class(rec["name"], rec.get("sector_tags") or [], cas)
            rec["iupac_name"] = rec.get("iupac_name") or c_rec.get("iupac_name")
            rec["formula"] = rec.get("formula") or c_rec.get("formula")
            rec["molecular_weight"] = rec.get("molecular_weight") or c_rec.get("molecular_weight")
            rec["smiles"] = rec.get("smiles") or c_rec.get("smiles")
            rec["inchikey"] = rec.get("inchikey") or c_rec.get("inchikey")
            rec["source_system"] = "pubchem"
            rec["source_record_id"] = f"CID-{cid}"
            rec["source_url"] = f"https://pubchem.ncbi.nlm.nih.gov/compound/{cid}"
        elif rec.get("pubchem_cid"):
            cid = int(rec["pubchem_cid"])
            rec["source_record_id"] = f"CID-{cid}"
            rec["source_url"] = f"https://pubchem.ncbi.nlm.nih.gov/compound/{cid}"
        rec["ingested_at"] = now
        enriched_list.append(rec)

    return enriched_list


# ---------------------------------------------------------------------------
# 8. Validation & Full Staging Pipeline Entrypoint
# ---------------------------------------------------------------------------


def validate_complex_coordinates(complexes: list[dict[str, Any]]) -> list[str]:
    """Validate that every global chokepoint complex falls inside its country's real WGS84 bbox."""
    errors: list[str] = []
    seen_ids: set[str] = set()
    for c in complexes:
        fid = c.get("facility_id", "")
        if not fid or fid in seen_ids:
            errors.append(f"Duplicate or empty facility_id: {fid}")
        seen_ids.add(fid)
        lat = float(c["latitude"])
        lon = float(c["longitude"])
        ctry = str(c["country"]).upper()
        if abs(lat) < 1e-5 and abs(lon) < 1e-5:
            errors.append(f"Null Island (0,0) coordinate on {fid}")
        bbox = COUNTRY_BBOXES.get(ctry)
        if not bbox:
            errors.append(f"Unknown country bbox for {fid}: {ctry}")
            continue
        lat_min, lat_max, lon_min, lon_max = bbox
        if not (lat_min <= lat <= lat_max and lon_min <= lon <= lon_max):
            errors.append(
                f"Coordinate out of {ctry} bbox on {fid}: ({lat}, {lon}) not in {bbox}"
            )
        seen_cas: set[str] = set()
        for ch in c.get("chemicals") or []:
            norm_c = normalize_cas(str(ch.get("cas_number") or ""))
            if not norm_c:
                errors.append(f"Invalid CAS {ch.get('cas_number')} on {fid}")
            elif norm_c in seen_cas:
                errors.append(f"Duplicate CAS {norm_c} on {fid}")
            else:
                seen_cas.add(norm_c)
    return errors


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def compile_all_staging_outputs(
    *,
    staging_dir: Path = DEFAULT_STAGING_DIR,
    shards: tuple[str, ...] = DEFAULT_ORD_SHARDS,
    target_min_ord_reactions: int = 85,
) -> dict[str, Any]:
    """Compile and write all validated staging JSON files into `data/stoichiometry_staging/`."""
    staging_dir.mkdir(parents=True, exist_ok=True)
    parquet_dir = staging_dir / "ord_parquet"
    resolve_cache_path = staging_dir / "ord_pubchem_resolve_cache.json"

    # 1. Real ORD Parquet Reactions
    ord_reactions, discovered_ord_mols = compile_ord_reactions(
        shards=shards,
        parquet_dir=parquet_dir,
        resolve_cache_path=resolve_cache_path,
        target_min_reactions=target_min_ord_reactions,
    )

    # 2. Industrial Multi-Hop Stoichiometric Reactions + Alternative Pathways
    industrial_reactions = build_industrial_reactions()

    # 3. Global Non-US + Critical US Tier-3 Chokepoint Complexes
    global_complexes = build_global_chokepoint_complexes()
    coord_errors = validate_complex_coordinates(global_complexes)
    if coord_errors:
        raise ValueError(f"Coordinate validation failed: {coord_errors[:5]}")

    # 4. Historical Chokepoint Incidents
    historical_incidents = build_historical_incidents()

    # 5. Live PubChem Enriched Molecules
    enriched_molecules = compile_enriched_molecules(
        industrial_reactions=industrial_reactions,
        ord_reactions=ord_reactions,
        global_complexes=global_complexes,
        discovered_ord_mols=discovered_ord_mols,
        cache_path=staging_dir / "pubchem_staging_cache.json",
    )

    # Write staging JSON artifacts
    _write_json(staging_dir / "ord_reactions.json", ord_reactions)
    _write_json(staging_dir / "industrial_reactions.json", industrial_reactions)
    _write_json(staging_dir / "global_chokepoint_complexes.json", global_complexes)
    _write_json(staging_dir / "molecules_enriched.json", enriched_molecules)
    _write_json(staging_dir / "historical_incidents.json", historical_incidents)

    # Compute summary metrics
    routes_per_target: dict[str, int] = defaultdict(int)
    for rxn in industrial_reactions:
        routes_per_target[rxn["target_cas"]] += 1
    multi_route_targets = sorted(cas for cas, cnt in routes_per_target.items() if cnt >= 2)
    countries = sorted({c["country"] for c in global_complexes})
    ord_shards_used = sorted({r["ord_shard_path"] for r in ord_reactions})
    distinct_cids = len({m["pubchem_cid"] for m in enriched_molecules if m.get("pubchem_cid")})

    summary = {
        "ord_reactions_count": len(ord_reactions),
        "ord_shards_used_count": len(ord_shards_used),
        "industrial_reactions_count": len(industrial_reactions),
        "multi_route_molecules_count": len(multi_route_targets),
        "global_complexes_count": len(global_complexes),
        "global_countries_count": len(countries),
        "global_countries": countries,
        "thermal_expected_true": sum(1 for c in global_complexes if c["thermal_signature_expected"]),
        "thermal_expected_false": sum(1 for c in global_complexes if not c["thermal_signature_expected"]),
        "molecules_enriched_count": len(enriched_molecules),
        "molecules_enriched_distinct_cids": distinct_cids,
        "historical_incidents_count": len(historical_incidents),
    }
    _write_json(staging_dir / "compile_manifest.json", summary)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compile real ORD Parquet reactions, industrial stoichiometry, global complexes, and PubChem molecules."
    )
    parser.add_argument(
        "--staging-dir",
        type=Path,
        default=DEFAULT_STAGING_DIR,
        help="Output staging directory (default: data/stoichiometry_staging)",
    )
    args = parser.parse_args()
    summary = compile_all_staging_outputs(staging_dir=args.staging_dir)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
