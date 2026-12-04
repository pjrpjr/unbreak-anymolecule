"""Unit tests for historical replay engine, BOM dossier generator, and static bundle exporter."""

from __future__ import annotations

import json
from pathlib import Path

from unbreak_anymolecule.db import (
    init_db,
    upsert_facility,
    upsert_facility_chemical,
    upsert_incident,
    upsert_molecule,
    upsert_reaction,
    upsert_rekor_proof,
    upsert_thermal_observation,
)
from unbreak_anymolecule.dossier import BomItem, generate_bom_dossier, render_dossier_markdown
from unbreak_anymolecule.export import export_static_bundles
from unbreak_anymolecule.graph import compile_graph
from unbreak_anymolecule.replay import (
    HistoricalReplayScenario,
    replay_historical_scenario,
    run_replay_suite,
)


def _make_mini_db(db_path: Path | str = ":memory:"):
    conn = init_db(db_path)
    mols = [
        ("14808-60-7", "Ultra-High-Purity Quartz (SiO2)", "refined_mineral_quartz", ["semiconductor"], 1),
        ("7440-21-3", "Electronic Silicon", "refined_mineral_quartz", ["semiconductor"], 1),
        ("10025-78-2", "Trichlorosilane (SiHCl3)", "industrial_gas", ["semiconductor"], 1),
        ("4904-61-4", "1,5,9-Cyclododecatriene (CDT)", "specialty_monomer_initiator", ["polymer"], 1),
        ("947-04-6", "Laurolactam", "specialty_monomer_initiator", ["polymer"], 1),
        ("25038-74-8", "Polyamide-12", "bulk_polymer_precursor", ["polymer"], 1),
        ("108-94-1", "Cyclohexanone", "bulk_polymer_precursor", ["polymer"], 2),
    ]
    for cas, name, scls, tags, tier in mols:
        upsert_molecule(
            conn,
            {
                "cas_number": cas,
                "name": name,
                "pubchem_cid": 1000 + tier,
                "storage_class": scls,
                "sector_tags": tags,
                "criticality_tier": tier,
                "source_system": "pubchem",
                "source_record_id": cas,
                "source_url": f"https://pubchem.ncbi.nlm.nih.gov/compound/{cas}",
            },
        )

    facs = [
        ("FAC-SP1", "Sibelco Spruce Pine", "Sibelco", "US", "NC", 35.91, -82.06, "212322", "quartz_mining_flotation", True, False),
        ("FAC-SP2", "TQC Spruce Pine", "TQC", "US", "NC", 35.92, -82.05, "212322", "quartz_mining_flotation", True, False),
        ("FAC-NO1", "TQC Drag", "TQC", "NO", "Nordland", 68.04, 16.08, "212322", "quartz_mining_flotation", True, False),
        ("FAC-DE1", "Evonik Marl CDT", "Evonik", "DE", "NRW", 51.68, 7.10, "325199", "petrochemical_complex", True, True),
        ("FAC-FR1", "Arkema Mont CDT", "Arkema", "FR", "NAQ", 43.41, -0.63, "325199", "petrochemical_complex", True, True),
        ("FAC-FAB1", "Chip Fab", "ChipCo", "US", "AZ", 33.30, -111.84, "334413", "semiconductor_fab", False, False),
    ]
    for fid, name, parent, ctry, reg, lat, lon, naics, ftype, choke, therm in facs:
        upsert_facility(
            conn,
            {
                "facility_id": fid,
                "name": name,
                "parent_company": parent,
                "country": ctry,
                "state_region": reg,
                "latitude": lat,
                "longitude": lon,
                "primary_naics": naics,
                "facility_type": ftype,
                "is_chokepoint_monitored": choke,
                "thermal_signature_expected": therm,
                "source_system": "test_fixture",
                "source_url": f"https://example.org/{fid}",
            },
        )

    fcs = [
        ("FAC-SP1", "14808-60-7", "synthesis_producer", True, True, 70.0, 0.98, "electronic_99_999"),
        ("FAC-SP2", "14808-60-7", "synthesis_producer", True, True, 20.0, 0.98, "electronic_99_999"),
        ("FAC-NO1", "14808-60-7", "synthesis_producer", True, True, 10.0, 0.95, "electronic_99_999"),
        ("FAC-DE1", "4904-61-4", "synthesis_producer", True, True, 55.0, 0.98, "industrial"),
        ("FAC-FR1", "4904-61-4", "synthesis_producer", True, True, 45.0, 0.95, "industrial"),
        ("FAC-FAB1", "14808-60-7", "on_site_reactant", False, False, 50.0, 0.05, "electronic_99_999"),
    ]
    for fid, cas, role, prod, sale, w, conf, grade in fcs:
        upsert_facility_chemical(
            conn,
            {
                "facility_id": fid,
                "cas_number": cas,
                "reporting_year": 2024,
                "activity_role": role,
                "produce_flag": prod,
                "sale_dist_flag": sale,
                "reactant_flag": (role == "on_site_reactant"),
                "estimated_capacity_weight": w,
                "synthesis_confidence": conf,
                "purity_grade": grade,
                "source_system": "test_fixture",
                "source_record_id": f"{fid}-{cas}",
                "source_url": f"https://example.org/{fid}",
            },
        )

    rxns = [
        ("RXN-1", "Quartz Reduction", "arc_furnace", "7440-21-3", "electronic_99_999", 180, "high", [("14808-60-7", "reactant")]),
        ("RXN-2", "Si Hydrochlorination", "fluidized_bed", "10025-78-2", "electronic_99_999", 120, "medium", [("7440-21-3", "reactant")]),
        ("RXN-3", "CDT to Laurolactam", "beckmann", "947-04-6", "industrial", 90, "medium", [("4904-61-4", "reactant")]),
        ("RXN-4", "Cyclohexanone to Laurolactam", "peroxide", "947-04-6", "industrial", 120, "high", [("108-94-1", "reactant")]),
        ("RXN-5", "Laurolactam to PA-12", "polymerization", "25038-74-8", "industrial", 90, "low", [("947-04-6", "reactant")]),
    ]
    for rid, name, fam, tgt, grade, qdays, capex, parts in rxns:
        upsert_reaction(
            conn,
            {
                "reaction_id": rid,
                "route_name": name,
                "process_family": fam,
                "target_cas": tgt,
                "yield_pct": 88.0,
                "purity_grade": grade,
                "qual_lead_time_days": qdays,
                "capex_delta_class": capex,
                "source_system": "uspto_literature_curated",
                "source_ref": rid,
                "source_url": f"https://example.org/{rid}",
            },
            participants=[
                {"cas_number": cas, "role": role, "stoich_coeff": 1.0} for cas, role in parts
            ]
            + [{"cas_number": tgt, "role": "product", "stoich_coeff": 1.0}],
        )

    upsert_thermal_observation(
        conn,
        {
            "obs_id": "OBS-DE1",
            "facility_id": "FAC-DE1",
            "observed_date": "2026-12-03",
            "satellite": "NOAA-20",
            "detections_count": 3,
            "max_frp_mw": 14.2,
            "mean_bright_ti4_k": 340.5,
            "min_distance_km": 0.5,
            "baseline_status": "active_thermal",
            "raw_hash": "a" * 64,
            "source_url": "https://firms.modaps.eosdis.nasa.gov/",
        },
    )
    upsert_incident(
        conn,
        {
            "incident_id": "INC-MARL-2012",
            "facility_id": "FAC-DE1",
            "facility_name": "Evonik Marl CDT",
            "country": "DE",
            "state_region": "NRW",
            "incident_date": "2012-03-31",
            "severity": "critical",
            "status": "completed",
            "affected_cas_list": ["4904-61-4", "947-04-6", "25038-74-8"],
            "summary": "CDT plant explosion disrupting global PA-12 supply.",
            "source_system": "historical_verified",
            "source_record_id": "MARL-2012",
            "source_url": "https://example.org/marl",
        },
    )
    upsert_rekor_proof(
        conn,
        {
            "proof_id": "REKOR-TEST-1",
            "artifact_type": "viirs_thermal_snapshot",
            "artifact_path": "data/viirs_snapshots/test.json",
            "artifact_sha256": "b" * 64,
            "rekor_log_index": 4114953400,
            "rekor_uuid": "uuid-test",
            "integrated_time": 1796300000,
            "rekor_url": "https://rekor.sigstore.dev/api/v1/log/entries?logIndex=4114953400",
            "verified_online": True,
        },
    )
    conn.commit()
    return conn


