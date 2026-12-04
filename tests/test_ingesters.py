"""Unit tests for EPA TRI, CSB XLSX, and stoichiometry staging ingesters."""

from __future__ import annotations

import json
from pathlib import Path

from unbreak_anymolecule.chem import classify_facility_chemical
from unbreak_anymolecule.db import init_db
from unbreak_anymolecule.ingest.csb import _excel_serial_to_iso, parse_csb_xlsx
from unbreak_anymolecule.ingest.epa_tri import _index_columns_by_number, _is_valid_us_coord
from unbreak_anymolecule.ingest.staging_merge import merge_staging_directory


def test_epa_tri_header_number_indexer_handles_double_spaces_and_cp1252() -> None:
    headers = [
        "1. FORM TYPE",
        "9. TRIFD",
        "41. PRIMARY NAICS CODE",
        "79. CAS NUMBER",
        "92.  PRODUCE THE CHEMICAL",
        "104. ADDED AS A FORMULATION COMPONENT",
        "136. ANCILLARY OR OTHER USE",
    ]
    idx = _index_columns_by_number(headers)
    assert idx[1] == 0
    assert idx[9] == 1
    assert idx[41] == 2
    assert idx[79] == 3
    assert idx[92] == 4
    assert idx[104] == 5
    assert idx[136] == 6


def test_epa_tri_us_coordinate_guard_rejects_null_island_and_unsigned_west() -> None:
    assert _is_valid_us_coord(30.22, -91.02) is True    # Geismar LA
    assert _is_valid_us_coord(18.46, -66.10) is True    # Puerto Rico
    assert _is_valid_us_coord(13.44, 144.79) is True    # Guam
    assert _is_valid_us_coord(0.0, 0.0) is False        # Null Island
    assert _is_valid_us_coord(30.22, 91.02) is False    # Unsigned positive West longitude trap!
    assert _is_valid_us_coord(301312.0, -910112.0) is False  # DDMMSS integer trap!


def test_hard_non_synthesis_naics_blocks_brick_kilns_fabs_wholesalers_paint() -> None:
    # Brick kiln (327120) emitting incidental HF byproduct with produce_flag=True
    brick = classify_facility_chemical(
        produce_flag=True,
        sale_dist_flag=False,
        byproduct_only=True,
        primary_naics="327120",
    )
    assert brick.activity_role != "synthesis_producer"

    # Semiconductor fab (334413) with produce_flag=True & sale_dist_flag=True anomaly
    fab = classify_facility_chemical(
        produce_flag=True,
        sale_dist_flag=True,
        on_site_use_flag=True,
        primary_naics="334413",
    )
    assert fab.activity_role != "synthesis_producer"

    # Chemical wholesaler (424690)
    wholesaler = classify_facility_chemical(
        produce_flag=True,
        sale_dist_flag=True,
        primary_naics="424690",
    )
    assert wholesaler.activity_role != "synthesis_producer"

    # Paint manufacturer (325510)
    paint = classify_facility_chemical(
        produce_flag=True,
        sale_dist_flag=True,
        primary_naics="325510",
    )
    assert paint.activity_role == "formulator_blender"


def test_csb_excel_serial_date_and_real_sample_parse() -> None:
    assert _excel_serial_to_iso("43931") == "2020-04-10"
    assert _excel_serial_to_iso("2024-09-27") == "2024-09-27"
    assert _excel_serial_to_iso("") is None

    sample_xlsx = (
        Path(__file__).resolve().parents[1]
        / "recon"
        / "samples"
        / "csb_accidental_releases_2026-09-01.xlsx"
    )
    if sample_xlsx.exists():
        events = parse_csb_xlsx(sample_xlsx.read_bytes())
        assert len(events) >= 600
        first = events[0]
        assert first["company"] == "Valero"
        assert first["city"] == "Meraux"
        assert first["state"] == "LA"
        assert first["incident_date"] == "2020-04-10"


def test_staging_merge_validates_cas_coords_and_merges_cleanly(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    staging.mkdir()

    (staging / "molecules_enriched.json").write_text(
        json.dumps(
            [
                {
                    "cas_number": "7664-39-3",
                    "name": "Hydrogen fluoride",
                    "pubchem_cid": 14917,
                    "formula": "FH",
                    "molecular_weight": 20.01,
                    "sector_tags": ["semiconductor", "battery"],
                    "criticality_tier": 1,
                    "source_system": "pubchem",
                    "source_url": "https://pubchem.ncbi.nlm.nih.gov/compound/14917",
                },
                {
                    "cas_number": "N450",  # invalid EPA category code -> skipped
                    "name": "Bad Category",
                },
            ]
        ),
        encoding="utf-8",
    )
    (staging / "global_chokepoint_complexes.json").write_text(
        json.dumps(
            [
                {
                    "facility_id": "GLB-JP-STELLA-IZUMI",
                    "name": "Stella Chemifa Izumi Plant",
                    "parent_company": "Stella Chemifa",
                    "country": "JP",
                    "state_region": "Osaka",
                    "latitude": 34.501,
                    "longitude": 135.402,
                    "primary_naics": "325180",
                    "facility_type": "electronic_chemical_purification",
                    "is_chokepoint_monitored": True,
                    "thermal_signature_expected": False,
                    "source_system": "verified_global_registry",
                    "source_url": "https://www.stella-chemifa.co.jp/en/",
                    "chemicals": [
                        {
                            "cas_number": "7664-39-3",
                            "activity_role": "synthesis_producer",
                            "purity_grade": "electronic_99_999",
                            "estimated_capacity_weight": 85.0,
                        }
                    ],
                },
                {
                    "facility_id": "BAD-NULL-ISLAND",
                    "name": "Bad Coords",
                    "country": "US",
                    "latitude": 0.0,
                    "longitude": 0.0,
                },
            ]
        ),
        encoding="utf-8",
    )
    (staging / "industrial_reactions.json").write_text(
        json.dumps(
            [
                {
                    "reaction_id": "IND-HF-001",
                    "route_name": "Fluorspar Acidulation",
                    "process_family": "acidulation",
                    "target_cas": "7664-39-3",
                    "yield_pct": 92.0,
                    "purity_grade": "industrial",
                    "qual_lead_time_days": 90,
                    "capex_delta_class": "medium",
                    "source_system": "uspto_literature_curated",
                    "source_ref": "Ullmann-HF",
                    "source_url": "https://pubchem.ncbi.nlm.nih.gov/compound/14917",
                    "participants": [
                        {"cas_number": "7789-75-5", "name": "Calcium fluoride", "role": "reactant", "stoich_coeff": 1.0},
                        {"cas_number": "7664-93-9", "name": "Sulfuric acid", "role": "reactant", "stoich_coeff": 1.0},
                    ],
                }
            ]
        ),
        encoding="utf-8",
    )

    conn = init_db(":memory:")
    st = merge_staging_directory(conn, staging_dir=staging)
    assert st["molecules_merged"] == 1
    assert st["complexes_merged"] == 1
    assert st["facility_chemicals_merged"] == 1
    assert st["industrial_reactions_merged"] == 1
    assert st["skipped_invalid"] == 2
    assert conn.execute("SELECT COUNT(*) FROM facilities").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM reactions").fetchone()[0] == 1
    conn.close()
