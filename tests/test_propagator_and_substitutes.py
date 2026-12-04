"""Unit tests for multi-hop shock propagation, substitute plant ranking, and alternative routes."""

from __future__ import annotations

import sqlite3

from unbreak_anymolecule.db import (
    init_db,
    upsert_facility,
    upsert_facility_chemical,
    upsert_molecule,
    upsert_reaction,
    upsert_thermal_observation,
)
from unbreak_anymolecule.graph import (
    ShockRequest,
    compile_alternative_routes,
    compile_graph,
    propagate_shock,
    rank_substitute_plants,
)


def _build_chain_graph() -> sqlite3.Connection:
    """Build a realistic 4-hop chain (Spruce Pine quartz -> Si -> SiHCl3 -> SiCl4 cycle -> Wafer)
    plus an alternative route test case (PA-12 via CDT vs castor-oil PA-11 / alternative route).
    """
    conn = init_db(":memory:")
    mols = [
        ("14808-60-7", "Ultra-High-Purity Quartz (SiO2)", "refined_mineral_quartz", ["semiconductor"], 1),
        ("7440-21-3", "Metallurgical / Electronic Silicon", "refined_mineral_quartz", ["semiconductor"], 1),
        ("10025-78-2", "Trichlorosilane (SiHCl3)", "industrial_gas", ["semiconductor"], 1),
        ("10026-04-7", "Silicon tetrachloride (SiCl4)", "electronic_wet_chemical", ["semiconductor"], 2),
        ("7803-62-5", "Silane (SiH4)", "industrial_gas", ["semiconductor"], 1),
        ("4904-61-4", "1,5,9-Cyclododecatriene (CDT)", "specialty_monomer_initiator", ["polymer"], 1),
        ("947-04-6", "Laurolactam", "specialty_monomer_initiator", ["polymer"], 1),
        ("25038-74-8", "Polyamide-12 (Nylon-12)", "bulk_polymer_precursor", ["polymer"], 1),
        ("106-99-0", "1,3-Butadiene", "industrial_gas", ["polymer"], 2),
        ("108-94-1", "Cyclohexanone", "bulk_polymer_precursor", ["polymer"], 2),
    ]
    for cas, name, scls, tags, tier in mols:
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

    facilities = [
        ("FAC-SP-SIBELCO", "Sibelco Spruce Pine", "Sibelco", "US", "NC", 35.91, -82.06, "212322", "quartz_mining_flotation", False, "No Violation"),
        ("FAC-SP-TQC", "The Quartz Corp Spruce Pine", "The Quartz Corp", "US", "NC", 35.92, -82.05, "212322", "quartz_mining_flotation", False, "No Violation"),
        ("FAC-NO-DRAG", "TQC Drag Quartz", "The Quartz Corp", "NO", "Nordland", 68.04, 16.08, "212322", "quartz_mining_flotation", False, "No Violation"),
        ("FAC-DE-MARL", "Evonik Marl CDT Unit", "Evonik", "DE", "NRW", 51.68, 7.10, "325199", "petrochemical_complex", True, "No Violation"),
        ("FAC-FR-MONT", "Arkema Mont CDT/Laurolactam", "Arkema", "FR", "NAQ", 43.41, -0.63, "325199", "petrochemical_complex", True, "No Violation"),
        ("FAC-JP-UBE", "UBE Industries Ube Complex", "UBE", "JP", "Yamaguchi", 33.94, 131.24, "325199", "petrochemical_complex", True, "No Violation"),
        ("FAC-US-DARK", "Unreliable Dark Plant", "DarkChem", "US", "TX", 29.70, -95.10, "325199", "petrochemical_complex", True, "High Priority Violator"),
        ("FAC-US-BLENDER", "CDT Formulator & Repackager", "BlendCorp", "US", "OH", 41.49, -81.69, "424690", "distributor_terminal", False, "No Violation"),
    ]
    for fid, name, parent, ctry, region, lat, lon, naics, ftype, therm, comp in facilities:
        upsert_facility(
            conn,
            {
                "facility_id": fid,
                "name": name,
                "parent_company": parent,
                "country": ctry,
                "state_region": region,
                "latitude": lat,
                "longitude": lon,
                "primary_naics": naics,
                "facility_type": ftype,
                "echo_compliance_status": comp,
                "is_chokepoint_monitored": True,
                "thermal_signature_expected": therm,
                "source_system": "verified_test_fixture",
                "source_url": f"https://example.org/{fid}",
            },
        )

    fc_rows = [
        ("FAC-SP-SIBELCO", "14808-60-7", "synthesis_producer", True, True, 70.0, 0.98, "electronic_99_999"),
        ("FAC-SP-TQC", "14808-60-7", "synthesis_producer", True, True, 20.0, 0.98, "electronic_99_999"),
        ("FAC-NO-DRAG", "14808-60-7", "synthesis_producer", True, True, 10.0, 0.95, "electronic_99_999"),
        ("FAC-DE-MARL", "4904-61-4", "synthesis_producer", True, True, 50.0, 0.98, "industrial"),
        ("FAC-FR-MONT", "4904-61-4", "synthesis_producer", True, True, 25.0, 0.95, "industrial"),
        ("FAC-JP-UBE", "4904-61-4", "synthesis_producer", True, True, 20.0, 0.95, "industrial"),
        ("FAC-US-DARK", "4904-61-4", "synthesis_producer", True, True, 5.0, 0.90, "industrial"),
        ("FAC-US-BLENDER", "4904-61-4", "formulator_blender", False, False, 100.0, 0.05, "industrial"),
        ("FAC-JP-UBE", "108-94-1", "synthesis_producer", True, True, 80.0, 0.95, "industrial"),
    ]
    for fid, cas, role, prod, sale, weight, conf, grade in fc_rows:
        upsert_facility_chemical(
            conn,
            {
                "facility_id": fid,
                "cas_number": cas,
                "reporting_year": 2024,
                "activity_role": role,
                "produce_flag": prod,
                "sale_dist_flag": sale,
                "formulation_flag": (role == "formulator_blender"),
                "estimated_capacity_weight": weight,
                "synthesis_confidence": conf,
                "purity_grade": grade,
                "source_system": "verified_test_fixture",
                "source_record_id": f"{fid}-{cas}",
                "source_url": f"https://example.org/{fid}",
            },
        )

    # Thermal status: FR and JP are active_thermal; US-DARK is thermally_dark
    for fid, status, cnt in [
        ("FAC-FR-MONT", "active_thermal", 5),
        ("FAC-JP-UBE", "active_thermal", 3),
        ("FAC-US-DARK", "thermally_dark", 0),
        ("FAC-NO-DRAG", "non_thermal_facility", 0),
    ]:
        upsert_thermal_observation(
            conn,
            {
                "obs_id": f"OBS-{fid}",
                "facility_id": fid,
                "observed_date": "2026-12-03",
                "satellite": "NOAA-20",
                "detections_count": cnt,
                "baseline_status": status,
                "raw_hash": "hash123",
                "source_url": "https://firms.modaps.eosdis.nasa.gov/",
            },
        )

    # Quartz -> Silicon -> SiHCl3 <-> SiCl4 (cycle!) -> SiH4
    upsert_reaction(
        conn,
        {
            "reaction_id": "RXN-Q-TO-SI",
            "route_name": "Carbothermic Quartz Reduction",
            "process_family": "arc_furnace",
            "target_cas": "7440-21-3",
            "yield_pct": 85.0,
            "temp_c": 1900.0,
            "purity_grade": "electronic_99_999",
            "qual_lead_time_days": 180,
            "capex_delta_class": "high",
            "source_system": "uspto_literature_curated",
            "source_ref": "Siemens-Polysilicon",
            "source_url": "https://example.org/si",
        },
        participants=[
            {"cas_number": "14808-60-7", "role": "reactant", "stoich_coeff": 1.0},
            {"cas_number": "7440-21-3", "role": "product", "stoich_coeff": 1.0},
        ],
    )
    upsert_reaction(
        conn,
        {
            "reaction_id": "RXN-SI-TO-TCS",
            "route_name": "Hydrochlorination of Silicon to SiHCl3",
            "process_family": "fluidized_bed",
            "target_cas": "10025-78-2",
            "yield_pct": 90.0,
            "temp_c": 300.0,
            "purity_grade": "electronic_99_999",
            "qual_lead_time_days": 120,
            "capex_delta_class": "medium",
            "source_system": "uspto_literature_curated",
            "source_ref": "TCS-Hydrochlorination",
            "source_url": "https://example.org/tcs",
        },
        participants=[
            {"cas_number": "7440-21-3", "role": "reactant", "stoich_coeff": 1.0},
            {"cas_number": "10025-78-2", "role": "product", "stoich_coeff": 1.0},
        ],
    )
    upsert_reaction(
        conn,
        {
            "reaction_id": "RXN-TCS-TO-SICL4",
            "route_name": "Siemens Polysilicon Deposition Byproduct SiCl4",
            "process_family": "cvd",
            "target_cas": "10026-04-7",
            "yield_pct": 75.0,
            "temp_c": 1100.0,
            "purity_grade": "electronic_99_999",
            "qual_lead_time_days": 150,
            "capex_delta_class": "high",
            "source_system": "uspto_literature_curated",
            "source_ref": "Siemens-CVD",
            "source_url": "https://example.org/sicl4",
        },
        participants=[
            {"cas_number": "10025-78-2", "role": "reactant", "stoich_coeff": 4.0},
            {"cas_number": "10026-04-7", "role": "product", "stoich_coeff": 3.0},
        ],
    )
    # Deliberate cycle edge: SiCl4 hydrogenation back to SiHCl3
    upsert_reaction(
        conn,
        {
            "reaction_id": "RXN-SICL4-RECYCLE-TCS",
            "route_name": "SiCl4 Hydrochlorination Recycle",
            "process_family": "hydrogenation",
            "target_cas": "10025-78-2",
            "yield_pct": 80.0,
            "temp_c": 500.0,
            "purity_grade": "electronic_99_999",
            "qual_lead_time_days": 90,
            "capex_delta_class": "medium",
            "source_system": "uspto_literature_curated",
            "source_ref": "SiCl4-Recycle",
            "source_url": "https://example.org/recycle",
        },
        participants=[
            {"cas_number": "10026-04-7", "role": "reactant", "stoich_coeff": 3.0},
            {"cas_number": "7440-21-3", "role": "reactant", "stoich_coeff": 1.0},
            {"cas_number": "10025-78-2", "role": "product", "stoich_coeff": 4.0},
        ],
    )
    upsert_reaction(
        conn,
        {
            "reaction_id": "RXN-TCS-TO-SIH4",
            "route_name": "Disproportionation of SiHCl3 to Silane (Union Carbide)",
            "process_family": "disproportionation",
            "target_cas": "7803-62-5",
            "yield_pct": 92.0,
            "temp_c": 80.0,
            "purity_grade": "electronic_99_999",
            "qual_lead_time_days": 180,
            "capex_delta_class": "high",
            "source_system": "uspto_literature_curated",
            "source_ref": "Union-Carbide-Silane",
            "source_url": "https://example.org/silane",
        },
        participants=[
            {"cas_number": "10025-78-2", "role": "reactant", "stoich_coeff": 4.0},
            {"cas_number": "7803-62-5", "role": "product", "stoich_coeff": 1.0},
        ],
    )

    # CDT -> Laurolactam (primary route) AND Cyclohexanone -> Laurolactam (alternative UBE route!)
    upsert_reaction(
        conn,
        {
            "reaction_id": "RXN-CDT-TO-LL",
            "route_name": "CDT Photonitrosation / Beckmann to Laurolactam",
            "process_family": "oximation_beckmann",
            "target_cas": "947-04-6",
            "yield_pct": 84.0,
            "temp_c": 120.0,
            "purity_grade": "industrial",
            "qual_lead_time_days": 90,
            "capex_delta_class": "medium",
            "source_system": "uspto_literature_curated",
            "source_ref": "Evonik-CDT-Route",
            "source_url": "https://example.org/cdt-ll",
        },
        participants=[
            {"cas_number": "4904-61-4", "role": "reactant", "stoich_coeff": 1.0},
            {"cas_number": "947-04-6", "role": "product", "stoich_coeff": 1.0},
        ],
    )
    upsert_reaction(
        conn,
        {
            "reaction_id": "RXN-CYCLOHEX-TO-LL",
            "route_name": "UBE Cyclohexanone + H2O2 + NH3 Peroxide Route to Laurolactam",
            "process_family": "peroxide_dimerization",
            "target_cas": "947-04-6",
            "yield_pct": 78.0,
            "temp_c": 95.0,
            "purity_grade": "industrial",
            "qual_lead_time_days": 120,
            "capex_delta_class": "high",
            "impurity_risk_flags": ["peroxide_safety_protocol"],
            "source_system": "uspto_literature_curated",
            "source_ref": "UBE-Cyclohexanone-Laurolactam",
            "source_url": "https://example.org/ube-ll",
        },
        participants=[
            {"cas_number": "108-94-1", "role": "reactant", "stoich_coeff": 2.0},
            {"cas_number": "947-04-6", "role": "product", "stoich_coeff": 1.0},
        ],
    )
    upsert_reaction(
        conn,
        {
            "reaction_id": "RXN-LL-TO-PA12",
            "route_name": "Ring-Opening Polymerization of Laurolactam to PA-12",
            "process_family": "polymerization",
            "target_cas": "25038-74-8",
            "yield_pct": 98.0,
            "temp_c": 280.0,
            "purity_grade": "industrial",
            "qual_lead_time_days": 120,
            "capex_delta_class": "low",
            "source_system": "uspto_literature_curated",
            "source_ref": "PA12-ROP",
            "source_url": "https://example.org/pa12",
        },
        participants=[
            {"cas_number": "947-04-6", "role": "reactant", "stoich_coeff": 1.0},
            {"cas_number": "25038-74-8", "role": "product", "stoich_coeff": 1.0},
        ],
    )
    conn.commit()
    return conn


