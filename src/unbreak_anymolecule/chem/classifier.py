"""Deterministic synthesis-vs-blending, thermal-signature, and capacity classifiers.

Strictly prevents chemical consumers (semiconductor fabs, battery cell plants, OEMs),
solvent blenders/formulators, and chemical distributors/repackagers from being counted
as primary chemical synthesis producers.
"""

from __future__ import annotations

from dataclasses import dataclass

ACTIVITY_ROLES: tuple[str, ...] = (
    "synthesis_producer",
    "on_site_reactant",
    "formulator_blender",
    "ancillary_user",
    "importer_distributor",
    "unknown",
)

PURITY_GRADES: tuple[str, ...] = (
    "electronic_99_999",
    "battery_grade",
    "pharma_gmp",
    "industrial",
)

STORAGE_CLASSES: tuple[str, ...] = (
    "industrial_gas",
    "rare_specialty_gas",
    "electronic_wet_chemical",
    "specialty_monomer_initiator",
    "pharma_api_intermediate",
    "bulk_polymer_precursor",
    "refined_mineral_quartz",
)

# Storage class physical inventory buffer ranges in days: (min_days, median_days, max_days)
STORAGE_BUFFER_DAYS: dict[str, tuple[int, int, int]] = {
    "industrial_gas": (3, 7, 14),
    "rare_specialty_gas": (21, 35, 60),
    "electronic_wet_chemical": (14, 21, 30),
    "specialty_monomer_initiator": (21, 35, 60),
    "pharma_api_intermediate": (30, 45, 75),
    "bulk_polymer_precursor": (30, 50, 90),
    "refined_mineral_quartz": (45, 75, 120),
}

# NAICS prefixes that represent primary chemical/mineral/metal synthesis or refining
SYNTHESIS_NAICS_PREFIXES: tuple[str, ...] = (
    "3251",    # Basic Chemical Manufacturing (petrochem, industrial gas, inorganic, organic)
    "3252",    # Resin, Synthetic Rubber, and Artificial Synthetic Fibers
    "32531",   # Fertilizer & Nitrogen/Phosphate Manufacturing (excludes 325320 pesticide blenders!)
    "325411",  # Medicinal and Botanical Manufacturing (API synthesis)
    "324110",  # Petroleum Refineries (strictly merchant aromatics/propylene only; fuel blenders excluded)
    "3313",    # Alumina and Aluminum Production (Gallium byproduct)
    "3314",    # Nonferrous Metal Smelting & Refining (Germanium/Cu/Zn/Si metal)
    "212",     # Mining (ultra-high-purity quartz, fluorspar, lithium brine/spodumene)
)

# Trace metalloid/heavy-metal impurities incidentally present in iron/steel ore reduction (3311xx)
STEEL_MILL_INCIDENTAL_METALLOID_CAS: frozenset[str] = frozenset(
    {
        "7440-38-2",  # Arsenic (ore contaminant in HBI/blast furnace slag, NEVER electronic GaAs feedstock!)
        "7439-92-1",  # Lead
        "7439-97-6",  # Mercury
        "7440-43-9",  # Cadmium
        "7440-47-3",  # Chromium
        "7440-66-6",  # Zinc fume
        "7439-96-5",  # Manganese
    }
)

