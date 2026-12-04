"""Unit & integration tests for ORD Parquet compilation, industrial stoichiometry,
global chokepoint complexes, and PubChem molecule enrichment.
"""

from __future__ import annotations

import json
import struct
from collections import defaultdict

import pytest

from unbreak_anymolecule.chem import is_valid_cas
from unbreak_anymolecule.db import init_db
from unbreak_anymolecule.graph.compiler import compile_graph
from unbreak_anymolecule.graph.propagator import ShockRequest, propagate_shock
from unbreak_anymolecule.ingest.ord_stoichiometry import (
    DEFAULT_ORD_PARQUET_DIR,
    DEFAULT_STAGING_DIR,
    _parse_pressure_bar,
    _parse_temperature_c,
    build_global_chokepoint_complexes,
    build_industrial_reactions,
    decode_ord_reaction_protobuf,
    read_ord_parquet_shard,
    validate_complex_coordinates,
)
from unbreak_anymolecule.ingest.staging_merge import merge_staging_directory


def _encode_varint(val: int) -> bytes:
    out = bytearray()
    while True:
        b = val & 0x7F
        val >>= 7
        if val:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _encode_float_msg(value: float, unit_enum: int) -> bytes:
    # field 1 (wire 5: fixed32 float), field 3 (wire 0: varint enum)
    return bytes([0x0D]) + struct.pack("<f", value) + bytes([0x18]) + _encode_varint(unit_enum)


def test_protobuf_unit_conversions() -> None:
    assert _parse_temperature_c(_encode_float_msg(110.0, 1)) == pytest.approx(110.0, abs=0.05)
    assert _parse_temperature_c(_encode_float_msg(212.0, 2)) == pytest.approx(100.0, abs=0.05)
    assert _parse_temperature_c(_encode_float_msg(373.15, 3)) == pytest.approx(100.0, abs=0.05)
    assert _parse_pressure_bar(_encode_float_msg(1.0, 2)) == pytest.approx(1.013, abs=0.01)
    assert _parse_pressure_bar(_encode_float_msg(14.696, 3)) == pytest.approx(1.013, abs=0.01)
    assert _parse_pressure_bar(_encode_float_msg(100.0, 6)) == pytest.approx(1.0, abs=0.01)


def test_real_ord_parquet_wire_decoding() -> None:
    sample_files = sorted(DEFAULT_ORD_PARQUET_DIR.glob("ord_dataset-*.parquet"))
    assert len(sample_files) >= 5, f"Expected >= 5 cached real ORD Parquet shards, got {len(sample_files)}"

    md, rxns = read_ord_parquet_shard(sample_files[0])
    assert rxns, "Decoded ORD Parquet shard should contain reactions"
    assert md.get("ord.dataset_id") or md.get("ord.name")

    first = rxns[0]
    assert first["reaction_id"].startswith("ord-")
    assert len(first["inputs"]) >= 1
    assert len(first["products"]) >= 1
    # Ensure decode_ord_reaction_protobuf handles empty bytes cleanly
    empty = decode_ord_reaction_protobuf(b"")
    assert empty["reaction_id"] == ""
    assert empty["inputs"] == []


def test_staged_ord_reactions_quality_and_provenance() -> None:
    path = DEFAULT_STAGING_DIR / "ord_reactions.json"
    assert path.exists(), f"Missing staged ORD reactions file: {path}"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, list)
    assert len(data) >= 60, f"Expected >= 60 real verified ORD reactions, got {len(data)}"

    shards_used = {r["ord_shard_path"] for r in data}
    assert len(shards_used) >= 5, f"Expected >= 5 distinct ORD Parquet shards, got {len(shards_used)}"

    seen_ids: set[str] = set()
    for r in data:
        rid = r["reaction_id"]
        assert rid.startswith("ord-"), f"Invalid ORD reaction ID: {rid}"
        assert rid not in seen_ids, f"Duplicate ORD reaction ID: {rid}"
        seen_ids.add(rid)
        assert r["source_system"] == "ord"
        assert r["source_url"].startswith("https://")
        assert is_valid_cas(r["target_cas"]), f"Invalid target CAS on {rid}: {r['target_cas']}"
        assert isinstance(r.get("target_pubchem_cid"), int) and r["target_pubchem_cid"] > 0

        parts = r["participants"]
        non_product = [p for p in parts if p["role"] != "product"]
        assert any(p["role"] in {"reactant", "reagent"} for p in non_product)
        assert len(non_product) >= 2
        for p in parts:
            assert is_valid_cas(p["cas_number"]), f"Invalid participant CAS on {rid}: {p['cas_number']}"
            assert isinstance(p.get("pubchem_cid"), int) and p["pubchem_cid"] > 0


