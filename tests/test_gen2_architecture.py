"""Gen-2 architectural regression tests for entity dedup, classifier hardening, CSB, VIIRS, and propagator."""

from __future__ import annotations

import json
from pathlib import Path

from unbreak_anymolecule.chem import classify_facility_chemical, infer_storage_class
from unbreak_anymolecule.db import (
    init_db,
    upsert_facility,
    upsert_facility_chemical,
    upsert_incident,
    upsert_molecule,
    upsert_reaction,
)
from unbreak_anymolecule.graph import (
    ShockRequest,
    compile_graph,
    propagate_shock,
    rank_substitute_plants,
)
from unbreak_anymolecule.ingest.csb import _match_facility
from unbreak_anymolecule.ingest.staging_merge import merge_staging_directory
from unbreak_anymolecule.ingest.viirs import ingest_viirs_thermal_heartbeats


def test_gen2_classifier_blocks_pesticide_refinery_and_steel_mill_leaks() -> None:
    # 325320 pesticide formulator blending NMP
    pest = classify_facility_chemical(
        produce_flag=True,
        sale_dist_flag=True,
        formulation_flag=True,
        primary_naics="325320",
        cas_number="872-50-4",
    )
    assert pest.activity_role == "formulator_blender"

    # 324110 refinery captive fuel-blending stream
    ref = classify_facility_chemical(
        produce_flag=True,
        sale_dist_flag=False,
        formulation_flag=True,
        primary_naics="324110",
        cas_number="108-88-3",
    )
    assert ref.activity_role == "formulator_blender"

    # 331110 direct-reduced iron steel mill emitting incidental Arsenic
    steel = classify_facility_chemical(
        produce_flag=True,
        sale_dist_flag=True,
        primary_naics="331110",
        cas_number="7440-38-2",
    )
    assert steel.activity_role == "ancillary_user"
    assert steel.synthesis_confidence <= 0.10


def test_gen2_rare_gas_storage_class_and_outage_duration_absorption() -> None:
    assert infer_storage_class("Neon", ["semiconductor"], "7440-01-9") == "rare_specialty_gas"
    assert infer_storage_class("Krypton", ["semiconductor"], "7439-90-9") == "rare_specialty_gas"

    conn = init_db(":memory:")
    upsert_molecule(
        conn,
        {
            "cas_number": "14808-60-7",
            "name": "UHP Quartz",
            "storage_class": "refined_mineral_quartz",
            "sector_tags": ["semiconductor"],
            "criticality_tier": 1,
            "source_system": "pubchem",
            "source_record_id": "24261",
            "source_url": "https://pubchem.ncbi.nlm.nih.gov/compound/24261",
        },
    )
    upsert_facility(
        conn,
        {
            "facility_id": "SP-1",
            "name": "Spruce Pine Mine",
            "country": "US",
            "state_region": "NC",
            "latitude": 35.91,
            "longitude": -82.06,
            "source_system": "verified",
            "source_url": "https://www.sibelco.com/",
        },
    )
    upsert_facility_chemical(
        conn,
        {
            "facility_id": "SP-1",
            "cas_number": "14808-60-7",
            "reporting_year": 2024,
            "activity_role": "synthesis_producer",
            "produce_flag": True,
            "sale_dist_flag": True,
            "estimated_capacity_weight": 90.0,
            "synthesis_confidence": 0.98,
            "purity_grade": "electronic_99_999",
            "source_system": "verified",
            "source_record_id": "SP-1-Q",
            "source_url": "https://www.sibelco.com/",
        },
    )
    conn.commit()
    g = compile_graph(conn)

    short_halt = propagate_shock(
        g,
        ShockRequest(
            disrupted_facility_ids=("SP-1",),
            required_purity_grade="electronic_99_999",
            outage_duration_days=14,
        ),
    )
    long_halt = propagate_shock(
        g,
        ShockRequest(
            disrupted_facility_ids=("SP-1",),
            required_purity_grade="electronic_99_999",
            outage_duration_days=120,
        ),
    )
    assert short_halt.outage_buffer_absorbed is True
    assert long_halt.outage_buffer_absorbed is False
    assert short_halt.cbi_underwriting_score < long_halt.cbi_underwriting_score
    conn.close()