def test_historical_replay_engine_passes_and_scores_metrics() -> None:
    conn = _make_mini_db()
    graph = compile_graph(conn)

    sc1 = HistoricalReplayScenario(
        case_id="CASE-SPRUCE-PINE",
        title="2024 Spruce Pine Quartz Hurricane Halt",
        disruption_date="2024-09-27",
        disrupted_regions=(("US", "NC"),),
        required_purity_grade="electronic_99_999",
        expected_affected_cas=("14808-60-7", "7440-21-3", "10025-78-2"),
        observed_lag_days_min=30,
        observed_lag_days_max=150,
        expected_min_hops=2,
        expected_min_cbi_score=65.0,
    )
    sc2 = HistoricalReplayScenario(
        case_id="CASE-EVONIK-MARL",
        title="2012 Evonik Marl CDT Explosion",
        disruption_date="2012-03-31",
        disrupted_facility_ids=("FAC-DE1",),
        expected_affected_cas=("4904-61-4", "947-04-6", "25038-74-8"),
        observed_lag_days_min=14,
        observed_lag_days_max=90,
        expected_min_hops=2,
        expected_min_cbi_score=50.0,
    )

    score1 = replay_historical_scenario(graph, sc1)
    assert score1.passed is True
    assert score1.cas_recall == 1.0
    assert score1.lag_window_overlaps is True

    suite = run_replay_suite(graph, [sc1, sc2])
    assert suite["total_cases"] == 2
    assert suite["passed_cases"] == 2
    assert suite["pass_rate"] == 1.0
    conn.close()


