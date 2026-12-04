"""Hostile Red-Team Falsification Suite for WISH-P08 (Unbreak-AnyMolecule).

Owned exclusively by `@hostile-redteam`.
Tests the live compiled substrate (`data/unbreak.db`), graph engine (`src/`),
historical shock replays against the independent blind ground-truth dossier
(`redteam/HISTORICAL_CASCADES_GROUND_TRUTH.json`), VIIRS thermal hygiene,
CSB incident attribution accuracy, and zero-upload web solver parity.

ZERO softened assertions: every test enforces real physical-chemistry,
regulatory, remote-sensing, and software invariants.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

import pytest

from unbreak_anymolecule.chem.cas import is_valid_cas
from unbreak_anymolecule.chem.classifier import classify_facility_chemical
from unbreak_anymolecule.dossier.generator import BomItem, generate_bom_dossier
from unbreak_anymolecule.graph.compiler import compile_graph
from unbreak_anymolecule.graph.propagator import ShockRequest, propagate_shock
from unbreak_anymolecule.graph.substitutes import rank_substitute_plants
from unbreak_anymolecule.replay.engine import (
    HistoricalReplayScenario,
    replay_historical_scenario,
)

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "unbreak.db"
GROUND_TRUTH_PATH = ROOT / "redteam" / "HISTORICAL_CASCADES_GROUND_TRUTH.json"
WEB_INDEX_PATH = ROOT / "web" / "index.html"
WEB_APP_PATH = ROOT / "web" / "app.js"
WEB_BUNDLE_PATH = ROOT / "web" / "data" / "graph_bundle.json"


@pytest.fixture(scope="module")
def db_conn() -> sqlite3.Connection:
    assert DB_PATH.exists(), f"Missing live database: {DB_PATH}"
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    yield conn
    conn.close()


@pytest.fixture(scope="module")
def compiled_graph(db_conn: sqlite3.Connection):
    return compile_graph(db_conn)


# =============================================================================
# 1. SYNTHESIS-VS-BLENDING, CONSUMER, BYPRODUCT & ZOMBIE FACILITY TRAPS
# =============================================================================


def test_trap_intel_ocotillo_semiconductor_fab_never_synthesis_producer(db_conn: sqlite3.Connection) -> None:
    """Trap 1: Intel Ocotillo (85248NTLCR4500S, NAICS 334413) & all semiconductor fabs must NEVER be synthesis_producer."""
    bad_rows = db_conn.execute(
        """
        SELECT f.facility_id, f.name, f.primary_naics, fc.cas_number, fc.activity_role
        FROM facility_chemicals fc
        JOIN facilities f ON f.facility_id = fc.facility_id
        WHERE (f.facility_id = '85248NTLCR4500S' OR f.primary_naics LIKE '334413%')
          AND fc.activity_role = 'synthesis_producer'
        """
    ).fetchall()
    assert len(bad_rows) == 0, f"Semiconductor fab leaked into synthesis_producer: {[dict(r) for r in bad_rows[:5]]}"


def test_trap_distributors_blenders_brick_kilns_never_synthesis_producer(db_conn: sqlite3.Connection) -> None:
    """Trap 2 & 3: Chemical wholesalers (424690), paint formulators (325510), brick kilns (3271xx),
    power plants (2211xx), and Form A blank-activity filings must NEVER be synthesis_producer."""
    bad = db_conn.execute(
        """
        SELECT f.facility_id, f.name, f.primary_naics, fc.cas_number, fc.activity_role
        FROM facility_chemicals fc
        JOIN facilities f ON f.facility_id = fc.facility_id
        WHERE fc.activity_role = 'synthesis_producer'
          AND (
              f.primary_naics LIKE '4246%'
              OR f.primary_naics LIKE '3255%'
              OR f.primary_naics LIKE '3271%'
              OR f.primary_naics LIKE '2211%'
              OR fc.produce_flag = 0
          )
        """
    ).fetchall()
    assert len(bad) == 0, f"Non-synthesis trap leaked: {[dict(r) for r in bad[:5]]}"

    # Classifier unit trap: Intel-like fab setting produce=1 + used_processed=1 + ancillary=1 (no sale_dist)
    cls_h2so4 = classify_facility_chemical(
        produce_flag=True,
        on_site_use_flag=True,
        sale_dist_flag=False,
        ancillary_flag=True,
        primary_naics="334413",
        facility_type="semiconductor_fab",
    )
    assert cls_h2so4.activity_role != "synthesis_producer"

    # Brick kiln trap: produce=1 + byproduct_only=True + sale_dist=0 on HF
    cls_brick = classify_facility_chemical(
        produce_flag=True,
        sale_dist_flag=False,
        byproduct_only=True,
        primary_naics="327120",
    )
    assert cls_brick.activity_role != "synthesis_producer"


def test_trap_pesticide_and_refinery_formulation_blenders_excluded_from_synthesis(db_conn: sqlite3.Connection) -> None:
    """F-04: Pesticide formulators (325320) blending NMP/solvents and petroleum refineries (324110)
    flagging fuel-blending formulation_flag=1 must NOT pollute commercial synthesis_producer pools."""
    pesticide_nmp_blenders = db_conn.execute(
        """
        SELECT f.facility_id, f.name, f.primary_naics, fc.cas_number, fc.formulation_flag
        FROM facility_chemicals fc
        JOIN facilities f ON f.facility_id = fc.facility_id
        WHERE fc.activity_role = 'synthesis_producer'
          AND f.primary_naics LIKE '325320%'
          AND fc.formulation_flag = 1
          AND fc.cas_number = '872-50-4'
        """
    ).fetchall()
    assert len(pesticide_nmp_blenders) == 0, (
        f"Pesticide formulators falsely marked as NMP synthesis_producer: {[dict(r) for r in pesticide_nmp_blenders]}"
    )

    refinery_fuel_blenders = db_conn.execute(
        """
        SELECT COUNT(*) FROM facility_chemicals fc
        JOIN facilities f ON f.facility_id = fc.facility_id
        WHERE fc.activity_role = 'synthesis_producer'
          AND f.primary_naics LIKE '324110%'
          AND (fc.formulation_flag = 1 OR fc.repackaging_flag = 1)
          AND fc.sale_dist_flag = 0
        """
    ).fetchone()[0]
    assert refinery_fuel_blenders == 0, (
        f"Found {refinery_fuel_blenders} captive fuel-blending 324110 refinery rows inside synthesis_producer"
    )


def test_trap_steel_mill_not_electronic_arsenic_producer(db_conn: sqlite3.Connection) -> None:
    """F-04: Direct-reduced iron steel mills (NAICS 331110, e.g. ArcelorMittal HBI) emitting trace
    incidental Arsenic (7440-38-2) must NOT be ranked as semiconductor Arsenic synthesis producers."""
    bad = db_conn.execute(
        """
        SELECT f.facility_id, f.name, f.primary_naics, fc.cas_number, fc.sale_dist_flag
        FROM facility_chemicals fc
        JOIN facilities f ON f.facility_id = fc.facility_id
        WHERE fc.cas_number = '7440-38-2'
          AND fc.activity_role = 'synthesis_producer'
          AND f.primary_naics LIKE '3311%'
        """
    ).fetchall()
    assert len(bad) == 0, f"Iron/steel mill falsely marked as Arsenic producer: {[dict(r) for r in bad]}"


def test_trap_tpc_port_neches_zombie_terminal_not_active_butadiene_producer(compiled_graph) -> None:
    """F-01: TPC Group Port Neches permanently ceased 1,3-Butadiene manufacturing after its Nov 27, 2019
    explosion and converted solely to a terminal (2024 EPA TRI 77651TXSPT212SP confirms NAICS 424690,
    0 synthesis edges). Neither 77651TXSPT212SP nor GLOBAL-US-TPC-PORT-NECHES may remain an active
    synthesis_producer of 106-99-0!"""
    bd_producers = compiled_graph.get_synthesis_producers("106-99-0")
    zombie_hits = [
        e for e in bd_producers
        if e.facility_id in {"77651TXSPT212SP", "GLOBAL-US-TPC-PORT-NECHES"}
        or "TPC" in (compiled_graph.facilities[e.facility_id].name or "").upper()
        and "PORT NECHES" in (compiled_graph.facilities[e.facility_id].name or "").upper()
    ]
    assert len(zombie_hits) == 0, (
        f"Post-explosion zombie terminal TPC Port Neches still active in 1,3-Butadiene producer pool: {zombie_hits}"
    )


# =============================================================================
# 2. ENTITY RESOLUTION, DOUBLE-COUNTING & CAPACITY SCALE HYGIENE
# =============================================================================


def test_no_us_physical_plant_double_counting_between_tri_and_global_staging(db_conn: sqlite3.Connection) -> None:
    """F-02: The same physical US chemical plant (e.g. Honeywell Geismar, Dow Plaquemine,
    Covestro Baytown, Daikin Decatur, Chemours Washington Works, Albemarle Silver Peak) must NOT
    exist as TWO separate rows (EPA TRIFID + GLOBAL-US-*) producing the same CAS number!"""
    rows = db_conn.execute(
        """
        SELECT f1.facility_id AS global_fid, f1.name AS global_name,
               f2.facility_id AS tri_fid, f2.name AS tri_name,
               fc1.cas_number
        FROM facilities f1
        JOIN facility_chemicals fc1 ON fc1.facility_id = f1.facility_id AND fc1.activity_role = 'synthesis_producer'
        JOIN facilities f2 ON f2.country = 'US' AND f2.source_system = 'epa_tri'
        JOIN facility_chemicals fc2 ON fc2.facility_id = f2.facility_id
             AND fc2.cas_number = fc1.cas_number
             AND fc2.activity_role = 'synthesis_producer'
        WHERE f1.country = 'US'
          AND f1.source_system != 'epa_tri'
          AND ABS(f1.latitude - f2.latitude) < 0.05
          AND ABS(f1.longitude - f2.longitude) < 0.05
          AND (
              LOWER(f2.name) LIKE '%' || LOWER(COALESCE(SUBSTR(f1.parent_company, 1, 6), 'ZZZZZZ')) || '%'
              OR LOWER(f1.name) LIKE '%' || LOWER(SUBSTR(f2.name, 1, 6)) || '%'
          )
        """
    ).fetchall()
    assert len(rows) == 0, (
        f"Found {len(rows)} double-counted US TRI <-> GLOBAL-US clone synthesis edges "
        f"(same physical site & same CAS!): {[dict(r) for r in rows[:6]]}"
    )


def test_capacity_weight_scale_consistency_between_tri_and_global(compiled_graph) -> None:
    """F-02: Global staged facility weights must not inflate 10x-50x above EPA TRI scale for
    world-scale US complexes (causing real EPA TRIFID shocks to vanish below 5% share!)."""
    # Compare max single-plant weight of TRI vs GLOBAL on major US commodity chemicals
    for cas in ("75-21-8", "7664-39-3", "107-21-1", "67-56-1"):
        edges = compiled_graph.get_synthesis_producers(cas)
        tri_max = max((e.estimated_capacity_weight for e in edges if e.source_system == "epa_tri_basic_plus"), default=0.0)
        glb_max = max((e.estimated_capacity_weight for e in edges if e.source_system != "epa_tri_basic_plus"), default=0.0)
        if tri_max > 0 and glb_max > 0:
            ratio = glb_max / tri_max
            assert ratio <= 5.0, (
                f"Weight scale distortion on {cas}: GLOBAL max={glb_max} vs TRI max={tri_max} (ratio={ratio:.1f}x > 5x)"
            )


def test_coordinates_valid_signed_wgs84(db_conn: sqlite3.Connection) -> None:
    """Trap 6: Zero unsigned positive US longitudes, zero Null Island (0,0), zero DDMMSS integer coords."""
    pos_us = db_conn.execute(
        "SELECT COUNT(*) FROM facilities WHERE country = 'US' AND longitude > 0 AND longitude < 140"
    ).fetchone()[0]
    null_island = db_conn.execute(
        "SELECT COUNT(*) FROM facilities WHERE ABS(latitude) < 1e-4 AND ABS(longitude) < 1e-4"
    ).fetchone()[0]
    assert pos_us == 0, f"Found {pos_us} US facilities with inverted positive longitude!"
    assert null_island == 0, f"Found {null_island} facilities on Null Island (0, 0)!"


# =============================================================================
# 3. PURITY-GRADE, POLYMORPH & POLYMER CAS ALIAS TRAPS
# =============================================================================


def test_trap_purity_grade_and_polymorph_separation(compiled_graph) -> None:
    """Trap 4:
    1) Electronic 6N HF substitute query must NEVER return industrial-grade HF plants.
    2) UHP Quartz (14808-60-7) and Generic/Synthetic Silica (7631-86-9) must remain separate CAS nodes.
    3) Key industrial polymer/polymorph CAS aliases (24937-16-4 PA-12 homopolymer, 60676-86-0 Fused Silica)
       must resolve in the graph/dossier instead of returning found_in_graph=False!"""
    # 1. Purity enforcement on HF
    hf_subs = rank_substitute_plants(
        compiled_graph,
        "7664-39-3",
        disrupted_facility_ids=["GLOBAL-JP-STELLA-IZUMIOTSU"],
        required_purity_grade="electronic_99_999",
    )
    assert all(c.purity_grade == "electronic_99_999" for c in hf_subs.candidates)
    assert hf_subs.excluded_purity_mismatch_count >= 1

    # 2. Separate polymorph CAS nodes despite identical PubChem CID 24261
    assert "14808-60-7" in compiled_graph.molecules
    assert "7631-86-9" in compiled_graph.molecules

    # 3. Polymer/polymorph CAS aliases must resolve cleanly in BOM stress-tester!
    dos = generate_bom_dossier(
        compiled_graph,
        [
            BomItem("24937-16-4", "industrial", label="Nylon-12 homopolymer alias"),
            BomItem("60676-86-0", "electronic_99_999", label="Fused Silica crucible alias"),
        ],
    )
    by_cas = {it.cas_number: it for it in dos.items}
    assert dos.bom_items_matched == 2, (
        f"Polymer/polymorph CAS aliases failed to resolve in BOM dossier! "
        f"Matched {dos.bom_items_matched}/2: {[(k, v.found_in_graph) for k, v in by_cas.items()]}"
    )


# =============================================================================
# 4. CSB INCIDENT ATTRIBUTION & SUBSTITUTE INCIDENT PENALTY
# =============================================================================


def test_csb_incident_matcher_zero_stopword_false_positives(db_conn: sqlite3.Connection) -> None:
    """F-03: CSB accidental releases must NOT be falsely attributed to unrelated companies via generic
    stopwords ('products', 'chemical', 'energy', 'gas', 'usa')."""
    known_bad_links = db_conn.execute(
        """
        SELECT i.incident_id, i.facility_name AS csb_name, f.facility_id, f.name AS tri_name
        FROM incidents i
        JOIN facilities f ON i.facility_id = f.facility_id
        WHERE i.source_system = 'csb'
          AND (
              (i.incident_id = 'CSB-REL-186' AND f.name LIKE '%STAINLESS%')
              OR (i.incident_id = 'CSB-REL-215' AND f.name LIKE '%NOURYON%')
              OR (i.incident_id = 'CSB-REL-285' AND f.name LIKE '%AIRGAS%')
              OR (i.incident_id = 'CSB-REL-99' AND f.name LIKE '%ALTERRA%')
              OR (i.incident_id = 'CSB-REL-338' AND f.name LIKE '%VIBRANTZ%')
              OR (i.incident_id = 'CSB-REL-405' AND f.name LIKE '%UNIVAR%')
          )
        """
    ).fetchall()
    assert len(known_bad_links) == 0, (
        f"Found {len(known_bad_links)} stopword false-positive CSB->TRI incident links: "
        f"{[dict(r) for r in known_bad_links]}"
    )


def test_substitute_ranker_flags_facilities_with_recorded_incidents(compiled_graph) -> None:
    """F-03: Facilities with recorded chemical safety incidents in `incidents` MUST carry an explicit
    incident warning (and risk penalty) when ranked as substitute suppliers."""
    # Find any synthesis producer that has >=1 incident in graph.incidents_by_facility
    checked = 0
    missing_warn = []
    for fid, incs in compiled_graph.incidents_by_facility.items():
        if not incs:
            continue
        edges = compiled_graph.synthesis_cas_by_facility.get(fid, [])
        if not edges:
            continue
        cas = edges[0].cas_number
        rep = rank_substitute_plants(compiled_graph, cas, limit=50)
        cand = next((c for c in rep.candidates if c.facility_id == fid), None)
        if cand is not None:
            checked += 1
            if not any("incident" in w.lower() for w in cand.warnings):
                missing_warn.append((fid, cand.facility_name, len(incs), cand.warnings))
        if checked >= 5:
            break
    assert checked > 0, "Expected at least one synthesis facility with recorded incidents"
    assert len(missing_warn) == 0, (
        f"Substitute ranker completely ignored recorded facility incidents on {len(missing_warn)}/{checked} plants: "
        f"{missing_warn[:3]}"
    )


# =============================================================================
# 5. PROPAGATOR REGION MATCHING & STOICHIOMETRY INTEGRITY
# =============================================================================


def test_propagator_region_matching_rejects_unsafe_substring_collisions(compiled_graph) -> None:
    """F-05: Shocking a 2-letter region like ('US', 'OR') or ('US', 'IN') must NOT match full state names
    containing that substring (e.g. 'North Carolina', 'Florida', 'Georgia', 'Indiana', 'Virginia')."""
    # Check directly against facilities that have full state names or mixed abbreviations
    from unbreak_anymolecule.graph.compiler import FacilityNode, StoichiometricPlantGraph
    from unbreak_anymolecule.graph.propagator import _resolve_disrupted_facilities

    mini = StoichiometricPlantGraph()
    for fid, st in [("F_OR", "OR"), ("F_NC", "North Carolina"), ("F_GA", "Georgia"), ("F_FL", "Florida"), ("F_LA", "LA"), ("F_AL", "Alabama"), ("F_OK", "Oklahoma")]:
        mini.facilities[fid] = FacilityNode(
            facility_id=fid, name=fid, parent_company=None, country="US",
            state_region=st, city="Test", latitude=35.0, longitude=-90.0,
            primary_naics="325110", facility_type="steam_cracker",
            epa_frs_id=None, echo_compliance_status=None,
            is_chokepoint_monitored=False, thermal_signature_expected=True,
            source_system="test", source_url="https://example.org",
        )
    hit_or = _resolve_disrupted_facilities(mini, ShockRequest(disrupted_regions=(("US", "OR"),)))
    assert hit_or == {"F_OR"}, f"Substring collision! ('US','OR') falsely hit: {hit_or}"
    hit_la = _resolve_disrupted_facilities(mini, ShockRequest(disrupted_regions=(("US", "LA"),)))
    assert hit_la == {"F_LA"}, f"Substring collision! ('US','LA') falsely hit: {hit_la}"


def test_stoichiometric_mass_conservation_and_no_missing_key_reactants(db_conn: sqlite3.Connection) -> None:
    """F-07: Industrial reactions must conserve mass (SUM(reactant mass_ratio) >= 0.85) and
    IND-POLY-080 (Butadiene hydrocyanation) must include Hydrogen Cyanide (74-90-8)."""
    violations = []
    for rx in db_conn.execute(
        "SELECT reaction_id, route_name FROM reactions WHERE source_system != 'ord'"
    ).fetchall():
        parts = db_conn.execute(
            "SELECT cas_number, role, mass_ratio_to_product FROM reaction_participants WHERE reaction_id = ?",
            (rx["reaction_id"],),
        ).fetchall()
        react_mrs = [p["mass_ratio_to_product"] for p in parts if p["role"] == "reactant" and p["mass_ratio_to_product"] is not None]
        if react_mrs and sum(react_mrs) < 0.85:
            violations.append((rx["reaction_id"], rx["route_name"], round(sum(react_mrs), 3)))
    assert len(violations) == 0, f"Mass conservation violations (sum reactant mass_ratio < 0.85): {violations}"

    # Verify HCN (74-90-8) is present in Butadiene Hydrocyanation (IND-POLY-080)
    hcn_row = db_conn.execute(
        "SELECT 1 FROM reaction_participants WHERE reaction_id = 'IND-POLY-080' AND cas_number = '74-90-8'"
    ).fetchone()
    assert hcn_row is not None, "IND-POLY-080 (Butadiene Hydrocyanation) is missing Hydrogen Cyanide (CAS 74-90-8)!"


# =============================================================================
# 6. VIIRS ORBITAL THERMAL INTEGRITY (SPATIAL BLEED & DOUBLE-COUNTING)
# =============================================================================


def test_viirs_zero_false_dark_and_zero_non_thermal_spatial_bleed(db_conn: sqlite3.Connection) -> None:
    """F-06:
    1) Zero ambient/non-thermal facilities (thermal_signature_expected=0) may be labeled `thermally_dark`.
    2) Non-thermal facilities (cryogenic ASUs, cleanrooms) must NOT be falsely labeled `active_thermal`
       due to distant 1-2.5km neighboring blast-furnace/cracker flare bleed."""
    false_dark = db_conn.execute(
        """
        SELECT COUNT(*) FROM thermal_observations t
        JOIN facilities f ON f.facility_id = t.facility_id
        WHERE f.thermal_signature_expected = 0 AND t.baseline_status = 'thermally_dark'
        """
    ).fetchone()[0]
    assert false_dark == 0, f"Found {false_dark} false thermally_dark alerts on non-thermal facilities!"

    bleed = db_conn.execute(
        """
        SELECT f.facility_id, f.name, f.facility_type, t.baseline_status, t.min_distance_km
        FROM thermal_observations t
        JOIN facilities f ON f.facility_id = t.facility_id
        WHERE f.thermal_signature_expected = 0 AND t.baseline_status != 'non_thermal_facility'
        """
    ).fetchall()
    assert len(bleed) == 0, (
        f"Spatial bleed! {len(bleed)} thermal_observations on thermal_signature_expected=0 facilities "
        f"were falsely labeled active/low_thermal: {[dict(r) for r in bleed[:5]]}"
    )


def test_viirs_daily_observations_do_not_double_count_7d_window(db_conn: sqlite3.Connection) -> None:
    """F-06: In `thermal_observations`, the latest_date row must store ONLY that single day's
    detections_count, NOT the cumulative 7-day window total overwriting the daily row!"""
    bad = []
    facs = db_conn.execute(
        """
        SELECT facility_id FROM thermal_observations
        WHERE detections_count > 0
        GROUP BY facility_id
        HAVING COUNT(*) >= 3
        """
    ).fetchall()
    for (fid,) in facs:
        rows = db_conn.execute(
            "SELECT observed_date, detections_count FROM thermal_observations WHERE facility_id = ? ORDER BY observed_date",
            (fid,),
        ).fetchall()
        prior_sum = sum(r["detections_count"] for r in rows[:-1])
        last_cnt = rows[-1]["detections_count"]
        # If latest single day >= sum of ALL previous days (when prior_sum >= 8), it's the 7d-overwrite bug
        if prior_sum >= 8 and last_cnt >= prior_sum:
            bad.append((fid, [(r["observed_date"], r["detections_count"]) for r in rows]))
    assert len(bad) == 0, (
        f"VIIRS 7d-window overwrite bug detected on {len(bad)} facilities (latest_date row holds 7d cumulative sum!): "
        f"{bad[:3]}"
    )


# =============================================================================
# 7. BLIND 7-CASE HISTORICAL CASCADE REPLAY BENCHMARK
# =============================================================================


def test_ground_truth_benchmark_json_integrity() -> None:
    """Verify blind ground-truth dossier itself has >= 6 real historical cases & 100% valid CAS digits."""
    data = json.loads(GROUND_TRUTH_PATH.read_text(encoding="utf-8"))
    cases = data["cases"]
    assert len(cases) >= 6
    for c in cases:
        assert len(c["citations"]) >= 3
        for m in c["primary_shock_cas"]:
            assert is_valid_cas(m["cas_number"])


def test_replay_case1_spruce_pine_helene_2024(compiled_graph) -> None:
    """HIST-01: 2024 Hurricane Helene Spruce Pine UHP Quartz halt must propagate 3+ hops to Si, TCS, SiCl4
    AND model outage_duration_days so a 14-day halt (<60-180d buffer) is distinguished from a 120-day halt."""
    sc = HistoricalReplayScenario(
        case_id="HIST-01-SPRUCE-PINE-2024",
        title="2024 Hurricane Helene — Spruce Pine UHP Quartz Halt",
        disruption_date="2024-09-26",
        disrupted_facility_ids=("GLOBAL-US-SIBELCO-SPRUCE-PINE", "GLOBAL-US-TQC-SPRUCE-PINE"),
        required_purity_grade="electronic_99_999",
        expected_affected_cas=("14808-60-7", "7440-21-3", "10025-78-2", "10026-04-7"),
        observed_lag_days_min=45,
        observed_lag_days_max=180,
        expected_min_hops=3,
        expected_min_cbi_score=75.0,
    )
    res = replay_historical_scenario(compiled_graph, sc, min_recall_to_pass=0.75)
    assert res.passed, f"HIST-01 failed: {res.failure_reasons}"

    # Verify ShockRequest supports outage_duration_days vs buffer comparison (14d real restart vs 120d halt)
    assert hasattr(ShockRequest, "outage_duration_days"), (
        "ShockRequest lacks outage_duration_days — cannot distinguish Sibelco's 14d buffer-absorbed halt from a 120d fab stoppage!"
    )
    short_res = propagate_shock(
        compiled_graph,
        ShockRequest(
            disrupted_facility_ids=("GLOBAL-US-SIBELCO-SPRUCE-PINE", "GLOBAL-US-TQC-SPRUCE-PINE"),
            required_purity_grade="electronic_99_999",
            outage_duration_days=14,
        ),
    )
    assert short_res.total_affected_molecules >= 4


def test_replay_case2_ukraine_neon_2022(compiled_graph) -> None:
    """HIST-02: 2022 Ukraine Neon halt (Ingas Mariupol + Cryoin Odesa) must hit CBI >= 70
    and reflect realistic 21-60d rare-gas cylinder buffers (NOT 4-day pipeline gas!)."""
    sc = HistoricalReplayScenario(
        case_id="HIST-02-UKRAINE-NEON-2022",
        title="2022 Ukraine Semiconductor-Grade Neon Halt",
        disruption_date="2022-02-24",
        disrupted_facility_ids=("GLOBAL-UA-INGAS-MARIUPOL", "GLOBAL-UA-CRYOIN-ODESA"),
        required_purity_grade="electronic_99_999",
        expected_affected_cas=("7440-01-9", "7439-90-9"),
        observed_lag_days_min=21,
        observed_lag_days_max=60,
        expected_min_hops=1,
        expected_min_cbi_score=70.0,
    )
    res = replay_historical_scenario(compiled_graph, sc, min_recall_to_pass=0.75)
    assert res.passed, f"HIST-02 failed: {res.failure_reasons}"
    assert res.predicted_lag_min_days is not None and res.predicted_lag_min_days >= 14, (
        f"HIST-02 Neon buffer too short ({res.predicted_lag_min_days}d): rare gases have 4-6 wk cylinder buffers, not 3d pipeline buffers!"
    )


def test_replay_case3_china_gallium_germanium_2023(compiled_graph) -> None:
    """HIST-03: 2023 China MOFCOM Gallium & Germanium export controls must reach GaAs, GaN, TMGa, GeCl4
    with >= 3 stoichiometric hops and CBI >= 80."""
    sc = HistoricalReplayScenario(
        case_id="HIST-03-CHINA-GA-GE-2023",
        title="2023 China Gallium & Germanium Export Controls",
        disruption_date="2023-07-03",
        disrupted_countries=("CN",),
        required_purity_grade="electronic_99_999",
        expected_affected_cas=("7440-55-3", "7440-56-4", "1445-79-0", "1303-00-0", "25617-97-4", "10038-98-9"),
        observed_lag_days_min=30,
        observed_lag_days_max=90,
        expected_min_hops=3,
        expected_min_cbi_score=80.0,
    )
    res = replay_historical_scenario(compiled_graph, sc, min_recall_to_pass=0.80)
    assert res.passed, f"HIST-03 failed: {res.failure_reasons}"


def test_replay_case4_evonik_marl_cdt_pa12_2012(compiled_graph) -> None:
    """HIST-04: 2012 Evonik Marl CDT explosion must demonstrate multi-hop propagation
    (CDT -> Cyclododecane -> CDON -> Laurolactam -> PA-12, >= 3 hops) and CBI >= 85!"""
    sc = HistoricalReplayScenario(
        case_id="HIST-04-EVONIK-MARL-PA12-2012",
        title="2012 Evonik Marl CDT Explosion -> PA-12",
        disruption_date="2012-03-31",
        disrupted_facility_ids=("GLOBAL-DE-EVONIK-MARL",),
        required_purity_grade=None,
        expected_affected_cas=("4904-61-4", "294-62-2", "830-13-7", "947-04-6", "25038-74-8"),
        observed_lag_days_min=14,
        observed_lag_days_max=45,
        expected_min_hops=3,
        expected_min_cbi_score=85.0,
    )
    res = replay_historical_scenario(compiled_graph, sc, min_recall_to_pass=0.80)
    assert res.passed, f"HIST-04 failed: {res.failure_reasons}"


def test_replay_case5a_winter_storm_uri_2021(compiled_graph) -> None:
    """HIST-05A: 2021 Winter Storm Uri (US TX + LA correlated freeze) must reach Ethylene, Propylene,
    EO, MEG, MDI, BPA, ECH, DGEBA Epoxy, and NMP with CBI >= 85."""
    sc = HistoricalReplayScenario(
        case_id="HIST-05A-WINTER-STORM-URI-2021",
        title="2021 Winter Storm Uri TX/LA Gulf Coast Freeze",
        disruption_date="2021-02-14",
        disrupted_regions=(("US", "TX"), ("US", "LA")),
        required_purity_grade=None,
        expected_affected_cas=("74-85-1", "115-07-1", "75-21-8", "107-21-1", "101-68-8", "80-05-7", "106-89-8", "1675-54-3", "872-50-4"),
        observed_lag_days_min=14,
        observed_lag_days_max=60,
        expected_min_hops=3,
        expected_min_cbi_score=85.0,
    )
    res = replay_historical_scenario(compiled_graph, sc, min_recall_to_pass=0.85)
    assert res.passed, f"HIST-05A failed: {res.failure_reasons}"


def test_replay_case5b_dow_plaquemine_eo_fire_via_real_trifid(compiled_graph) -> None:
    """HIST-05B: Replaying the 2023 Dow Plaquemine EO fire via its REAL EPA TRIFID (70765THDWCHIGHW)
    must detect both Ethylene Oxide (75-21-8) and downstream MEG (107-21-1) — fails if cloned/drowned!"""
    sc = HistoricalReplayScenario(
        case_id="HIST-05B-DOW-PLAQUEMINE-2023",
        title="2023 Dow Plaquemine Glycol-2 EO Fire (via real EPA TRIFID 70765THDWCHIGHW)",
        disruption_date="2023-07-14",
        disrupted_facility_ids=("70765THDWCHIGHW",),
        required_purity_grade=None,
        expected_affected_cas=("75-21-8", "107-21-1"),
        observed_lag_days_min=14,
        observed_lag_days_max=60,
        expected_min_hops=1,
        expected_min_cbi_score=55.0,
    )
    res = replay_historical_scenario(compiled_graph, sc, min_recall_to_pass=0.80)
    assert res.passed, f"HIST-05B Dow Plaquemine TRIFID replay failed: {res.failure_reasons}"


def test_replay_case6_japan_korea_electronic_hf_2019(compiled_graph) -> None:
    """HIST-06: 2019 Japan-South Korea Electronic-Grade HF & 6FDA export restrictions must hit
    HF (7664-39-3), 6FDA (1107-00-2), and SiF4 (7783-61-1) with >= 2 hops and CBI >= 85."""
    sc = HistoricalReplayScenario(
        case_id="HIST-06-JAPAN-KOREA-HF-2019",
        title="2019 Japan-South Korea Electronic-Grade HF / 6FDA Export Restrictions",
        disruption_date="2019-07-04",
        disrupted_countries=("JP",),
        required_purity_grade="electronic_99_999",
        expected_affected_cas=("7664-39-3", "1107-00-2", "7783-61-1"),
        observed_lag_days_min=14,
        observed_lag_days_max=35,
        expected_min_hops=2,
        expected_min_cbi_score=85.0,
    )
    res = replay_historical_scenario(compiled_graph, sc, min_recall_to_pass=0.85)
    assert res.passed, f"HIST-06 failed: {res.failure_reasons}"


# =============================================================================
# 8. ZERO-UPLOAD WEB APP CSP, FEATURE PARITY & SOLVER-DRIFT AUDIT
# =============================================================================


def test_web_app_zero_inline_style_csp_violations_and_valid_number_formatting() -> None:
    """F-08: web/index.html enforces `style-src 'self'`, so web/app.js must NOT inject inline
    `style="..."` attributes into DOM strings, and must format numbers with Number(...).toLocaleString()."""
    index_html = WEB_INDEX_PATH.read_text(encoding="utf-8")
    app_js = WEB_APP_PATH.read_text(encoding="utf-8")

    assert "style-src 'self'" in index_html
    inline_styles = re.findall(r'style\s*=\s*["\'][^"\']+["\']', app_js)
    assert len(inline_styles) == 0, (
        f"CSP violation! web/app.js injects {len(inline_styles)} inline style attributes under `style-src 'self'`: {inline_styles}"
    )

    bad_locale = re.findall(r"String\([^)]+\)\.toLocaleString\(\)", app_js)
    assert len(bad_locale) == 0, (
        f"Broken formatting: web/app.js calls .toLocaleString() on String() instead of Number(): {bad_locale}"
    )


def test_web_app_includes_upstream_chokepoint_tracer_regional_shocks_and_replay_backtest() -> None:
    """F-08: Zero-upload web app must match Python core capabilities:
    1) Reverse upstream Tier-3/4 chokepoint tracing in BOM scan
    2) Alternative-route evaluation + parentHhi in local shock propagator (eliminating 2x-3x Python-vs-JS drift!)
    3) Regional shock mode (e.g. TX/LA Winter Storm Uri)
    4) Reproducible Historical Shock Replay Backtest view."""
    index_html = WEB_INDEX_PATH.read_text(encoding="utf-8")
    app_js = WEB_APP_PATH.read_text(encoding="utf-8")

    assert "evaluateRouteAlternatives" in app_js, (
        "web/app.js local shock propagator omits evaluateRouteAlternatives (causing 2x-3x drift vs Python)!"
    )
    assert "parentHhiAfter" in app_js or "parentHhi" in app_js.split("let cbi = 0")[1][:700], (
        "web/app.js CBI scorer omits parent_company_hhi (diverging from Python propagator.py)!"
    )
    assert "traceUpstream" in app_js or "upstreamChokepoints" in app_js, (
        "web/app.js BOM scanner lacks reverse upstream Tier-3/4 chokepoint tracing!"
    )
    assert 'value="region"' in index_html, (
        "web/index.html Shock Simulator lacks regional shock mode (cannot simulate US TX/LA Winter Storm Uri)!"
    )
    assert "replay" in index_html.lower() and "backtest" in index_html.lower(), (
        "web/index.html Observatory lacks a reproducible Historical Shock Replay Backtest view!"
    )
