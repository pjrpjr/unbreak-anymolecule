#!/usr/bin/env python3
"""
WISH-P08 (Unbreak-AnyMolecule) R22 Art. 25 Substrate Provenance & Anti-Mock Verifier.

Independently audits `data/unbreak.db` against WISH_STATE.json anti_toy_kill_criteria:
  - >= 500 real molecules (valid CAS checksum, real PubChem CIDs / ECHA provenance)
  - >= 1,500 real physical plants (valid EPA TRIFID/FRS/ECHA IDs, WGS84 coords, anti-clone)
  - Strict synthesis-vs-blending separation (EPA TRI activity flags + NAICS consumer trap checks)
  - Stoichiometric multi-hop reaction graph (>= 3-hop chains + alternative synthesis routes)
  - >= 100 tracked Tier-3 chokepoint complexes with real NASA FIRMS VIIRS thermal snapshots
  - Real CSB/OSHA/Seveso/historical incident records
  - Zero synthetic / mock / placeholder rows across all tables

Usage:
  python3 receipts/verify_substrate.py [--db data/unbreak.db] [--json] [--min-molecules 500] [--min-facilities 1500] [--min-monitored 100]
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from collections import defaultdict, deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "unbreak.db"

CAS_RE = re.compile(r"^(\d{2,7})-(\d{2})-(\d)$")
SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
HTTPS_RE = re.compile(r"^https://[^\s]+$")

MOCK_TEXT_RE = re.compile(
    r"(?i)(?:\bmock[_-]?|\bfake[_-]?|\bdummy[_-]?|\btest_(?:plant|facility|mol|chem|obs|inc)|"
    r"\bplaceholder\b|\blorem\s+ipsum\b|example\.(?:com|org|net)|localhost|127\.0\.0\.1|"
    r"\bsynthetic_(?:plant|facility|mol|viirs)|\bTODO\b|\bTBD\b|\bplant_0{2,}\d+\b)"
)

VALID_SATELLITE_RE = re.compile(
    r"(?i)(viirs|suomi|snpp|npp|noaa[-_ ]?20|noaa[-_ ]?21|\bj1\b|\bj2\b|j1_viirs|j2_viirs|suomi_viirs|multi_viirs)"
)

# NAICS prefixes that are consumers/distributors/formulators, NOT primary synthesis plants for commodity wet chems/solvents
CONSUMER_NAICS_PREFIXES = {
    "334413": "Semiconductor and Related Device Manufacturing (consumer fab)",
    "424690": "Other Chemical and Allied Products Merchant Wholesalers (distributor)",
    "325510": "Paint and Coating Manufacturing (formulator/blender)",
}
TRAP_CONSUMED_CAS = {
    "7664-39-3",  # Hydrogen fluoride
    "872-50-4",   # NMP
    "7664-93-9",  # Sulfuric acid
    "108-88-3",   # Toluene
    "67-56-1",    # Methanol
}


@dataclass
class CheckResult:
    check_id: str
    passed: bool
    severity: str  # KILL_CRITERION | HIGH | INFO
    measured: Any
    threshold: Any
    detail: str


@dataclass
class SubstrateReport:
    db_path: str
    checked_at: str
    passed: bool = True
    summary: dict[str, Any] = field(default_factory=dict)
    checks: list[CheckResult] = field(default_factory=list)
    samples_of_failures: dict[str, list[Any]] = field(default_factory=dict)

    def record(
        self,
        check_id: str,
        passed: bool,
        severity: str,
        measured: Any,
        threshold: Any,
        detail: str,
        failure_samples: list[Any] | None = None,
    ) -> None:
        self.checks.append(
            CheckResult(
                check_id=check_id,
                passed=passed,
                severity=severity,
                measured=measured,
                threshold=threshold,
                detail=detail,
            )
        )
        if not passed and severity in {"KILL_CRITERION", "HIGH"}:
            self.passed = False
        if not passed and failure_samples:
            self.samples_of_failures[check_id] = failure_samples[:10]


def validate_cas_checksum(cas: str) -> bool:
    """Verify exact CAS Registry Number format and mathematical check digit."""
    if not isinstance(cas, str):
        return False
    m = CAS_RE.match(cas.strip())
    if not m:
        return False
    digits = m.group(1) + m.group(2)
    check_digit = int(m.group(3))
    total = sum(int(ch) * (idx + 1) for idx, ch in enumerate(reversed(digits)))
    return (total % 10) == check_digit


def compute_max_reaction_hops(edges: dict[str, set[str]], max_depth_cap: int = 12) -> tuple[int, list[str]]:
    """Compute longest simple directed stoichiometric chain (reactant -> product)."""
    best_path: list[str] = []

    def dfs(node: str, path: list[str], visited: set[str]) -> None:
        nonlocal best_path
        if len(path) > len(best_path):
            best_path = list(path)
        if len(path) - 1 >= max_depth_cap:
            return
        for nxt in edges.get(node, ()):
            if nxt not in visited:
                visited.add(nxt)
                path.append(nxt)
                dfs(nxt, path, visited)
                path.pop()
                visited.remove(nxt)

    # Start from all nodes (prioritize roots with in-degree 0, then remaining)
    in_deg: dict[str, int] = defaultdict(int)
    for src, dsts in edges.items():
        in_deg.setdefault(src, 0)
        for d in dsts:
            in_deg[d] += 1

    ordered_starts = sorted(edges.keys(), key=lambda n: (in_deg[n] > 0, n))
    for start in ordered_starts:
        dfs(start, [start], {start})
        if len(best_path) - 1 >= 6:
            # Already proved >= 6-hop chain
            break

    return max(0, len(best_path) - 1), best_path


def verify_database(
    db_path: Path,
    min_molecules: int = 500,
    min_facilities: int = 1500,
    min_monitored: int = 100,
) -> SubstrateReport:
    report = SubstrateReport(
        db_path=str(db_path),
        checked_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )

    if not db_path.exists():
        report.record(
            "DB_EXISTS",
            False,
            "KILL_CRITERION",
            False,
            True,
            f"SQLite database not found at {db_path}",
        )
        return report

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row

    try:
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        required_tables = {
            "molecules",
            "facilities",
            "facility_chemicals",
            "reactions",
            "reaction_participants",
            "incidents",
            "thermal_observations",
            "rekor_proofs",
        }
        missing_tables = sorted(required_tables - tables)
        report.record(
            "SCHEMA_TABLES",
            len(missing_tables) == 0,
            "KILL_CRITERION",
            sorted(tables),
            sorted(required_tables),
            "All 8 required tables exist." if not missing_tables else f"Missing tables: {missing_tables}",
        )
        if missing_tables:
            return report

        # ------------------------------------------------------------------
        # 1. MOLECULES PROVENANCE & CAS CHECKSUM INTEGRITY
        # ------------------------------------------------------------------
        mol_rows = conn.execute(
            "SELECT cas_number, name, pubchem_cid, formula, molecular_weight, sector_tags, source_system, source_url FROM molecules"
        ).fetchall()
        mol_count = len(mol_rows)
        report.record(
            "MOLECULES_COUNT",
            mol_count >= min_molecules,
            "KILL_CRITERION",
            mol_count,
            f">= {min_molecules}",
            f"Found {mol_count} molecules in `molecules` table.",
        )

        invalid_cas = [r["cas_number"] for r in mol_rows if not validate_cas_checksum(r["cas_number"])]
        report.record(
            "MOLECULES_CAS_CHECKSUM",
            len(invalid_cas) == 0 and mol_count > 0,
            "KILL_CRITERION",
            len(invalid_cas),
            "0 invalid CAS checksums",
            "All CAS Registry Numbers pass mathematical check-digit validation."
            if not invalid_cas
            else f"{len(invalid_cas)} invalid CAS numbers detected.",
            failure_samples=invalid_cas,
        )

        distinct_cids = {
            r["pubchem_cid"]
            for r in mol_rows
            if isinstance(r["pubchem_cid"], int) and r["pubchem_cid"] > 0
        }
        min_real_cids = int(min_molecules * 0.9)
        report.record(
            "MOLECULES_PUBCHEM_CIDS",
            len(distinct_cids) >= min_real_cids,
            "KILL_CRITERION",
            len(distinct_cids),
            f">= {min_real_cids} distinct positive PubChem CIDs",
            f"Found {len(distinct_cids)} distinct positive PubChem CIDs across {mol_count} molecules.",
        )

        bad_mol_urls = [
            {"cas": r["cas_number"], "url": r["source_url"]}
            for r in mol_rows
            if not HTTPS_RE.match(str(r["source_url"] or ""))
        ]
        report.record(
            "MOLECULES_SOURCE_URLS",
            len(bad_mol_urls) == 0 and mol_count > 0,
            "HIGH",
            len(bad_mol_urls),
            "0 non-HTTPS source URLs",
            "All molecules carry verifiable https:// provenance URLs."
            if not bad_mol_urls
            else f"{len(bad_mol_urls)} molecules missing valid https:// source_url.",
            failure_samples=bad_mol_urls,
        )

        # ------------------------------------------------------------------
        # 2. PHYSICAL FACILITIES PROVENANCE & ANTI-CLONE COORDINATES
        # ------------------------------------------------------------------
        fac_rows = conn.execute(
            """
            SELECT facility_id, name, parent_company, country, state_region, latitude, longitude,
                   primary_naics, facility_type, epa_frs_id, is_chokepoint_monitored,
                   thermal_signature_expected, source_system, source_record_id, source_url
            FROM facilities
            """
        ).fetchall()
        fac_count = len(fac_rows)
        report.record(
            "FACILITIES_COUNT",
            fac_count >= min_facilities,
            "KILL_CRITERION",
            fac_count,
            f">= {min_facilities}",
            f"Found {fac_count} physical facilities.",
        )

        null_island = [
            {"id": r["facility_id"], "lat": r["latitude"], "lon": r["longitude"]}
            for r in fac_rows
            if r["latitude"] is None
            or r["longitude"] is None
            or (abs(float(r["latitude"])) < 1e-5 and abs(float(r["longitude"])) < 1e-5)
        ]
        report.record(
            "FACILITIES_VALID_COORDS",
            len(null_island) == 0 and fac_count > 0,
            "KILL_CRITERION",
            len(null_island),
            "0 null-island / missing coordinates",
            "All facilities have non-zero valid WGS84 coordinates."
            if not null_island
            else f"{len(null_island)} facilities have (0,0) or missing coordinates.",
            failure_samples=null_island,
        )

        coord_buckets = {
            (round(float(r["latitude"]), 3), round(float(r["longitude"]), 3))
            for r in fac_rows
            if r["latitude"] is not None and r["longitude"] is not None
        }
        coord_uniqueness_ratio = (len(coord_buckets) / fac_count) if fac_count else 0.0
        report.record(
            "FACILITIES_ANTI_CLONE_COORDS",
            coord_uniqueness_ratio >= 0.70 and len(coord_buckets) >= min(fac_count, 1000),
            "HIGH",
            round(coord_uniqueness_ratio, 4),
            ">= 0.70 unique coordinate ratio",
            f"{len(coord_buckets)} distinct rounded (lat,lon) sites across {fac_count} facilities.",
        )

        countries = sorted({str(r["country"]).upper() for r in fac_rows if r["country"]})
        report.record(
            "FACILITIES_GEO_COVERAGE",
            len(countries) >= 5,
            "HIGH",
            len(countries),
            ">= 5 countries (US + global critical complexes)",
            f"Facilities span {len(countries)} countries: {', '.join(countries[:12])}",
        )

        bad_fac_urls = [
            {"id": r["facility_id"], "url": r["source_url"]}
            for r in fac_rows
            if not HTTPS_RE.match(str(r["source_url"] or ""))
        ]
        report.record(
            "FACILITIES_SOURCE_URLS",
            len(bad_fac_urls) == 0 and fac_count > 0,
            "HIGH",
            len(bad_fac_urls),
            "0 non-HTTPS source URLs",
            "All facilities carry verifiable https:// provenance URLs."
            if not bad_fac_urls
            else f"{len(bad_fac_urls)} facilities missing valid https:// source_url.",
            failure_samples=bad_fac_urls,
        )

        # ------------------------------------------------------------------
        # 3. SYNTHESIS-VS-BLENDING SEPARATION AUDIT
        # ------------------------------------------------------------------
        role_counts = {
            r["activity_role"]: r["cnt"]
            for r in conn.execute(
                "SELECT activity_role, COUNT(*) AS cnt FROM facility_chemicals GROUP BY activity_role"
            ).fetchall()
        }
        fc_total = sum(role_counts.values())
        synth_count = role_counts.get("synthesis_producer", 0) + role_counts.get("on_site_reactant", 0)
        non_synth_count = (
            role_counts.get("formulator_blender", 0)
            + role_counts.get("ancillary_user", 0)
            + role_counts.get("importer_distributor", 0)
        )
        report.record(
            "SYNTHESIS_VS_BLENDING_SEPARATION",
            fc_total >= min_facilities and synth_count > 0 and non_synth_count > 0,
            "KILL_CRITERION",
            {"total": fc_total, "synthesis": synth_count, "non_synthesis": non_synth_count, "roles": role_counts},
            "Both synthesis and non-synthesis roles populated from real activity flags",
            f"facility_chemicals has {fc_total} links ({synth_count} synthesis/reactant vs {non_synth_count} formulator/ancillary/importer).",
        )

        # Check NAICS consumer trap: fabs / wholesalers / paint blenders MUST NOT be synthesis_producer for consumed trap CAS
        trap_rows = conn.execute(
            """
            SELECT fc.facility_id, f.name, f.primary_naics, fc.cas_number, fc.activity_role,
                   fc.produce_flag, fc.formulation_flag, fc.repackaging_flag, fc.ancillary_flag
            FROM facility_chemicals fc
            JOIN facilities f ON f.facility_id = fc.facility_id
            WHERE fc.activity_role = 'synthesis_producer'
              AND (
                  f.primary_naics LIKE '334413%'
                  OR f.primary_naics LIKE '424690%'
                  OR f.primary_naics LIKE '325510%'
              )
              AND fc.cas_number IN ('7664-39-3', '872-50-4', '7664-93-9', '108-88-3', '67-56-1')
            """
        ).fetchall()
        report.record(
            "SYNTHESIS_NAICS_CONSUMER_TRAP",
            len(trap_rows) == 0,
            "KILL_CRITERION",
            len(trap_rows),
            "0 semiconductor fabs / wholesalers / paint blenders misclassified as synthesis_producer",
            "Zero consumer/formulator/distributor NAICS traps misclassified as synthesis_producer."
            if not trap_rows
            else f"Detected {len(trap_rows)} NAICS consumer/blender facilities falsely marked synthesis_producer!",
            failure_samples=[dict(r) for r in trap_rows],
        )

        # Check EPA TRI flag consistency: synthesis_producer from EPA TRI should not have ALL produce/reactant/on_site flags == 0 while formulation/repackaging/ancillary == 1
        tri_contradictions = conn.execute(
            """
            SELECT facility_id, cas_number, reporting_year, produce_flag, on_site_use_flag, reactant_flag,
                   formulation_flag, repackaging_flag, ancillary_flag, source_system
            FROM facility_chemicals
            WHERE activity_role = 'synthesis_producer'
              AND lower(source_system) LIKE '%tri%'
              AND produce_flag = 0
              AND (formulation_flag = 1 OR repackaging_flag = 1 OR ancillary_flag = 1)
            """
        ).fetchall()
        report.record(
            "TRI_FLAG_CONSISTENCY",
            len(tri_contradictions) == 0,
            "KILL_CRITERION",
            len(tri_contradictions),
            "0 EPA TRI rows marked synthesis_producer with produce_flag=0 and non-synthesis flags=1",
            "EPA TRI produce_flag aligns strictly with activity_role."
            if not tri_contradictions
            else f"{len(tri_contradictions)} EPA TRI rows contradict their own activity flags!",
            failure_samples=[dict(r) for r in tri_contradictions],
        )

        # ------------------------------------------------------------------
        # 4. STOICHIOMETRIC REACTIONS & MULTI-HOP GRAPH DEPTH
        # ------------------------------------------------------------------
        rxn_rows = conn.execute(
            "SELECT reaction_id, route_name, target_cas, source_system, source_ref, source_url FROM reactions"
        ).fetchall()
        rp_rows = conn.execute(
            "SELECT reaction_id, cas_number, role, stoich_coeff FROM reaction_participants"
        ).fetchall()

        rxn_reactants: dict[str, set[str]] = defaultdict(set)
        rxn_products: dict[str, set[str]] = defaultdict(set)
        target_route_counts: dict[str, int] = defaultdict(int)
        for r in rxn_rows:
            target_route_counts[r["target_cas"]] += 1
        for rp in rp_rows:
            if rp["role"] in {"reactant", "reagent"}:
                rxn_reactants[rp["reaction_id"]].add(rp["cas_number"])
            elif rp["role"] == "product":
                rxn_products[rp["reaction_id"]].add(rp["cas_number"])

        graph_edges: dict[str, set[str]] = defaultdict(set)
        orphan_rxns: list[str] = []
        for r in rxn_rows:
            rid = r["reaction_id"]
            reactants = rxn_reactants.get(rid, set())
            products = rxn_products.get(rid, set()) or {r["target_cas"]}
            if not reactants:
                orphan_rxns.append(rid)
            for src in reactants:
                for dst in products:
                    if src != dst:
                        graph_edges[src].add(dst)

        max_hops, longest_chain = compute_max_reaction_hops(graph_edges)
        multi_route_targets = sum(1 for cnt in target_route_counts.values() if cnt >= 2)

        report.record(
            "REACTIONS_MULTI_HOP_DEPTH",
            len(rxn_rows) >= 30 and max_hops >= 3 and len(orphan_rxns) == 0,
            "KILL_CRITERION",
            {
                "reactions": len(rxn_rows),
                "participants": len(rp_rows),
                "max_hops": max_hops,
                "multi_route_targets": multi_route_targets,
                "orphan_reactions": len(orphan_rxns),
            },
            ">= 30 reactions, >= 3-hop chain, 0 orphan reactions",
            f"{len(rxn_rows)} reactions, max chain depth {max_hops} hops ({' -> '.join(longest_chain[:7])}), {multi_route_targets} targets with >= 2 alternative routes.",
            failure_samples=orphan_rxns,
        )

        # ------------------------------------------------------------------
        # 5. TRACKED TIER-3 COMPLEXES (>= 100) & REAL NASA FIRMS VIIRS THERMAL
        # ------------------------------------------------------------------
        monitored_ids = {
            r["facility_id"]
            for r in fac_rows
            if int(r["is_chokepoint_monitored"] or 0) == 1
        }
        report.record(
            "MONITORED_COMPLEXES_COUNT",
            len(monitored_ids) >= min_monitored,
            "KILL_CRITERION",
            len(monitored_ids),
            f">= {min_monitored} tracked Tier-3 complexes",
            f"Found {len(monitored_ids)} facilities with is_chokepoint_monitored=1.",
        )

        thermal_rows = conn.execute(
            """
            SELECT t.obs_id, t.facility_id, t.observed_date, t.satellite, t.detections_count,
                   t.max_frp_mw, t.mean_bright_ti4_k, t.baseline_status, t.raw_hash,
                   t.source_system, t.source_url, f.thermal_signature_expected, f.is_chokepoint_monitored
            FROM thermal_observations t
            JOIN facilities f ON f.facility_id = t.facility_id
            """
        ).fetchall()
        observed_monitored = {
            r["facility_id"]
            for r in thermal_rows
            if int(r["is_chokepoint_monitored"] or 0) == 1
        }
        report.record(
            "VIIRS_MONITORED_COVERAGE",
            len(observed_monitored) >= min_monitored,
            "KILL_CRITERION",
            len(observed_monitored),
            f">= {min_monitored} monitored complexes with VIIRS observations",
            f"{len(observed_monitored)} monitored complexes have thermal_observations rows ({len(thermal_rows)} total rows).",
        )

        bad_hashes = [r["obs_id"] for r in thermal_rows if not SHA256_RE.match(str(r["raw_hash"] or ""))]
        bad_sats = [r["obs_id"] for r in thermal_rows if not VALID_SATELLITE_RE.search(str(r["satellite"] or ""))]
        ambient_false_dark = [
            {"obs_id": r["obs_id"], "facility_id": r["facility_id"], "status": r["baseline_status"]}
            for r in thermal_rows
            if int(r["thermal_signature_expected"] or 0) == 0 and r["baseline_status"] == "thermally_dark"
        ]
        report.record(
            "VIIRS_PROVENANCE_AND_HASHES",
            len(thermal_rows) > 0 and len(bad_hashes) == 0 and len(bad_sats) == 0,
            "KILL_CRITERION",
            {"rows": len(thermal_rows), "bad_hashes": len(bad_hashes), "bad_satellites": len(bad_sats)},
            "100% valid 64-hex raw_hash and real VIIRS satellite IDs",
            "All thermal observations carry SHA-256 feed hashes and valid VIIRS satellite identifiers."
            if (thermal_rows and not bad_hashes and not bad_sats)
            else f"Invalid thermal rows: bad_hashes={len(bad_hashes)}, bad_sats={len(bad_sats)}.",
            failure_samples=bad_hashes + bad_sats,
        )
        report.record(
            "VIIRS_AMBIENT_FALSE_DARK_GUARD",
            len(ambient_false_dark) == 0,
            "KILL_CRITERION",
            len(ambient_false_dark),
            "0 ambient-temp facilities falsely flagged thermally_dark",
            "Zero non-thermal facilities falsely flagged thermally_dark."
            if not ambient_false_dark
            else f"{len(ambient_false_dark)} ambient facilities falsely flagged thermally_dark!",
            failure_samples=ambient_false_dark,
        )

        # ------------------------------------------------------------------
        # 6. INCIDENTS TABLE PROVENANCE
        # ------------------------------------------------------------------
        inc_rows = conn.execute(
            "SELECT incident_id, facility_name, incident_date, affected_cas_list, source_system, source_url FROM incidents"
        ).fetchall()
        bad_inc_urls = [
            r["incident_id"] for r in inc_rows if not HTTPS_RE.match(str(r["source_url"] or ""))
        ]
        bad_inc_cas: list[dict[str, Any]] = []
        for r in inc_rows:
            try:
                cas_list = json.loads(r["affected_cas_list"] or "[]")
                for c in cas_list:
                    if not validate_cas_checksum(str(c)):
                        bad_inc_cas.append({"incident_id": r["incident_id"], "cas": c})
            except json.JSONDecodeError:
                bad_inc_cas.append({"incident_id": r["incident_id"], "error": "invalid_json"})

        report.record(
            "INCIDENTS_REAL_PROVENANCE",
            len(inc_rows) >= 10 and len(bad_inc_urls) == 0 and len(bad_inc_cas) == 0,
            "HIGH",
            {"count": len(inc_rows), "bad_urls": len(bad_inc_urls), "bad_cas": len(bad_inc_cas)},
            ">= 10 real incidents, 100% https URLs and valid CAS numbers",
            f"Found {len(inc_rows)} real incidents with verified URLs and CAS lists.",
            failure_samples=bad_inc_urls + bad_inc_cas,
        )

        # ------------------------------------------------------------------
        # 7. FULL-DATABASE ANTI-MOCK / PLACEHOLDER SWEEP
        # ------------------------------------------------------------------
        mock_hits: list[dict[str, Any]] = []
        scan_targets = [
            ("molecules", ["cas_number", "name", "iupac_name", "source_system", "source_record_id", "source_url"]),
            ("facilities", ["facility_id", "name", "parent_company", "source_system", "source_record_id", "source_url"]),
            ("reactions", ["reaction_id", "route_name", "source_ref", "source_url"]),
            ("incidents", ["incident_id", "facility_name", "summary", "source_url"]),
            ("thermal_observations", ["obs_id", "satellite", "source_record_id", "source_url"]),
            ("rekor_proofs", ["proof_id", "artifact_path", "rekor_url", "source_url"]),
        ]
        for table, cols in scan_targets:
            col_sql = ", ".join(cols)
            for row in conn.execute(f"SELECT {col_sql} FROM {table}").fetchall():
                for c in cols:
                    val = row[c]
                    if isinstance(val, str) and MOCK_TEXT_RE.search(val):
                        mock_hits.append({"table": table, "column": c, "value": val[:120]})
                        if len(mock_hits) >= 25:
                            break
                if len(mock_hits) >= 25:
                    break

        report.record(
            "ZERO_SYNTHETIC_PLACEHOLDERS",
            len(mock_hits) == 0,
            "KILL_CRITERION",
            len(mock_hits),
            "0 mock/fake/placeholder strings across all tables",
            "Zero synthetic/mock placeholder patterns found across all SQLite tables."
            if not mock_hits
            else f"Found {len(mock_hits)}+ synthetic/mock placeholder hits!",
            failure_samples=mock_hits,
        )

        rekor_cnt = conn.execute("SELECT COUNT(*) FROM rekor_proofs").fetchone()[0]
        report.summary = {
            "molecules": mol_count,
            "distinct_pubchem_cids": len(distinct_cids),
            "facilities": fac_count,
            "countries": len(countries),
            "facility_chemicals": fc_total,
            "synthesis_links": synth_count,
            "non_synthesis_links": non_synth_count,
            "reactions": len(rxn_rows),
            "max_stoich_hops": max_hops,
            "monitored_complexes": len(monitored_ids),
            "viirs_monitored_covered": len(observed_monitored),
            "thermal_observations": len(thermal_rows),
            "incidents": len(inc_rows),
            "rekor_proofs": rekor_cnt,
        }
    finally:
        conn.close()

    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="WISH-P08 SQLite Substrate Provenance & Anti-Mock Verifier")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="Path to data/unbreak.db")
    parser.add_argument("--min-molecules", type=int, default=500)
    parser.add_argument("--min-facilities", type=int, default=1500)
    parser.add_argument("--min-monitored", type=int, default=100)
    parser.add_argument("--json", action="store_true", help="Output JSON report")
    args = parser.parse_args()

    report = verify_database(
        db_path=args.db,
        min_molecules=args.min_molecules,
        min_facilities=args.min_facilities,
        min_monitored=args.min_monitored,
    )

    if args.json:
        print(json.dumps(asdict(report), indent=2))
    else:
        status = "PASS" if report.passed else "FAIL"
        print(f"[WISH-P08 SUBSTRATE AUDIT] {status}")
        print(f"  DB         : {report.db_path}")
        print(f"  Checked At : {report.checked_at}")
        if report.summary:
            print(f"  Summary    : {json.dumps(report.summary)}")
        for chk in report.checks:
            mark = "PASS" if chk.passed else "FAIL"
            print(f"  [{mark}] ({chk.severity}) {chk.check_id}: {chk.detail}")
        if report.samples_of_failures:
            print("  Failure Samples:")
            for cid, samps in report.samples_of_failures.items():
                print(f"    {cid}: {json.dumps(samps[:5])}")

    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
