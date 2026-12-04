"""Deterministic multi-hop stoichiometric shock-wave propagator (1 to 6 hops).

Gen-2 Architectural Capabilities:
- Exact normalized US state / region matching (zero substring collisions like 'OR' in 'North Carolina')
- Topological multi-hop cascade depth preservation for integrated Verbund complexes & country shocks
- `outage_duration_days` vs physical inventory buffer-absorption modeling
- Nonlinear supply-cliff CBI (Contingent Business Interruption) Underwriting Risk Score (0-100)
- Facility HHI, Country HHI, and Parent-Company HHI before & after shock (strictly verified synthesis pool)
"""

from __future__ import annotations

import heapq
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from typing import Any

from unbreak_anymolecule.chem.cas import resolve_cas_alias
from unbreak_anymolecule.chem.classifier import STORAGE_BUFFER_DAYS
from unbreak_anymolecule.graph.compiler import (
    ReactionNode,
    StoichiometricPlantGraph,
    is_purity_compatible,
)

# Role criticality multipliers when an upstream input is disrupted
ROLE_CRITICALITY: dict[str, float] = {
    "reactant": 1.0,
    "reagent": 0.85,
    "catalyst": 0.75,
    "solvent": 0.55,
}

# Canonical US state full-name <-> 2-letter USPS code mapping (prevents substring false matches!)
US_STATE_NAME_TO_ABBR: dict[str, str] = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR",
    "california": "CA", "colorado": "CO", "connecticut": "CT", "delaware": "DE",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID",
    "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
    "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN", "mississippi": "MS",
    "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK",
    "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC",
    "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT",
    "vermont": "VT", "virginia": "VA", "washington": "WA", "west virginia": "WV",
    "wisconsin": "WI", "wyoming": "WY", "district of columbia": "DC", "puerto rico": "PR",
}
US_VALID_ABBRS: frozenset[str] = frozenset(US_STATE_NAME_TO_ABBR.values())


def _canonicalize_region(country: str, region: str | None) -> str:
    """Normalize a state/region string for exact matching (maps full US state names -> 2-letter code)."""
    if not region:
        return ""
    norm = " ".join(region.strip().lower().split())
    if country.upper() == "US":
        if norm.upper() in US_VALID_ABBRS:
            return norm.upper()
        if norm in US_STATE_NAME_TO_ABBR:
            return US_STATE_NAME_TO_ABBR[norm]
    return norm


@dataclass(frozen=True)
class ShockRequest:
    """Parameters defining a physical plant, regional, or direct CAS disruption."""

    disrupted_facility_ids: tuple[str, ...] = ()
    disrupted_countries: tuple[str, ...] = ()
    disrupted_regions: tuple[tuple[str, str], ...] = ()  # (country, state_region)
    disrupted_cas_shocks: dict[str, float] = field(default_factory=dict)  # cas -> fractional loss (0..1]
    required_purity_grade: str | None = None
    max_hops: int = 6
    min_propagated_share: float = 0.05
    outage_duration_days: int | None = None


@dataclass(frozen=True)
class AffectedMoleculeHop:
    cas_number: str
    molecule_name: str
    hop_distance: int
    storage_class: str
    sector_tags: tuple[str, ...]
    affected_capacity_share: float  # 0.0 .. 1.0
    facility_hhi_before: float
    facility_hhi_after: float
    country_hhi_before: float
    country_hhi_after: float
    parent_company_hhi_before: float
    parent_company_hhi_after: float
    min_days_to_stockout: int
    max_days_to_stockout: int
    via_reaction_id: str | None
    via_route_name: str | None
    upstream_cas: str | None
    alternative_route_available: bool
    min_alt_qual_lead_time_days: int | None
    excluded_non_synthesis_sites: int
    buffer_absorbs_outage: bool = False