def test_bom_dossier_generator_json_and_markdown() -> None:
    conn = _make_mini_db()
    graph = compile_graph(conn)

    dossier = generate_bom_dossier(
        graph,
        [
            BomItem(cas_number="14808-60-7", required_purity_grade="electronic_99_999"),
            BomItem(cas_number="25038-74-8", required_purity_grade="industrial"),
            BomItem(cas_number="9999-99-9", label="Unknown CAS"),
        ],
    )
    assert dossier.bom_items_evaluated == 3
    assert dossier.bom_items_matched == 2
    assert dossier.portfolio_cbi_score >= 60.0
    assert dossier.highest_risk_cas == "14808-60-7"

    # PA-12 item should uncover upstream CDT chokepoint!
    pa12 = next(it for it in dossier.items if it.cas_number == "25038-74-8")
    upstream_cas = {u.upstream_cas for u in pa12.upstream_chokepoints}
    assert "4904-61-4" in upstream_cas

    # Quartz item must report 1 excluded non-synthesis site (FAC-FAB1)
    quartz = next(it for it in dossier.items if it.cas_number == "14808-60-7")
    assert quartz.excluded_non_synthesis_sites == 1

    md = render_dossier_markdown(dossier)
    assert "# Confidential CAS-BOM Cascade Stress-Test" in md
    assert "14808-60-7" in md
    assert "Sibelco Spruce Pine" in md
    conn.close()


def test_static_bundle_exporter_writes_deterministic_json(tmp_path: Path) -> None:
    conn = _make_mini_db()
    out_dir = tmp_path / "web_data"
    meta = export_static_bundles(conn, out_dir)

    assert meta["molecules_exported"] == 7
    assert meta["chokepoints_exported"] == 5
    assert meta["rekor_proofs_exported"] == 1

    gb = json.loads((out_dir / "graph_bundle.json").read_text(encoding="utf-8"))
    assert "14808-60-7" in gb["molecules"]
    assert gb["molecules"]["14808-60-7"]["excluded_non_synthesis"] == 1
    # FAC-FAB1 is not a producer or chokepoint -> excluded from client bundle producers
    assert all(p["fid"] != "FAC-FAB1" for p in gb["molecules"]["14808-60-7"]["producers"])

    cl = json.loads((out_dir / "chokepoints_live.json").read_text(encoding="utf-8"))
    assert cl["monitored_complexes_count"] == 5
    assert cl["rekor_proofs_count"] == 1
    assert cl["incidents_count"] == 1
    conn.close()