def test_staged_industrial_reactions_depth_and_alternatives() -> None:
    path = DEFAULT_STAGING_DIR / "industrial_reactions.json"
    assert path.exists(), f"Missing staged industrial reactions file: {path}"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert len(data) >= 120, f"Expected >= 120 industrial reactions, got {len(data)}"

    valid_grades = {"electronic_99_999", "battery_grade", "pharma_gmp", "industrial"}
    valid_capex = {"drop_in_existing", "low", "medium", "high", "greenfield"}
    routes_per_target: dict[str, int] = defaultdict(int)
    seen_ids: set[str] = set()

    for r in data:
        rid = r["reaction_id"]
        assert rid not in seen_ids
        seen_ids.add(rid)
        assert is_valid_cas(r["target_cas"])
        assert r["purity_grade"] in valid_grades
        assert r["capex_delta_class"] in valid_capex
        assert r["qual_lead_time_days"] >= 0
        assert r["source_url"].startswith("https://")
        assert isinstance(r["impurity_risk_flags"], list)
        routes_per_target[r["target_cas"]] += 1

        parts = r["participants"]
        assert any(p["role"] in {"reactant", "reagent"} for p in parts)
        react_sum = sum(p["mass_ratio_to_product"] for p in parts if p["role"] == "reactant")
        assert react_sum >= 0.90, f"Mass conservation violation on {rid}: sum(reactant mass_ratio)={react_sum:.3f} < 0.90"
        for p in parts:
            assert is_valid_cas(p["cas_number"])
            assert p["stoich_coeff"] > 0
            assert p["mass_ratio_to_product"] is not None and p["mass_ratio_to_product"] > 0

    # F-07: IND-POLY-080 (Butadiene Hydrocyanation to HMD) MUST include Hydrogen Cyanide (74-90-8)
    poly_080 = next(r for r in data if r["reaction_id"] == "IND-POLY-080")
    assert any(p["cas_number"] == "74-90-8" and p["role"] == "reactant" for p in poly_080["participants"])

    multi_route = [cas for cas, cnt in routes_per_target.items() if cnt >= 2]
    assert len(multi_route) >= 25, (
        f"Expected >= 25 high-criticality molecules with >= 2 alternative routes, got {len(multi_route)}"
    )

    # Key mandated routes must be present
    for cas in (
        "10025-78-2",  # TCS
        "7440-21-3",   # Polysilicon
        "7664-39-3",   # HF
        "7783-82-6",   # WF6
        "7783-54-2",   # NF3
        "7440-01-9",   # Neon
        "1445-79-0",   # TMGa
        "1303-00-0",   # GaAs
        "25617-97-4",  # GaN
        "7782-65-2",   # GeH4
        "21324-40-3",  # LiPF6
        "171611-11-3", # LiFSI
        "616-38-6",    # DMC
        "872-50-4",    # NMP
        "15365-14-7",  # LFP
        "24937-79-9",  # PVDF
        "25038-74-8",  # PA-12
        "25035-04-5",  # PA-11
        "106-89-8",    # ECH
        "1675-54-3",   # DGEBA
        "101-68-8",    # MDI
        "64-19-7",     # Acetic acid
        "108-05-4",    # VAM
        "75980-60-8",  # TPO
        "84434-11-7",  # TPO-L
        "162881-26-7", # BAPO
        "103-90-2",    # Acetaminophen
        "15687-27-1",  # Ibuprofen
        "50-78-2",     # Aspirin
        "26787-78-0",  # Amoxicillin
        "657-24-9",    # Metformin
    ):
        assert cas in routes_per_target, f"Missing target CAS route in industrial_reactions.json: {cas}"


