"""Unit tests for SQLite substrate schema, provenance constraints, and graph compiler."""

from __future__ import annotations

import sqlite3

import pytest

from unbreak_anymolecule.db import (
    get_substrate_stats,
    init_db,
    upsert_facility,
    upsert_facility_chemical,
    upsert_molecule,
    upsert_reaction,
    upsert_thermal_observation,
)
from unbreak_anymolecule.graph import compile_graph, compute_hhi


def _seed_sample_db() -> sqlite3.Connection:
    conn = init_db(":memory:")
    molecules = [
        ("7789-75-5", "Fluorspar (CaF2)", "refined_mineral_quartz", ["semiconductor", "specialty_chem"], 1),
        ("7664-39-3", "Hydrogen fluoride", "electronic_wet_chemical", ["semiconductor", "battery"], 1),
        ("21324-40-3", "Lithium hexafluorophosphate", "electronic_wet_chemical", ["battery"], 1),
    ]
    for cas, name, scls, tags, tier in molecules:
        upsert_molecule(
            conn,
            {
                "cas_number": cas,
                "name": name,
                "storage_class": scls,
                "sector_tags": tags,
                "criticality_tier": tier,
                "source_system": "pubchem",
                "source_record_id": cas,
                "source_url": f"https://pubchem.ncbi.nlm.nih.gov/compound/{cas}",
            },
        )

    # Plant A: verified electronic HF producer (with two reporting years to test deduplication!)
    upsert_facility(
        conn,
        {
            "facility_id": "FAC-SYNTH-JP1",
            "name": "Stella Chemifa Izumi Plant",
            "parent_company": "Stella Chemifa",
            "country": "JP",
            "state_region": "Osaka",
            "latitude": 34.50,
            "longitude": 135.40,
            "primary_naics": "325180",
            "facility_type": "electronic_chemical_purification",
            "is_chokepoint_monitored": True,
            "thermal_signature_expected": False,
            "source_system": "verified_test_fixture",
            "source_url": "https://example.org/jp1",
        },
    )
    # Plant B: verified US industrial HF producer
    upsert_facility(
        conn,
        {
            "facility_id": "FAC-SYNTH-US1",
            "name": "Honeywell Geismar Complex",
            "parent_company": "Honeywell",
            "country": "US",
            "state_region": "LA",
            "latitude": 30.22,
            "longitude": -91.02,
            "primary_naics": "325180",
            "facility_type": "petrochemical_complex",
            "is_chokepoint_monitored": True,
            "thermal_signature_expected": True,
            "source_system": "epa_tri",
            "source_url": "https://data.epa.gov/efservice/TRI_FACILITY",
        },
    )
    # Plant C: Semiconductor fab (consumer — MUST BE EXCLUDED from synthesis pool!)
    upsert_facility(
        conn,
        {
            "facility_id": "FAC-FAB-US2",
            "name": "Semiconductor Fab Oregon",
            "parent_company": "ChipCo",
            "country": "US",
            "state_region": "OR",
            "latitude": 45.54,
            "longitude": -122.92,
            "primary_naics": "334413",
            "facility_type": "semiconductor_fab",
            "source_system": "epa_tri",
            "source_url": "https://data.epa.gov/efservice/TRI_FACILITY",
        },
    )
    # Plant D: Chemical repackager/blender (MUST BE EXCLUDED from synthesis pool!)
    upsert_facility(
        conn,
        {
            "facility_id": "FAC-BLEND-US3",
            "name": "Acid Repackaging Terminal",
            "parent_company": "DistCo",
            "country": "US",
            "state_region": "TX",
            "latitude": 29.74,
            "longitude": -95.20,
            "primary_naics": "424690",
            "facility_type": "distributor_terminal",
            "source_system": "epa_tri",
            "source_url": "https://data.epa.gov/efservice/TRI_FACILITY",
        },
    )

    # Reporting years 2022 and 2023 for JP1 -> compiler must deduplicate to latest year (2023)
    for yr, w in [(2022, 60.0), (2023, 80.0)]:
        upsert_facility_chemical(
            conn,
            {
                "facility_id": "FAC-SYNTH-JP1",
                "cas_number": "7664-39-3",
                "reporting_year": yr,
                "activity_role": "synthesis_producer",
                "produce_flag": True,
                "sale_dist_flag": True,
                "estimated_capacity_weight": w,
                "synthesis_confidence": 0.96,
                "purity_grade": "electronic_99_999",
                "source_system": "verified_test_fixture",
                "source_record_id": f"JP1-{yr}",
                "source_url": "https://example.org/jp1",
            },
        )
    upsert_facility_chemical(
        conn,
        {
            "facility_id": "FAC-SYNTH-US1",
            "cas_number": "7664-39-3",
            "reporting_year": 2023,
            "activity_role": "synthesis_producer",
            "produce_flag": True,
            "sale_dist_flag": True,
            "estimated_capacity_weight": 120.0,
            "synthesis_confidence": 0.95,
            "purity_grade": "industrial",
            "source_system": "epa_tri",
            "source_record_id": "US1-2023",
            "source_url": "https://data.epa.gov/efservice/TRI_REPORTING_FORM",
        },
    )
    upsert_facility_chemical(
        conn,
        {
            "facility_id": "FAC-FAB-US2",
            "cas_number": "7664-39-3",
            "reporting_year": 2023,
            "activity_role": "on_site_reactant",
            "produce_flag": False,
            "reactant_flag": True,
            "estimated_capacity_weight": 50.0,
            "synthesis_confidence": 0.05,
            "purity_grade": "electronic_99_999",
            "source_system": "epa_tri",
            "source_record_id": "US2-2023",
            "source_url": "https://data.epa.gov/efservice/TRI_REPORTING_FORM",
        },
    )
    upsert_facility_chemical(
        conn,
        {
            "facility_id": "FAC-BLEND-US3",
            "cas_number": "7664-39-3",
            "reporting_year": 2023,
            "activity_role": "formulator_blender",
            "produce_flag": False,
            "repackaging_flag": True,
            "estimated_capacity_weight": 90.0,
            "synthesis_confidence": 0.05,
            "purity_grade": "industrial",
            "source_system": "epa_tri",
            "source_record_id": "US3-2023",
            "source_url": "https://data.epa.gov/efservice/TRI_REPORTING_FORM",
        },
    )

    upsert_reaction(
        conn,
        {
            "reaction_id": "RXN-HF-FROM-CAF2",
            "route_name": "Acid-grade Fluorspar + H2SO4 Kiln",
            "process_family": "acidulation",
            "target_cas": "7664-39-3",
            "yield_pct": 92.0,
            "temp_c": 250.0,
            "purity_grade": "industrial",
            "qual_lead_time_days": 90,
            "capex_delta_class": "medium",
            "source_system": "uspto_literature_curated",
            "source_ref": "Ullmann Encyclopedia HF",
            "source_url": "https://doi.org/10.1002/14356007.a11_307",
        },
        participants=[
            {"cas_number": "7789-75-5", "role": "reactant", "stoich_coeff": 1.0, "mass_ratio_to_product": 1.95},
            {"cas_number": "7664-39-3", "role": "product", "stoich_coeff": 2.0, "mass_ratio_to_product": 1.0},
        ],
    )
    upsert_reaction(
        conn,
        {
            "reaction_id": "RXN-LIPF6-FROM-HF",
            "route_name": "PF5 + LiF in Anhydrous HF",
            "process_family": "fluorination",
            "target_cas": "21324-40-3",
            "yield_pct": 88.0,
            "temp_c": 25.0,
            "purity_grade": "battery_grade",
            "qual_lead_time_days": 150,
            "capex_delta_class": "high",
            "impurity_risk_flags": ["trace_water_hf_degradation"],
            "source_system": "uspto_literature_curated",
            "source_ref": "US6162413A",
            "source_url": "https://patents.google.com/patent/US6162413A",
        },
        participants=[
            {"cas_number": "7664-39-3", "role": "reactant", "stoich_coeff": 6.0, "mass_ratio_to_product": 0.79},
            {"cas_number": "21324-40-3", "role": "product", "stoich_coeff": 1.0, "mass_ratio_to_product": 1.0},
        ],
    )

    upsert_thermal_observation(
        conn,
        {
            "obs_id": "OBS-US1-2026-12-03",
            "facility_id": "FAC-SYNTH-US1",
            "observed_date": "2026-12-03",
            "satellite": "NOAA-20",
            "detections_count": 4,
            "max_frp_mw": 18.5,
            "mean_bright_ti4_k": 342.1,
            "min_distance_km": 0.42,
            "baseline_status": "active_thermal",
            "raw_hash": "abc123",
            "source_url": "https://firms.modaps.eosdis.nasa.gov/",
        },
    )
    conn.commit()
    return conn


