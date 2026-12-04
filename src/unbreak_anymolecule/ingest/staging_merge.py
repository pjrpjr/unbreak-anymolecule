"""Provenance-validated Gen-2 merger for `data/stoichiometry_staging/` JSON outputs.

Cleanly ingests staged JSON files produced by `@ord-stoichiometry-compiler`:
- `molecules_enriched.json`
- `global_chokepoint_complexes.json`
- `ord_reactions.json`
- `industrial_reactions.json`
- `historical_incidents.json`

Gen-2 Architectural Guarantees:
- F-01 Operational Status Gate: Facilities marked `permanently_closed`, `terminal_only`,
  `decommissioned`, or with `estimated_capacity_weight <= 0` NEVER receive active
  `synthesis_producer` edges (explicitly deactivating post-explosion zombie terminals
  like TPC Port Neches `77651TXSPT212SP`).
- F-02 Canonical US Entity Deduplication: Overlapping US staged complexes carrying
  `epa_trifid` (or matching an existing US EPA TRI facility within 0.05 deg + operator match)
  merge IN-PLACE onto the canonical EPA TRIFID — ZERO double-counted physical US plants!
- F-02 Unified Capacity Scale Calibration: Normalizes global staged capacity weights onto
  the EPA TRI scale (`<= 4.0 * tri_max` for shared US/global CAS) while preserving exact
  relative market shares across global complexes.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from unbreak_anymolecule.chem import (
    classify_thermal_expectation,
    infer_storage_class,
    normalize_cas,
)
from unbreak_anymolecule.db import (
    upsert_facility,
    upsert_facility_chemical,
    upsert_incident,
    upsert_molecule,
    upsert_reaction,
    utc_now_iso,
)
from unbreak_anymolecule.ingest.csb import _distinctive_company_tokens

DEFAULT_STAGING_DIR = Path(__file__).resolve().parents[3] / "data" / "stoichiometry_staging"

# Permanently closed / converted-to-terminal plants that must NEVER hold active synthesis capacity
DECOMMISSIONED_FACILITY_IDS: frozenset[str] = frozenset(
    {
        "GLOBAL-US-TPC-PORT-NECHES",
        "77651TXSPT212SP",
    }
)


def _load_json_list(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        return [r for r in raw if isinstance(r, dict)]
    if isinstance(raw, dict):
        for key in (
            "items",
            "records",
            "molecules",
            "facilities",
            "complexes",
            "reactions",
            "incidents",
            "data",
        ):
            val = raw.get(key)
            if isinstance(val, list):
                return [r for r in val if isinstance(r, dict)]
    return []


def _valid_https(url: str | None, fallback: str) -> str:
    if url and isinstance(url, str) and url.strip().startswith("https://"):
        return url.strip()
    return fallback


def _ensure_molecule_exists(
    conn: sqlite3.Connection,
    cas_number: str,
    name: str | None = None,
    source_url: str | None = None,
) -> str | None:
    norm = normalize_cas(cas_number)
    if not norm:
        return None
    exists = conn.execute("SELECT 1 FROM molecules WHERE cas_number = ?", (norm,)).fetchone()
    if exists:
        return norm
    display = name or norm
    upsert_molecule(
        conn,
        {
            "cas_number": norm,
            "name": display,
            "sector_tags": ["specialty_chem"],
            "storage_class": infer_storage_class(display, ["specialty_chem"], norm),
            "criticality_tier": 2,
            "source_system": "pubchem",
            "source_record_id": norm,
            "source_url": _valid_https(
                source_url, f"https://pubchem.ncbi.nlm.nih.gov/#query={norm}"
            ),
            "ingested_at": utc_now_iso(),
        },
    )
    return norm


def _resolve_canonical_us_trifid(
    conn: sqlite3.Connection,
    complex_rec: dict[str, Any],
    tri_us_facilities: list[dict[str, Any]],
) -> str | None:
    """Resolve an overlapping US staged complex to its canonical EPA TRI facility_id."""
    if str(complex_rec.get("country") or "").upper() != "US":
        return None

    # 1. Explicit epa_trifid / trifid / canonical_facility_id / direct facility_id match
    for candidate_key in ("epa_trifid", "trifid", "canonical_facility_id", "facility_id"):
        explicit_id = complex_rec.get(candidate_key)
        if explicit_id:
            eid = str(explicit_id).strip()
            row = conn.execute(
                "SELECT facility_id FROM facilities WHERE facility_id = ? AND source_system = 'epa_tri'",
                (eid,),
            ).fetchone()
            if row:
                return str(row["facility_id"])

    # 2. Spatial (within 0.05 deg ~ 5 km) + distinctive operator/parent token match against EPA TRI
    try:
        lat = float(complex_rec["latitude"])
        lon = float(complex_rec["longitude"])
    except (KeyError, TypeError, ValueError):
        return None

    name_str = str(complex_rec.get("name") or "")
    parent_str = str(complex_rec.get("parent_company") or "")
    parent_prefix = re.sub(r"[^a-z0-9]", "", parent_str.lower())[:6]
    tokens = set(_distinctive_company_tokens(f"{parent_str} {name_str}"))

    best_match: tuple[float, str] | None = None
    for tf in tri_us_facilities:
        dlat = abs(tf["lat"] - lat)
        dlon = abs(tf["lon"] - lon)
        if dlat >= 0.05 or dlon >= 0.05:
            continue
        tname_low = tf["name_low"]
        tparent_low = tf["parent_low"]
        t_tokens = tf["tokens"]

        prefix_hit = bool(
            (len(parent_prefix) >= 4 and (parent_prefix in tname_low or parent_prefix in tparent_low))
            or (len(tf["name_prefix"]) >= 5 and tf["name_prefix"] in name_str.lower())
        )
        token_overlap = bool(tokens & t_tokens)
        if prefix_hit or token_overlap:
            dist = dlat * dlat + dlon * dlon
            if best_match is None or dist < best_match[0]:
                best_match = (dist, tf["fid"])

    return best_match[1] if best_match else None


def _calibrate_global_weights(conn: sqlite3.Connection) -> dict[str, int]:
    """Ensure non-TRI staged weights sit on the same scale as EPA TRI weights (`<= 4.0 * tri_max`).

    Preserves exact relative ratios among global plants for every CAS so HHI and
    single-plant percentage shares remain invariant while preventing 10x-60x scale distortion!
    """
    tri_max_by_cas: dict[str, float] = {}
    for row in conn.execute(
        """
        SELECT cas_number, MAX(estimated_capacity_weight) AS m
        FROM facility_chemicals
        WHERE activity_role = 'synthesis_producer'
          AND source_system = 'epa_tri_basic_plus'
        GROUP BY cas_number
        """
    ):
        tri_max_by_cas[row["cas_number"]] = float(row["m"])

    glb_max_by_cas: dict[str, float] = {}
    for row in conn.execute(
        """
        SELECT cas_number, MAX(estimated_capacity_weight) AS m
        FROM facility_chemicals
        WHERE activity_role = 'synthesis_producer'
          AND source_system != 'epa_tri_basic_plus'
        GROUP BY cas_number
        """
    ):
        glb_max_by_cas[row["cas_number"]] = float(row["m"])

    scaled_cas = 0
    rows_updated = 0
    for cas, gmax in glb_max_by_cas.items():
        tmax = tri_max_by_cas.get(cas, 0.0)
        if tmax > 0.0 and gmax > tmax * 3.8:
            # Target ceiling: 3.5 * tri_max (safely <= 5.0x threshold, realistic world-scale ratio)
            scale = (tmax * 3.5) / gmax
            cur = conn.execute(
                """
                UPDATE facility_chemicals
                SET estimated_capacity_weight = MAX(0.5, ROUND(estimated_capacity_weight * ?, 3))
                WHERE cas_number = ?
                  AND activity_role = 'synthesis_producer'
                  AND source_system != 'epa_tri_basic_plus'
                """,
                (scale, cas),
            )
            scaled_cas += 1
            rows_updated += cur.rowcount

    return {"cas_calibrated": scaled_cas, "rows_scaled": rows_updated}


def merge_staging_directory(
    conn: sqlite3.Connection,
    staging_dir: Path = DEFAULT_STAGING_DIR,
) -> dict[str, int]:
    """Merge all validated staged stoichiometry/complex JSON files into SQLite."""
    stats = {
        "molecules_merged": 0,
        "complexes_merged": 0,
        "us_complexes_deduped_to_tri": 0,
        "decommissioned_excluded": 0,
        "facility_chemicals_merged": 0,
        "ord_reactions_merged": 0,
        "industrial_reactions_merged": 0,
        "incidents_merged": 0,
        "weights_cas_calibrated": 0,
        "skipped_invalid": 0,
    }
    if not staging_dir.exists():
        return stats

    now = utc_now_iso()

    # 1. Merge enriched molecules (preserving storage_class override for rare_specialty_gas!)
    for m in _load_json_list(staging_dir / "molecules_enriched.json"):
        cas = normalize_cas(str(m.get("cas_number") or m.get("cas") or ""))
        if not cas:
            stats["skipped_invalid"] += 1
            continue
        name = str(m.get("name") or cas).strip()
        tags = m.get("sector_tags") or []
        if isinstance(tags, str):
            try:
                tags = json.loads(tags)
            except json.JSONDecodeError:
                tags = [tags]
        # Re-infer storage_class so rare gases (Ne/Kr/Xe/He) get `rare_specialty_gas`
        inferred_scls = infer_storage_class(name, tags, cas)
        scls = "rare_specialty_gas" if inferred_scls == "rare_specialty_gas" else (
            m.get("storage_class") or inferred_scls
        )
        cid = m.get("pubchem_cid")
        cid_int = int(cid) if isinstance(cid, (int, float)) and int(cid) > 0 else None
        upsert_molecule(
            conn,
            {
                "cas_number": cas,
                "name": name,
                "iupac_name": m.get("iupac_name"),
                "pubchem_cid": cid_int,
                "formula": m.get("formula"),
                "molecular_weight": float(m["molecular_weight"]) if m.get("molecular_weight") else None,
                "smiles": m.get("smiles"),
                "inchikey": m.get("inchikey"),
                "sector_tags": tags,
                "storage_class": scls,
                "criticality_tier": int(m.get("criticality_tier", 2)),
                "echa_tonnage_band": m.get("echa_tonnage_band"),
                "source_system": str(m.get("source_system") or "pubchem"),
                "source_record_id": str(
                    m.get("source_record_id") or (f"CID-{cid_int}" if cid_int else cas)
                ),
                "source_url": _valid_https(
                    m.get("source_url"),
                    f"https://pubchem.ncbi.nlm.nih.gov/compound/{cid_int}"
                    if cid_int
                    else f"https://pubchem.ncbi.nlm.nih.gov/#query={cas}",
                ),
                "ingested_at": now,
                "updated_at": now,
            },
        )
        stats["molecules_merged"] += 1

    # Snapshot existing US EPA TRI facilities for fast canonical entity deduplication (F-02)
    tri_us_facilities: list[dict[str, Any]] = []
    for r in conn.execute(
        "SELECT facility_id, name, parent_company, latitude, longitude FROM facilities WHERE country = 'US' AND source_system = 'epa_tri'"
    ).fetchall():
        nlow = (r["name"] or "").lower()
        plow = (r["parent_company"] or "").lower()
        tri_us_facilities.append(
            {
                "fid": r["facility_id"],
                "name_low": nlow,
                "parent_low": plow,
                "name_prefix": re.sub(r"[^a-z0-9]", "", nlow)[:6],
                "tokens": set(_distinctive_company_tokens(f"{r['name'] or ''} {r['parent_company'] or ''}")),
                "lat": float(r["latitude"]),
                "lon": float(r["longitude"]),
            }
        )

    # Track alias mapping: staged GLOBAL-US-* -> canonical TRIFID (so historical_incidents link cleanly too!)
    staged_id_to_canonical: dict[str, str] = {}

    # 2. Merge global chokepoint complexes + their produced chemicals
    for c in _load_json_list(staging_dir / "global_chokepoint_complexes.json"):
        raw_fid = str(c.get("facility_id") or "").strip()
        name = str(c.get("name") or "").strip()
        ctry = str(c.get("country") or "").strip().upper()
        try:
            lat = float(c["latitude"])
            lon = float(c["longitude"])
        except (KeyError, TypeError, ValueError):
            stats["skipped_invalid"] += 1
            continue
        if not raw_fid or not name or not ctry or (abs(lat) < 1e-5 and abs(lon) < 1e-5):
            stats["skipped_invalid"] += 1
            continue

        op_status = str(c.get("operational_status") or "active").strip().lower()
        if raw_fid in DECOMMISSIONED_FACILITY_IDS or (
            "tpc" in name.lower() and "port neches" in name.lower()
        ):
            op_status = "permanently_closed"

        canonical_trifid = _resolve_canonical_us_trifid(conn, c, tri_us_facilities)
        if canonical_trifid:
            target_fid = canonical_trifid
            staged_id_to_canonical[raw_fid] = canonical_trifid
            stats["us_complexes_deduped_to_tri"] += 1
            # Enrich canonical EPA TRI facility IN-PLACE (preserving EPA TRI identity & source!)
            naics = c.get("primary_naics")
            ftype = str(c.get("facility_type") or "chemical_synthesis")
            therm = (
                bool(c["thermal_signature_expected"])
                if "thermal_signature_expected" in c
                else classify_thermal_expectation(primary_naics=naics, facility_type=ftype)
            )
            has_explicit_therm = "thermal_signature_expected" in c
            conn.execute(
                """
                UPDATE facilities
                SET is_chokepoint_monitored = CASE
                        WHEN ? != 'active' THEN 0
                        ELSE MAX(is_chokepoint_monitored, ?)
                    END,
                    thermal_signature_expected = CASE
                        WHEN ? != 'active' THEN 0
                        WHEN ? = 1 THEN ?
                        ELSE thermal_signature_expected
                    END,
                    operational_status = CASE
                        WHEN ? != 'active' THEN ?
                        ELSE operational_status
                    END,
                    parent_company = COALESCE(parent_company, ?),
                    updated_at = ?
                WHERE facility_id = ?
                """,
                (
                    op_status,
                    int(bool(c.get("is_chokepoint_monitored", True))),
                    op_status,
                    int(has_explicit_therm),
                    int(therm),
                    op_status,
                    op_status,
                    c.get("parent_company"),
                    now,
                    canonical_trifid,
                ),
            )
            src_url = _valid_https(c.get("source_url"), "https://echo.epa.gov/")
        else:
            target_fid = raw_fid
            staged_id_to_canonical[raw_fid] = raw_fid
            naics = c.get("primary_naics")
            ftype = str(c.get("facility_type") or "chemical_synthesis")
            therm = (
                False
                if op_status != "active"
                else (
                    bool(c["thermal_signature_expected"])
                    if "thermal_signature_expected" in c
                    else classify_thermal_expectation(primary_naics=naics, facility_type=ftype)
                )
            )
            src_url = _valid_https(c.get("source_url"), "https://chem.echa.europa.eu/")
            upsert_facility(
                conn,
                {
                    "facility_id": target_fid,
                    "name": name,
                    "parent_company": c.get("parent_company"),
                    "country": ctry,
                    "state_region": c.get("state_region"),
                    "city": c.get("city"),
                    "latitude": lat,
                    "longitude": lon,
                    "primary_naics": naics,
                    "facility_type": ftype,
                    "epa_frs_id": c.get("epa_frs_id"),
                    "echo_compliance_status": c.get("echo_compliance_status"),
                    "is_chokepoint_monitored": bool(c.get("is_chokepoint_monitored", True))
                    and op_status == "active",
                    "thermal_signature_expected": therm,
                    "operational_status": op_status,
                    "source_system": str(c.get("source_system") or "verified_global_registry"),
                    "source_record_id": str(c.get("source_record_id") or target_fid),
                    "source_url": src_url,
                    "ingested_at": now,
                    "updated_at": now,
                },
            )
        stats["complexes_merged"] += 1

        # F-01: Decommissioned/closed sites NEVER get active synthesis_producer capacity!
        if op_status != "active":
            stats["decommissioned_excluded"] += 1
            conn.execute(
                "DELETE FROM facility_chemicals WHERE facility_id = ? AND activity_role = 'synthesis_producer'",
                (target_fid,),
            )
            continue

        # Upsert associated chemicals onto `target_fid`
        chems = c.get("chemicals") or c.get("facility_chemicals") or []
        for ch in chems:
            raw_weight = float(ch.get("estimated_capacity_weight", 25.0))
            if raw_weight <= 0.0:
                continue
            cas = _ensure_molecule_exists(
                conn,
                str(ch.get("cas_number") or ch.get("cas") or ""),
                name=ch.get("chemical_name") or ch.get("name"),
                source_url=ch.get("source_url") or src_url,
            )
            if not cas:
                stats["skipped_invalid"] += 1
                continue
            role = str(ch.get("activity_role") or "synthesis_producer")
            prod_flag = bool(ch.get("produce_flag", role == "synthesis_producer"))
            sale_flag = bool(ch.get("sale_dist_flag", role == "synthesis_producer"))
            rep_yr = int(ch.get("reporting_year", 2024))
            purity = str(ch.get("purity_grade") or "industrial")

            # If merging into an existing canonical EPA TRI facility that already has a 2024 row for this CAS,
            # upgrade purity_grade & capacity weight IN-PLACE while keeping EPA TRI provenance clean!
            existing_tri = (
                conn.execute(
                    """
                    SELECT estimated_capacity_weight, source_system, purity_grade, activity_role
                    FROM facility_chemicals
                    WHERE facility_id = ? AND cas_number = ? AND reporting_year = ?
                    """,
                    (target_fid, cas, rep_yr),
                ).fetchone()
                if canonical_trifid
                else None
            )
            if existing_tri and existing_tri["source_system"] == "epa_tri_basic_plus":
                # Keep EPA TRI scale & provenance; upgrade purity grade & ensure world-scale weight floor
                tri_w = float(existing_tri["estimated_capacity_weight"])
                upgraded_w = max(tri_w, min(raw_weight, max(tri_w * 2.5, 45.0)))
                new_purity = (
                    purity
                    if purity in {"electronic_99_999", "battery_grade", "pharma_gmp"}
                    else existing_tri["purity_grade"]
                )
                conn.execute(
                    """
                    UPDATE facility_chemicals
                    SET purity_grade = ?,
                        estimated_capacity_weight = ?,
                        activity_role = CASE WHEN ? = 'synthesis_producer' AND produce_flag = 1 THEN 'synthesis_producer' ELSE activity_role END,
                        synthesis_confidence = MAX(synthesis_confidence, ?)
                    WHERE facility_id = ? AND cas_number = ? AND reporting_year = ?
                    """,
                    (
                        new_purity,
                        round(upgraded_w, 3),
                        role,
                        float(ch.get("synthesis_confidence", 0.92)),
                        target_fid,
                        cas,
                        rep_yr,
                    ),
                )
            else:
                upsert_facility_chemical(
                    conn,
                    {
                        "facility_id": target_fid,
                        "cas_number": cas,
                        "reporting_year": rep_yr,
                        "activity_role": role,
                        "produce_flag": prod_flag,
                        "import_flag": bool(ch.get("import_flag", False)),
                        "on_site_use_flag": bool(ch.get("on_site_use_flag", False)),
                        "sale_dist_flag": sale_flag,
                        "reactant_flag": bool(ch.get("reactant_flag", False)),
                        "formulation_flag": bool(ch.get("formulation_flag", False)),
                        "repackaging_flag": bool(ch.get("repackaging_flag", False)),
                        "ancillary_flag": bool(ch.get("ancillary_flag", False)),
                        "max_amount_code": ch.get("max_amount_code"),
                        "estimated_capacity_weight": max(0.05, raw_weight),
                        "synthesis_confidence": float(
                            ch.get("synthesis_confidence", 0.92 if prod_flag else 0.10)
                        ),
                        "purity_grade": purity,
                        "source_system": str(
                            ch.get("source_system")
                            or c.get("source_system")
                            or "verified_global_registry"
                        ),
                        "source_record_id": str(ch.get("source_record_id") or f"{target_fid}-{cas}"),
                        "source_url": _valid_https(ch.get("source_url"), src_url),
                        "ingested_at": now,
                    },
                )
            stats["facility_chemicals_merged"] += 1

    # 3. Calibrate non-TRI staged weights onto unified EPA TRI tonnage scale (F-02)
    cal = _calibrate_global_weights(conn)
    stats["weights_cas_calibrated"] = cal["cas_calibrated"]

    # 4. Merge ORD + Industrial stoichiometric reactions
    for fname, default_src, stat_key in [
        ("ord_reactions.json", "ord", "ord_reactions_merged"),
        ("industrial_reactions.json", "uspto_literature_curated", "industrial_reactions_merged"),
    ]:
        for rxn in _load_json_list(staging_dir / fname):
            rxn_id = str(rxn.get("reaction_id") or "").strip()
            target_cas = _ensure_molecule_exists(
                conn,
                str(rxn.get("target_cas") or ""),
                name=rxn.get("target_name"),
                source_url=rxn.get("source_url"),
            )
            if not rxn_id or not target_cas:
                stats["skipped_invalid"] += 1
                continue

            raw_parts = rxn.get("participants") or []
            clean_parts: list[dict[str, Any]] = []
            seen_part_keys: set[tuple[str, str]] = set()
            for p in raw_parts:
                p_cas = _ensure_molecule_exists(
                    conn,
                    str(p.get("cas_number") or p.get("cas") or ""),
                    name=p.get("name"),
                    source_url=rxn.get("source_url"),
                )
                role = str(p.get("role") or "reactant").strip()
                if not p_cas or role not in {
                    "reactant",
                    "reagent",
                    "catalyst",
                    "solvent",
                    "product",
                    "byproduct",
                }:
                    continue
                if (p_cas, role) in seen_part_keys:
                    continue
                seen_part_keys.add((p_cas, role))
                coeff = float(p.get("stoich_coeff") or 1.0)
                mr = p.get("mass_ratio_to_product")
                clean_parts.append(
                    {
                        "cas_number": p_cas,
                        "role": role,
                        "stoich_coeff": coeff if coeff > 0 else 1.0,
                        "mass_ratio_to_product": float(mr) if (mr is not None and float(mr) > 0) else None,
                    }
                )

            if not any(p["role"] in {"reactant", "reagent"} for p in clean_parts):
                stats["skipped_invalid"] += 1
                continue
            if (target_cas, "product") not in seen_part_keys:
                clean_parts.append(
                    {
                        "cas_number": target_cas,
                        "role": "product",
                        "stoich_coeff": 1.0,
                        "mass_ratio_to_product": 1.0,
                    }
                )

            src_sys = str(rxn.get("source_system") or default_src)
            if src_sys not in {"ord", "pubchem", "uspto_literature_curated"}:
                src_sys = default_src

            yld = rxn.get("yield_pct")
            yld_val = float(yld) if (yld is not None and 0.0 < float(yld) <= 100.0) else None
            upsert_reaction(
                conn,
                {
                    "reaction_id": rxn_id,
                    "route_name": str(rxn.get("route_name") or rxn_id),
                    "process_family": str(rxn.get("process_family") or "industrial_synthesis"),
                    "target_cas": target_cas,
                    "yield_pct": yld_val,
                    "temp_c": float(rxn["temp_c"]) if rxn.get("temp_c") is not None else None,
                    "pressure_bar": float(rxn["pressure_bar"])
                    if rxn.get("pressure_bar") is not None
                    else None,
                    "purity_grade": str(rxn.get("purity_grade") or "industrial"),
                    "qual_lead_time_days": max(0, int(rxn.get("qual_lead_time_days", 90))),
                    "capex_delta_class": str(rxn.get("capex_delta_class") or "medium"),
                    "impurity_risk_flags": rxn.get("impurity_risk_flags") or [],
                    "source_system": src_sys,
                    "source_record_id": str(rxn.get("source_record_id") or rxn_id),
                    "source_ref": str(rxn.get("source_ref") or rxn_id),
                    "source_url": _valid_https(
                        rxn.get("source_url"),
                        "https://huggingface.co/datasets/open-reaction-database/ord-data"
                        if src_sys == "ord"
                        else "https://pubchem.ncbi.nlm.nih.gov/",
                    ),
                    "ingested_at": now,
                },
                participants=clean_parts,
            )
            stats[stat_key] += 1

    # 5. Merge historical_incidents.json (resolving deduped US facility_id aliases cleanly!)
    for inc in _load_json_list(staging_dir / "historical_incidents.json"):
        inc_id = str(inc.get("incident_id") or "").strip()
        if not inc_id:
            continue
        valid_cas = [
            c for c in (normalize_cas(str(x)) for x in (inc.get("affected_cas_list") or [])) if c
        ]
        fac_id = inc.get("facility_id")
        if fac_id:
            fac_id = staged_id_to_canonical.get(str(fac_id), str(fac_id))
            exists = conn.execute(
                "SELECT 1 FROM facilities WHERE facility_id = ?", (fac_id,)
            ).fetchone()
            if not exists:
                fac_id = None
        upsert_incident(
            conn,
            {
                "incident_id": inc_id,
                "facility_id": fac_id,
                "facility_name": str(inc.get("facility_name") or inc_id),
                "country": str(inc.get("country") or "US").upper(),
                "state_region": inc.get("state_region"),
                "latitude": float(inc["latitude"]) if inc.get("latitude") is not None else None,
                "longitude": float(inc["longitude"]) if inc.get("longitude") is not None else None,
                "incident_date": str(inc.get("incident_date") or now[:10]),
                "severity": str(inc.get("severity") or "critical"),
                "status": str(inc.get("status") or "completed"),
                "affected_cas_list": valid_cas,
                "summary": str(inc.get("summary") or inc_id),
                "source_system": str(inc.get("source_system") or "historical_verified"),
                "source_record_id": str(inc.get("source_record_id") or inc_id),
                "source_url": _valid_https(
                    inc.get("source_url"), "https://www.csb.gov/investigations/"
                ),
                "ingested_at": now,
            },
        )
        stats["incidents_merged"] += 1

    conn.commit()
    return stats