# NAICS prefixes that are STRICTLY downstream consumers, blenders, or distributors
NON_SYNTHESIS_CONSUMER_NAICS_PREFIXES: tuple[str, ...] = (
    "3344",    # Semiconductor & Electronic Component Mfg (fabs are CONSUMERS of HF/NMP/H2SO4!)
    "334",     # Computer & Electronic Product Mfg
    "33591",   # Battery Manufacturing (cell makers are consumers of LiPF6/NMP/PVDF)
    "336",     # Transportation Equipment / Automotive OEMs
    "4246",    # Chemical and Allied Products Merchant Wholesalers (distributors)
    "4247",    # Petroleum and Petroleum Products Merchant Wholesalers (terminals)
    "4931",    # Warehousing and Storage
    "3255",    # Paint, Coating, and Adhesive Manufacturing (formulators/blenders)
    "3256",    # Soap, Cleaning Compound, and Toilet Preparation (formulators/blenders)
    "325412",  # Pharmaceutical Preparation Mfg (dosage tableting/formulation unless API site)
    "326",     # Plastics and Rubber Products Mfg (molders/extruders, not resin synthesis)
    "332",     # Fabricated Metal Product Mfg (plating/etching users)
    "2211",    # Electric Power Generation (ancillary/combustion byproduct)
    "3271",    # Clay Product and Refractory Mfg (brick kilns emit incidental HF byproduct!)
    "3272",    # Glass and Glass Product Mfg
    "562",     # Waste Management and Remediation
)

# High-temperature continuous thermal processes detectable by VIIRS Nightfire / Active Fire
HIGH_THERMAL_NAICS_PREFIXES: tuple[str, ...] = (
    "325110",  # Petrochemical Manufacturing (steam crackers, reformers, flares)
    "324110",  # Petroleum Refineries (FCCUs, reformers, flares)
    "325311",  # Nitrogenous Fertilizer / Ammonia synthesis (high-temp SMR + flares)
    "325180",  # Other Basic Inorganic Chemicals (chlor-alkali/furnaces/HF kilns — selectively thermal)
    "325199",  # All Other Basic Organic Chemical Mfg (large petrochemical complexes)
    "325211",  # Plastics Material and Resin Mfg (continuous polymerization + flares)
    "325212",  # Synthetic Rubber Mfg
    "3311",    # Iron and Steel Mills (BOF/BF -> crude neon & slag)
    "3313",    # Alumina and Aluminum Production (Hall-Heroult smelters -> Ga)
    "3314",    # Nonferrous Metal Smelting & Refining (Zn/Cu/Pb smelters -> Ge/Ga/In)
    "327310",  # Cement / High-temp rotary kilns
    "327410",  # Lime Mfg
)

# Ambient/cold or cleanroom facilities where VIIRS fire detections are NOT expected
NON_THERMAL_FACILITY_TYPES: frozenset[str] = frozenset(
    {
        "formulator_blender",
        "distributor_terminal",
        "semiconductor_fab",
        "electronic_chemical_purification",
        "pharma_gmp_cleanroom",
        "air_separation_standalone",
        "quartz_mining_flotation",
        "warehouse_terminal",
        "ambient_batch_reactor",
    }
)

HIGH_THERMAL_FACILITY_TYPES: frozenset[str] = frozenset(
    {
        "steam_cracker",
        "petrochemical_complex",
        "petroleum_refinery",
        "smelter_refinery",
        "ammonia_reformer",
        "high_temp_kiln_furnace",
        "polysilicon_siemens_plant",
        "integrated_steel_asu",
    }
)

# Official EPA TRI Form R Max Amount On-Site codes (01-11) -> log-scaled relative capacity weights
TRI_MAX_AMOUNT_WEIGHTS: dict[str, float] = {
    "01": 0.05,   # 0 - 99 lbs
    "02": 0.15,   # 100 - 999 lbs
    "03": 0.50,   # 1,000 - 9,999 lbs
    "04": 1.50,   # 10,000 - 99,999 lbs
    "05": 4.00,   # 100,000 - 999,999 lbs
    "06": 10.0,   # 1,000,000 - 9,999,999 lbs
    "07": 25.0,   # 10,000,000 - 49,999,999 lbs
    "08": 50.0,   # 50,000,000 - 99,999,999 lbs
    "09": 100.0,  # 100,000,000 - 499,999,999 lbs
    "10": 200.0,  # 500,000,000 - 999,999,999 lbs
    "11": 400.0,  # >= 1,000,000,000 lbs
}


@dataclass(frozen=True)
class ActivityClassification:
    activity_role: str
    synthesis_confidence: float
    is_merchant_producer: bool
    reason: str


