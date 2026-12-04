"""Chemical identity, CAS validation, and synthesis-vs-blending classification."""

from .cas import CAS_ALIAS_MAP, format_tri_cas, is_valid_cas, normalize_cas, resolve_cas_alias
from .classifier import (
    ACTIVITY_ROLES,
    PURITY_GRADES,
    STORAGE_CLASSES,
    classify_facility_chemical,
    classify_thermal_expectation,
    infer_storage_class,
    max_amount_code_to_weight,
)

__all__ = [
    "ACTIVITY_ROLES",
    "CAS_ALIAS_MAP",
    "PURITY_GRADES",
    "STORAGE_CLASSES",
    "classify_facility_chemical",
    "classify_thermal_expectation",
    "format_tri_cas",
    "infer_storage_class",
    "is_valid_cas",
    "max_amount_code_to_weight",
    "normalize_cas",
    "resolve_cas_alias",
]
