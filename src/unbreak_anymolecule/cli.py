"""Command-line interface for Unbreak-AnyMolecule."""

from __future__ import annotations

import json
from pathlib import Path

import click

from unbreak_anymolecule.db import DEFAULT_DB_PATH, connect_db, get_substrate_stats, init_db
from unbreak_anymolecule.dossier import BomItem, generate_bom_dossier, render_dossier_markdown
from unbreak_anymolecule.export import export_static_bundles
from unbreak_anymolecule.graph import (
    ShockRequest,
    compile_alternative_routes,
    compile_graph,
    propagate_shock,
    rank_substitute_plants,
)
from unbreak_anymolecule.ingest.csb import ingest_csb_incidents
from unbreak_anymolecule.ingest.echa import enrich_molecules_from_echa
from unbreak_anymolecule.ingest.epa_echo import enrich_facilities_from_echo
from unbreak_anymolecule.ingest.epa_tri import ingest_epa_tri_basic_plus
from unbreak_anymolecule.ingest.pubchem import enrich_db_molecules_from_pubchem
from unbreak_anymolecule.ingest.staging_merge import DEFAULT_STAGING_DIR, merge_staging_directory
from unbreak_anymolecule.ingest.viirs import ingest_viirs_thermal_heartbeats
from unbreak_anymolecule.rekor import publish_artifact, verify_online


@click.group()
def main() -> None:
    """Unbreak-AnyMolecule: Planetary stoichiometric-to-plant chemical cascade compiler."""


@main.command()
@click.option("--db", type=click.Path(path_type=Path), default=DEFAULT_DB_PATH)
def stats(db: Path) -> None:
    """Print substrate database counts and synthesis-vs-blending breakdown."""
    conn = init_db(db)
    try:
        click.echo(json.dumps(get_substrate_stats(conn), indent=2))
    finally:
        conn.close()


@main.command()
@click.option("--db", type=click.Path(path_type=Path), default=DEFAULT_DB_PATH)
@click.option("--facility", "facilities", multiple=True, help="Disrupted facility_id (repeatable)")
@click.option("--country", "countries", multiple=True, help="Disrupted ISO-2 country code")
@click.option("--cas", "cas_shocks", multiple=True, help="Direct CAS shock as CAS:SHARE (e.g. 7664-39-3:0.8)")
@click.option("--purity", default=None, help="Optional purity grade filter")
@click.option("--max-hops", default=6, type=int)
def shock(
    db: Path,
    facilities: tuple[str, ...],
    countries: tuple[str, ...],
    cas_shocks: tuple[str, ...],
    purity: str | None,
    max_hops: int,
) -> None:
    """Run deterministic multi-hop shock propagation."""
    parsed_cas: dict[str, float] = {}
    for item in cas_shocks:
        if ":" in item:
            cas, share_s = item.split(":", 1)
            parsed_cas[cas.strip()] = float(share_s)
        else:
            parsed_cas[item.strip()] = 1.0

    graph = compile_graph(db)
    res = propagate_shock(
        graph,
        ShockRequest(
            disrupted_facility_ids=facilities,
            disrupted_countries=countries,
            disrupted_cas_shocks=parsed_cas,
            required_purity_grade=purity,
            max_hops=max_hops,
        ),
    )
    click.echo(json.dumps(res.to_dict(), indent=2))


@main.command()
@click.argument("cas_number")
@click.option("--db", type=click.Path(path_type=Path), default=DEFAULT_DB_PATH)
@click.option("--disrupted", multiple=True, help="Disrupted facility_id to exclude")
@click.option("--exclude-country", multiple=True, help="Excluded ISO-2 country code")
@click.option("--purity", default=None, help="Required purity grade")
@click.option("--limit", default=15, type=int)
def substitutes(
    cas_number: str,
    db: Path,
    disrupted: tuple[str, ...],
    exclude_country: tuple[str, ...],
    purity: str | None,
    limit: int,
) -> None:
    """Rank unaffected verified synthesis_producer substitute plants for a CAS."""
    graph = compile_graph(db)
    rep = rank_substitute_plants(
        graph,
        target_cas=cas_number,
        disrupted_facility_ids=disrupted,
        excluded_countries=exclude_country,
        required_purity_grade=purity,
        limit=limit,
    )
    click.echo(json.dumps(rep.to_dict(), indent=2))