@dataclass(frozen=True)
class ShockPropagationResult:
    disrupted_facility_ids: tuple[str, ...]
    disrupted_countries: tuple[str, ...]
    disrupted_regions: tuple[tuple[str, str], ...]
    required_purity_grade: str | None
    max_hops_reached: int
    total_affected_molecules: int
    affected_sectors: tuple[str, ...]
    min_system_stockout_days: int | None
    max_capacity_loss_pct: float
    cbi_underwriting_score: float
    cbi_risk_band: str
    cbi_score_breakdown: dict[str, float]
    hops: tuple[AffectedMoleculeHop, ...]
    outage_duration_days: int | None = None
    outage_buffer_absorbed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _resolve_disrupted_facilities(
    graph: StoichiometricPlantGraph,
    req: ShockRequest,
) -> set[str]:
    disrupted = set(req.disrupted_facility_ids)
    country_set = {c.upper() for c in req.disrupted_countries}
    region_set = {(c.upper(), _canonicalize_region(c, r)) for c, r in req.disrupted_regions}

    for fid, fac in graph.facilities.items():
        fac_ctry = fac.country.upper()
        if fac_ctry in country_set:
            disrupted.add(fid)
            continue
        fac_region = _canonicalize_region(fac_ctry, fac.state_region)
        if not fac_region:
            continue
        for c, r in region_set:
            if fac_ctry == c and fac_region == r:
                disrupted.add(fid)
                break
    return disrupted


def _buffer_days_for_shock(storage_class: str, affected_share: float) -> tuple[int, int]:
    min_d, _med_d, max_d = STORAGE_BUFFER_DAYS.get(storage_class, (30, 50, 90))
    clamped = max(0.05, min(1.0, affected_share))
    factor = 1.0 + (1.0 - clamped) * 0.5
    return max(1, round(min_d * factor)), max(2, round(max_d * factor))


def _evaluate_route_alternatives(
    graph: StoichiometricPlantGraph,
    target_cas: str,
    shocked_cas_shares: dict[str, float],
    disrupted_facilities: set[str],
    required_purity_grade: str | None,
) -> tuple[bool, int | None, float]:
    """Check whether `target_cas` has unaffected alternative synthesis routes.

    Returns (has_unaffected_alt, min_alt_qual_days, effective_downstream_shock).
    """
    routes = [
        r
        for r in graph.reactions_by_target_cas.get(target_cas, [])
        if is_purity_compatible(r.purity_grade, required_purity_grade)
    ]
    if not routes:
        return False, None, 0.0

    route_exposures: list[tuple[float, ReactionNode]] = []
    unaffected_alts: list[ReactionNode] = []

    for rxn in routes:
        max_input_exposure = 0.0
        inputs = rxn.input_participants()
        for part in inputs:
            if part.cas_number in shocked_cas_shares:
                role_mult = ROLE_CRITICALITY.get(part.role, 0.7)
                exposure = shocked_cas_shares[part.cas_number] * role_mult
                max_input_exposure = max(max_input_exposure, exposure)
        route_exposures.append((max_input_exposure, rxn))
        if max_input_exposure < 0.05:
            reactants = rxn.reactant_cas_numbers()
            all_available = True
            for r_cas in reactants:
                producers = graph.get_synthesis_producers(r_cas)
                if producers and not any(e.facility_id not in disrupted_facilities for e in producers):
                    all_available = False
                    break
            if all_available:
                unaffected_alts.append(rxn)

    if not route_exposures:
        return False, None, 0.0

    worst_primary = max(exp for exp, _ in route_exposures)
    if unaffected_alts:
        min_qual = min(r.qual_lead_time_days for r in unaffected_alts)
        switch_friction = min(0.85, 0.25 + (min_qual / 365.0) * 0.65)
        return True, min_qual, min(1.0, worst_primary * switch_friction)

    min_exposure = min(exp for exp, _ in route_exposures)
    return False, None, min(1.0, min_exposure if min_exposure > 0.0 else worst_primary)