def test_staged_global_chokepoint_complexes_and_coordinates() -> None:
    path = DEFAULT_STAGING_DIR / "global_chokepoint_complexes.json"
    assert path.exists(), f"Missing staged global complexes file: {path}"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert len(data) >= 120, f"Expected >= 120 global chokepoint complexes, got {len(data)}"

    errors = validate_complex_coordinates(data)
    assert errors == [], f"Coordinate/CAS hygiene errors: {errors}"

    countries = {c["country"] for c in data}
    assert len(countries) >= 15, f"Expected >= 15 countries, got {len(countries)}"
    for required_ctry in ("US", "DE", "NL", "BE", "FR", "IT", "GB", "JP", "KR", "CN", "TW", "UA", "SA", "QA", "MY", "SG", "CL", "AU"):
        assert required_ctry in countries, f"Missing mandated country: {required_ctry}"

    # Verify thermal_signature_expected physical accuracy on iconic facilities & canonical EPA TRIFIDs
    by_id = {c["facility_id"]: c for c in data}
    assert by_id["GLOBAL-US-SIBELCO-SPRUCE-PINE"]["thermal_signature_expected"] is False
    assert by_id["GLOBAL-US-TQC-SPRUCE-PINE"]["thermal_signature_expected"] is False
    assert by_id["GLOBAL-UA-INGAS-MARIUPOL"]["thermal_signature_expected"] is False
    assert by_id["GLOBAL-UA-CRYOIN-ODESA"]["thermal_signature_expected"] is False
    assert by_id["GLOBAL-JP-STELLA-IZUMIOTSU"]["thermal_signature_expected"] is False
    assert by_id["GLOBAL-KR-SOULBRAIN-GONGJU"]["thermal_signature_expected"] is False
    assert by_id["GLOBAL-IT-IGM-MORTARA"]["thermal_signature_expected"] is False
    assert by_id["27604MLLNC8801N"]["thermal_signature_expected"] is False  # Mallinckrodt Raleigh canonical TRIFID

    assert by_id["GLOBAL-DE-EVONIK-MARL"]["thermal_signature_expected"] is True
    assert by_id["70734LLDSGHWY31"]["thermal_signature_expected"] is True  # Honeywell Geismar canonical TRIFID
    assert by_id["70765THDWCHIGHW"]["thermal_signature_expected"] is True  # Dow Plaquemine canonical TRIFID
    assert by_id["GLOBAL-DE-WACKER-BURGHAUSEN"]["thermal_signature_expected"] is True
    assert by_id["GLOBAL-CN-CHINALCO-SHANDONG"]["thermal_signature_expected"] is True
    assert by_id["GLOBAL-CN-YUNNAN-LINCANG-GE"]["thermal_signature_expected"] is True

    # F-01: TPC Port Neches permanently closed / terminal-only (ZERO active Butadiene synthesis!)
    tpc_pn = by_id["77651TXSPT212SP"]
    assert tpc_pn["operational_status"] == "permanently_closed"
    assert tpc_pn["chemicals"] == []
    assert tpc_pn["thermal_signature_expected"] is False

    # F-02: US TRI-mapped complexes carry canonical epa_trifid and calibrated weights
    trifid_mapped = [c for c in data if c.get("epa_trifid")]
    assert len(trifid_mapped) >= 45
    for c in data:
        for ch in c["chemicals"]:
            assert ch["estimated_capacity_weight"] <= 60.0, f"Uncalibrated global weight on {c['facility_id']}: {ch}"


