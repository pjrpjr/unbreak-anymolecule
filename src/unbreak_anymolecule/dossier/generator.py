"""Automated Confidential CAS-BOM Cascade Stress-Test & Substitute-Plant Dossier generator.

Produces both machine-readable JSON and executive Markdown dossiers showing:
- Per-CAS Facility HHI, Country HHI, and Parent-Company HHI (strictly verified synthesis pool)
- Hidden Tier-3/4 single-point-of-failure (SPOF) physical plants & upstream precursor bottlenecks
- Worst-case single-plant and single-country outage simulations (1–6 hop stockout timeline + CBI 0–100 score)
- Ranked unaffected drop-in substitute synthesis plants (excluding blenders/repackagers/fabs)
- Alternative synthesis routes with purity-grade compatibility & qualification lead times
"""

from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass
from typing import Any

from unbreak_anymolecule.chem import normalize_cas, resolve_cas_alias
from unbreak_anymolecule.db import utc_now_iso
from unbreak_anymolecule.graph.compiler import StoichiometricPlantGraph, is_purity_compatible
from unbreak_anymolecule.graph.propagator import ShockRequest, propagate_shock
from unbreak_anymolecule.graph.substitutes import (
    compile_alternative_routes,
    rank_substitute_plants,
)


@dataclass(frozen=True)
class BomItem:
    cas_number: str
    required_purity_grade: str | None = None
    annual_spend_usd: float | None = None
    label: str | None = None


@dataclass(frozen=True)
class UpstreamChokepoint:
    upstream_cas: str
    upstream_name: str
    hops_upstream: int
    facility_hhi: float
    country_hhi: float
    producer_count: int
    top_plant_id: str | None
    top_plant_name: str | None
    top_plant_country: str | None
    top_plant_share_pct: float


