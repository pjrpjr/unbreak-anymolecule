"""Stoichiometric-to-plant dependency graph compiler.

Compiles verified SQLite rows into an in-memory directed graph linking:
  physical synthesis facilities <-> CAS molecules <-> downstream stoichiometric reactions.

Strictly excludes `formulator_blender`, `ancillary_user`, `importer_distributor`,
`on_site_reactant`, and `unknown` rows from synthesis capacity pools, and deduplicates
multi-year facility-chemical filings to the latest reporting year per (facility, CAS).
"""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from unbreak_anymolecule.chem.cas import resolve_cas_alias
from unbreak_anymolecule.db import DEFAULT_DB_PATH, connect_db

# Which facility/route purity grades satisfy a requested required_purity_grade
PURITY_COMPATIBILITY: dict[str, frozenset[str]] = {
    "electronic_99_999": frozenset({"electronic_99_999"}),
    "pharma_gmp": frozenset({"pharma_gmp"}),
    "battery_grade": frozenset({"battery_grade", "electronic_99_999"}),
    "industrial": frozenset({"industrial", "battery_grade", "pharma_gmp", "electronic_99_999"}),
}


def is_purity_compatible(available_grade: str, required_grade: str | None) -> bool:
    """Return True if an available purity grade can satisfy the required purity grade."""
    if not required_grade:
        return True
    allowed = PURITY_COMPATIBILITY.get(required_grade, frozenset({required_grade}))
    return available_grade in allowed


def compute_hhi(weights: dict[str, float]) -> float:
    """Compute Herfindahl-Hirschman Index (0..10000) from entity capacity weights.

    Returns 10000.0 when no positive capacity remains (complete supply collapse).
    """
    positives = [w for w in weights.values() if w > 0.0]
    total = sum(positives)
    if total <= 0.0:
        return 10000.0
    return round(sum(((w / total) * 100.0) ** 2 for w in positives), 2)


@dataclass(frozen=True)
class MoleculeNode:
    cas_number: str
    name: str
    iupac_name: str | None
    pubchem_cid: int | None
    formula: str | None
    molecular_weight: float | None
    smiles: str | None
    inchikey: str | None
    sector_tags: tuple[str, ...]
    storage_class: str
    criticality_tier: int
    echa_tonnage_band: str | None
    source_system: str
    source_url: str


@dataclass(frozen=True)
class FacilityNode:
    facility_id: str
    name: str
    parent_company: str | None
    country: str
    state_region: str | None
    city: str | None
    latitude: float
    longitude: float
    primary_naics: str | None
    facility_type: str
    epa_frs_id: str | None
    echo_compliance_status: str | None
    is_chokepoint_monitored: bool
    thermal_signature_expected: bool
    source_system: str
    source_url: str
    operational_status: str = "active"


@dataclass(frozen=True)
class FacilityChemicalEdge:
    facility_id: str
    cas_number: str
    reporting_year: int
    activity_role: str
    produce_flag: bool
    import_flag: bool
    on_site_use_flag: bool
    sale_dist_flag: bool
    reactant_flag: bool
    formulation_flag: bool
    repackaging_flag: bool
    ancillary_flag: bool
    max_amount_code: str | None
    estimated_capacity_weight: float
    synthesis_confidence: float
    purity_grade: str
    source_system: str
    source_record_id: str


@dataclass(frozen=True)
class ReactionParticipant:
    reaction_id: str
    cas_number: str
    role: str
    stoich_coeff: float
    mass_ratio_to_product: float | None


@dataclass(frozen=True)
class ReactionNode:
    reaction_id: str
    route_name: str
    process_family: str
    target_cas: str
    yield_pct: float | None
    temp_c: float | None
    pressure_bar: float | None
    purity_grade: str
    qual_lead_time_days: int
    capex_delta_class: str
    impurity_risk_flags: tuple[str, ...]
    source_system: str
    source_ref: str
    source_url: str
    participants: tuple[ReactionParticipant, ...] = ()

    def input_participants(self) -> tuple[ReactionParticipant, ...]:
        return tuple(
            p for p in self.participants if p.role in {"reactant", "reagent", "catalyst", "solvent"}
        )

    def reactant_cas_numbers(self) -> tuple[str, ...]:
        return tuple(p.cas_number for p in self.participants if p.role == "reactant")