def test_schema_enforces_check_constraints() -> None:
    conn = init_db(":memory:")
    with pytest.raises(sqlite3.IntegrityError):
        upsert_facility(
            conn,
            {
                "facility_id": "BAD-COORD",
                "name": "Invalid Plant",
                "country": "US",
                "latitude": 120.0,  # out of range
                "longitude": 0.0,
                "source_system": "test",
                "source_url": "https://example.org",
            },
        )
    conn.close()


def test_graph_compiler_excludes_blenders_and_deduplicates_years() -> None:
    conn = _seed_sample_db()
    stats = get_substrate_stats(conn)
    assert stats["molecules"] == 3
    assert stats["facilities"] == 4

    graph = compile_graph(conn)
    producers = graph.get_synthesis_producers("7664-39-3")
    producer_ids = {p.facility_id for p in producers}
    assert producer_ids == {"FAC-SYNTH-JP1", "FAC-SYNTH-US1"}
    # Multi-year deduplication: JP1 must appear once with 2023 weight=80.0
    jp1_edge = next(p for p in producers if p.facility_id == "FAC-SYNTH-JP1")
    assert jp1_edge.reporting_year == 2023
    assert jp1_edge.estimated_capacity_weight == 80.0

    # Fab and blender must be quarantined in excluded pool
    excluded_ids = {e.facility_id for e in graph.excluded_non_synthesis_by_cas["7664-39-3"]}
    assert excluded_ids == {"FAC-FAB-US2", "FAC-BLEND-US3"}

    # Purity filter: only JP1 qualifies for electronic_99_999
    elec_producers = graph.get_synthesis_producers("7664-39-3", required_purity_grade="electronic_99_999")
    assert [p.facility_id for p in elec_producers] == ["FAC-SYNTH-JP1"]
    conn.close()


def test_compute_hhi_edge_cases() -> None:
    assert compute_hhi({}) == 10000.0
    assert compute_hhi({"A": 100.0}) == 10000.0
    assert compute_hhi({"A": 50.0, "B": 50.0}) == 5000.0
    assert compute_hhi({"A": 25.0, "B": 25.0, "C": 25.0, "D": 25.0}) == 2500.0
