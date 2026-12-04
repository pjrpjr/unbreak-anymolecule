"""CAS Registry Number validation and EPA TRI format normalization."""

from __future__ import annotations

import re

_CAS_PATTERN = re.compile(r"^(\d{2,7})-(\d{2})-(\d)$")
_DIGITS_ONLY = re.compile(r"^\d{5,10}$")

# Canonical industrial polymer / polymorph CAS aliases -> primary graph CAS fallback
# Only used when an input CAS is not directly present as its own node in `molecules`.
CAS_ALIAS_MAP: dict[str, str] = {
    "24937-16-4": "25038-74-8",  # Polyamide-12 (Nylon-12) homopolymer <-> laurolactam PA-12
    "60676-86-0": "14808-60-7",  # Fused Silica (vitreous quartz crucible) <-> UHP Quartz SiO2
    "25068-38-6": "1675-54-3",   # DGEBA epoxy polymer <-> DGEBA monomer
    "9016-87-9": "101-68-8",     # Polymeric pMDI <-> 4,4'-MDI
}


def resolve_cas_alias(cas: str, known_cas: set[str] | dict[str, object]) -> str:
    """Resolve a CAS number directly against `known_cas`, falling back to `CAS_ALIAS_MAP`."""
    norm = normalize_cas(cas) or cas.strip()
    if norm in known_cas:
        return norm
    alias_target = CAS_ALIAS_MAP.get(norm)
    if alias_target and alias_target in known_cas:
        return alias_target
    return norm


def is_valid_cas(cas: str) -> bool:
    """Validate a hyphenated CAS Registry Number using the official check-digit algorithm."""
    if not cas or not isinstance(cas, str):
        return False
    m = _CAS_PATTERN.match(cas.strip())
    if not m:
        return False
    part1, part2, check = m.groups()
    if part1.startswith("0"):
        return False
    digits = part1 + part2
    total = sum((idx + 1) * int(ch) for idx, ch in enumerate(reversed(digits)))
    return (total % 10) == int(check)


def format_tri_cas(raw: str) -> str | None:
    """Convert an EPA TRI zero-padded chemical ID (e.g. '000074851' or '007664393') to CAS.

    Returns None for EPA chemical category codes (e.g., 'N450', 'N100') or invalid check digits.
    """
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip().upper()
    if not cleaned or cleaned.startswith("N") or cleaned in {"MIXTURE", "TRD SECRT", "NA"}:
        return None
    if "-" in cleaned:
        return normalize_cas(cleaned)
    if not _DIGITS_ONLY.match(cleaned):
        return None
    stripped = cleaned.lstrip("0")
    if len(stripped) < 5 or len(stripped) > 10:
        return None
    candidate = f"{stripped[:-3]}-{stripped[-3:-1]}-{stripped[-1]}"
    return candidate if is_valid_cas(candidate) else None


def normalize_cas(raw: str) -> str | None:
    """Normalize a raw CAS string (hyphenated or zero-padded) into canonical CAS format.

    Returns None if the string cannot be validated as a real CAS Registry Number.
    """
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if text.lower().startswith("cas"):
        text = re.sub(r"^cas[\s:#-]*", "", text, flags=re.IGNORECASE).strip()
    if "-" in text:
        parts = text.split("-")
        if len(parts) != 3 or not all(p.isdigit() for p in parts):
            return None
        part1 = parts[0].lstrip("0")
        part2 = parts[1].zfill(2) if len(parts[1]) <= 2 else parts[1]
        part3 = parts[2]
        candidate = f"{part1}-{part2}-{part3}"
        return candidate if is_valid_cas(candidate) else None
    return format_tri_cas(text)