def test_spruce_pine_4hop_cascade_and_cycle_safety() -> None:
    conn = _build_chain_graph()
    graph = compile_graph(conn)

    res = propagate_shock(
        graph,
        ShockRequest(
            disrupted_regions=(("US", "NC"),),
            required_purity_grade="electronic_99_999",
            max_hops=6,
        ),
    )
    assert set(res.disrupted_facility_ids) == {"FAC-SP-SIBELCO", "FAC-SP-TQC"}
    assert res.max_hops_reached == 3  # Quartz(0) -> Si(1) -> TCS(2) -> SiCl4 & SiH4 (3)
    assert res.cbi_underwriting_score >= 75.0
    assert res.cbi_risk_band in {"high", "critical_extreme"}

    by_cas = {h.cas_number: h for h in res.hops}
    assert by_cas["14808-60-7"].hop_distance == 0
    assert abs(by_cas["14808-60-7"].affected_capacity_share - 0.90) < 1e-4
    # Post-shock only Norway remains -> Facility HHI jumps to 10000
    assert by_cas["14808-60-7"].facility_hhi_after == 10000.0
    assert by_cas["7440-21-3"].hop_distance == 1
    assert by_cas["10025-78-2"].hop_distance == 2
    assert by_cas["7803-62-5"].hop_distance == 3
    # Monotonic buffer accumulation along chain
    assert by_cas["14808-60-7"].min_days_to_stockout < by_cas["7440-21-3"].min_days_to_stockout
    assert by_cas["7440-21-3"].min_days_to_stockout < by_cas["10025-78-2"].min_days_to_stockout
    conn.close()