def test_staged_molecules_enriched_and_polymorph_separation() -> None:
    path = DEFAULT_STAGING_DIR / "molecules_enriched.json"
    assert path.exists(), f"Missing staged molecules file: {path}"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert len(data) >= 200, f"Expected >= 200 enriched staged molecules, got {len(data)}"

    by_cas: dict[str, dict] = {}
    for m in data:
        cas = m["cas_number"]
        assert is_valid_cas(cas), f"Invalid CAS in molecules_enriched.json: {cas}"
        assert cas not in by_cas, f"Duplicate CAS primary key: {cas}"
        by_cas[cas] = m

    # Critical polymorph & alias preservation: UHP Quartz, Amorphous Silica, Fused Silica, PA-12 homopolymer, Water, HCN
    assert "14808-60-7" in by_cas
    assert "7631-86-9" in by_cas
    assert "60676-86-0" in by_cas
    assert "24937-16-4" in by_cas
    assert "7732-18-5" in by_cas
    assert "74-90-8" in by_cas
    assert by_cas["14808-60-7"]["name"] != by_cas["7631-86-9"]["name"]

    cids = {m["pubchem_cid"] for m in data if isinstance(m.get("pubchem_cid"), int) and m["pubchem_cid"] > 0}
    assert len(cids) >= 180, f"Expected >= 180 distinct live PubChem CIDs in staging, got {len(cids)}"