@main.command()
@click.argument("cas_number")
@click.option("--db", type=click.Path(path_type=Path), default=DEFAULT_DB_PATH)
@click.option("--disrupted-cas", multiple=True, help="Disrupted precursor CAS")
@click.option("--purity", default=None, help="Required purity grade")
def routes(
    cas_number: str,
    db: Path,
    disrupted_cas: tuple[str, ...],
    purity: str | None,
) -> None:
    """Compile and rank alternative synthesis pathways for a target CAS."""
    graph = compile_graph(db)
    rep = compile_alternative_routes(
        graph,
        target_cas=cas_number,
        disrupted_cas_set=disrupted_cas,
        required_purity_grade=purity,
    )
    click.echo(json.dumps(rep.to_dict(), indent=2))


@main.command("rekor-notarize")
@click.argument("artifact_path", type=click.Path(exists=True, path_type=Path))
@click.option("--artifact-type", default="viirs_thermal_snapshot")
@click.option("--db", type=click.Path(path_type=Path), default=DEFAULT_DB_PATH)
def rekor_notarize(artifact_path: Path, artifact_type: str, db: Path) -> None:
    """Notarize an artifact to Sigstore Rekor v1 and record proof in SQLite."""
    conn = connect_db(db) if db.exists() else init_db(db)
    try:
        res = publish_artifact(artifact_path, artifact_type, db_conn=conn)
        click.echo(json.dumps(res.to_dict(), indent=2))
    finally:
        conn.close()


@main.command("rekor-verify")
@click.option("--log-index", type=int, required=True)
@click.option("--sha256", "expected_sha256", required=True)
def rekor_verify(log_index: int, expected_sha256: str) -> None:
    """Independently verify a Sigstore Rekor v1 inclusion proof online."""
    res = verify_online(expected_sha256=expected_sha256, log_index=log_index)
    click.echo(json.dumps(res.to_dict(), indent=2))


@main.command()
@click.option("--db", type=click.Path(path_type=Path), default=DEFAULT_DB_PATH)
@click.option("--cas", "cas_items", multiple=True, required=True, help="CAS or CAS:PURITY")
@click.option("--format", "fmt", type=click.Choice(["json", "markdown"]), default="markdown")
def dossier(db: Path, cas_items: tuple[str, ...], fmt: str) -> None:
    """Generate a Confidential CAS-BOM Cascade Stress-Test Dossier."""
    items: list[BomItem] = []
    for raw in cas_items:
        if ":" in raw:
            cas, purity = raw.split(":", 1)
            items.append(BomItem(cas_number=cas.strip(), required_purity_grade=purity.strip()))
        else:
            items.append(BomItem(cas_number=raw.strip()))
    graph = compile_graph(db)
    dos = generate_bom_dossier(graph, items)
    if fmt == "json":
        click.echo(json.dumps(dos.to_dict(), indent=2))
    else:
        click.echo(render_dossier_markdown(dos))


@main.command("export-web")
@click.option("--db", type=click.Path(path_type=Path), default=DEFAULT_DB_PATH)
@click.option("--out-dir", type=click.Path(path_type=Path), default=Path("web/data"))
def export_web(db: Path, out_dir: Path) -> None:
    """Export static client-side zero-upload JSON bundles for the web observatory."""
    meta = export_static_bundles(db, out_dir)
    click.echo(json.dumps(meta, indent=2))


@main.command("build-db")
@click.option("--db", type=click.Path(path_type=Path), default=DEFAULT_DB_PATH)
@click.option("--staging-dir", type=click.Path(path_type=Path), default=DEFAULT_STAGING_DIR)
@click.option("--echa-limit", type=int, default=120)
@click.option("--pubchem-limit", type=int, default=750)
@click.option("--viirs-window", type=click.Choice(["24h", "7d"]), default="7d")
def build_db(
    db: Path,
    staging_dir: Path,
    echa_limit: int,
    pubchem_limit: int,
    viirs_window: str,
) -> None:
    """Run full live ingestion pipeline (EPA TRI, Staging, PubChem, ECHA, ECHO, CSB, VIIRS)."""
    conn = init_db(db)
    try:
        out = {
            "epa_tri": ingest_epa_tri_basic_plus(conn, chokepoint_top_n=80),
            "staging_merge": merge_staging_directory(conn, staging_dir=staging_dir),
            "pubchem": enrich_db_molecules_from_pubchem(conn, max_live_cid_lookups=pubchem_limit),
            "echa": enrich_molecules_from_echa(conn, limit=echa_limit),
            "epa_echo": enrich_facilities_from_echo(conn),
            "csb": ingest_csb_incidents(conn),
            "viirs": ingest_viirs_thermal_heartbeats(
                conn, window=viirs_window, satellites=("NOAA-20", "NOAA-21"), chokepoint_only=True
            ),
        }
        out["export"] = export_static_bundles(conn)
        out["final_stats"] = get_substrate_stats(conn)
        click.echo(json.dumps(out, indent=2))
    finally:
        conn.close()


if __name__ == "__main__":
    main()