def _naics_matches(naics: str | None, prefixes: tuple[str, ...]) -> bool:
    if not naics:
        return False
    code = str(naics).strip()
    return any(code.startswith(p) for p in prefixes)


def max_amount_code_to_weight(code: str | None) -> float:
    """Convert EPA TRI MAX_AMOUNT_CODE ('01'..'11' or integer 1..11) to capacity weight."""
    if not code:
        return 1.0
    norm = str(code).strip().zfill(2)
    return TRI_MAX_AMOUNT_WEIGHTS.get(norm, 1.0)


# Hard non-synthesis NAICS prefixes that NEVER commercially synthesize base chemicals
HARD_NON_SYNTHESIS_NAICS_PREFIXES: tuple[str, ...] = (
    "334413",  # Semiconductor fabs (consumers, never chemical synthesizers)
    "424690",  # Chemical merchant wholesalers (distributors/repackagers)
    "4247",    # Petroleum wholesalers / bulk terminals
    "4931",    # Warehousing and storage
    "325510",  # Paint and coating formulators/blenders
    "3271",    # Clay/brick/refractory kilns (incidental HF byproduct only)
    "2211",    # Electric power generation (incidental combustion byproducts)
)


def classify_facility_chemical(
    *,
    produce_flag: bool,
    import_flag: bool = False,
    on_site_use_flag: bool = False,
    sale_dist_flag: bool = False,
    reactant_flag: bool = False,
    formulation_flag: bool = False,
    repackaging_flag: bool = False,
    ancillary_flag: bool = False,
    byproduct_only: bool = False,
    primary_naics: str | None = None,
    facility_type: str | None = None,
    cas_number: str | None = None,
) -> ActivityClassification:
    """Classify a facility's role for a specific CAS number.

    Strict synthesis-vs-blending discipline:
    - Downstream consumer/distributor/formulator NAICS (e.g., 334413 semiconductor fab,
      424690 chemical distributor, 325510 paint formulator) NEVER receive high-confidence
      `synthesis_producer` status unless they explicitly synthesize for commercial sale AND
      are not a pure consumer/repackager.
    - Pure `formulation_flag` or `repackaging_flag` without `produce_flag` is strictly
      `formulator_blender` (excluded from substitute synthesis capacity).
    - Pure `import_flag` without `produce_flag` is strictly `importer_distributor`.
    - Incidental byproduct-only production (`byproduct_only=True` without `sale_dist_flag`)
      is NOT counted as merchant synthesis supply.
    """
    naics = (primary_naics or "").strip()
    ftype = (facility_type or "").strip().lower()

    is_consumer_naics = _naics_matches(naics, NON_SYNTHESIS_CONSUMER_NAICS_PREFIXES)
    is_synthesis_naics = _naics_matches(naics, SYNTHESIS_NAICS_PREFIXES)

    # Hard block for known non-chemical-synthesis consumer/distributor/formulator facility types & NAICS
    if ftype in {"semiconductor_fab", "distributor_terminal", "warehouse_terminal"} or _naics_matches(
        naics, HARD_NON_SYNTHESIS_NAICS_PREFIXES
    ):
        if formulation_flag or repackaging_flag or naics.startswith("325510"):
            return ActivityClassification(
                activity_role="formulator_blender",
                synthesis_confidence=0.05,
                is_merchant_producer=False,
                reason=f"non-synthesis formulator/repackager (naics={naics}, ftype={ftype})",
            )
        if (import_flag or naics.startswith(("424690", "4247", "4931"))) and not reactant_flag:
            return ActivityClassification(
                activity_role="importer_distributor",
                synthesis_confidence=0.02,
                is_merchant_producer=False,
                reason=f"non-synthesis importer/distributor (naics={naics}, ftype={ftype})",
            )
        if reactant_flag or (on_site_use_flag and naics.startswith("334413")):
            return ActivityClassification(
                activity_role="on_site_reactant",
                synthesis_confidence=0.05,
                is_merchant_producer=False,
                reason=f"downstream reactant consumer (naics={naics}, ftype={ftype})",
            )
        return ActivityClassification(
            activity_role="ancillary_user",
            synthesis_confidence=0.02,
            is_merchant_producer=False,
            reason=f"non-synthesis downstream/incidental user (naics={naics}, ftype={ftype})",
        )

    # Gen-2 F-04 Guard 1: Pesticide formulators (325320) blending solvents/carriers
    if naics.startswith("325320") and (formulation_flag or repackaging_flag):
        return ActivityClassification(
            activity_role="formulator_blender",
            synthesis_confidence=0.12,
            is_merchant_producer=False,
            reason="pesticide formulator (325320) with formulation/repackaging flag is not chemical synthesis",
        )

    # Gen-2 F-04 Guard 2: Petroleum refineries (324110) fuel-pool blending / non-merchant formulation
    if naics.startswith("324110") and (formulation_flag or repackaging_flag) and not sale_dist_flag:
        return ActivityClassification(
            activity_role="formulator_blender",
            synthesis_confidence=0.15,
            is_merchant_producer=False,
            reason="refinery (324110) captive fuel-pool blending/formulation is not merchant chemical synthesis",
        )

    # Gen-2 F-04 Guard 3: Iron & steel mills (3311xx) trace ore metalloids (e.g. Arsenic in HBI)
    if naics.startswith("3311") and (
        (cas_number in STEEL_MILL_INCIDENTAL_METALLOID_CAS) or not sale_dist_flag
    ):
        return ActivityClassification(
            activity_role="ancillary_user",
            synthesis_confidence=0.05,
            is_merchant_producer=False,
            reason=f"iron/steel mill (3311xx) incidental trace element/captive stream (cas={cas_number})",
        )

    # Case 1: Explicit chemical production reported
    if produce_flag:
        # Incidental impurity / wastewater byproduct at a non-chemical consumer (e.g. fab or power plant)
        if is_consumer_naics and not sale_dist_flag:
            role = "on_site_reactant" if reactant_flag else "ancillary_user"
            return ActivityClassification(
                activity_role=role,
                synthesis_confidence=0.15,
                is_merchant_producer=False,
                reason=f"produce_flag set at consumer NAICS {naics} without sale_dist_flag (likely incidental/byproduct)",
            )

        if byproduct_only and not sale_dist_flag:
            return ActivityClassification(
                activity_role="ancillary_user",
                synthesis_confidence=0.20,
                is_merchant_producer=False,
                reason="incidental manufacturing byproduct/impurity only, not sold",
            )

        # Commercial merchant chemical synthesis (highest confidence)
        if sale_dist_flag:
            if is_synthesis_naics:
                return ActivityClassification(
                    activity_role="synthesis_producer",
                    synthesis_confidence=0.95,
                    is_merchant_producer=True,
                    reason=f"produce_flag + sale_dist_flag at synthesis NAICS {naics}",
                )
            if not is_consumer_naics:
                return ActivityClassification(
                    activity_role="synthesis_producer",
                    synthesis_confidence=0.82,
                    is_merchant_producer=True,
                    reason=f"produce_flag + sale_dist_flag at compatible NAICS {naics or 'unknown'}",
                )
            # Consumer/formulator NAICS claiming both produce and sale_dist (e.g. specialty resin unit)
            if not (formulation_flag or repackaging_flag):
                return ActivityClassification(
                    activity_role="synthesis_producer",
                    synthesis_confidence=0.60,
                    is_merchant_producer=True,
                    reason=f"produce_flag + sale_dist_flag without formulation/repackaging at NAICS {naics}",
                )
            return ActivityClassification(
                activity_role="formulator_blender",
                synthesis_confidence=0.25,
                is_merchant_producer=False,
                reason=f"formulation/repackaging dominant at consumer/formulator NAICS {naics}",
            )

        # Captive on-site chemical production (synthesized on-site for downstream conversion)
        if is_synthesis_naics and (on_site_use_flag or not (formulation_flag or repackaging_flag)):
            return ActivityClassification(
                activity_role="synthesis_producer",
                synthesis_confidence=0.78,
                is_merchant_producer=False,
                reason=f"captive synthesis (produce_flag, no sale_dist_flag) at synthesis NAICS {naics}",
            )

        if not is_consumer_naics and not (formulation_flag or repackaging_flag or ancillary_flag):
            return ActivityClassification(
                activity_role="synthesis_producer",
                synthesis_confidence=0.65,
                is_merchant_producer=False,
                reason="produce_flag without blending/ancillary flags",
            )

        return ActivityClassification(
            activity_role="formulator_blender" if (formulation_flag or repackaging_flag) else "on_site_reactant",
            synthesis_confidence=0.30,
            is_merchant_producer=False,
            reason="produce_flag confounded by formulation/ancillary flags without synthesis NAICS",
        )

    # Case 2: produce_flag is FALSE — NEVER a synthesis_producer!
    if formulation_flag or repackaging_flag:
        return ActivityClassification(
            activity_role="formulator_blender",
            synthesis_confidence=0.05,
            is_merchant_producer=False,
            reason="formulation/repackaging without produce_flag",
        )
    if import_flag:
        return ActivityClassification(
            activity_role="importer_distributor",
            synthesis_confidence=0.05,
            is_merchant_producer=False,
            reason="import_flag without produce_flag",
        )
    if reactant_flag:
        return ActivityClassification(
            activity_role="on_site_reactant",
            synthesis_confidence=0.10,
            is_merchant_producer=False,
            reason="reactant_flag without produce_flag (downstream consumer)",
        )
    if ancillary_flag:
        return ActivityClassification(
            activity_role="ancillary_user",
            synthesis_confidence=0.02,
            is_merchant_producer=False,
            reason="ancillary_flag only",
        )
    if is_consumer_naics:
        return ActivityClassification(
            activity_role="ancillary_user",
            synthesis_confidence=0.02,
            is_merchant_producer=False,
            reason=f"no production flags at consumer NAICS {naics}",
        )
    return ActivityClassification(
        activity_role="unknown",
        synthesis_confidence=0.0,
        is_merchant_producer=False,
        reason="no activity flags present",
    )