@dataclass(frozen=True)
class ThermalRecord:
    obs_id: str
    facility_id: str
    observed_date: str
    satellite: str
    detections_count: int
    max_frp_mw: float | None
    mean_bright_ti4_k: float | None
    min_distance_km: float | None
    baseline_status: str
    raw_hash: str


@dataclass(frozen=True)
class IncidentRecord:
    incident_id: str
    facility_id: str | None
    facility_name: str
    country: str
    state_region: str | None
    incident_date: str
    severity: str
    status: str
    affected_cas_list: tuple[str, ...]
    summary: str
    source_system: str
    source_url: str


@dataclass
class StoichiometricPlantGraph:
    """Compiled directed graph of physical synthesis facilities and chemical reactions."""

    molecules: dict[str, MoleculeNode] = field(default_factory=dict)
    facilities: dict[str, FacilityNode] = field(default_factory=dict)
    synthesis_producers_by_cas: dict[str, list[FacilityChemicalEdge]] = field(
        default_factory=lambda: defaultdict(list)
    )
    excluded_non_synthesis_by_cas: dict[str, list[FacilityChemicalEdge]] = field(
        default_factory=lambda: defaultdict(list)
    )
    synthesis_cas_by_facility: dict[str, list[FacilityChemicalEdge]] = field(
        default_factory=lambda: defaultdict(list)
    )
    reactions_by_id: dict[str, ReactionNode] = field(default_factory=dict)
    reactions_by_target_cas: dict[str, list[ReactionNode]] = field(
        default_factory=lambda: defaultdict(list)
    )
    downstream_reactions_by_input_cas: dict[str, list[tuple[ReactionNode, ReactionParticipant]]] = (
        field(default_factory=lambda: defaultdict(list))
    )
    latest_thermal_by_facility: dict[str, ThermalRecord] = field(default_factory=dict)
    incidents_by_facility: dict[str, list[IncidentRecord]] = field(
        default_factory=lambda: defaultdict(list)
    )
    min_synthesis_confidence: float = 0.5

    def get_synthesis_producers(
        self,
        cas_number: str,
        required_purity_grade: str | None = None,
    ) -> list[FacilityChemicalEdge]:
        """Return verified active synthesis_producer edges for a CAS (optionally purity-filtered)."""
        resolved = resolve_cas_alias(cas_number, self.molecules)
        edges = self.synthesis_producers_by_cas.get(resolved, [])
        if not required_purity_grade:
            return list(edges)
        return [e for e in edges if is_purity_compatible(e.purity_grade, required_purity_grade)]

    def compute_concentration_metrics(
        self,
        cas_number: str,
        excluded_facility_ids: set[str] | None = None,
        excluded_countries: set[str] | None = None,
        required_purity_grade: str | None = None,
    ) -> dict[str, float | int]:
        """Compute capacity totals and Facility/Country/Parent-Company HHI for a CAS."""
        resolved = resolve_cas_alias(cas_number, self.molecules)
        excluded_facs = excluded_facility_ids or set()
        excluded_ctrys = {c.upper() for c in (excluded_countries or set())}
        producers = self.get_synthesis_producers(resolved, required_purity_grade)

        fac_weights: dict[str, float] = defaultdict(float)
        country_weights: dict[str, float] = defaultdict(float)
        parent_weights: dict[str, float] = defaultdict(float)

        for edge in producers:
            fac = self.facilities.get(edge.facility_id)
            if fac is None:
                continue
            if edge.facility_id in excluded_facs or fac.country.upper() in excluded_ctrys:
                continue
            w = edge.estimated_capacity_weight
            fac_weights[edge.facility_id] += w
            country_weights[fac.country.upper()] += w
            parent_key = (fac.parent_company or fac.facility_id).strip().upper()
            parent_weights[parent_key] += w

        return {
            "producer_count": len(fac_weights),
            "total_capacity_weight": round(sum(fac_weights.values()), 4),
            "facility_hhi": compute_hhi(fac_weights),
            "country_hhi": compute_hhi(country_weights),
            "parent_company_hhi": compute_hhi(parent_weights),
            "excluded_non_synthesis_count": len(self.excluded_non_synthesis_by_cas.get(resolved, [])),
        }

    def summary(self) -> dict[str, int]:
        return {
            "molecules": len(self.molecules),
            "facilities": len(self.facilities),
            "synthesis_producer_edges": sum(len(v) for v in self.synthesis_producers_by_cas.values()),
            "excluded_non_synthesis_edges": sum(
                len(v) for v in self.excluded_non_synthesis_by_cas.values()
            ),
            "reactions": len(self.reactions_by_id),
            "facilities_with_thermal": len(self.latest_thermal_by_facility),
        }