def test_gen2_csb_matcher_blocks_stopword_false_positives_and_keeps_true_matches() -> None:
    by_state_city = {
        ("PA", "bridgeville"): [("F1", "universal stainless & alloy products inc", 40.35, -80.11)],
        ("TX", "pasadena"): [("F2", "nouryon functional chemicals llc", 29.71, -95.15)],
        ("CA", "san jose"): [("F3", "airgas usa llc - san jose", 37.33, -121.89)],
        ("TN", "chattanooga"): [("F4", "univar solutions usa", 35.04, -85.30)],
        ("LA", "plaquemine"): [("F5", "the dow chemical co - louisiana operations", 30.29, -91.23)],
    }
    assert _match_facility("Air Products", "Bridgeville", "PA", by_state_city)[0] is None
    assert _match_facility("Nippon Chemical", "Pasadena", "TX", by_state_city)[0] is None
    assert _match_facility("Pacific Gas and Electric", "San Jose", "CA", by_state_city)[0] is None
    assert _match_facility("TS USA", "Chattanooga", "TN", by_state_city)[0] is None
    # True match still resolves cleanly!
    assert _match_facility("Dow", "Plaquemine", "LA", by_state_city)[0] == "F5"


def test_gen2_incident_aware_substitutes_and_decommissioned_gate() -> None:
    conn = init_db(":memory:")
    upsert_molecule(
        conn,
        {
            "cas_number": "106-99-0",
            "name": "1,3-Butadiene",
            "storage_class": "industrial_gas",
            "sector_tags": ["polymer"],
            "criticality_tier": 1,
            "source_system": "pubchem",
            "source_record_id": "7845",
            "source_url": "https://pubchem.ncbi.nlm.nih.gov/compound/7845",
        },
    )
    for fid, name, op_status in [
        ("ACTIVE-CLEAN", "Clean Butadiene Plant", "active"),
        ("ACTIVE-INC", "Incident-Prone Plant", "active"),
        ("ZOMBIE-CLOSED", "TPC Port Neches Closed", "permanently_closed"),
    ]:
        upsert_facility(
            conn,
            {
                "facility_id": fid,
                "name": name,
                "country": "US",
                "state_region": "TX",
                "latitude": 29.9,
                "longitude": -94.0,
                "operational_status": op_status,
                "source_system": "epa_tri",
                "source_url": "https://echo.epa.gov/",
            },
        )
        upsert_facility_chemical(
            conn,
            {
                "facility_id": fid,
                "cas_number": "106-99-0",
                "reporting_year": 2024,
                "activity_role": "synthesis_producer",
                "produce_flag": True,
                "sale_dist_flag": True,
                "estimated_capacity_weight": 50.0,
                "synthesis_confidence": 0.95,
                "source_system": "epa_tri_basic_plus",
                "source_record_id": f"{fid}-BD",
                "source_url": "https://www.epa.gov/",
            },
        )

    upsert_incident(
        conn,
        {
            "incident_id": "INC-TEST-1",
            "facility_id": "ACTIVE-INC",
            "facility_name": "Incident-Prone Plant",
            "country": "US",
            "state_region": "TX",
            "incident_date": "2024-06-01",
            "severity": "critical_fatality",
            "status": "reported",
            "affected_cas_list": ["106-99-0"],
            "summary": "Severe release event",
            "source_system": "csb",
            "source_record_id": "1",
            "source_url": "https://www.csb.gov/",
        },
    )
    conn.commit()
    g = compile_graph(conn)

    # Zombie closed plant is excluded from synthesis pool!
    prod_ids = {e.facility_id for e in g.get_synthesis_producers("106-99-0")}
    assert "ZOMBIE-CLOSED" not in prod_ids
    assert prod_ids == {"ACTIVE-CLEAN", "ACTIVE-INC"}

    rep = rank_substitute_plants(g, "106-99-0")
    assert rep.candidates[0].facility_id == "ACTIVE-CLEAN"
    inc_cand = next(c for c in rep.candidates if c.facility_id == "ACTIVE-INC")
    assert inc_cand.recorded_incident_count == 1
    assert any("recorded_safety_incidents" in w for w in inc_cand.warnings)
    assert inc_cand.composite_score < rep.candidates[0].composite_score
    conn.close()


