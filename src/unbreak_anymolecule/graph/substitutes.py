"""Drop-in substitute-plant ranker and alternative synthesis route compiler.

Strictly excludes blenders, formulators, repackagers, importers, and downstream consumers
from substitute synthesis capacity pools, enforces purity-grade compatibility, and scores
unaffected producers by capacity, merchant availability, geographic/corporate diversification,
ECHO compliance status, and VIIRS thermal heartbeat liveness.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from unbreak_anymolecule.chem.cas import resolve_cas_alias
from unbreak_anymolecule.graph.compiler import (
    StoichiometricPlantGraph,
    is_purity_compatible,
)

CAPEX_PENALTY: dict[str, float] = {
    "drop_in_existing": 0.0,
    "low": 8.0,
    "medium": 18.0,
    "high": 32.0,
    "greenfield": 48.0,
}


@dataclass(frozen=True)
class SubstitutePlantCandidate:
    facility_id: str
    facility_name: str
    parent_company: str | None
    country: str
    state_region: str | None
    latitude: float
    longitude: float
    purity_grade: str
    purity_compatible: bool
    is_merchant_producer: bool
    estimated_capacity_weight: float
    unaffected_capacity_share_pct: float
    synthesis_confidence: float
    echo_compliance_status: str | None
    thermal_status: str
    thermal_signature_expected: bool
    geographic_diversified: bool
    corporate_diversified: bool
    composite_score: float
    warnings: tuple[str, ...]
    recorded_incident_count: int = 0
    recent_incidents: tuple[str, ...] = ()


@dataclass(frozen=True)
class SubstitutePlantsReport:
    target_cas: str
    target_name: str
    required_purity_grade: str | None
    disrupted_facility_ids: tuple[str, ...]
    excluded_non_synthesis_count: int
    excluded_purity_mismatch_count: int
    total_unaffected_verified_producers: int
    candidates: tuple[SubstitutePlantCandidate, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AlternativeRouteCandidate:
    reaction_id: str
    route_name: str
    process_family: str
    target_cas: str
    purity_grade: str
    purity_compatible: bool
    is_shock_free: bool
    impacted_inputs: tuple[str, ...]
    required_reactants: tuple[str, ...]
    precursor_availability_score: float  # 0.0 .. 1.0
    step_delta: int
    yield_pct: float | None
    temp_c: float | None
    pressure_bar: float | None
    qual_lead_time_days: int
    capex_delta_class: str
    impurity_risk_flags: tuple[str, ...]
    feasibility_score: float  # 0.0 .. 100.0
    source_system: str
    source_ref: str


@dataclass(frozen=True)
class AlternativeRoutesReport:
    target_cas: str
    target_name: str
    required_purity_grade: str | None
    disrupted_cas_list: tuple[str, ...]
    total_routes_evaluated: int
    shock_free_routes_count: int
    routes: tuple[AlternativeRouteCandidate, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _compliance_score(status: str | None) -> tuple[float, str | None]:
    if not status:
        return 10.0, None
    s = status.lower()
    if any(k in s for k in ("high priority", "significant", "snc", "hpv", "severe")):
        return 2.0, f"compliance_flag:{status}"
    if any(k in s for k in ("violation", "enforcement", "informal")):
        return 6.0, f"compliance_notice:{status}"
    return 15.0, None


def _thermal_score(
    expected: bool,
    status: str | None,
) -> tuple[float, str, str | None]:
    if not expected:
        return 10.0, "non_thermal_facility", None
    if not status or status == "baseline_building":
        return 9.0, status or "baseline_building", None
    if status == "active_thermal":
        return 15.0, "active_thermal", None
    if status == "low_thermal":
        return 6.0, "low_thermal", "viirs_low_thermal_output"
    if status == "thermally_dark":
        return 0.0, "thermally_dark", "viirs_thermally_dark_alert"
    return 10.0, status, None


def rank_substitute_plants(
    graph: StoichiometricPlantGraph,
    target_cas: str,
    disrupted_facility_ids: set[str] | list[str] | tuple[str, ...] = (),
    excluded_countries: set[str] | list[str] | tuple[str, ...] = (),
    required_purity_grade: str | None = None,
    include_purity_mismatches: bool = False,
    limit: int = 20,
) -> SubstitutePlantsReport:
    """Rank unaffected verified synthesis_producer facilities for a target CAS."""
    disrupted_set = set(disrupted_facility_ids)
    excluded_ctry_set = {c.upper() for c in excluded_countries}

    disrupted_countries = {
        graph.facilities[fid].country.upper()
        for fid in disrupted_set
        if fid in graph.facilities
    } | excluded_ctry_set
    disrupted_parents = {
        (graph.facilities[fid].parent_company or "").strip().upper()
        for fid in disrupted_set
        if fid in graph.facilities and graph.facilities[fid].parent_company
    }

    resolved_cas = resolve_cas_alias(target_cas, graph.molecules)
    all_producers = graph.synthesis_producers_by_cas.get(resolved_cas, [])
    excluded_non_synth = len(graph.excluded_non_synthesis_by_cas.get(resolved_cas, []))

    eligible = []
    purity_mismatch_count = 0
    for edge in all_producers:
        if edge.facility_id in disrupted_set:
            continue
        fac = graph.facilities.get(edge.facility_id)
        if fac is None:
            continue
        if fac.country.upper() in excluded_ctry_set:
            continue
        compat = is_purity_compatible(edge.purity_grade, required_purity_grade)
        if not compat:
            purity_mismatch_count += 1
            if not include_purity_mismatches:
                continue
        eligible.append((edge, fac, compat))

    total_unaffected_weight = sum(e.estimated_capacity_weight for e, _f, _c in eligible) or 1.0
    max_weight = max((e.estimated_capacity_weight for e, _f, _c in eligible), default=1.0) or 1.0

    candidates: list[SubstitutePlantCandidate] = []
    for edge, fac, compat in eligible:
        warnings: list[str] = []

        # 1. Capacity + merchant commercial availability (0..35)
        cap_norm = edge.estimated_capacity_weight / max_weight
        merchant_bonus = 10.0 if edge.sale_dist_flag else 2.0
        if not edge.sale_dist_flag:
            warnings.append("captive_producer_not_flagged_for_sale_distribution")
        cap_score = 25.0 * cap_norm + merchant_bonus

        # 2. Geographic & corporate diversification (0..20)
        geo_div = fac.country.upper() not in disrupted_countries if disrupted_countries else True
        parent_norm = (fac.parent_company or "").strip().upper()
        corp_div = (not parent_norm) or (parent_norm not in disrupted_parents)
        div_score = (12.0 if geo_div else 3.0) + (8.0 if corp_div else 2.0)
        if not geo_div:
            warnings.append(f"same_country_as_disruption:{fac.country}")
        if not corp_div:
            warnings.append(f"same_parent_company_as_disruption:{fac.parent_company}")

        # 3. Compliance (0..15)
        comp_score, comp_warn = _compliance_score(fac.echo_compliance_status)
        if comp_warn:
            warnings.append(comp_warn)

        # 4. VIIRS Thermal heartbeat liveness (0..15)
        t_rec = graph.latest_thermal_by_facility.get(fac.facility_id)
        t_score, t_status, t_warn = _thermal_score(
            fac.thermal_signature_expected,
            t_rec.baseline_status if t_rec else None,
        )
        if t_warn:
            warnings.append(t_warn)

        # 5. Synthesis confidence & purity match (0..15)
        conf_score = 15.0 * edge.synthesis_confidence
        if not compat:
            conf_score *= 0.25
            warnings.append(
                f"purity_grade_mismatch:plant={edge.purity_grade},required={required_purity_grade}"
            )

        # 6. Gen-2 F-03: Recorded chemical safety incident risk penalty & explicit warnings
        fac_incidents = graph.incidents_by_facility.get(fac.facility_id, [])
        inc_count = len(fac_incidents)
        inc_penalty = 0.0
        recent_inc_labels: list[str] = []
        if inc_count > 0:
            inc_penalty = min(15.0, 4.0 * inc_count)
            has_severe = any(
                any(k in (inc.severity or "").lower() for k in ("critical", "fatality", "high", "explosion"))
                for inc in fac_incidents
            )
            if has_severe:
                inc_penalty += 6.0
            latest_dt = fac_incidents[0].incident_date
            warnings.append(
                f"recorded_safety_incidents:{inc_count}_events_latest_{latest_dt}"
            )
            if has_severe:
                warnings.append(f"severe_incident_history:{fac_incidents[0].incident_id}")
            recent_inc_labels = [
                f"{inc.incident_id} ({inc.incident_date}, {inc.severity})"
                for inc in fac_incidents[:3]
            ]

        composite = round(
            max(0.0, min(100.0, cap_score + div_score + comp_score + t_score + conf_score - inc_penalty)),
            2,
        )
        share_pct = round((edge.estimated_capacity_weight / total_unaffected_weight) * 100.0, 2)

        candidates.append(
            SubstitutePlantCandidate(
                facility_id=fac.facility_id,
                facility_name=fac.name,
                parent_company=fac.parent_company,
                country=fac.country,
                state_region=fac.state_region,
                latitude=fac.latitude,
                longitude=fac.longitude,
                purity_grade=edge.purity_grade,
                purity_compatible=compat,
                is_merchant_producer=edge.sale_dist_flag,
                estimated_capacity_weight=edge.estimated_capacity_weight,
                unaffected_capacity_share_pct=share_pct,
                synthesis_confidence=edge.synthesis_confidence,
                echo_compliance_status=fac.echo_compliance_status,
                thermal_status=t_status,
                thermal_signature_expected=fac.thermal_signature_expected,
                geographic_diversified=geo_div,
                corporate_diversified=corp_div,
                composite_score=composite,
                warnings=tuple(warnings),
                recorded_incident_count=inc_count,
                recent_incidents=tuple(recent_inc_labels),
            )
        )

    candidates.sort(
        key=lambda c: (
            -int(c.purity_compatible),
            -c.composite_score,
            -c.estimated_capacity_weight,
            c.facility_id,
        )
    )

    mol = graph.molecules.get(target_cas)
    return SubstitutePlantsReport(
        target_cas=target_cas,
        target_name=mol.name if mol else target_cas,
        required_purity_grade=required_purity_grade,
        disrupted_facility_ids=tuple(sorted(disrupted_set)),
        excluded_non_synthesis_count=excluded_non_synth,
        excluded_purity_mismatch_count=purity_mismatch_count,
        total_unaffected_verified_producers=len(candidates),
        candidates=tuple(candidates[:limit]),
    )


def compile_alternative_routes(
    graph: StoichiometricPlantGraph,
    target_cas: str,
    disrupted_cas_set: set[str] | list[str] | tuple[str, ...] = (),
    disrupted_facility_ids: set[str] | list[str] | tuple[str, ...] = (),
    required_purity_grade: str | None = None,
) -> AlternativeRoutesReport:
    """Compile and rank alternative synthesis pathways for a target CAS."""
    disrupted_cas = set(disrupted_cas_set)
    disrupted_facs = set(disrupted_facility_ids)

    routes = graph.reactions_by_target_cas.get(target_cas, [])
    candidates: list[AlternativeRouteCandidate] = []

    for rxn in routes:
        inputs = rxn.input_participants()
        input_cas_all = [p.cas_number for p in inputs]
        reactants = [p.cas_number for p in inputs if p.role == "reactant"]
        impacted = sorted({c for c in input_cas_all if c in disrupted_cas})
        is_shock_free = len(impacted) == 0

        # Evaluate precursor availability across unaffected verified synthesis plants
        checked_inputs = reactants or input_cas_all
        if checked_inputs:
            avail_scores: list[float] = []
            for p_cas in checked_inputs:
                if p_cas in disrupted_cas:
                    avail_scores.append(0.0)
                    continue
                producers = graph.get_synthesis_producers(p_cas)
                if not producers:
                    # Unknown global producer count for common commodity reagent -> conservative 0.65
                    avail_scores.append(0.65)
                else:
                    unaffected = [e for e in producers if e.facility_id not in disrupted_facs]
                    avail_scores.append(len(unaffected) / len(producers))
            precursor_avail = round(sum(avail_scores) / len(avail_scores), 3)
        else:
            precursor_avail = 0.5

        compat = is_purity_compatible(rxn.purity_grade, required_purity_grade)

        # Compute route feasibility score (0..100)
        score = 50.0 if is_shock_free else 10.0
        score += 25.0 * precursor_avail
        if compat:
            score += 15.0
        else:
            score -= 25.0
        if rxn.yield_pct is not None:
            score += 10.0 * (rxn.yield_pct / 100.0)
        else:
            score += 5.0
        score -= CAPEX_PENALTY.get(rxn.capex_delta_class, 18.0) * 0.5
        score -= min(20.0, (rxn.qual_lead_time_days / 365.0) * 20.0)
        score -= min(15.0, len(rxn.impurity_risk_flags) * 3.5)
        feasibility = round(max(0.0, min(100.0, score)), 2)

        # Step delta relative to 1-step baseline route
        step_delta = 0 if is_shock_free and rxn.capex_delta_class == "drop_in_existing" else 1

        candidates.append(
            AlternativeRouteCandidate(
                reaction_id=rxn.reaction_id,
                route_name=rxn.route_name,
                process_family=rxn.process_family,
                target_cas=rxn.target_cas,
                purity_grade=rxn.purity_grade,
                purity_compatible=compat,
                is_shock_free=is_shock_free,
                impacted_inputs=tuple(impacted),
                required_reactants=tuple(sorted(set(reactants))),
                precursor_availability_score=precursor_avail,
                step_delta=step_delta,
                yield_pct=rxn.yield_pct,
                temp_c=rxn.temp_c,
                pressure_bar=rxn.pressure_bar,
                qual_lead_time_days=rxn.qual_lead_time_days,
                capex_delta_class=rxn.capex_delta_class,
                impurity_risk_flags=rxn.impurity_risk_flags,
                feasibility_score=feasibility,
                source_system=rxn.source_system,
                source_ref=rxn.source_ref,
            )
        )

    candidates.sort(
        key=lambda r: (
            -int(r.is_shock_free),
            -int(r.purity_compatible),
            -r.feasibility_score,
            r.qual_lead_time_days,
            r.reaction_id,
        )
    )

    mol = graph.molecules.get(target_cas)
    return AlternativeRoutesReport(
        target_cas=target_cas,
        target_name=mol.name if mol else target_cas,
        required_purity_grade=required_purity_grade,
        disrupted_cas_list=tuple(sorted(disrupted_cas)),
        total_routes_evaluated=len(candidates),
        shock_free_routes_count=sum(1 for c in candidates if c.is_shock_free),
        routes=tuple(candidates),
    )
