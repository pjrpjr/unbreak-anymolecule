"""Deterministic historical chemical shock replay engine."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from unbreak_anymolecule.graph.compiler import StoichiometricPlantGraph
from unbreak_anymolecule.graph.propagator import ShockRequest, propagate_shock


@dataclass(frozen=True)
class HistoricalReplayScenario:
    """Specification of a documented real-world physical chemical disruption."""

    case_id: str
    title: str
    disruption_date: str
    disrupted_facility_ids: tuple[str, ...] = ()
    disrupted_countries: tuple[str, ...] = ()
    disrupted_regions: tuple[tuple[str, str], ...] = ()
    disrupted_cas_shocks: dict[str, float] = field(default_factory=dict)
    required_purity_grade: str | None = None
    expected_affected_cas: tuple[str, ...] = ()
    observed_lag_days_min: int = 7
    observed_lag_days_max: int = 90
    expected_min_hops: int = 1
    expected_min_cbi_score: float = 40.0
    source_urls: tuple[str, ...] = ()


@dataclass(frozen=True)
class HistoricalReplayScore:
    """Quantitative accuracy report comparing predicted cascade against historical ground truth."""

    case_id: str
    title: str
    disruption_date: str
    expected_cas_count: int
    predicted_cas_count: int
    matched_expected_cas: tuple[str, ...]
    missed_expected_cas: tuple[str, ...]
    cas_recall: float
    cas_precision: float
    cas_f1: float
    predicted_lag_min_days: int | None
    predicted_lag_max_days: int | None
    observed_lag_min_days: int
    observed_lag_max_days: int
    lag_window_overlaps: bool
    lag_midpoint_error_days: float | None
    max_hops_reached: int
    expected_min_hops: int
    cbi_underwriting_score: float
    cbi_risk_band: str
    max_capacity_loss_pct: float
    passed: bool
    failure_reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def replay_historical_scenario(
    graph: StoichiometricPlantGraph,
    scenario: HistoricalReplayScenario,
    *,
    min_recall_to_pass: float = 0.65,
) -> HistoricalReplayScore:
    """Replay a historical disruption on `graph` and score recall, precision, and lag overlap."""
    req = ShockRequest(
        disrupted_facility_ids=scenario.disrupted_facility_ids,
        disrupted_countries=scenario.disrupted_countries,
        disrupted_regions=scenario.disrupted_regions,
        disrupted_cas_shocks=dict(scenario.disrupted_cas_shocks),
        required_purity_grade=scenario.required_purity_grade,
        max_hops=6,
    )
    result = propagate_shock(graph, req)

    expected_set = set(scenario.expected_affected_cas)
    predicted_set = {h.cas_number for h in result.hops}
    matched = sorted(expected_set & predicted_set)
    missed = sorted(expected_set - predicted_set)

    recall = round(len(matched) / len(expected_set), 4) if expected_set else 1.0
    precision = round(len(matched) / len(predicted_set), 4) if predicted_set else 0.0
    f1 = (
        round((2.0 * precision * recall) / (precision + recall), 4)
        if (precision + recall) > 0
        else 0.0
    )

    # Evaluate predicted stockout window over matched (or all) affected hops
    relevant_hops = [h for h in result.hops if h.cas_number in expected_set] or list(result.hops)
    if relevant_hops:
        pred_min = min(h.min_days_to_stockout for h in relevant_hops)
        pred_max = max(h.max_days_to_stockout for h in relevant_hops)
        # Overlap check: [pred_min, pred_max] intersects [obs_min, obs_max]
        lag_overlaps = pred_min <= scenario.observed_lag_days_max and pred_max >= scenario.observed_lag_days_min
        pred_mid = 0.5 * (pred_min + pred_max)
        obs_mid = 0.5 * (scenario.observed_lag_days_min + scenario.observed_lag_days_max)
        lag_err = round(abs(pred_mid - obs_mid), 2)
    else:
        pred_min = None
        pred_max = None
        lag_overlaps = False
        lag_err = None

    failures: list[str] = []
    if recall < min_recall_to_pass:
        failures.append(f"recall {recall:.2f} < {min_recall_to_pass:.2f} (missed: {missed})")
    if not lag_overlaps:
        failures.append(
            f"predicted lag [{pred_min}, {pred_max}] does not overlap observed "
            f"[{scenario.observed_lag_days_min}, {scenario.observed_lag_days_max}]"
        )
    if result.max_hops_reached < scenario.expected_min_hops:
        failures.append(
            f"max_hops_reached {result.max_hops_reached} < expected {scenario.expected_min_hops}"
        )
    if result.cbi_underwriting_score < scenario.expected_min_cbi_score:
        failures.append(
            f"cbi_score {result.cbi_underwriting_score} < expected {scenario.expected_min_cbi_score}"
        )

    return HistoricalReplayScore(
        case_id=scenario.case_id,
        title=scenario.title,
        disruption_date=scenario.disruption_date,
        expected_cas_count=len(expected_set),
        predicted_cas_count=len(predicted_set),
        matched_expected_cas=tuple(matched),
        missed_expected_cas=tuple(missed),
        cas_recall=recall,
        cas_precision=precision,
        cas_f1=f1,
        predicted_lag_min_days=pred_min,
        predicted_lag_max_days=pred_max,
        observed_lag_min_days=scenario.observed_lag_days_min,
        observed_lag_max_days=scenario.observed_lag_days_max,
        lag_window_overlaps=lag_overlaps,
        lag_midpoint_error_days=lag_err,
        max_hops_reached=result.max_hops_reached,
        expected_min_hops=scenario.expected_min_hops,
        cbi_underwriting_score=result.cbi_underwriting_score,
        cbi_risk_band=result.cbi_risk_band,
        max_capacity_loss_pct=result.max_capacity_loss_pct,
        passed=(len(failures) == 0),
        failure_reasons=tuple(failures),
    )


def run_replay_suite(
    graph: StoichiometricPlantGraph,
    scenarios: list[HistoricalReplayScenario],
    *,
    min_recall_to_pass: float = 0.65,
) -> dict[str, Any]:
    """Run all historical replay scenarios and aggregate suite accuracy metrics."""
    scores = [
        replay_historical_scenario(graph, sc, min_recall_to_pass=min_recall_to_pass)
        for sc in scenarios
    ]
    total = len(scores)
    passed_count = sum(1 for s in scores if s.passed)
    mean_recall = round(sum(s.cas_recall for s in scores) / total, 4) if total else 0.0
    lag_overlap_rate = (
        round(sum(1 for s in scores if s.lag_window_overlaps) / total, 4) if total else 0.0
    )
    return {
        "total_cases": total,
        "passed_cases": passed_count,
        "pass_rate": round(passed_count / total, 4) if total else 0.0,
        "mean_cas_recall": mean_recall,
        "lag_overlap_rate": lag_overlap_rate,
        "cases": [s.to_dict() for s in scores],
    }
