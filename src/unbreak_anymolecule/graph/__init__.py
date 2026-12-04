"""Planetary stoichiometric-to-plant dependency graph, shock propagator, and substitute engine."""

from .compiler import (
    FacilityChemicalEdge,
    FacilityNode,
    IncidentRecord,
    MoleculeNode,
    ReactionNode,
    ReactionParticipant,
    StoichiometricPlantGraph,
    ThermalRecord,
    compile_graph,
    compute_hhi,
    is_purity_compatible,
)
from .propagator import (
    AffectedMoleculeHop,
    ShockPropagationResult,
    ShockRequest,
    propagate_shock,
)
from .substitutes import (
    AlternativeRouteCandidate,
    AlternativeRoutesReport,
    SubstitutePlantCandidate,
    SubstitutePlantsReport,
    compile_alternative_routes,
    rank_substitute_plants,
)

__all__ = [
    "AffectedMoleculeHop",
    "AlternativeRouteCandidate",
    "AlternativeRoutesReport",
    "FacilityChemicalEdge",
    "FacilityNode",
    "IncidentRecord",
    "MoleculeNode",
    "ReactionNode",
    "ReactionParticipant",
    "ShockPropagationResult",
    "ShockRequest",
    "StoichiometricPlantGraph",
    "SubstitutePlantCandidate",
    "SubstitutePlantsReport",
    "ThermalRecord",
    "compile_alternative_routes",
    "compile_graph",
    "compute_hhi",
    "is_purity_compatible",
    "propagate_shock",
    "rank_substitute_plants",
]