def test_end_to_end_staging_merge_and_multihop_cascades() -> None:
    conn = init_db(":memory:")
    try:
        stats = merge_staging_directory(conn, DEFAULT_STAGING_DIR)
        assert stats["skipped_invalid"] == 0, f"Staging merge skipped invalid records: {stats}"
        assert stats["ord_reactions_merged"] >= 60
        assert stats["industrial_reactions_merged"] >= 120
        assert stats["complexes_merged"] >= 120
        assert stats["molecules_merged"] >= 200

        graph = compile_graph(conn)

        # Cascade 1: Spruce Pine UHP Quartz outage -> 3+ hops under strict electronic_99_999 purity!
        spruce_res = propagate_shock(
            graph,
            ShockRequest(
                disrupted_facility_ids=("GLOBAL-US-SIBELCO-SPRUCE-PINE", "GLOBAL-US-TQC-SPRUCE-PINE"),
                required_purity_grade="electronic_99_999",
                max_hops=6,
            ),
        )
        spruce_cas = {h.cas_number for h in spruce_res.hops}
        assert spruce_res.max_hops_reached >= 3, f"Expected >= 3 hops from Spruce Pine, got {spruce_res.max_hops_reached}"
        assert "14808-60-7" in spruce_cas
        assert "10025-78-2" in spruce_cas  # Trichlorosilane
        assert "7440-21-3" in spruce_cas   # Polysilicon
        assert "7803-62-5" in spruce_cas   # Silane
        assert "12033-89-5" in spruce_cas  # Silicon Nitride (hop 3 via Silane)

        # Cascade 2: Fluorspar mine outage -> 5-6 hop cross-sector cascade (HF -> F2/PF5/VDF -> WF6/NF3/LiPF6/PVDF)
        fluorspar_res = propagate_shock(
            graph,
            ShockRequest(
                disrupted_facility_ids=("GLOBAL-MX-KOURA-LAS-CUEVAS",),
                max_hops=6,
            ),
        )
        fluorspar_cas = {h.cas_number for h in fluorspar_res.hops}
        assert fluorspar_res.max_hops_reached >= 5
        for expected in ("7789-75-5", "7664-39-3", "7783-82-6", "7783-54-2", "21324-40-3", "24937-79-9"):
            assert expected in fluorspar_cas

        # Cascade 3: Direct 1,3-Butadiene -> CDT -> Cyclododecane -> Cyclododecanone -> Oxime -> Laurolactam -> PA-12 (6 hops!)
        # while Bio PA-11 (25035-04-5) remains completely unaffected!
        bd_res = propagate_shock(
            graph,
            ShockRequest(
                disrupted_cas_shocks={"106-99-0": 1.0},
                max_hops=6,
            ),
        )
        bd_cas = {h.cas_number for h in bd_res.hops}
        assert bd_res.max_hops_reached >= 3
        for expected in ("4904-61-4", "294-62-2", "830-13-7", "946-89-4", "947-04-6", "25038-74-8"):
            assert expected in bd_cas
        assert "25035-04-5" not in bd_cas  # Bio PA-11 is independent of Butadiene/CDT!

        # Cascade 4: Evonik Marl CDT explosion propagates >= 3 hops to PA-12 (CBI >= 85) without impacting Bio PA-11
        marl_res = propagate_shock(
            graph,
            ShockRequest(
                disrupted_facility_ids=("GLOBAL-DE-EVONIK-MARL",),
                max_hops=6,
            ),
        )
        marl_cas = {h.cas_number for h in marl_res.hops}
        assert marl_res.max_hops_reached >= 3, f"Expected >= 3 hops from Evonik Marl CDT, got {marl_res.max_hops_reached}"
        assert marl_res.cbi_underwriting_score >= 85.0
        assert {"4904-61-4", "294-62-2", "830-13-7", "947-04-6", "25038-74-8", "24937-16-4"}.issubset(marl_cas)
        assert "25035-04-5" not in marl_cas

        # Cascade 5: China Ga/Ge export curb (country shock propagates >= 3 hops under strict electronic_99_999!)
        cn_res = propagate_shock(
            graph,
            ShockRequest(
                disrupted_countries=("CN",),
                required_purity_grade="electronic_99_999",
                max_hops=6,
            ),
        )
        cn_cas = {h.cas_number for h in cn_res.hops}
        assert cn_res.max_hops_reached >= 3, f"Expected >= 3 hops from China Ga/Ge, got {cn_res.max_hops_reached}"
        for expected in ("7440-55-3", "1445-79-0", "1303-00-0", "25617-97-4", "7440-56-4", "10038-98-9", "7782-65-2"):
            assert expected in cn_cas, f"Missing expected China Ga/Ge cascade CAS: {expected}"

        # Cascade 6: Dow Plaquemine canonical TRIFID 70765THDWCHIGHW EO fire hits EO & downstream MEG
        dow_res = propagate_shock(
            graph,
            ShockRequest(
                disrupted_facility_ids=("70765THDWCHIGHW",),
                max_hops=4,
            ),
        )
        dow_cas = {h.cas_number for h in dow_res.hops}
        assert {"75-21-8", "107-21-1"}.issubset(dow_cas)

        ga_res = propagate_shock(
            graph,
            ShockRequest(
                disrupted_cas_shocks={"7440-55-3": 0.9},
                required_purity_grade="electronic_99_999",
                max_hops=6,
            ),
        )
        assert ga_res.max_hops_reached >= 2
        assert {"13450-90-3", "1445-79-0", "1303-00-0", "25617-97-4"}.issubset({h.cas_number for h in ga_res.hops})

        ge_res = propagate_shock(
            graph,
            ShockRequest(
                disrupted_cas_shocks={"1314-13-2": 0.9},
                required_purity_grade="electronic_99_999",
                max_hops=6,
            ),
        )
        assert ge_res.max_hops_reached >= 3
        assert {"1310-53-8", "7440-56-4", "10038-98-9", "7782-65-2"}.issubset({h.cas_number for h in ge_res.hops})

        # Cascade 6: Ukraine Ingas + Cryoin Neon halt -> electronic Neon + KrF2 DUV excimer
        ua_res = propagate_shock(
            graph,
            ShockRequest(
                disrupted_facility_ids=("GLOBAL-UA-INGAS-MARIUPOL", "GLOBAL-UA-CRYOIN-ODESA"),
                required_purity_grade="electronic_99_999",
                max_hops=4,
            ),
        )
        ua_cas = {h.cas_number for h in ua_res.hops}
        assert "7440-01-9" in ua_cas
        assert "13773-81-4" in ua_cas
    finally:
        conn.close()


def test_static_builders_sanity() -> None:
    rxns = build_industrial_reactions()
    facs = build_global_chokepoint_complexes()
    assert len(rxns) >= 120
    assert len(facs) >= 120
    assert validate_complex_coordinates(facs) == []
