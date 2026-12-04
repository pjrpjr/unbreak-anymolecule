#!/usr/bin/env python3
"""Unified Gen-1 live substrate ingestion pipeline -> `data/unbreak.db`.

Executes end-to-end real-world public data ingestion with zero fabrication:
  1. US EPA TRI Basic Plus 2024 Bulk ZIP (`us_2024.zip`: `US_1a_2024.txt` + `US_1b_2024.txt`)
  2. Merge `data/stoichiometry_staging/` (`molecules_enriched.json`,
     `global_chokepoint_complexes.json`, `ord_reactions.json`, `industrial_reactions.json`)
  3. NIH PubChem PUG REST 2-step batch enrichment (`SMILES`/`ConnectivitySMILES`, CIDs, MW)
  4. EU ECHA CHEM public JSON API REACH tonnage bands (`tonnageBand`)
  5. US EPA ECHO compliance enrichment (`p_ncs`, FRS/TRI cross-link)
  6. US CSB Accidental Release Events XLSX (677+ real events) + CSB investigations HTML
  7. NASA FIRMS NOAA-20 (`J1`) & NOAA-21 (`J2`) VIIRS 7-day orbital thermal heartbeats
  8. Static zero-upload JSON bundle export (`web/data/graph_bundle.json`, `chokepoints_live.json`)

Usage:
  .venv/bin/python scripts/build_gen1_db.py [--db data/unbreak.db] [--skip-echo] [--skip-echa] [--skip-viirs]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from unbreak_anymolecule.db import DEFAULT_DB_PATH, get_substrate_stats, init_db
from unbreak_anymolecule.export import export_static_bundles
from unbreak_anymolecule.ingest.csb import ingest_csb_incidents
from unbreak_anymolecule.ingest.echa import enrich_molecules_from_echa
from unbreak_anymolecule.ingest.epa_echo import enrich_facilities_from_echo
from unbreak_anymolecule.ingest.epa_tri import ingest_epa_tri_basic_plus
from unbreak_anymolecule.ingest.pubchem import enrich_db_molecules_from_pubchem
from unbreak_anymolecule.ingest.staging_merge import DEFAULT_STAGING_DIR, merge_staging_directory
from unbreak_anymolecule.ingest.viirs import ingest_viirs_thermal_heartbeats


def run_build_pipeline(
    *,
    db_path: Path = DEFAULT_DB_PATH,
    staging_dir: Path = DEFAULT_STAGING_DIR,
    skip_tri: bool = False,
    skip_staging: bool = False,
    skip_pubchem: bool = False,
    skip_echa: bool = False,
    skip_echo: bool = False,
    skip_csb: bool = False,
    skip_viirs: bool = False,
    skip_export: bool = False,
    echa_limit: int = 120,
    pubchem_limit: int = 750,
    viirs_window: str = "7d",
) -> dict[str, Any]:
    """Run all selected live ingestion stages into `db_path` and return a summary report."""
    report: dict[str, Any] = {"db_path": str(db_path), "stages": {}}
    conn = init_db(db_path)
    try:
        if not skip_tri:
            print("[1/8] Ingesting US EPA TRI 2024 Basic Plus ZIP...", flush=True)
            tri_stats = ingest_epa_tri_basic_plus(conn, chokepoint_top_n=80)
            report["stages"]["epa_tri"] = tri_stats
            print(f"      EPA TRI done: {json.dumps(tri_stats)}", flush=True)

        if not skip_staging:
            print(f"[2/8] Merging stoichiometry staging dir ({staging_dir})...", flush=True)
            st_stats = merge_staging_directory(conn, staging_dir=staging_dir)
            report["stages"]["staging_merge"] = st_stats
            print(f"      Staging merge done: {json.dumps(st_stats)}", flush=True)

        if not skip_pubchem:
            print("[3/8] Enriching molecules via NIH PubChem PUG REST batch API...", flush=True)
            pc_stats = enrich_db_molecules_from_pubchem(
                conn, max_live_cid_lookups=pubchem_limit
            )
            report["stages"]["pubchem"] = pc_stats
            print(f"      PubChem done: {json.dumps(pc_stats)}", flush=True)

        if not skip_echa:
            print("[4/8] Enriching EU REACH tonnage bands via ECHA CHEM API...", flush=True)
            echa_stats = enrich_molecules_from_echa(conn, limit=echa_limit)
            report["stages"]["echa"] = echa_stats
            print(f"      ECHA CHEM done: {json.dumps(echa_stats)}", flush=True)

        if not skip_echo:
            print("[5/8] Enriching US compliance status via EPA ECHO API...", flush=True)
            echo_stats = enrich_facilities_from_echo(conn)
            report["stages"]["epa_echo"] = echo_stats
            print(f"      EPA ECHO done: {json.dumps(echo_stats)}", flush=True)

        if not skip_csb:
            print("[6/8] Ingesting US CSB Accidental Release Events & Investigations...", flush=True)
            csb_stats = ingest_csb_incidents(conn)
            report["stages"]["csb"] = csb_stats
            print(f"      US CSB done: {json.dumps(csb_stats)}", flush=True)

        if not skip_viirs:
            print(
                f"[7/8] Ingesting NASA FIRMS NOAA-20 & NOAA-21 VIIRS ({viirs_window}) heartbeats...",
                flush=True,
            )
            viirs_stats = ingest_viirs_thermal_heartbeats(
                conn,
                window=viirs_window,
                satellites=("NOAA-20", "NOAA-21"),
                chokepoint_only=True,
                use_cache_if_present=True,
            )
            report["stages"]["viirs"] = viirs_stats
            print(f"      NASA FIRMS VIIRS done: {json.dumps(viirs_stats)}", flush=True)

        if not skip_export:
            print("[8/8] Exporting static zero-upload web bundles...", flush=True)
            exp_stats = export_static_bundles(conn)
            report["stages"]["web_export"] = exp_stats
            print(f"      Export done: {json.dumps(exp_stats)}", flush=True)

        report["final_stats"] = get_substrate_stats(conn)
    finally:
        conn.close()

    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Build WISH-P08 Gen-1 real-data SQLite database.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--staging-dir", type=Path, default=DEFAULT_STAGING_DIR)
    parser.add_argument("--skip-tri", action="store_true")
    parser.add_argument("--skip-staging", action="store_true")
    parser.add_argument("--skip-pubchem", action="store_true")
    parser.add_argument("--skip-echa", action="store_true")
    parser.add_argument("--skip-echo", action="store_true")
    parser.add_argument("--skip-csb", action="store_true")
    parser.add_argument("--skip-viirs", action="store_true")
    parser.add_argument("--skip-export", action="store_true")
    parser.add_argument("--echa-limit", type=int, default=120)
    parser.add_argument("--pubchem-limit", type=int, default=750)
    parser.add_argument("--viirs-window", choices=["24h", "7d"], default="7d")
    args = parser.parse_args()

    rep = run_build_pipeline(
        db_path=args.db,
        staging_dir=args.staging_dir,
        skip_tri=args.skip_tri,
        skip_staging=args.skip_staging,
        skip_pubchem=args.skip_pubchem,
        skip_echa=args.skip_echa,
        skip_echo=args.skip_echo,
        skip_csb=args.skip_csb,
        skip_viirs=args.skip_viirs,
        skip_export=args.skip_export,
        echa_limit=args.echa_limit,
        pubchem_limit=args.pubchem_limit,
        viirs_window=args.viirs_window,
    )
    print("\n=== FINAL SUBSTRATE STATS ===")
    print(json.dumps(rep["final_stats"], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