def _compute_cbi_score(
    hops: list[AffectedMoleculeHop],
    required_purity_grade: str | None,
    outage_duration_days: int | None = None,
) -> tuple[float, str, dict[str, float]]:
    """Compute transparent 0-100 CBI Underwriting Risk Score with nonlinear supply-cliff response."""
    if not hops:
        return (
            0.0,
            "minimal",
            {
                "capacity_loss_component": 0.0,
                "concentration_component": 0.0,
                "cascade_breadth_component": 0.0,
                "stockout_urgency_component": 0.0,
                "purity_qual_friction_component": 0.0,
            },
        )

    max_loss = max(h.affected_capacity_share for h in hops)
    # Concave supply-cliff curve: losing 45-55% of a global specialty molecule causes acute shortage!
    cap_comp = round(35.0 * (max_loss ** 0.65), 2)

    max_hhi_after = max(
        max(h.facility_hhi_after, h.country_hhi_after, h.parent_company_hhi_after) for h in hops
    )
    conc_comp = round(25.0 * min(1.0, max_hhi_after / 10000.0), 2)

    max_hop = max(h.hop_distance for h in hops)
    distinct_mols = len(hops)
    breadth_norm = min(1.0, (max_hop / 4.0) * 0.55 + (min(distinct_mols, 10) / 10.0) * 0.45)
    breadth_comp = round(20.0 * breadth_norm, 2)

    min_stockout = min(h.min_days_to_stockout for h in hops)
    urgency_norm = max(0.1, min(1.0, 1.0 - ((min_stockout - 3.0) / 100.0)))
    # If an explicit short outage_duration_days is strictly absorbed by physical inventory buffers,
    # attenuate stockout urgency cleanly (distinguishing 14d Spruce Pine restart vs 120d halt!)
    if outage_duration_days is not None and outage_duration_days < min_stockout:
        ratio = max(0.1, outage_duration_days / max(1, min_stockout))
        urgency_norm *= ratio
    urgency_comp = round(10.0 * urgency_norm, 2)

    high_friction = (
        required_purity_grade in {"electronic_99_999", "pharma_gmp"}
        or any("semiconductor" in h.sector_tags or "pharma" in h.sector_tags for h in hops)
        or any(
            (h.min_alt_qual_lead_time_days or 180) >= 120
            for h in hops
            if not h.alternative_route_available or (h.min_alt_qual_lead_time_days or 0) >= 120
        )
    )
    no_alt_ratio = sum(1 for h in hops if not h.alternative_route_available) / len(hops)
    purity_comp = round(10.0 * min(1.0, (0.5 if high_friction else 0.2) + 0.5 * no_alt_ratio), 2)

    total = round(min(100.0, cap_comp + conc_comp + breadth_comp + urgency_comp + purity_comp), 2)
    if total >= 80.0:
        band = "critical_extreme"
    elif total >= 60.0:
        band = "high"
    elif total >= 35.0:
        band = "elevated"
    elif total >= 15.0:
        band = "moderate"
    else:
        band = "low"

    return (
        total,
        band,
        {
            "capacity_loss_component": cap_comp,
            "concentration_component": conc_comp,
            "cascade_breadth_component": breadth_comp,
            "stockout_urgency_component": urgency_comp,
            "purity_qual_friction_component": purity_comp,
        },
    )


def _identify_upstream_direct_roots(
    graph: StoichiometricPlantGraph,
    direct_shocks: dict[str, float],
    required_purity_grade: str | None,
) -> set[str]:
    """Identify stoichiometric root precursors inside `direct_shocks`.

    Prevents integrated Verbund complexes (e.g. Evonik Marl CDT->Cyclododecane->CDON->Laurolactam->PA-12)
    and dominant export countries (e.g. China Ga->GaCl3->TMGa->GaAs/GaN) from collapsing an entire
    multi-hop synthesis chain into flat Hop 0!
    """
    roots: set[str] = set()
    for cas in direct_shocks:
        routes = [
            r
            for r in graph.reactions_by_target_cas.get(cas, [])
            if is_purity_compatible(r.purity_grade, required_purity_grade)
        ]
        has_shocked_upstream = False
        for rxn in routes:
            for part in rxn.input_participants():
                if (
                    part.role in {"reactant", "reagent"}
                    and part.cas_number != cas
                    and part.cas_number in direct_shocks
                    and direct_shocks[part.cas_number] >= 0.15
                ):
                    has_shocked_upstream = True
                    break
            if has_shocked_upstream:
                break
        if not has_shocked_upstream:
            roots.add(cas)
    return roots


