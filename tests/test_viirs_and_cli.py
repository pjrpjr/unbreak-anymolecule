"""Unit tests for VIIRS spatial matching, anti-false-alarm baseline logic, and CLI."""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from unbreak_anymolecule.cli import main
from unbreak_anymolecule.db import init_db, upsert_facility, upsert_molecule
from unbreak_anymolecule.ingest.viirs import (
    determine_baseline_status,
    haversine_km,
    parse_viirs_csv,
)


def test_haversine_distance_accuracy() -> None:
    # ~111.195 km per degree latitude
    dist = haversine_km(30.0, -91.0, 31.0, -91.0)
    assert 111.0 <= dist <= 111.5
    assert haversine_km(30.0, -91.0, 30.0, -91.0) == 0.0


def test_viirs_baseline_never_falsely_marks_non_thermal_or_short_history_dark() -> None:
    # Cleanroom/blender with 0 detections -> non_thermal_facility (NEVER thermally_dark)
    assert (
        determine_baseline_status(
            thermal_signature_expected=False,
            detections_count=0,
            prior_days_observed=30,
            prior_active_days=0,
            consecutive_zero_days=30,
        )
        == "non_thermal_facility"
    )
    # High-temp cracker with < 7 days baseline -> baseline_building (NEVER false alarm)
    assert (
        determine_baseline_status(
            thermal_signature_expected=True,
            detections_count=0,
            prior_days_observed=3,
            prior_active_days=2,
            consecutive_zero_days=1,
        )
        == "baseline_building"
    )
    # High-temp cracker with >= 7d baseline, >= 50% active history, and >= 3 consecutive zero days -> thermally_dark
    assert (
        determine_baseline_status(
            thermal_signature_expected=True,
            detections_count=0,
            prior_days_observed=14,
            prior_active_days=11,
            consecutive_zero_days=4,
        )
        == "thermally_dark"
    )
    # Any live detection -> active_thermal
    assert (
        determine_baseline_status(
            thermal_signature_expected=True,
            detections_count=2,
            prior_days_observed=1,
            prior_active_days=0,
            consecutive_zero_days=0,
        )
        == "active_thermal"
    )


def test_parse_viirs_csv_valid_and_malformed_rows() -> None:
    sample = (
        b"latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,confidence,version,bright_ti5,frp,daynight\n"
        b"30.221,-91.019,345.2,0.4,0.4,2026-12-03,0735,N20,nominal,2.0NRT,290.1,12.4,N\n"
        b"bad_lat,-91.019,345.2,0.4,0.4,2026-12-03,0735,N20,nominal,2.0NRT,290.1,12.4,N\n"
    )
    dets = parse_viirs_csv(sample, "NOAA-20")
    assert len(dets) == 1
    assert dets[0].frp == 12.4
    assert dets[0].satellite == "NOAA-20"


def test_cli_stats_command(tmp_path: Path) -> None:
    db_file = tmp_path / "cli_test.db"
    conn = init_db(db_file)
    upsert_molecule(
        conn,
        {
            "cas_number": "74-85-1",
            "name": "Ethylene",
            "storage_class": "industrial_gas",
            "sector_tags": ["polymer"],
            "criticality_tier": 1,
            "source_system": "pubchem",
            "source_record_id": "CID-6325",
            "source_url": "https://pubchem.ncbi.nlm.nih.gov/compound/6325",
        },
    )
    upsert_facility(
        conn,
        {
            "facility_id": "FAC-CLI-1",
            "name": "Gulf Cracker",
            "country": "US",
            "latitude": 29.75,
            "longitude": -95.1,
            "primary_naics": "325110",
            "is_chokepoint_monitored": True,
            "thermal_signature_expected": True,
            "source_system": "epa_tri",
            "source_url": "https://data.epa.gov/",
        },
    )
    conn.commit()
    conn.close()

    runner = CliRunner()
    result = runner.invoke(main, ["stats", "--db", str(db_file)])
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["molecules"] == 1
    assert payload["facilities"] == 1
    assert payload["chokepoint_monitored_facilities"] == 1
