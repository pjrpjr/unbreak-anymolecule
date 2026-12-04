"""Deterministic static JSON bundle exporter for the Zero-Upload Browser Observatory.

Generates:
- `web/data/graph_bundle.json`: Compact client-side stoichiometric-to-plant graph (molecules,
  CAS aliases, verified active synthesis producer summaries, incident counts, excluded-blender
  counts, reactions, storage classes) so a buyer's private CAS BOM runs 100% locally in-browser
  with ZERO network uploads and < 1% solver parity against Python.
- `web/data/chokepoints_live.json`: Monitored Tier-3 physical complexes with latest NASA FIRMS
  NOAA-20/NOAA-21 VIIRS thermal heartbeat telemetry, CSB/historical incidents, and Sigstore Rekor proofs.
- `web/data/replay_results.json`: Reproducible 7-case historical physical chemical cascade backtest
  results computed directly from `data/unbreak.db` for the Observatory Replay Backtest tab.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

from unbreak_anymolecule.chem.cas import CAS_ALIAS_MAP
from unbreak_anymolecule.chem.classifier import STORAGE_BUFFER_DAYS
from unbreak_anymolecule.db import DEFAULT_DB_PATH, connect_db, utc_now_iso
from unbreak_anymolecule.graph.compiler import StoichiometricPlantGraph, compile_graph
from unbreak_anymolecule.replay.engine import HistoricalReplayScenario, run_replay_suite

DEFAULT_WEB_DATA_DIR = Path(__file__).resolve().parents[3] / "web" / "data"

CANONICAL_HISTORICAL_SCENARIOS: tuple[HistoricalReplayScenario, ...] = (
    HistoricalReplayScenario(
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
    ),
    HistoricalReplayScenario(
        case_id="HIST-02-UKRAINE-NEON-2022",
        title="2022 Ukraine Semiconductor-Grade Neon Halt (Ingas & Cryoin)",
        disruption_date="2022-02-24",
        disrupted_facility_ids=("GLOBAL-UA-INGAS-MARIUPOL", "GLOBAL-UA-CRYOIN-ODESA"),
        required_purity_grade="electronic_99_999",
        expected_affected_cas=("7440-01-9", "7439-90-9"),
        observed_lag_days_min=21,
        observed_lag_days_max=60,
        expected_min_hops=1,
        expected_min_cbi_score=70.0,
    ),
    HistoricalReplayScenario(
        case_id="HIST-03-CHINA-GA-GE-2023",
        title="2023 China MOFCOM Gallium & Germanium Export Controls",
        disruption_date="2023-07-03",
        disrupted_countries=("CN",),
        required_purity_grade="electronic_99_999",
        expected_affected_cas=(
            "7440-55-3",
            "7440-56-4",
            "1445-79-0",
            "1303-00-0",
            "25617-97-4",
            "10038-98-9",
        ),
        observed_lag_days_min=30,
        observed_lag_days_max=90,
        expected_min_hops=3,
        expected_min_cbi_score=80.0,
    ),
    HistoricalReplayScenario(
        case_id="HIST-04-EVONIK-MARL-PA12-2012",
        title="2012 Evonik Marl CDT Explosion -> Global PA-12 Shortage",
        disruption_date="2012-03-31",
        disrupted_facility_ids=("GLOBAL-DE-EVONIK-MARL",),
        required_purity_grade=None,
        expected_affected_cas=("4904-61-4", "294-62-2", "830-13-7", "947-04-6", "25038-74-8"),
        observed_lag_days_min=14,
        observed_lag_days_max=45,
        expected_min_hops=3,
        expected_min_cbi_score=85.0,
    ),
    HistoricalReplayScenario(
        case_id="HIST-05A-WINTER-STORM-URI-2021",
        title="2021 Winter Storm Uri — US TX/LA Gulf Coast Freeze",
        disruption_date="2021-02-14",
        disrupted_regions=(("US", "TX"), ("US", "LA")),
        required_purity_grade=None,
        expected_affected_cas=(
            "74-85-1",
            "115-07-1",
            "75-21-8",
            "107-21-1",
            "101-68-8",
            "80-05-7",
            "106-89-8",
            "1675-54-3",
            "872-50-4",
        ),
        observed_lag_days_min=14,
        observed_lag_days_max=60,
        expected_min_hops=3,
        expected_min_cbi_score=85.0,
    ),
    HistoricalReplayScenario(
        case_id="HIST-05B-DOW-PLAQUEMINE-2023",
        title="2023 Dow Plaquemine Glycol-2 EO Fire (EPA TRIFID 70765THDWCHIGHW)",
        disruption_date="2023-07-14",
        disrupted_facility_ids=("70765THDWCHIGHW",),
        required_purity_grade=None,
        expected_affected_cas=("75-21-8", "107-21-1"),
        observed_lag_days_min=14,
        observed_lag_days_max=60,
        expected_min_hops=1,
        expected_min_cbi_score=55.0,
    ),
    HistoricalReplayScenario(
        case_id="HIST-06-JAPAN-KOREA-HF-2019",
        title="2019 Japan-South Korea Electronic-Grade HF / 6FDA Export Curbs",
        disruption_date="2019-07-04",
        disrupted_countries=("JP",),
        required_purity_grade="electronic_99_999",
        expected_affected_cas=("7664-39-3", "1107-00-2", "7783-61-1"),
        observed_lag_days_min=14,
        observed_lag_days_max=35,
        expected_min_hops=2,
        expected_min_cbi_score=85.0,
    ),
)


def _export_replay_results(
    graph: StoichiometricPlantGraph,
    out_dir: Path,
    generated_at: str,
) -> dict[str, Any]:
    suite = run_replay_suite(graph, list(CANONICAL_HISTORICAL_SCENARIOS), min_recall_to_pass=0.75)
    # Attach trigger metadata so the client-side JS replay panel can reproduce each case locally!
    triggers_by_id = {
        sc.case_id: {
            "facility_ids": list(sc.disrupted_facility_ids),
            "countries": list(sc.disrupted_countries),
            "regions": [list(r) for r in sc.disrupted_regions],
            "purity": sc.required_purity_grade or "",
            "expected_cas": list(sc.expected_affected_cas),
        }
        for sc in CANONICAL_HISTORICAL_SCENARIOS
    }
    for case in suite["cases"]:
        case["trigger"] = triggers_by_id.get(case["case_id"], {})

    payload = {
        "schema_version": "2.0",
        "generated_at_utc": generated_at,
        **suite,
    }
    replay_path = out_dir / "replay_results.json"
    replay_bytes = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
    replay_path.write_bytes(replay_bytes)
    return {
        "replay_results_path": str(replay_path),
        "replay_results_sha256": hashlib.sha256(replay_bytes).hexdigest(),
        "replay_passed_cases": suite["passed_cases"],
        "replay_total_cases": suite["total_cases"],
    }


def export_static_bundles(
    db_or_conn: Path | str | sqlite3.Connection = DEFAULT_DB_PATH,
    output_dir: Path | str = DEFAULT_WEB_DATA_DIR,
) -> dict[str, Any]:
    """Export deterministic static JSON bundles for the zero-upload web app."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    close_conn = False
    if isinstance(db_or_conn, sqlite3.Connection):
        conn = db_or_conn
    else:
        conn = connect_db(db_or_conn)
        close_conn = True

    try:
        graph = compile_graph(conn)
        generated_at = utc_now_iso()

        # 1. Build graph_bundle.json (compact, deterministic, client-side ready)
        molecules_out: dict[str, dict[str, Any]] = {}
        for cas in sorted(graph.molecules):
            mol = graph.molecules[cas]
            producers = graph.get_synthesis_producers(cas)
            metrics = graph.compute_concentration_metrics(cas)
            molecules_out[cas] = {
                "cas": cas,
                "name": mol.name,
                "formula": mol.formula,
                "mw": mol.molecular_weight,
                "cid": mol.pubchem_cid,
                "sectors": list(mol.sector_tags),
                "storage_class": mol.storage_class,
                "tier": mol.criticality_tier,
                "tonnage": mol.echa_tonnage_band,
                "facility_hhi": metrics["facility_hhi"],
                "country_hhi": metrics["country_hhi"],
                "parent_hhi": metrics["parent_company_hhi"],
                "excluded_non_synthesis": metrics["excluded_non_synthesis_count"],
                "producers": [
                    {
                        "fid": e.facility_id,
                        "w": round(e.estimated_capacity_weight, 3),
                        "purity": e.purity_grade,
                        "merchant": e.sale_dist_flag,
                        "conf": round(e.synthesis_confidence, 2),
                    }
                    for e in producers
                ],
            }

        referenced_fids = {
            e.facility_id
            for edges in graph.synthesis_producers_by_cas.values()
            for e in edges
        } | {fid for fid, f in graph.facilities.items() if f.is_chokepoint_monitored}

        facilities_out: dict[str, dict[str, Any]] = {}
        for fid in sorted(referenced_fids):
            f = graph.facilities[fid]
            t = graph.latest_thermal_by_facility.get(fid)
            fac_incs = graph.incidents_by_facility.get(fid, [])
            has_severe = any(
                any(k in (inc.severity or "").lower() for k in ("critical", "fatality", "high", "explosion"))
                for inc in fac_incs
            )
            facilities_out[fid] = {
                "fid": fid,
                "name": f.name,
                "parent": f.parent_company,
                "country": f.country,
                "region": f.state_region,
                "lat": round(f.latitude, 5),
                "lon": round(f.longitude, 5),
                "naics": f.primary_naics,
                "type": f.facility_type,
                "status": f.operational_status,
                "compliance": f.echo_compliance_status,
                "chokepoint": f.is_chokepoint_monitored,
                "thermal_expected": f.thermal_signature_expected,
                "thermal_status": t.baseline_status
                if t
                else (
                    "baseline_building"
                    if f.thermal_signature_expected
                    else "non_thermal_facility"
                ),
                "incident_count": len(fac_incs),
                "has_severe_incident": has_severe,
                "latest_incident_date": fac_incs[0].incident_date if fac_incs else None,
            }

        reactions_out: list[dict[str, Any]] = []
        for rxn_id in sorted(graph.reactions_by_id):
            r = graph.reactions_by_id[rxn_id]
            reactions_out.append(
                {
                    "id": r.reaction_id,
                    "name": r.route_name,
                    "family": r.process_family,
                    "target_cas": r.target_cas,
                    "purity": r.purity_grade,
                    "yield_pct": r.yield_pct,
                    "qual_days": r.qual_lead_time_days,
                    "capex": r.capex_delta_class,
                    "impurity_risks": list(r.impurity_risk_flags),
                    "source_system": r.source_system,
                    "source_ref": r.source_ref,
                    "inputs": [
                        {"cas": p.cas_number, "role": p.role, "coeff": p.stoich_coeff}
                        for p in r.input_participants()
                    ],
                }
            )

        graph_bundle = {
            "schema_version": "2.0",
            "generated_at_utc": generated_at,
            "zero_upload_guarantee": "All CAS-BOM stress calculations run 100% locally in browser memory; zero BOM data leaves the client.",
            "cas_aliases": CAS_ALIAS_MAP,
            "storage_buffer_days": {k: list(v) for k, v in STORAGE_BUFFER_DAYS.items()},
            "summary": graph.summary(),
            "molecules": molecules_out,
            "facilities": facilities_out,
            "reactions": reactions_out,
        }
        graph_path = out_dir / "graph_bundle.json"
        graph_bytes = json.dumps(graph_bundle, indent=2, sort_keys=True).encode("utf-8")
        graph_path.write_bytes(graph_bytes)

        # 2. Build chokepoints_live.json (monitored complexes + VIIRS + incidents + Rekor proofs)
        chokepoints: list[dict[str, Any]] = []
        for fid in sorted(graph.facilities):
            f = graph.facilities[fid]
            if not f.is_chokepoint_monitored:
                continue
            t = graph.latest_thermal_by_facility.get(fid)
            produced_cas = [
                {
                    "cas": e.cas_number,
                    "name": graph.molecules[e.cas_number].name
                    if e.cas_number in graph.molecules
                    else e.cas_number,
                    "purity": e.purity_grade,
                    "weight": round(e.estimated_capacity_weight, 3),
                }
                for e in graph.synthesis_cas_by_facility.get(fid, [])
            ]
            chokepoints.append(
                {
                    "facility_id": fid,
                    "name": f.name,
                    "parent_company": f.parent_company,
                    "country": f.country,
                    "state_region": f.state_region,
                    "latitude": round(f.latitude, 5),
                    "longitude": round(f.longitude, 5),
                    "primary_naics": f.primary_naics,
                    "facility_type": f.facility_type,
                    "operational_status": f.operational_status,
                    "thermal_signature_expected": f.thermal_signature_expected,
                    "incident_count": len(graph.incidents_by_facility.get(fid, [])),
                    "latest_thermal": {
                        "observed_date": t.observed_date,
                        "satellite": t.satellite,
                        "detections_count": t.detections_count,
                        "max_frp_mw": t.max_frp_mw,
                        "mean_bright_ti4_k": t.mean_bright_ti4_k,
                        "min_distance_km": t.min_distance_km,
                        "baseline_status": t.baseline_status,
                        "raw_hash": t.raw_hash,
                    }
                    if t
                    else None,
                    "produced_molecules": produced_cas,
                    "source_system": f.source_system,
                    "source_url": f.source_url,
                }
            )

        rekor_rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT proof_id, artifact_type, artifact_path, artifact_sha256,
                       rekor_log_index, rekor_uuid, integrated_time, rekor_url, verified_online
                FROM rekor_proofs
                ORDER BY integrated_time DESC
                """
            ).fetchall()
        ]
        incident_rows = [
            {
                "incident_id": r["incident_id"],
                "facility_id": r["facility_id"],
                "facility_name": r["facility_name"],
                "country": r["country"],
                "state_region": r["state_region"],
                "incident_date": r["incident_date"],
                "severity": r["severity"],
                "status": r["status"],
                "affected_cas_list": json.loads(r["affected_cas_list"]),
                "summary": r["summary"],
                "source_system": r["source_system"],
                "source_url": r["source_url"],
            }
            for r in conn.execute("SELECT * FROM incidents ORDER BY incident_date DESC").fetchall()
        ]

        chokepoints_bundle = {
            "schema_version": "2.0",
            "generated_at_utc": generated_at,
            "monitored_complexes_count": len(chokepoints),
            "rekor_proofs_count": len(rekor_rows),
            "incidents_count": len(incident_rows),
            "rekor_proofs": rekor_rows,
            "incidents": incident_rows,
            "chokepoints": chokepoints,
        }
        chokepoints_path = out_dir / "chokepoints_live.json"
        chokepoints_bytes = json.dumps(chokepoints_bundle, indent=2, sort_keys=True).encode("utf-8")
        chokepoints_path.write_bytes(chokepoints_bytes)

        # 3. Export reproducible 7-case historical cascade replay results
        replay_meta = _export_replay_results(graph, out_dir, generated_at)

        return {
            "graph_bundle_path": str(graph_path),
            "graph_bundle_sha256": hashlib.sha256(graph_bytes).hexdigest(),
            "graph_bundle_bytes": len(graph_bytes),
            "chokepoints_live_path": str(chokepoints_path),
            "chokepoints_live_sha256": hashlib.sha256(chokepoints_bytes).hexdigest(),
            "chokepoints_live_bytes": len(chokepoints_bytes),
            "molecules_exported": len(molecules_out),
            "facilities_exported": len(facilities_out),
            "chokepoints_exported": len(chokepoints),
            "rekor_proofs_exported": len(rekor_rows),
            **replay_meta,
        }
    finally:
        if close_conn:
            conn.close()