def propagate_shock(
    graph: StoichiometricPlantGraph,
    request: ShockRequest,
) -> ShockPropagationResult:
    """Run deterministic multi-hop Dijkstra/BFS shock propagation (1 to 6 hops)."""
    max_hops = max(0, min(6, int(request.max_hops)))
    disrupted_facs = _resolve_disrupted_facilities(graph, request)
    purity = request.required_purity_grade

    # Step 1: Identify directly affected CAS molecules and their capacity share loss
    direct_shocks: dict[str, float] = {}

    candidate_cas: set[str] = set()
    for fid in disrupted_facs:
        for edge in graph.synthesis_cas_by_facility.get(fid, []):
            if is_purity_compatible(edge.purity_grade, purity):
                candidate_cas.add(edge.cas_number)

    for cas in candidate_cas:
        producers = graph.get_synthesis_producers(cas, purity)
        total_w = sum(e.estimated_capacity_weight for e in producers)
        if total_w <= 0.0:
            continue
        lost_w = sum(
            e.estimated_capacity_weight for e in producers if e.facility_id in disrupted_facs
        )
        share = lost_w / total_w
        if share >= request.min_propagated_share:
            direct_shocks[cas] = min(1.0, share)

    # Merge explicit direct CAS shocks (resolving CAS aliases cleanly)
    for raw_cas, share in request.disrupted_cas_shocks.items():
        cas = resolve_cas_alias(raw_cas, graph.molecules)
        if cas in graph.molecules and share >= request.min_propagated_share:
            direct_shocks[cas] = max(direct_shocks.get(cas, 0.0), min(1.0, float(share)))

    # Step 2: Topological Hop-0 root seeding + Dijkstra multi-hop cascade expansion
    pq: list[tuple[int, int, int, float, str, str | None, str | None, str | None]] = []
    best_state: dict[str, tuple[int, int, int, float, str | None, str | None, str | None]] = {}
    known_shocks: dict[str, float] = dict(direct_shocks)

    def _seed_hop0(cas_set: set[str]) -> None:
        for cas in sorted(cas_set):
            if cas in best_state:
                continue
            share = direct_shocks[cas]
            mol = graph.molecules.get(cas)
            storage_cls = mol.storage_class if mol else "bulk_polymer_precursor"
            min_d, max_d = _buffer_days_for_shock(storage_cls, share)
            best_state[cas] = (0, min_d, max_d, share, None, None, None)
            heapq.heappush(pq, (0, min_d, max_d, -share, cas, None, None, None))

    def _drain_pq() -> None:
        while pq:
            hop, min_d, max_d, neg_share, cas, _via_rxn, _via_route, _up_cas = heapq.heappop(pq)
            share = -neg_share
            prev = best_state.get(cas)
            if prev is not None and (hop > prev[0] or (hop == prev[0] and share < prev[3] - 1e-9)):
                continue
            if hop >= max_hops:
                continue

            downstream_by_target: dict[str, list[tuple[ReactionNode, float]]] = defaultdict(list)
            for rxn, part in graph.downstream_reactions_by_input_cas.get(cas, []):
                if not is_purity_compatible(rxn.purity_grade, purity):
                    continue
                role_mult = ROLE_CRITICALITY.get(part.role, 0.7)
                downstream_by_target[rxn.target_cas].append((rxn, share * role_mult))

            for target_cas, rxn_hits in sorted(downstream_by_target.items()):
                existing = best_state.get(target_cas)
                if existing is not None and existing[0] <= hop:
                    continue

                rxn_hits.sort(key=lambda item: (-item[1], item[0].reaction_id))
                trigger_rxn, raw_transmitted = rxn_hits[0]

                _has_alt, _min_alt_q, eff_shock = _evaluate_route_alternatives(
                    graph=graph,
                    target_cas=target_cas,
                    shocked_cas_shares=known_shocks,
                    disrupted_facilities=disrupted_facs,
                    required_purity_grade=purity,
                )
                propagated_share = max(eff_shock, raw_transmitted * 0.5) if eff_shock > 0 else 0.0
                # If target is ALSO directly shocked at the same complex/country, preserve full loss!
                downstream_share = min(1.0, max(propagated_share, direct_shocks.get(target_cas, 0.0)))
                if downstream_share < request.min_propagated_share:
                    continue

                target_mol = graph.molecules.get(target_cas)
                storage_cls = target_mol.storage_class if target_mol else "bulk_polymer_precursor"
                add_min, add_max = _buffer_days_for_shock(storage_cls, downstream_share)
                next_min_d = min_d + max(2, round(add_min * 0.5))
                next_max_d = max_d + max(5, round(add_max * 0.5))
                next_hop = hop + 1

                if existing is None or (
                    next_hop < existing[0]
                    or (next_hop == existing[0] and downstream_share > existing[3] + 1e-9)
                ):
                    best_state[target_cas] = (
                        next_hop,
                        next_min_d,
                        next_max_d,
                        downstream_share,
                        trigger_rxn.reaction_id,
                        trigger_rxn.route_name,
                        cas,
                    )
                    known_shocks[target_cas] = max(known_shocks.get(target_cas, 0.0), downstream_share)
                    heapq.heappush(
                        pq,
                        (
                            next_hop,
                            next_min_d,
                            next_max_d,
                            -downstream_share,
                            target_cas,
                            trigger_rxn.reaction_id,
                            trigger_rxn.route_name,
                            cas,
                        ),
                    )

    root_direct = _identify_upstream_direct_roots(graph, direct_shocks, purity)
    _seed_hop0(root_direct)
    _drain_pq()

    # Cycle-breaking safety pass: ensure any directly shocked CAS inside a closed cycle is also seeded
    while True:
        unreached = [c for c in direct_shocks if c not in best_state]
        if not unreached:
            break
        # Pick highest-shock unreached CAS as cycle entry root
        unreached.sort(key=lambda c: (-direct_shocks[c], c))
        _seed_hop0({unreached[0]})
        _drain_pq()

    # Step 3: Materialize structured hop results with before/after HHI & buffer-absorption flags
    hop_results: list[AffectedMoleculeHop] = []
    all_sectors: set[str] = set()
    outage_days = request.outage_duration_days

    for cas, (hop, min_d, max_d, share, via_rxn_id, via_route, upstream_cas) in best_state.items():
        mol = graph.molecules.get(cas)
        mol_name = mol.name if mol else cas
        storage_cls = mol.storage_class if mol else "bulk_polymer_precursor"
        sectors = mol.sector_tags if mol else ()
        all_sectors.update(sectors)

        before = graph.compute_concentration_metrics(cas, required_purity_grade=purity)
        after = graph.compute_concentration_metrics(
            cas,
            excluded_facility_ids=disrupted_facs,
            required_purity_grade=purity,
        )
        if not disrupted_facs and share >= 0.99:
            fac_hhi_after = 10000.0
            ctry_hhi_after = 10000.0
            parent_hhi_after = 10000.0
        else:
            fac_hhi_after = float(after["facility_hhi"])
            ctry_hhi_after = float(after["country_hhi"])
            parent_hhi_after = float(after["parent_company_hhi"])

        has_alt, min_alt_q, _ = _evaluate_route_alternatives(
            graph=graph,
            target_cas=cas,
            shocked_cas_shares=known_shocks,
            disrupted_facilities=disrupted_facs,
            required_purity_grade=purity,
        )

        absorbed = bool(outage_days is not None and outage_days < min_d)

        hop_results.append(
            AffectedMoleculeHop(
                cas_number=cas,
                molecule_name=mol_name,
                hop_distance=hop,
                storage_class=storage_cls,
                sector_tags=sectors,
                affected_capacity_share=round(share, 4),
                facility_hhi_before=float(before["facility_hhi"]),
                facility_hhi_after=fac_hhi_after,
                country_hhi_before=float(before["country_hhi"]),
                country_hhi_after=ctry_hhi_after,
                parent_company_hhi_before=float(before["parent_company_hhi"]),
                parent_company_hhi_after=parent_hhi_after,
                min_days_to_stockout=min_d,
                max_days_to_stockout=max_d,
                via_reaction_id=via_rxn_id,
                via_route_name=via_route,
                upstream_cas=upstream_cas,
                alternative_route_available=has_alt,
                min_alt_qual_lead_time_days=min_alt_q,
                excluded_non_synthesis_sites=int(before["excluded_non_synthesis_count"]),
                buffer_absorbs_outage=absorbed,
            )
        )

    hop_results.sort(key=lambda h: (h.hop_distance, -h.affected_capacity_share, h.cas_number))

    cbi_score, cbi_band, cbi_breakdown = _compute_cbi_score(hop_results, purity, outage_days)
    max_hops_reached = max((h.hop_distance for h in hop_results), default=0)
    min_sys_days = min((h.min_days_to_stockout for h in hop_results), default=None)
    max_loss_pct = round(max((h.affected_capacity_share for h in hop_results), default=0.0) * 100.0, 2)
    sys_absorbed = bool(
        outage_days is not None and min_sys_days is not None and outage_days < min_sys_days
    )

    return ShockPropagationResult(
        disrupted_facility_ids=tuple(sorted(disrupted_facs)),
        disrupted_countries=tuple(sorted({c.upper() for c in request.disrupted_countries})),
        disrupted_regions=tuple(request.disrupted_regions),
        required_purity_grade=purity,
        max_hops_reached=max_hops_reached,
        total_affected_molecules=len(hop_results),
        affected_sectors=tuple(sorted(all_sectors)),
        min_system_stockout_days=min_sys_days,
        max_capacity_loss_pct=max_loss_pct,
        cbi_underwriting_score=cbi_score,
        cbi_risk_band=cbi_band,
        cbi_score_breakdown=cbi_breakdown,
        hops=tuple(hop_results),
        outage_duration_days=outage_days,
        outage_buffer_absorbed=sys_absorbed,
    )