def test_gen2_topological_verbund_multihop_and_viirs_no_bleed_or_double_count(tmp_path: Path) -> None:
    conn = init_db(":memory:")
    for cas, name in [
        ("4904-61-4", "CDT"),
        ("294-62-2", "Cyclododecane"),
        ("830-13-7", "CDON"),
        ("947-04-6", "Laurolactam"),
    ]:
        upsert_molecule(
            conn,
            {
                "cas_number": cas,
                "name": name,
                "storage_class": "specialty_monomer_initiator",
                "sector_tags": ["polymer"],
                "criticality_tier": 1,
                "source_system": "pubchem",
                "source_record_id": cas,
                "source_url": f"https://pubchem.ncbi.nlm.nih.gov/#query={cas}",
            },
        )

    upsert_facility(
        conn,
        {
            "facility_id": "VERBUND-1",
            "name": "Integrated Verbund Park",
            "country": "DE",
            "state_region": "NRW",
            "latitude": 51.68,
            "longitude": 7.10,
            "is_chokepoint_monitored": True,
            "thermal_signature_expected": True,
            "source_system": "verified",
            "source_url": "https://chem.echa.europa.eu/",
        },
    )
    upsert_facility(
        conn,
        {
            "facility_id": "NONTHERM-ASU",
            "name": "Cryogenic ASU Adjacent to Furnace",
            "country": "US",
            "state_region": "IN",
            "latitude": 41.65,
            "longitude": -87.44,
            "is_chokepoint_monitored": True,
            "thermal_signature_expected": False,
            "source_system": "verified",
            "source_url": "https://echo.epa.gov/",
        },
    )
    # Integrated Verbund produces ALL 4 intermediates on-site!
    for cas in ("4904-61-4", "294-62-2", "830-13-7", "947-04-6"):
        upsert_facility_chemical(
            conn,
            {
                "facility_id": "VERBUND-1",
                "cas_number": cas,
                "reporting_year": 2024,
                "activity_role": "synthesis_producer",
                "produce_flag": True,
                "sale_dist_flag": True,
                "estimated_capacity_weight": 50.0,
                "synthesis_confidence": 0.95,
                "source_system": "verified",
                "source_record_id": f"V-{cas}",
                "source_url": "https://chem.echa.europa.eu/",
            },
        )
    for rid, src, dst in [
        ("R1", "4904-61-4", "294-62-2"),
        ("R2", "294-62-2", "830-13-7"),
        ("R3", "830-13-7", "947-04-6"),
    ]:
        upsert_reaction(
            conn,
            {
                "reaction_id": rid,
                "route_name": f"{src}->{dst}",
                "process_family": "oxidation",
                "target_cas": dst,
                "source_system": "uspto_literature_curated",
                "source_ref": rid,
                "source_url": "https://pubchem.ncbi.nlm.nih.gov/",
            },
            participants=[
                {"cas_number": src, "role": "reactant", "stoich_coeff": 1.0},
                {"cas_number": dst, "role": "product", "stoich_coeff": 1.0},
            ],
        )
    conn.commit()

    # Verify topological multi-hop preserves 3 hops instead of collapsing to 0!
    g = compile_graph(conn)
    res = propagate_shock(g, ShockRequest(disrupted_facility_ids=("VERBUND-1",)))
    assert res.max_hops_reached == 3
    by_cas = {h.cas_number: h.hop_distance for h in res.hops}
    assert by_cas == {"4904-61-4": 0, "294-62-2": 1, "830-13-7": 2, "947-04-6": 3}

    # Verify VIIRS zero bleed on non-thermal ASU & zero 7d overwrite double-counting!
    cache_dir = tmp_path / "firms"
    snap_dir = tmp_path / "snaps"
    cache_dir.mkdir()
    csv_data = (
        b"latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,confidence,version,bright_ti5,frp,daynight\n"
        # Day 1 & Day 2 & Day 3 hits at thermal VERBUND-1 (2+2+1 = 5 total; latest day has ONLY 1!)
        b"51.681,7.101,340.0,0.4,0.4,2026-12-01,0100,N20,nominal,2.0NRT,290.0,10.0,N\n"
        b"51.681,7.101,341.0,0.4,0.4,2026-12-01,1300,N20,nominal,2.0NRT,290.0,11.0,D\n"
        b"51.681,7.101,342.0,0.4,0.4,2026-12-02,0100,N20,nominal,2.0NRT,290.0,12.0,N\n"
        b"51.681,7.101,343.0,0.4,0.4,2026-12-02,1300,N20,nominal,2.0NRT,290.0,13.0,D\n"
        b"51.681,7.101,344.0,0.4,0.4,2026-12-03,0100,N20,nominal,2.0NRT,290.0,14.0,N\n"
        # Neighboring blast furnace flare 1.8 km away from non-thermal ASU
        b"41.665,-87.440,355.0,0.4,0.4,2026-12-03,0200,N20,high,2.0NRT,292.0,22.0,N\n"
    )
    (cache_dir / "NOAA-20_7d.csv").write_bytes(csv_data)

    ingest_viirs_thermal_heartbeats(
        conn,
        window="7d",
        satellites=("NOAA-20",),
        cache_dir=cache_dir,
        snapshot_dir=snap_dir,
        use_cache_if_present=True,
    )
    # Non-thermal ASU must stay non_thermal_facility with 0 detections!
    asu_rows = conn.execute(
        "SELECT baseline_status, detections_count FROM thermal_observations WHERE facility_id = 'NONTHERM-ASU'"
    ).fetchall()
    assert len(asu_rows) == 1
    assert asu_rows[0]["baseline_status"] == "non_thermal_facility"
    assert asu_rows[0]["detections_count"] == 0

    # Thermal VERBUND-1 latest_date (2026-12-03) must have detections_count == 1 (NOT cumulative 5!)
    v_rows = conn.execute(
        "SELECT observed_date, detections_count FROM thermal_observations WHERE facility_id = 'VERBUND-1' ORDER BY observed_date"
    ).fetchall()
    assert [(r["observed_date"], r["detections_count"]) for r in v_rows] == [
        ("2026-12-01", 2),
        ("2026-12-02", 2),
        ("2026-12-03", 1),
    ]
    conn.close()


