"""Confidential CAS-BOM Cascade Stress-Test & Substitute-Plant Dossier generator."""

from .generator import (
    BomItem,
    BomItemStressResult,
    BomStressDossier,
    generate_bom_dossier,
    render_dossier_markdown,
)

__all__ = [
    "BomItem",
    "BomItemStressResult",
    "BomStressDossier",
    "generate_bom_dossier",
    "render_dossier_markdown",
]