def classify_thermal_expectation(
    primary_naics: str | None = None,
    facility_type: str | None = None,
) -> bool:
    """Determine whether a facility is expected to emit persistent VIIRS thermal anomalies.

    Distinguishes high-temperature continuous operations (steam crackers, refineries,
    smelters, rotary kilns, flares) from ambient-temperature batch chemical units,
    cleanroom purifiers, cryogenic ASUs, warehouses, and semiconductor fabs.
    """
    ftype = (facility_type or "").strip().lower()
    if ftype in HIGH_THERMAL_FACILITY_TYPES:
        return True
    if ftype in NON_THERMAL_FACILITY_TYPES:
        return False
    naics = (primary_naics or "").strip()
    if _naics_matches(naics, NON_SYNTHESIS_CONSUMER_NAICS_PREFIXES):
        return False
    return _naics_matches(naics, HIGH_THERMAL_NAICS_PREFIXES)


def infer_storage_class(
    name: str,
    sector_tags: list[str] | tuple[str, ...] | None = None,
    cas_number: str | None = None,
) -> str:
    """Infer physical inventory storage class for buffer depletion modeling."""
    tags = {t.lower() for t in (sector_tags or [])}
    lname = (name or "").lower()

    # Exact high-criticality CAS overrides
    # Cylinder-stockpiled rare/noble excimer gases hold 3-8 week fab safety stocks (NOT 3-day pipeline!)
    rare_gas_cas = {
        "7440-01-9",   # Neon (DUV excimer lithography gas)
        "7439-90-9",   # Krypton (KrF excimer laser gas)
        "7440-63-3",   # Xenon (3D NAND plasma etching)
        "7440-59-7",   # Helium (cryogenic / fab cooling)
    }
    gas_cas = {
        "7440-37-1",   # Argon
        "7782-50-5",   # Chlorine
        "7664-41-7",   # Ammonia
        "7783-54-2",   # Nitrogen trifluoride (NF3)
        "7803-62-5",   # Silane (SiH4)
        "74-85-1",     # Ethylene
        "115-07-1",    # Propylene
        "75-21-8",     # Ethylene oxide
        "106-99-0",    # 1,3-Butadiene
        "75-01-4",     # Vinyl chloride
        "1333-74-0",   # Hydrogen
        "630-08-0",    # Carbon monoxide
        "74-86-2",     # Acetylene
        "7783-06-4",   # Hydrogen sulfide
        "75-44-5",     # Phosgene
        "7782-41-4",   # Fluorine
        "10025-78-2",  # Trichlorosilane (volatile cryogenic/pressurized liquid)
        "7783-61-1",   # Silicon tetrafluoride
        "7783-82-6",   # Tungsten hexafluoride (WF6)
    }
    mineral_cas = {
        "14808-60-7",  # Quartz / SiO2
        "60676-86-0",  # Fused Silica (vitreous quartz)
        "7440-21-3",   # Silicon / Polysilicon
        "7440-55-3",   # Gallium
        "7440-56-4",   # Germanium
        "7789-75-5",   # Fluorspar / CaF2
        "554-13-2",    # Lithium carbonate
        "1310-65-2",   # Lithium hydroxide
        "7440-48-4",   # Cobalt
        "7440-02-0",   # Nickel
        "7782-42-5",   # Graphite
        "1303-00-0",   # Gallium arsenide
        "25617-97-4",  # Gallium nitride
    }
    electronic_wet_cas = {
        "7664-39-3",   # Hydrogen fluoride
        "7664-93-9",   # Sulfuric acid
        "7722-84-1",   # Hydrogen peroxide
        "7697-37-2",   # Nitric acid
        "7664-38-2",   # Phosphoric acid
        "75-59-2",     # TMAH
        "872-50-4",    # NMP
        "108-65-6",    # PGMEA
        "107-98-2",    # PGME
        "21324-40-3",  # LiPF6
        "10038-98-9",  # Germanium tetrachloride
        "10026-04-7",  # Silicon tetrachloride
    }
    if cas_number in rare_gas_cas:
        return "rare_specialty_gas"
    if cas_number in gas_cas:
        return "industrial_gas"
    if cas_number in mineral_cas:
        return "refined_mineral_quartz"
    if cas_number in electronic_wet_cas:
        return "electronic_wet_chemical"

    if "industrial_gas" in tags or any(k in lname for k in ("gas", "fluoride", "silane", "oxide", "chlorine", "ammonia", "neon", "krypton", "xenon")):
        if "electronic" in lname or "semiconductor" in tags:
            return "industrial_gas" if any(k in lname for k in ("gas", "neon", "silane", "trifluoride", "hexafluoride", "chlorine", "ammonia")) else "electronic_wet_chemical"
        if any(k in lname for k in ("neon", "argon", "helium", "chlorine", "ammonia", "ethylene", "propylene", "butadiene", "phosgene", "silane")):
            return "industrial_gas"
    if "semiconductor" in tags:
        return "electronic_wet_chemical"
    if "pharma" in tags:
        return "pharma_api_intermediate"
    if any(k in lname for k in ("photoinitiator", "peroxide", "acrylate", "methacrylate", "laurolactam", "cyclododecatriene", "isocyanate", "epichlorohydrin", "initiator", "resin")):
        return "specialty_monomer_initiator"
    if any(k in lname for k in ("quartz", "silica", "silicon", "gallium", "germanium", "lithium", "cobalt", "nickel", "graphite", "fluorspar")):
        return "refined_mineral_quartz"
    return "bulk_polymer_precursor"
