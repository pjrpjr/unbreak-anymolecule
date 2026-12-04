"""Unit tests for CAS validation and synthesis-vs-blending classification."""

from __future__ import annotations

import pytest

from unbreak_anymolecule.chem import (
    classify_facility_chemical,
    classify_thermal_expectation,
    format_tri_cas,
    infer_storage_class,
    is_valid_cas,
    max_amount_code_to_weight,
    normalize_cas,
)


@pytest.mark.parametrize(
    "cas",
    [
        "7664-39-3",   # Hydrogen fluoride
        "74-85-1",     # Ethylene
        "14808-60-7",  # Quartz / SiO2
        "7440-01-9",   # Neon
        "7440-55-3",   # Gallium
        "7440-56-4",   # Germanium
        "4904-61-4",   # 1,5,9-Cyclododecatriene (CDT)
        "947-04-6",    # Laurolactam
        "872-50-4",    # NMP
        "21324-40-3",  # LiPF6
        "75980-60-8",  # TPO photoinitiator
    ],
)
def test_valid_cas_numbers(cas: str) -> None:
    assert is_valid_cas(cas) is True
    assert normalize_cas(cas) == cas


@pytest.mark.parametrize(
    "bad_cas",
    [
        "",
        "7664-39-4",     # wrong check digit
        "07664-39-3",    # leading zero invalid in strict check
        "N450",          # EPA TRI category code
        "MIXTURE",
        "123-456-7",
        "abc-de-f",
    ],
)
def test_invalid_cas_rejected(bad_cas: str) -> None:
    assert is_valid_cas(bad_cas) is False


def test_epa_tri_zero_padded_cas_conversion() -> None:
    assert format_tri_cas("000074851") == "74-85-1"
    assert format_tri_cas("007664393") == "7664-39-3"
    assert format_tri_cas("0000872504") == "872-50-4"
    assert format_tri_cas("N450") is None
    assert format_tri_cas("N100") is None
    assert normalize_cas("CAS 007664393") == "7664-39-3"


def test_semiconductor_fab_never_classified_as_synthesis_producer() -> None:
    # Even if an Intel/TSMC fab reports HF or incidental nitrate production without commercial sale
    res_reactant = classify_facility_chemical(
        produce_flag=False,
        reactant_flag=True,
        on_site_use_flag=True,
        primary_naics="334413",
    )
    assert res_reactant.activity_role == "on_site_reactant"
    assert res_reactant.synthesis_confidence < 0.2

    res_incidental = classify_facility_chemical(
        produce_flag=True,
        on_site_use_flag=True,
        sale_dist_flag=False,
        primary_naics="334413",
    )
    assert res_incidental.activity_role != "synthesis_producer"
    assert res_incidental.synthesis_confidence < 0.25


def test_distributor_and_formulator_rejected_from_synthesis() -> None:
    res_dist = classify_facility_chemical(
        produce_flag=False,
        import_flag=True,
        repackaging_flag=True,
        primary_naics="424690",
    )
    assert res_dist.activity_role == "formulator_blender"
    assert res_dist.is_merchant_producer is False

    res_imp = classify_facility_chemical(
        produce_flag=False,
        import_flag=True,
        primary_naics="424690",
    )
    assert res_imp.activity_role == "importer_distributor"

    res_paint = classify_facility_chemical(
        produce_flag=False,
        formulation_flag=True,
        primary_naics="325510",
    )
    assert res_paint.activity_role == "formulator_blender"


def test_verified_chemical_synthesis_producer_classified_high_confidence() -> None:
    res_merchant = classify_facility_chemical(
        produce_flag=True,
        sale_dist_flag=True,
        primary_naics="325180",
    )
    assert res_merchant.activity_role == "synthesis_producer"
    assert res_merchant.is_merchant_producer is True
    assert res_merchant.synthesis_confidence >= 0.90

    res_captive = classify_facility_chemical(
        produce_flag=True,
        on_site_use_flag=True,
        sale_dist_flag=False,
        primary_naics="325110",
    )
    assert res_captive.activity_role == "synthesis_producer"
    assert res_captive.is_merchant_producer is False
    assert 0.70 <= res_captive.synthesis_confidence < 0.90


def test_thermal_expectation_distinguishes_crackers_from_cleanrooms() -> None:
    assert classify_thermal_expectation(primary_naics="325110") is True
    assert classify_thermal_expectation(primary_naics="324110") is True
    assert classify_thermal_expectation(facility_type="smelter_refinery") is True
    assert classify_thermal_expectation(primary_naics="334413") is False
    assert classify_thermal_expectation(primary_naics="424690") is False
    assert classify_thermal_expectation(facility_type="electronic_chemical_purification") is False
    assert classify_thermal_expectation(facility_type="air_separation_standalone") is False


def test_max_amount_code_monotonicity_and_storage_classes() -> None:
    weights = [max_amount_code_to_weight(f"{i:02d}") for i in range(1, 12)]
    assert weights == sorted(weights)
    assert weights[0] < weights[-1]
    assert infer_storage_class("Neon", ["semiconductor"], "7440-01-9") == "rare_specialty_gas"
    assert infer_storage_class("Chlorine", ["industrial_gas"], "7782-50-5") == "industrial_gas"
    assert infer_storage_class("Hydrogen fluoride", ["semiconductor"], "7664-39-3") == "electronic_wet_chemical"
    assert infer_storage_class("Quartz", ["semiconductor"], "14808-60-7") == "refined_mineral_quartz"