@dataclass(frozen=True)
class BomItemStressResult:
    cas_number: str
    molecule_name: str
    found_in_graph: bool
    required_purity_grade: str | None
    storage_class: str
    sector_tags: tuple[str, ...]
    verified_synthesis_producers: int
    excluded_non_synthesis_sites: int
    facility_hhi: float
    country_hhi: float
    parent_company_hhi: float
    spof_facility_id: str | None
    spof_facility_name: str | None
    spof_facility_country: str | None
    spof_capacity_share_pct: float
    spof_cbi_score: float
    spof_cbi_band: str
    spof_min_stockout_days: int | None
    spof_max_stockout_days: int | None
    spof_affected_downstream_count: int
    upstream_chokepoints: tuple[UpstreamChokepoint, ...]
    top_substitute_plants: tuple[dict[str, Any], ...]
    alternative_routes: tuple[dict[str, Any], ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class BomStressDossier:
    dossier_title: str
    generated_at_utc: str
    bom_items_evaluated: int
    bom_items_matched: int
    portfolio_cbi_score: float
    portfolio_risk_band: str
    highest_risk_cas: str | None
    critical_spof_facilities: tuple[dict[str, Any], ...]
    items: tuple[BomItemStressResult, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _trace_upstream_chokepoints(
    graph: StoichiometricPlantGraph,
    target_cas: str,
    required_purity_grade: str | None,
    max_upstream_hops: int = 3,
) -> list[UpstreamChokepoint]:
    """Walk reverse stoichiometric reactions up to `max_upstream_hops` to uncover hidden Tier-3/4 bottlenecks."""
    visited = {target_cas}
    queue: deque[tuple[str, int]] = deque([(target_cas, 0)])
    chokepoints: list[UpstreamChokepoint] = []

    while queue:
        curr_cas, depth = queue.popleft()
        if depth >= max_upstream_hops:
            continue
        routes = [
            r
            for r in graph.reactions_by_target_cas.get(curr_cas, [])
            if is_purity_compatible(r.purity_grade, required_purity_grade)
        ] or graph.reactions_by_target_cas.get(curr_cas, [])

        for rxn in routes:
            for part in rxn.input_participants():
                if part.role not in {"reactant", "reagent"}:
                    continue
                up_cas = part.cas_number
                if up_cas in visited:
                    continue
                visited.add(up_cas)
                metrics = graph.compute_concentration_metrics(up_cas)
                producers = graph.get_synthesis_producers(up_cas)
                total_w = sum(e.estimated_capacity_weight for e in producers) or 1.0
                top_edge = producers[0] if producers else None
                top_fac = graph.facilities.get(top_edge.facility_id) if top_edge else None
                top_share = (
                    round((top_edge.estimated_capacity_weight / total_w) * 100.0, 2)
                    if top_edge
                    else 0.0
                )
                up_mol = graph.molecules.get(up_cas)
                # Record upstream node if concentrated (HHI >= 2500 or <= 3 verified producers)
                if float(metrics["facility_hhi"]) >= 2500.0 or int(metrics["producer_count"]) <= 3:
                    chokepoints.append(
                        UpstreamChokepoint(
                            upstream_cas=up_cas,
                            upstream_name=up_mol.name if up_mol else up_cas,
                            hops_upstream=depth + 1,
                            facility_hhi=float(metrics["facility_hhi"]),
                            country_hhi=float(metrics["country_hhi"]),
                            producer_count=int(metrics["producer_count"]),
                            top_plant_id=top_fac.facility_id if top_fac else None,
                            top_plant_name=top_fac.name if top_fac else None,
                            top_plant_country=top_fac.country if top_fac else None,
                            top_plant_share_pct=top_share,
                        )
                    )
                queue.append((up_cas, depth + 1))

    chokepoints.sort(key=lambda c: (-c.facility_hhi, c.hops_upstream, c.upstream_cas))
    return chokepoints[:8]


def generate_bom_dossier(
    graph: StoichiometricPlantGraph,
    bom_items: list[BomItem],
    *,
    dossier_title: str = "Confidential CAS-BOM Cascade Stress-Test & Substitute-Plant Dossier",
    substitute_limit: int = 5,
) -> BomStressDossier:
    """Compile a full multi-hop BOM stress-test and substitute-plant dossier."""
    item_results: list[BomItemStressResult] = []
    spof_index: dict[str, dict[str, Any]] = {}

    for item in bom_items:
        raw_norm = normalize_cas(item.cas_number) or item.cas_number.strip()
        norm_cas = resolve_cas_alias(raw_norm, graph.molecules)
        mol = graph.molecules.get(norm_cas)
        if mol is None:
            item_results.append(
                BomItemStressResult(
                    cas_number=norm_cas,
                    molecule_name=item.label or norm_cas,
                    found_in_graph=False,
                    required_purity_grade=item.required_purity_grade,
                    storage_class="unknown",
                    sector_tags=(),
                    verified_synthesis_producers=0,
                    excluded_non_synthesis_sites=0,
                    facility_hhi=0.0,
                    country_hhi=0.0,
                    parent_company_hhi=0.0,
                    spof_facility_id=None,
                    spof_facility_name=None,
                    spof_facility_country=None,
                    spof_capacity_share_pct=0.0,
                    spof_cbi_score=0.0,
                    spof_cbi_band="unknown",
                    spof_min_stockout_days=None,
                    spof_max_stockout_days=None,
                    spof_affected_downstream_count=0,
                    upstream_chokepoints=(),
                    top_substitute_plants=(),
                    alternative_routes=(),
                    warnings=("cas_not_present_in_compiled_graph",),
                )
            )
            continue

        purity = item.required_purity_grade
        metrics = graph.compute_concentration_metrics(norm_cas, required_purity_grade=purity)
        producers = graph.get_synthesis_producers(norm_cas, required_purity_grade=purity)
        total_w = sum(e.estimated_capacity_weight for e in producers) or 1.0

        warnings: list[str] = []
        if not producers:
            warnings.append(
                f"zero_verified_synthesis_producers_for_purity:{purity or 'any'}"
            )

        # Identify single largest plant (primary physical SPOF) and simulate its outage
        spof_edge = producers[0] if producers else None
        spof_fac = graph.facilities.get(spof_edge.facility_id) if spof_edge else None
        spof_share_pct = (
            round((spof_edge.estimated_capacity_weight / total_w) * 100.0, 2)
            if spof_edge
            else 0.0
        )

        if spof_fac is not None:
            shock_res = propagate_shock(
                graph,
                ShockRequest(
                    disrupted_facility_ids=(spof_fac.facility_id,),
                    required_purity_grade=purity,
                    max_hops=6,
                ),
            )
            subs_rep = rank_substitute_plants(
                graph,
                target_cas=norm_cas,
                disrupted_facility_ids=(spof_fac.facility_id,),
                required_purity_grade=purity,
                limit=substitute_limit,
            )
            routes_rep = compile_alternative_routes(
                graph,
                target_cas=norm_cas,
                disrupted_cas_set=(norm_cas,),
                disrupted_facility_ids=(spof_fac.facility_id,),
                required_purity_grade=purity,
            )
            # Track shared SPOF plants across multiple BOM items!
            entry = spof_index.setdefault(
                spof_fac.facility_id,
                {
                    "facility_id": spof_fac.facility_id,
                    "facility_name": spof_fac.name,
                    "parent_company": spof_fac.parent_company,
                    "country": spof_fac.country,
                    "state_region": spof_fac.state_region,
                    "exposed_bom_cas": [],
                    "max_cbi_score": 0.0,
                },
            )
            entry["exposed_bom_cas"].append(norm_cas)
            entry["max_cbi_score"] = max(entry["max_cbi_score"], shock_res.cbi_underwriting_score)

            cas_hop = next((h for h in shock_res.hops if h.cas_number == norm_cas), None)
            min_days = cas_hop.min_days_to_stockout if cas_hop else shock_res.min_system_stockout_days
            max_days = cas_hop.max_days_to_stockout if cas_hop else None
            cbi_score = shock_res.cbi_underwriting_score
            cbi_band = shock_res.cbi_risk_band
            downstream_cnt = max(0, shock_res.total_affected_molecules - 1)
            subs_dicts = tuple(asdict(c) for c in subs_rep.candidates)
            routes_dicts = tuple(asdict(r) for r in routes_rep.routes[:5])
        else:
            # Direct 100% CAS shock fallback when no facility is mapped at that purity
            shock_res = propagate_shock(
                graph,
                ShockRequest(
                    disrupted_cas_shocks={norm_cas: 1.0},
                    required_purity_grade=purity,
                    max_hops=6,
                ),
            )
            routes_rep = compile_alternative_routes(
                graph,
                target_cas=norm_cas,
                disrupted_cas_set=(norm_cas,),
                required_purity_grade=purity,
            )
            cas_hop = next((h for h in shock_res.hops if h.cas_number == norm_cas), None)
            min_days = cas_hop.min_days_to_stockout if cas_hop else None
            max_days = cas_hop.max_days_to_stockout if cas_hop else None
            cbi_score = shock_res.cbi_underwriting_score
            cbi_band = shock_res.cbi_risk_band
            downstream_cnt = max(0, shock_res.total_affected_molecules - 1)
            subs_dicts = ()
            routes_dicts = tuple(asdict(r) for r in routes_rep.routes[:5])

        upstream = tuple(_trace_upstream_chokepoints(graph, norm_cas, purity))

        item_results.append(
            BomItemStressResult(
                cas_number=norm_cas,
                molecule_name=mol.name,
                found_in_graph=True,
                required_purity_grade=purity,
                storage_class=mol.storage_class,
                sector_tags=mol.sector_tags,
                verified_synthesis_producers=int(metrics["producer_count"]),
                excluded_non_synthesis_sites=int(metrics["excluded_non_synthesis_count"]),
                facility_hhi=float(metrics["facility_hhi"]),
                country_hhi=float(metrics["country_hhi"]),
                parent_company_hhi=float(metrics["parent_company_hhi"]),
                spof_facility_id=spof_fac.facility_id if spof_fac else None,
                spof_facility_name=spof_fac.name if spof_fac else None,
                spof_facility_country=spof_fac.country if spof_fac else None,
                spof_capacity_share_pct=spof_share_pct,
                spof_cbi_score=cbi_score,
                spof_cbi_band=cbi_band,
                spof_min_stockout_days=min_days,
                spof_max_stockout_days=max_days,
                spof_affected_downstream_count=downstream_cnt,
                upstream_chokepoints=upstream,
                top_substitute_plants=subs_dicts,
                alternative_routes=routes_dicts,
                warnings=tuple(warnings),
            )
        )

    matched = [r for r in item_results if r.found_in_graph]
    matched.sort(key=lambda r: (-r.spof_cbi_score, -r.facility_hhi, r.cas_number))
    # Portfolio CBI score dominated by worst-link bottleneck + average tail exposure
    if matched:
        max_cbi = matched[0].spof_cbi_score
        mean_cbi = sum(r.spof_cbi_score for r in matched) / len(matched)
        portfolio_cbi = round(min(100.0, 0.70 * max_cbi + 0.30 * mean_cbi), 2)
        highest_cas = matched[0].cas_number
    else:
        portfolio_cbi = 0.0
        highest_cas = None

    if portfolio_cbi >= 80.0:
        port_band = "critical_extreme"
    elif portfolio_cbi >= 60.0:
        port_band = "high"
    elif portfolio_cbi >= 35.0:
        port_band = "elevated"
    elif portfolio_cbi >= 15.0:
        port_band = "moderate"
    else:
        port_band = "low"

    critical_spofs = tuple(
        sorted(
            spof_index.values(),
            key=lambda s: (-len(s["exposed_bom_cas"]), -s["max_cbi_score"], s["facility_id"]),
        )
    )

    return BomStressDossier(
        dossier_title=dossier_title,
        generated_at_utc=utc_now_iso(),
        bom_items_evaluated=len(item_results),
        bom_items_matched=len(matched),
        portfolio_cbi_score=portfolio_cbi,
        portfolio_risk_band=port_band,
        highest_risk_cas=highest_cas,
        critical_spof_facilities=critical_spofs,
        items=tuple(item_results),
    )


def render_dossier_markdown(dossier: BomStressDossier) -> str:
    """Render a `BomStressDossier` into a clean executive Markdown report."""
    lines = [
        f"# {dossier.dossier_title}",
        "",
        f"- **Generated (UTC)**: `{dossier.generated_at_utc}`",
        f"- **BOM Molecules Evaluated**: `{dossier.bom_items_evaluated}` (matched: `{dossier.bom_items_matched}`)",
        f"- **Portfolio CBI Underwriting Risk Score**: `{dossier.portfolio_cbi_score} / 100` (`{dossier.portfolio_risk_band}`)",
        f"- **Highest-Risk Bottleneck CAS**: `{dossier.highest_risk_cas or 'N/A'}`",
        "",
        "## 1. BOM Concentration & Single-Point-of-Failure Summary",
        "",
        "| CAS | Molecule | Purity | Verified Synthesis Plants (Excluded Blenders/Users) | Facility HHI | Country HHI | Top SPOF Plant | SPOF Share % | Stockout Window (d) | CBI Score |",
        "| --- | --- | --- | ---: | ---: | ---: | --- | ---: | --- | ---: |",
    ]
    for it in dossier.items:
        spof_label = (
            f"{it.spof_facility_name} ({it.spof_facility_country})"
            if it.spof_facility_name
            else "Unmapped"
        )
        stockout = (
            f"{it.spof_min_stockout_days}-{it.spof_max_stockout_days}d"
            if it.spof_min_stockout_days is not None
            else "N/A"
        )
        lines.append(
            f"| `{it.cas_number}` | {it.molecule_name} | `{it.required_purity_grade or 'any'}` "
            f"| {it.verified_synthesis_producers} (excl. {it.excluded_non_synthesis_sites}) "
            f"| {it.facility_hhi:.0f} | {it.country_hhi:.0f} | {spof_label} "
            f"| {it.spof_capacity_share_pct:.1f}% | {stockout} | **{it.spof_cbi_score:.1f}** |"
        )

    lines.extend(["", "## 2. Ranked Drop-In Substitute Synthesis Plants & Alternative Routes", ""])
    for it in dossier.items:
        if not it.found_in_graph:
            continue
        lines.append(f"### `{it.cas_number}` — {it.molecule_name}")
        if it.upstream_chokepoints:
            lines.append("- **Hidden Tier-3/4 Upstream Chokepoints**:")
            for up in it.upstream_chokepoints[:4]:
                lines.append(
                    f"  - Hop -{up.hops_upstream}: `{up.upstream_cas}` ({up.upstream_name}) — "
                    f"Facility HHI `{up.facility_hhi:.0f}`, Country HHI `{up.country_hhi:.0f}`, "
                    f"Top plant: {up.top_plant_name or 'N/A'} ({up.top_plant_country or 'N/A'}, {up.top_plant_share_pct:.1f}%)"
                )
        if it.top_substitute_plants:
            lines.append("- **Top Unaffected Verified Synthesis Substitute Plants**:")
            for sub in it.top_substitute_plants[:3]:
                lines.append(
                    f"  - **{sub['facility_name']}** (`{sub['country']}`, `{sub['purity_grade']}`) — "
                    f"Score `{sub['composite_score']}/100`, Thermal `{sub['thermal_status']}`, "
                    f"Merchant `{sub['is_merchant_producer']}`"
                )
        else:
            lines.append("- **Top Unaffected Verified Synthesis Substitute Plants**: None verified at required purity.")
        if it.alternative_routes:
            lines.append("- **Alternative Synthesis Routes**:")
            for rt in it.alternative_routes[:3]:
                lines.append(
                    f"  - **{rt['route_name']}** (`{rt['process_family']}`, `{rt['purity_grade']}`) — "
                    f"Feasibility `{rt['feasibility_score']}/100`, Qual Lead `{rt['qual_lead_time_days']}d`, "
                    f"CapEx `{rt['capex_delta_class']}`, Ref: `{rt['source_ref']}`"
                )
        lines.append("")

    return "\n".join(lines).strip() + "\n"