def _parse_json_tuple(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return tuple(str(x) for x in parsed)
    except json.JSONDecodeError:
        pass
    return ()


def compile_graph(
    db_or_conn: Path | str | sqlite3.Connection = DEFAULT_DB_PATH,
    min_synthesis_confidence: float = 0.5,
) -> StoichiometricPlantGraph:
    """Compile the full directed stoichiometric-to-plant graph from SQLite."""
    close_conn = False
    if isinstance(db_or_conn, sqlite3.Connection):
        conn = db_or_conn
    else:
        conn = connect_db(db_or_conn)
        close_conn = True

    try:
        graph = StoichiometricPlantGraph(min_synthesis_confidence=min_synthesis_confidence)

        # 1. Load molecules
        for row in conn.execute("SELECT * FROM molecules"):
            mol = MoleculeNode(
                cas_number=row["cas_number"],
                name=row["name"],
                iupac_name=row["iupac_name"],
                pubchem_cid=row["pubchem_cid"],
                formula=row["formula"],
                molecular_weight=row["molecular_weight"],
                smiles=row["smiles"],
                inchikey=row["inchikey"],
                sector_tags=_parse_json_tuple(row["sector_tags"]),
                storage_class=row["storage_class"],
                criticality_tier=int(row["criticality_tier"]),
                echa_tonnage_band=row["echa_tonnage_band"],
                source_system=row["source_system"],
                source_url=row["source_url"],
            )
            graph.molecules[mol.cas_number] = mol

        # 2. Load facilities
        fac_cols = {r[1] for r in conn.execute("PRAGMA table_info(facilities)").fetchall()}
        has_op_status = "operational_status" in fac_cols
        for row in conn.execute("SELECT * FROM facilities"):
            fac = FacilityNode(
                facility_id=row["facility_id"],
                name=row["name"],
                parent_company=row["parent_company"],
                country=row["country"].upper(),
                state_region=row["state_region"],
                city=row["city"],
                latitude=float(row["latitude"]),
                longitude=float(row["longitude"]),
                primary_naics=row["primary_naics"],
                facility_type=row["facility_type"],
                epa_frs_id=row["epa_frs_id"],
                echo_compliance_status=row["echo_compliance_status"],
                is_chokepoint_monitored=bool(row["is_chokepoint_monitored"]),
                thermal_signature_expected=bool(row["thermal_signature_expected"]),
                operational_status=str(row["operational_status"]) if has_op_status else "active",
                source_system=row["source_system"],
                source_url=row["source_url"],
            )
            graph.facilities[fac.facility_id] = fac

        # 3. Load latest-year facility_chemicals per (facility_id, cas_number) to avoid double counting
        fc_query = """
            SELECT fc.*
            FROM facility_chemicals fc
            INNER JOIN (
                SELECT facility_id, cas_number, MAX(reporting_year) AS max_year
                FROM facility_chemicals
                GROUP BY facility_id, cas_number
            ) latest
            ON fc.facility_id = latest.facility_id
               AND fc.cas_number = latest.cas_number
               AND fc.reporting_year = latest.max_year
        """
        for row in conn.execute(fc_query):
            edge = FacilityChemicalEdge(
                facility_id=row["facility_id"],
                cas_number=row["cas_number"],
                reporting_year=int(row["reporting_year"]),
                activity_role=row["activity_role"],
                produce_flag=bool(row["produce_flag"]),
                import_flag=bool(row["import_flag"]),
                on_site_use_flag=bool(row["on_site_use_flag"]),
                sale_dist_flag=bool(row["sale_dist_flag"]),
                reactant_flag=bool(row["reactant_flag"]),
                formulation_flag=bool(row["formulation_flag"]),
                repackaging_flag=bool(row["repackaging_flag"]),
                ancillary_flag=bool(row["ancillary_flag"]),
                max_amount_code=row["max_amount_code"],
                estimated_capacity_weight=float(row["estimated_capacity_weight"]),
                synthesis_confidence=float(row["synthesis_confidence"]),
                purity_grade=row["purity_grade"],
                source_system=row["source_system"],
                source_record_id=row["source_record_id"],
            )
            # STRICT synthesis-vs-blending & active operational_status separation gate (F-01, F-04)
            fac = graph.facilities.get(edge.facility_id)
            is_active_fac = fac is not None and fac.operational_status == "active"
            if (
                is_active_fac
                and edge.activity_role == "synthesis_producer"
                and edge.produce_flag
                and edge.estimated_capacity_weight > 0.0
                and edge.synthesis_confidence >= min_synthesis_confidence
            ):
                graph.synthesis_producers_by_cas[edge.cas_number].append(edge)
                graph.synthesis_cas_by_facility[edge.facility_id].append(edge)
            else:
                graph.excluded_non_synthesis_by_cas[edge.cas_number].append(edge)

        # Deterministic ordering
        for cas in graph.synthesis_producers_by_cas:
            graph.synthesis_producers_by_cas[cas].sort(
                key=lambda e: (-e.estimated_capacity_weight, e.facility_id)
            )

        # 4. Load reactions & participants
        participants_by_rxn: dict[str, list[ReactionParticipant]] = defaultdict(list)
        for row in conn.execute("SELECT * FROM reaction_participants"):
            part = ReactionParticipant(
                reaction_id=row["reaction_id"],
                cas_number=row["cas_number"],
                role=row["role"],
                stoich_coeff=float(row["stoich_coeff"]),
                mass_ratio_to_product=row["mass_ratio_to_product"],
            )
            participants_by_rxn[part.reaction_id].append(part)

        for row in conn.execute("SELECT * FROM reactions"):
            rxn_id = row["reaction_id"]
            parts = tuple(
                sorted(
                    participants_by_rxn.get(rxn_id, []),
                    key=lambda p: (p.role, p.cas_number),
                )
            )
            rxn = ReactionNode(
                reaction_id=rxn_id,
                route_name=row["route_name"],
                process_family=row["process_family"],
                target_cas=row["target_cas"],
                yield_pct=row["yield_pct"],
                temp_c=row["temp_c"],
                pressure_bar=row["pressure_bar"],
                purity_grade=row["purity_grade"],
                qual_lead_time_days=int(row["qual_lead_time_days"]),
                capex_delta_class=row["capex_delta_class"],
                impurity_risk_flags=_parse_json_tuple(row["impurity_risk_flags"]),
                source_system=row["source_system"],
                source_ref=row["source_ref"],
                source_url=row["source_url"],
                participants=parts,
            )
            graph.reactions_by_id[rxn_id] = rxn
            graph.reactions_by_target_cas[rxn.target_cas].append(rxn)
            for part in rxn.input_participants():
                # Avoid self-loop edges where input CAS == target CAS
                if part.cas_number != rxn.target_cas:
                    graph.downstream_reactions_by_input_cas[part.cas_number].append((rxn, part))

        # 5. Load latest thermal observation per facility
        thermal_query = """
            SELECT t.*
            FROM thermal_observations t
            INNER JOIN (
                SELECT facility_id, MAX(observed_date) AS max_date
                FROM thermal_observations
                GROUP BY facility_id
            ) latest
            ON t.facility_id = latest.facility_id AND t.observed_date = latest.max_date
            ORDER BY t.ingested_at DESC
        """
        for row in conn.execute(thermal_query):
            fid = row["facility_id"]
            if fid not in graph.latest_thermal_by_facility:
                graph.latest_thermal_by_facility[fid] = ThermalRecord(
                    obs_id=row["obs_id"],
                    facility_id=fid,
                    observed_date=row["observed_date"],
                    satellite=row["satellite"],
                    detections_count=int(row["detections_count"]),
                    max_frp_mw=row["max_frp_mw"],
                    mean_bright_ti4_k=row["mean_bright_ti4_k"],
                    min_distance_km=row["min_distance_km"],
                    baseline_status=row["baseline_status"],
                    raw_hash=row["raw_hash"],
                )

        # 6. Load incidents
        for row in conn.execute("SELECT * FROM incidents ORDER BY incident_date DESC"):
            inc = IncidentRecord(
                incident_id=row["incident_id"],
                facility_id=row["facility_id"],
                facility_name=row["facility_name"],
                country=row["country"].upper(),
                state_region=row["state_region"],
                incident_date=row["incident_date"],
                severity=row["severity"],
                status=row["status"],
                affected_cas_list=_parse_json_tuple(row["affected_cas_list"]),
                summary=row["summary"],
                source_system=row["source_system"],
                source_url=row["source_url"],
            )
            if inc.facility_id:
                graph.incidents_by_facility[inc.facility_id].append(inc)

        return graph
    finally:
        if close_conn:
            conn.close()