def test_substitute_plant_ranker_excludes_blenders_and_penalizes_dark_plants() -> None:
    conn = _build_chain_graph()
    graph = compile_graph(conn)

    report = rank_substitute_plants(
        graph,
        target_cas="4904-61-4",
        disrupted_facility_ids=["FAC-DE-MARL"],
    )
    assert report.excluded_non_synthesis_count == 1  # FAC-US-BLENDER excluded!
    ids = [c.facility_id for c in report.candidates]
    assert "FAC-US-BLENDER" not in ids
    assert "FAC-DE-MARL" not in ids
    assert ids[0] == "FAC-FR-MONT"  # Highest capacity + active_thermal + clean compliance + geo diversified
    assert ids[-1] == "FAC-US-DARK"  # Penalized for thermally_dark + High Priority Violator
    dark = next(c for c in report.candidates if c.facility_id == "FAC-US-DARK")
    assert "viirs_thermally_dark_alert" in dark.warnings
    assert any("compliance_flag" in w for w in dark.warnings)
    conn.close()


def test_alternative_route_compiler_identifies_shock_free_ube_route() -> None:
    conn = _build_chain_graph()
    graph = compile_graph(conn)

    alt = compile_alternative_routes(
        graph,
        target_cas="947-04-6",
        disrupted_cas_set=["4904-61-4"],  # CDT disrupted
        disrupted_facility_ids=["FAC-DE-MARL"],
    )
    assert alt.total_routes_evaluated == 2
    assert alt.shock_free_routes_count == 1
    assert alt.routes[0].reaction_id == "RXN-CYCLOHEX-TO-LL"
    assert alt.routes[0].is_shock_free is True
    assert alt.routes[0].precursor_availability_score == 1.0
    assert alt.routes[1].reaction_id == "RXN-CDT-TO-LL"
    assert alt.routes[1].is_shock_free is False
    assert "4904-61-4" in alt.routes[1].impacted_inputs
    conn.close()