def test_gen2_staging_merge_deduplicates_us_tri_and_calibrates_weights(tmp_path: Path) -> None:
    conn = init_db(":memory:")
    upsert_molecule(
        conn,
        {
            "cas_number": "75-21-8",
            "name": "Ethylene oxide",
            "storage_class": "industrial_gas",
            "sector_tags": ["polymer"],
            "criticality_tier": 1,
            "source_system": "pubchem",
            "source_record_id": "6354",
            "source_url": "https://pubchem.ncbi.nlm.nih.gov/compound/6354",
        },
    )
    upsert_facility(
        conn,
        {
            "facility_id": "70765THDWCHIGHW",
            "name": "THE DOW CHEMICAL CO - LOUISIANA OPERATIONS",
            "parent_company": "THE DOW CHEMICAL CO",
            "country": "US",
            "state_region": "LA",
            "latitude": 30.292,
            "longitude": -91.235,
            "primary_naics": "325110",
            "facility_type": "steam_cracker",
            "thermal_signature_expected": True,
            "source_system": "epa_tri",
            "source_url": "https://echo.epa.gov/",
        },
    )
    upsert_facility_chemical(
        conn,
        {
            "facility_id": "70765THDWCHIGHW",
            "cas_number": "75-21-8",
            "reporting_year": 2024,
            "activity_role": "synthesis_producer",
            "produce_flag": True,
            "sale_dist_flag": True,
            "estimated_capacity_weight": 25.0,
            "synthesis_confidence": 0.95,
            "source_system": "epa_tri_basic_plus",
            "source_record_id": "DOW-EO",
            "source_url": "https://www.epa.gov/",
        },
    )
    conn.commit()

    staging = tmp_path / "staging"
    staging.mkdir()
    (staging / "global_chokepoint_complexes.json").write_text(
        json.dumps(
            [
                {
                    "facility_id": "GLOBAL-US-DOW-PLAQUEMINE",
                    "epa_trifid": "70765THDWCHIGHW",
                    "name": "Dow Plaquemine Louisiana Operations",
                    "parent_company": "Dow Inc.",
                    "country": "US",
                    "state_region": "LA",
                    "latitude": 30.293,
                    "longitude": -91.236,
                    "source_url": "https://corporate.dow.com/",
                    "chemicals": [{"cas_number": "75-21-8", "estimated_capacity_weight": 380.0}],
                },
                {
                    "facility_id": "GLOBAL-DE-BASF-LUDWIGSHAFEN",
                    "name": "BASF Ludwigshafen Verbund",
                    "parent_company": "BASF SE",
                    "country": "DE",
                    "state_region": "RP",
                    "latitude": 49.50,
                    "longitude": 8.43,
                    "source_url": "https://www.basf.com/",
                    "chemicals": [{"cas_number": "75-21-8", "estimated_capacity_weight": 400.0}],
                },
            ]
        ),
        encoding="utf-8",
    )

    st = merge_staging_directory(conn, staging_dir=staging)
    assert st["us_complexes_deduped_to_tri"] == 1
    # Zero clone row GLOBAL-US-DOW-PLAQUEMINE created!
    fids = {r[0] for r in conn.execute("SELECT facility_id FROM facilities").fetchall()}
    assert fids == {"70765THDWCHIGHW", "GLOBAL-DE-BASF-LUDWIGSHAFEN"}
    # Weight calibrated cleanly (ratio <= 5.0)
    g = compile_graph(conn)
    prods = {e.facility_id: e.estimated_capacity_weight for e in g.get_synthesis_producers("75-21-8")}
    assert prods["GLOBAL-DE-BASF-LUDWIGSHAFEN"] / prods["70765THDWCHIGHW"] <= 5.0
    conn.close()
