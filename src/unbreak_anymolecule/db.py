"""Production SQLite substrate for Unbreak-AnyMolecule (`data/unbreak.db`).

Every row carries explicit provenance (`source_system`, `source_record_id`, `source_url`, `ingested_at`).
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_DB_PATH = Path(__file__).resolve().parents[2] / "data" / "unbreak.db"

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS molecules (
    cas_number          TEXT PRIMARY KEY,
    name                TEXT NOT NULL,
    iupac_name          TEXT,
    pubchem_cid         INTEGER,
    formula             TEXT,
    molecular_weight    REAL,
    smiles              TEXT,
    inchikey            TEXT,
    sector_tags         TEXT NOT NULL DEFAULT '[]',
    storage_class       TEXT NOT NULL DEFAULT 'bulk_polymer_precursor'
                        CHECK (storage_class IN (
                            'industrial_gas',
                            'rare_specialty_gas',
                            'electronic_wet_chemical',
                            'specialty_monomer_initiator',
                            'pharma_api_intermediate',
                            'bulk_polymer_precursor',
                            'refined_mineral_quartz'
                        )),
    criticality_tier    INTEGER NOT NULL DEFAULT 3 CHECK (criticality_tier IN (1, 2, 3)),
    echa_tonnage_band   TEXT,
    source_system       TEXT NOT NULL,
    source_record_id    TEXT NOT NULL,
    source_url          TEXT NOT NULL,
    ingested_at         TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS facilities (
    facility_id                 TEXT PRIMARY KEY,
    name                        TEXT NOT NULL,
    parent_company              TEXT,
    country                     TEXT NOT NULL,
    state_region                TEXT,
    city                        TEXT,
    latitude                    REAL NOT NULL CHECK (latitude BETWEEN -90.0 AND 90.0),
    longitude                   REAL NOT NULL CHECK (longitude BETWEEN -180.0 AND 180.0),
    primary_naics               TEXT,
    facility_type               TEXT NOT NULL DEFAULT 'chemical_plant',
    epa_frs_id                  TEXT,
    echo_compliance_status      TEXT,
    is_chokepoint_monitored     INTEGER NOT NULL DEFAULT 0 CHECK (is_chokepoint_monitored IN (0, 1)),
    thermal_signature_expected  INTEGER NOT NULL DEFAULT 0 CHECK (thermal_signature_expected IN (0, 1)),
    operational_status          TEXT NOT NULL DEFAULT 'active'
                                CHECK (operational_status IN (
                                    'active',
                                    'terminal_only',
                                    'permanently_closed',
                                    'decommissioned',
                                    'incident_halted'
                                )),
    source_system               TEXT NOT NULL,
    source_record_id            TEXT NOT NULL,
    source_url                  TEXT NOT NULL,
    ingested_at                 TEXT NOT NULL,
    updated_at                  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS facility_chemicals (
    facility_id                 TEXT NOT NULL REFERENCES facilities(facility_id) ON DELETE CASCADE,
    cas_number                  TEXT NOT NULL REFERENCES molecules(cas_number) ON DELETE CASCADE,
    reporting_year              INTEGER NOT NULL CHECK (reporting_year >= 1987 AND reporting_year <= 2100),
    activity_role               TEXT NOT NULL CHECK (activity_role IN (
                                    'synthesis_producer',
                                    'on_site_reactant',
                                    'formulator_blender',
                                    'ancillary_user',
                                    'importer_distributor',
                                    'unknown'
                                )),
    produce_flag                INTEGER NOT NULL DEFAULT 0 CHECK (produce_flag IN (0, 1)),
    import_flag                 INTEGER NOT NULL DEFAULT 0 CHECK (import_flag IN (0, 1)),
    on_site_use_flag            INTEGER NOT NULL DEFAULT 0 CHECK (on_site_use_flag IN (0, 1)),
    sale_dist_flag              INTEGER NOT NULL DEFAULT 0 CHECK (sale_dist_flag IN (0, 1)),
    reactant_flag               INTEGER NOT NULL DEFAULT 0 CHECK (reactant_flag IN (0, 1)),
    formulation_flag            INTEGER NOT NULL DEFAULT 0 CHECK (formulation_flag IN (0, 1)),
    repackaging_flag            INTEGER NOT NULL DEFAULT 0 CHECK (repackaging_flag IN (0, 1)),
    ancillary_flag              INTEGER NOT NULL DEFAULT 0 CHECK (ancillary_flag IN (0, 1)),
    max_amount_code             TEXT,
    estimated_capacity_weight   REAL NOT NULL DEFAULT 1.0 CHECK (estimated_capacity_weight > 0.0),
    synthesis_confidence        REAL NOT NULL DEFAULT 0.0 CHECK (synthesis_confidence >= 0.0 AND synthesis_confidence <= 1.0),
    purity_grade                TEXT NOT NULL DEFAULT 'industrial' CHECK (purity_grade IN (
                                    'electronic_99_999',
                                    'battery_grade',
                                    'pharma_gmp',
                                    'industrial'
                                )),
    source_system               TEXT NOT NULL,
    source_record_id            TEXT NOT NULL,
    source_url                  TEXT NOT NULL,
    ingested_at                 TEXT NOT NULL,
    PRIMARY KEY (facility_id, cas_number, reporting_year)
);

CREATE TABLE IF NOT EXISTS reactions (
    reaction_id         TEXT PRIMARY KEY,
    route_name          TEXT NOT NULL,
    process_family      TEXT NOT NULL,
    target_cas          TEXT NOT NULL REFERENCES molecules(cas_number) ON DELETE CASCADE,
    yield_pct           REAL CHECK (yield_pct IS NULL OR (yield_pct > 0.0 AND yield_pct <= 100.0)),
    temp_c              REAL,
    pressure_bar        REAL,
    purity_grade        TEXT NOT NULL DEFAULT 'industrial' CHECK (purity_grade IN (
                            'electronic_99_999',
                            'battery_grade',
                            'pharma_gmp',
                            'industrial'
                        )),
    qual_lead_time_days INTEGER NOT NULL DEFAULT 90 CHECK (qual_lead_time_days >= 0),
    capex_delta_class   TEXT NOT NULL DEFAULT 'medium' CHECK (capex_delta_class IN (
                            'drop_in_existing',
                            'low',
                            'medium',
                            'high',
                            'greenfield'
                        )),
    impurity_risk_flags TEXT NOT NULL DEFAULT '[]',
    source_system       TEXT NOT NULL CHECK (source_system IN (
                            'ord',
                            'pubchem',
                            'uspto_literature_curated'
                        )),
    source_record_id    TEXT NOT NULL,
    source_ref          TEXT NOT NULL,
    source_url          TEXT NOT NULL,
    ingested_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reaction_participants (
    reaction_id             TEXT NOT NULL REFERENCES reactions(reaction_id) ON DELETE CASCADE,
    cas_number              TEXT NOT NULL REFERENCES molecules(cas_number) ON DELETE CASCADE,
    role                    TEXT NOT NULL CHECK (role IN (
                                'reactant',
                                'reagent',
                                'catalyst',
                                'solvent',
                                'product',
                                'byproduct'
                            )),
    stoich_coeff            REAL NOT NULL DEFAULT 1.0 CHECK (stoich_coeff > 0.0),
    mass_ratio_to_product   REAL CHECK (mass_ratio_to_product IS NULL OR mass_ratio_to_product > 0.0),
    PRIMARY KEY (reaction_id, cas_number, role)
);

CREATE TABLE IF NOT EXISTS incidents (
    incident_id         TEXT PRIMARY KEY,
    facility_id         TEXT REFERENCES facilities(facility_id) ON DELETE SET NULL,
    facility_name       TEXT NOT NULL,
    country             TEXT NOT NULL,
    state_region        TEXT,
    latitude            REAL CHECK (latitude IS NULL OR (latitude BETWEEN -90.0 AND 90.0)),
    longitude           REAL CHECK (longitude IS NULL OR (longitude BETWEEN -180.0 AND 180.0)),
    incident_date       TEXT NOT NULL,
    severity            TEXT NOT NULL,
    status              TEXT NOT NULL,
    affected_cas_list   TEXT NOT NULL DEFAULT '[]',
    summary             TEXT NOT NULL,
    source_system       TEXT NOT NULL CHECK (source_system IN (
                            'csb',
                            'osha',
                            'seveso',
                            'historical_verified'
                        )),
    source_record_id    TEXT NOT NULL,
    source_url          TEXT NOT NULL,
    ingested_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS thermal_observations (
    obs_id              TEXT PRIMARY KEY,
    facility_id         TEXT NOT NULL REFERENCES facilities(facility_id) ON DELETE CASCADE,
    observed_date       TEXT NOT NULL,
    satellite           TEXT NOT NULL,
    detections_count    INTEGER NOT NULL DEFAULT 0 CHECK (detections_count >= 0),
    max_frp_mw          REAL,
    mean_bright_ti4_k   REAL,
    min_distance_km     REAL,
    baseline_status     TEXT NOT NULL CHECK (baseline_status IN (
                            'active_thermal',
                            'low_thermal',
                            'thermally_dark',
                            'baseline_building',
                            'non_thermal_facility'
                        )),
    raw_hash            TEXT NOT NULL,
    source_system       TEXT NOT NULL DEFAULT 'nasa_firms_viirs',
    source_record_id    TEXT NOT NULL,
    source_url          TEXT NOT NULL,
    ingested_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rekor_proofs (
    proof_id            TEXT PRIMARY KEY,
    artifact_type       TEXT NOT NULL,
    artifact_path       TEXT NOT NULL,
    artifact_sha256     TEXT NOT NULL,
    rekor_log_index     INTEGER NOT NULL,
    rekor_uuid          TEXT NOT NULL,
    integrated_time     INTEGER NOT NULL,
    rekor_url           TEXT NOT NULL,
    verified_online     INTEGER NOT NULL DEFAULT 0 CHECK (verified_online IN (0, 1)),
    source_system       TEXT NOT NULL DEFAULT 'sigstore_rekor',
    source_record_id    TEXT NOT NULL,
    source_url          TEXT NOT NULL,
    ingested_at         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_molecules_cid ON molecules(pubchem_cid);
CREATE INDEX IF NOT EXISTS idx_molecules_tier ON molecules(criticality_tier);
CREATE INDEX IF NOT EXISTS idx_facilities_country ON facilities(country);
CREATE INDEX IF NOT EXISTS idx_facilities_chokepoint ON facilities(is_chokepoint_monitored);
CREATE INDEX IF NOT EXISTS idx_facilities_naics ON facilities(primary_naics);
CREATE INDEX IF NOT EXISTS idx_fc_cas_role ON facility_chemicals(cas_number, activity_role);
CREATE INDEX IF NOT EXISTS idx_fc_facility ON facility_chemicals(facility_id);
CREATE INDEX IF NOT EXISTS idx_reactions_target ON reactions(target_cas);
CREATE INDEX IF NOT EXISTS idx_rp_cas_role ON reaction_participants(cas_number, role);
CREATE INDEX IF NOT EXISTS idx_incidents_facility ON incidents(facility_id);
CREATE INDEX IF NOT EXISTS idx_incidents_date ON incidents(incident_date);
CREATE INDEX IF NOT EXISTS idx_thermal_fac_date ON thermal_observations(facility_id, observed_date);
"""


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _json_dumps_field(value: Any) -> str:
    if isinstance(value, str):
        # Validate JSON if string
        json.loads(value)
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def connect_db(db_path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open a configured SQLite connection (enabling foreign keys & Row factory)."""
    path_str = str(db_path)
    if path_str != ":memory:":
        Path(path_str).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path_str)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    if path_str != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def init_db(db_path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Initialize SQLite database schema and return an open connection."""
    conn = connect_db(db_path)
    conn.executescript(SCHEMA_SQL)
    conn.commit()
    return conn


@contextmanager
def db_session(db_path: Path | str = DEFAULT_DB_PATH) -> Iterator[sqlite3.Connection]:
    """Context manager that opens, commits, and closes a SQLite database connection."""
    conn = init_db(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def upsert_molecule(conn: sqlite3.Connection, rec: dict[str, Any]) -> None:
    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO molecules (
            cas_number, name, iupac_name, pubchem_cid, formula, molecular_weight,
            smiles, inchikey, sector_tags, storage_class, criticality_tier,
            echa_tonnage_band, source_system, source_record_id, source_url,
            ingested_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(cas_number) DO UPDATE SET
            name = COALESCE(NULLIF(excluded.name, ''), molecules.name),
            iupac_name = COALESCE(excluded.iupac_name, molecules.iupac_name),
            pubchem_cid = COALESCE(excluded.pubchem_cid, molecules.pubchem_cid),
            formula = COALESCE(excluded.formula, molecules.formula),
            molecular_weight = COALESCE(excluded.molecular_weight, molecules.molecular_weight),
            smiles = COALESCE(excluded.smiles, molecules.smiles),
            inchikey = COALESCE(excluded.inchikey, molecules.inchikey),
            sector_tags = CASE WHEN excluded.sector_tags != '[]' THEN excluded.sector_tags ELSE molecules.sector_tags END,
            storage_class = excluded.storage_class,
            criticality_tier = MIN(molecules.criticality_tier, excluded.criticality_tier),
            echa_tonnage_band = COALESCE(excluded.echa_tonnage_band, molecules.echa_tonnage_band),
            source_system = excluded.source_system,
            source_record_id = excluded.source_record_id,
            source_url = excluded.source_url,
            updated_at = excluded.updated_at
        """,
        (
            rec["cas_number"],
            rec["name"],
            rec.get("iupac_name"),
            rec.get("pubchem_cid"),
            rec.get("formula"),
            rec.get("molecular_weight"),
            rec.get("smiles"),
            rec.get("inchikey"),
            _json_dumps_field(rec.get("sector_tags", [])),
            rec.get("storage_class", "bulk_polymer_precursor"),
            int(rec.get("criticality_tier", 3)),
            rec.get("echa_tonnage_band"),
            rec["source_system"],
            str(rec.get("source_record_id") or rec["cas_number"]),
            rec["source_url"],
            rec.get("ingested_at") or now,
            rec.get("updated_at") or now,
        ),
    )


def upsert_facility(conn: sqlite3.Connection, rec: dict[str, Any]) -> None:
    now = utc_now_iso()
    op_status = str(rec.get("operational_status") or "active").strip().lower()
    if op_status not in {
        "active",
        "terminal_only",
        "permanently_closed",
        "decommissioned",
        "incident_halted",
    }:
        op_status = "active"
    conn.execute(
        """
        INSERT INTO facilities (
            facility_id, name, parent_company, country, state_region, city,
            latitude, longitude, primary_naics, facility_type, epa_frs_id,
            echo_compliance_status, is_chokepoint_monitored, thermal_signature_expected,
            operational_status, source_system, source_record_id, source_url,
            ingested_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(facility_id) DO UPDATE SET
            name = excluded.name,
            parent_company = COALESCE(excluded.parent_company, facilities.parent_company),
            country = excluded.country,
            state_region = COALESCE(excluded.state_region, facilities.state_region),
            city = COALESCE(excluded.city, facilities.city),
            latitude = excluded.latitude,
            longitude = excluded.longitude,
            primary_naics = COALESCE(excluded.primary_naics, facilities.primary_naics),
            facility_type = excluded.facility_type,
            epa_frs_id = COALESCE(excluded.epa_frs_id, facilities.epa_frs_id),
            echo_compliance_status = COALESCE(excluded.echo_compliance_status, facilities.echo_compliance_status),
            is_chokepoint_monitored = MAX(facilities.is_chokepoint_monitored, excluded.is_chokepoint_monitored),
            thermal_signature_expected = excluded.thermal_signature_expected,
            operational_status = CASE
                WHEN excluded.operational_status != 'active' THEN excluded.operational_status
                ELSE facilities.operational_status
            END,
            source_system = excluded.source_system,
            source_record_id = excluded.source_record_id,
            source_url = excluded.source_url,
            updated_at = excluded.updated_at
        """,
        (
            rec["facility_id"],
            rec["name"],
            rec.get("parent_company"),
            str(rec["country"]).upper(),
            rec.get("state_region"),
            rec.get("city"),
            float(rec["latitude"]),
            float(rec["longitude"]),
            rec.get("primary_naics"),
            rec.get("facility_type", "chemical_plant"),
            rec.get("epa_frs_id"),
            rec.get("echo_compliance_status"),
            int(bool(rec.get("is_chokepoint_monitored", False))),
            int(bool(rec.get("thermal_signature_expected", False))),
            op_status,
            rec["source_system"],
            str(rec.get("source_record_id") or rec["facility_id"]),
            rec["source_url"],
            rec.get("ingested_at") or now,
            rec.get("updated_at") or now,
        ),
    )


def upsert_facility_chemical(conn: sqlite3.Connection, rec: dict[str, Any]) -> None:
    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO facility_chemicals (
            facility_id, cas_number, reporting_year, activity_role,
            produce_flag, import_flag, on_site_use_flag, sale_dist_flag,
            reactant_flag, formulation_flag, repackaging_flag, ancillary_flag,
            max_amount_code, estimated_capacity_weight, synthesis_confidence,
            purity_grade, source_system, source_record_id, source_url, ingested_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(facility_id, cas_number, reporting_year) DO UPDATE SET
            activity_role = excluded.activity_role,
            produce_flag = excluded.produce_flag,
            import_flag = excluded.import_flag,
            on_site_use_flag = excluded.on_site_use_flag,
            sale_dist_flag = excluded.sale_dist_flag,
            reactant_flag = excluded.reactant_flag,
            formulation_flag = excluded.formulation_flag,
            repackaging_flag = excluded.repackaging_flag,
            ancillary_flag = excluded.ancillary_flag,
            max_amount_code = COALESCE(excluded.max_amount_code, facility_chemicals.max_amount_code),
            estimated_capacity_weight = excluded.estimated_capacity_weight,
            synthesis_confidence = excluded.synthesis_confidence,
            purity_grade = excluded.purity_grade,
            source_system = excluded.source_system,
            source_record_id = excluded.source_record_id,
            source_url = excluded.source_url,
            ingested_at = excluded.ingested_at
        """,
        (
            rec["facility_id"],
            rec["cas_number"],
            int(rec["reporting_year"]),
            rec["activity_role"],
            int(bool(rec.get("produce_flag", False))),
            int(bool(rec.get("import_flag", False))),
            int(bool(rec.get("on_site_use_flag", False))),
            int(bool(rec.get("sale_dist_flag", False))),
            int(bool(rec.get("reactant_flag", False))),
            int(bool(rec.get("formulation_flag", False))),
            int(bool(rec.get("repackaging_flag", False))),
            int(bool(rec.get("ancillary_flag", False))),
            rec.get("max_amount_code"),
            float(rec.get("estimated_capacity_weight", 1.0)),
            float(rec.get("synthesis_confidence", 0.0)),
            rec.get("purity_grade", "industrial"),
            rec["source_system"],
            str(rec["source_record_id"]),
            rec["source_url"],
            rec.get("ingested_at") or now,
        ),
    )


def upsert_reaction(
    conn: sqlite3.Connection,
    rec: dict[str, Any],
    participants: Iterable[dict[str, Any]] | None = None,
) -> None:
    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO reactions (
            reaction_id, route_name, process_family, target_cas, yield_pct,
            temp_c, pressure_bar, purity_grade, qual_lead_time_days,
            capex_delta_class, impurity_risk_flags, source_system,
            source_record_id, source_ref, source_url, ingested_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(reaction_id) DO UPDATE SET
            route_name = excluded.route_name,
            process_family = excluded.process_family,
            target_cas = excluded.target_cas,
            yield_pct = excluded.yield_pct,
            temp_c = excluded.temp_c,
            pressure_bar = excluded.pressure_bar,
            purity_grade = excluded.purity_grade,
            qual_lead_time_days = excluded.qual_lead_time_days,
            capex_delta_class = excluded.capex_delta_class,
            impurity_risk_flags = excluded.impurity_risk_flags,
            source_system = excluded.source_system,
            source_record_id = excluded.source_record_id,
            source_ref = excluded.source_ref,
            source_url = excluded.source_url,
            ingested_at = excluded.ingested_at
        """,
        (
            rec["reaction_id"],
            rec["route_name"],
            rec["process_family"],
            rec["target_cas"],
            rec.get("yield_pct"),
            rec.get("temp_c"),
            rec.get("pressure_bar"),
            rec.get("purity_grade", "industrial"),
            int(rec.get("qual_lead_time_days", 90)),
            rec.get("capex_delta_class", "medium"),
            _json_dumps_field(rec.get("impurity_risk_flags", [])),
            rec["source_system"],
            str(rec.get("source_record_id") or rec["reaction_id"]),
            rec["source_ref"],
            rec["source_url"],
            rec.get("ingested_at") or now,
        ),
    )
    if participants is not None:
        for p in participants:
            conn.execute(
                """
                INSERT INTO reaction_participants (
                    reaction_id, cas_number, role, stoich_coeff, mass_ratio_to_product
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(reaction_id, cas_number, role) DO UPDATE SET
                    stoich_coeff = excluded.stoich_coeff,
                    mass_ratio_to_product = excluded.mass_ratio_to_product
                """,
                (
                    rec["reaction_id"],
                    p["cas_number"],
                    p["role"],
                    float(p.get("stoich_coeff", 1.0)),
                    p.get("mass_ratio_to_product"),
                ),
            )


def upsert_incident(conn: sqlite3.Connection, rec: dict[str, Any]) -> None:
    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO incidents (
            incident_id, facility_id, facility_name, country, state_region,
            latitude, longitude, incident_date, severity, status,
            affected_cas_list, summary, source_system, source_record_id,
            source_url, ingested_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(incident_id) DO UPDATE SET
            facility_id = COALESCE(excluded.facility_id, incidents.facility_id),
            facility_name = excluded.facility_name,
            country = excluded.country,
            state_region = excluded.state_region,
            latitude = COALESCE(excluded.latitude, incidents.latitude),
            longitude = COALESCE(excluded.longitude, incidents.longitude),
            incident_date = excluded.incident_date,
            severity = excluded.severity,
            status = excluded.status,
            affected_cas_list = excluded.affected_cas_list,
            summary = excluded.summary,
            source_system = excluded.source_system,
            source_record_id = excluded.source_record_id,
            source_url = excluded.source_url,
            ingested_at = excluded.ingested_at
        """,
        (
            rec["incident_id"],
            rec.get("facility_id"),
            rec["facility_name"],
            str(rec["country"]).upper(),
            rec.get("state_region"),
            rec.get("latitude"),
            rec.get("longitude"),
            rec["incident_date"],
            rec["severity"],
            rec["status"],
            _json_dumps_field(rec.get("affected_cas_list", [])),
            rec["summary"],
            rec["source_system"],
            str(rec.get("source_record_id") or rec["incident_id"]),
            rec["source_url"],
            rec.get("ingested_at") or now,
        ),
    )


def upsert_thermal_observation(conn: sqlite3.Connection, rec: dict[str, Any]) -> None:
    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO thermal_observations (
            obs_id, facility_id, observed_date, satellite, detections_count,
            max_frp_mw, mean_bright_ti4_k, min_distance_km, baseline_status,
            raw_hash, source_system, source_record_id, source_url, ingested_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(obs_id) DO UPDATE SET
            detections_count = excluded.detections_count,
            max_frp_mw = excluded.max_frp_mw,
            mean_bright_ti4_k = excluded.mean_bright_ti4_k,
            min_distance_km = excluded.min_distance_km,
            baseline_status = excluded.baseline_status,
            raw_hash = excluded.raw_hash,
            source_system = excluded.source_system,
            source_record_id = excluded.source_record_id,
            source_url = excluded.source_url,
            ingested_at = excluded.ingested_at
        """,
        (
            rec["obs_id"],
            rec["facility_id"],
            rec["observed_date"],
            rec["satellite"],
            int(rec.get("detections_count", 0)),
            rec.get("max_frp_mw"),
            rec.get("mean_bright_ti4_k"),
            rec.get("min_distance_km"),
            rec["baseline_status"],
            rec["raw_hash"],
            rec.get("source_system", "nasa_firms_viirs"),
            str(rec.get("source_record_id") or rec["obs_id"]),
            rec["source_url"],
            rec.get("ingested_at") or now,
        ),
    )


def upsert_rekor_proof(conn: sqlite3.Connection, rec: dict[str, Any]) -> None:
    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO rekor_proofs (
            proof_id, artifact_type, artifact_path, artifact_sha256,
            rekor_log_index, rekor_uuid, integrated_time, rekor_url,
            verified_online, source_system, source_record_id, source_url, ingested_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(proof_id) DO UPDATE SET
            rekor_log_index = excluded.rekor_log_index,
            rekor_uuid = excluded.rekor_uuid,
            integrated_time = excluded.integrated_time,
            rekor_url = excluded.rekor_url,
            verified_online = excluded.verified_online,
            ingested_at = excluded.ingested_at
        """,
        (
            rec["proof_id"],
            rec["artifact_type"],
            rec["artifact_path"],
            rec["artifact_sha256"],
            int(rec["rekor_log_index"]),
            rec["rekor_uuid"],
            int(rec["integrated_time"]),
            rec["rekor_url"],
            int(bool(rec.get("verified_online", False))),
            rec.get("source_system", "sigstore_rekor"),
            str(rec.get("source_record_id") or rec["rekor_uuid"]),
            rec.get("source_url") or rec["rekor_url"],
            rec.get("ingested_at") or now,
        ),
    )


def get_substrate_stats(conn: sqlite3.Connection) -> dict[str, Any]:
    """Return comprehensive row counts and synthesis-vs-blending breakdown."""
    tables = [
        "molecules",
        "facilities",
        "facility_chemicals",
        "reactions",
        "reaction_participants",
        "incidents",
        "thermal_observations",
        "rekor_proofs",
    ]
    counts = {
        t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        for t in tables
    }
    role_rows = conn.execute(
        "SELECT activity_role, COUNT(*) AS cnt FROM facility_chemicals GROUP BY activity_role"
    ).fetchall()
    counts["facility_chemicals_by_role"] = {r["activity_role"]: r["cnt"] for r in role_rows}
    counts["chokepoint_monitored_facilities"] = conn.execute(
        "SELECT COUNT(*) FROM facilities WHERE is_chokepoint_monitored = 1"
    ).fetchone()[0]
    counts["thermal_monitored_facilities_distinct"] = conn.execute(
        "SELECT COUNT(DISTINCT facility_id) FROM thermal_observations"
    ).fetchone()[0]
    counts["countries_distinct"] = conn.execute(
        "SELECT COUNT(DISTINCT country) FROM facilities"
    ).fetchone()[0]
    return counts
