"""Live US EPA TRI Basic Plus Bulk ZIP ingester (`us_2024.zip`).

Streams `US_1a_2024.txt` (Max Amount On-Site & releases) and `US_1b_2024.txt`
(all 13 Form R Section 3 synthesis-vs-blending activity flags + facility coordinates,
NAICS, FRS ID, parent company, and CAS numbers) joined 1:1 on `78. DOCUMENT CONTROL NUMBER`.

Strict hygiene:
- Validates mathematical CAS check digit; rejects EPA non-CAS category codes (`N100`, `N450`, ...).
- Rejects Null Island (0, 0) and out-of-range coordinates; verifies US signed longitudes.
- Excludes Form A (`1. FORM TYPE == 'A'`) from `synthesis_producer` classification.
- Passes incidental byproduct/impurity flags (`96.`, `97.`) into `classify_facility_chemical`.
"""

from __future__ import annotations

import csv
import io
import re
import sqlite3
import zipfile
from pathlib import Path
from typing import Any

from unbreak_anymolecule.chem import (
    classify_facility_chemical,
    classify_thermal_expectation,
    infer_storage_class,
    max_amount_code_to_weight,
    normalize_cas,
)
from unbreak_anymolecule.db import (
    upsert_facility,
    upsert_facility_chemical,
    upsert_molecule,
    utc_now_iso,
)
from unbreak_anymolecule.ingest.http_client import download_file_streaming

EPA_TRI_2024_ZIP_URL = "https://www.epa.gov/system/files/other-files/2025-11/us_2024.zip"
DEFAULT_TRI_CACHE_PATH = (
    Path(__file__).resolve().parents[3] / "data" / "raw_cache" / "epa_tri" / "us_2024.zip"
)

# Priority NAICS prefixes to ingest:
# - Primary chemical, resin, fertilizer, pharma API, refining, and primary metal synthesis
# - PLUS downstream fabs (334413), wholesalers (424690), coatings (325510), battery cells (33591)
#   so synthesis-vs-blending/consumer separation is backed by real EPA TRI data!
TARGET_NAICS_PREFIXES: tuple[str, ...] = (
    "3251",    # Basic Chemical Manufacturing
    "3252",    # Resin, Synthetic Rubber, Artificial Fibers
    "3253",    # Pesticide, Fertilizer, Agricultural Chemical
    "3254",    # Pharmaceutical and Medicine Manufacturing
    "3255",    # Paint, Coating, and Adhesive Manufacturing (formulator trap set)
    "3256",    # Soap, Cleaning Compound, Toilet Prep (formulator trap set)
    "3259",    # Other Chemical Product and Preparation
    "3241",    # Petroleum and Coal Products Manufacturing (refineries, coking, aromatics)
    "3311",    # Iron and Steel Mills and Ferroalloy Mfg (integrated ASU / crude neon / coke chem)
    "3312",    # Steel Product Manufacturing
    "3313",    # Alumina and Aluminum Production (Gallium byproduct refineries)
    "3314",    # Nonferrous Metal Production & Processing (Germanium/Copper/Zinc smelters)
    "212",     # Mining (ultra-high-purity quartz, fluorspar, lithium, critical minerals)
    "334413",  # Semiconductor & Related Device Mfg (consumer trap set)
    "33591",   # Battery Manufacturing (consumer trap set)
    "424690",  # Other Chemical & Allied Products Merchant Wholesalers (distributor trap set)
)

# High-criticality CAS numbers for tiering & chokepoint selection
TIER1_CAS: frozenset[str] = frozenset(
    {
        "7664-39-3",   # Hydrogen fluoride
        "74-85-1",     # Ethylene
        "115-07-1",    # Propylene
        "75-21-8",     # Ethylene oxide
        "106-99-0",    # 1,3-Butadiene
        "101-68-8",    # MDI
        "872-50-4",    # NMP
        "106-89-8",    # Epichlorohydrin
        "80-05-7",     # Bisphenol A
        "64-19-7",     # Acetic acid
        "7782-50-5",   # Chlorine
        "7664-41-7",   # Ammonia
        "7664-93-9",   # Sulfuric acid
        "7697-37-2",   # Nitric acid
        "7664-38-2",   # Phosphoric acid
        "10025-78-2",  # Trichlorosilane
        "7803-62-5",   # Silane
        "7783-54-2",   # NF3
        "75-44-5",     # Phosgene
        "67-56-1",     # Methanol
        "71-43-2",     # Benzene
        "108-88-3",    # Toluene
        "50-00-0",     # Formaldehyde
        "62-53-3",     # Aniline
        "108-95-2",    # Phenol
        "75-01-4",     # Vinyl chloride
        "107-13-1",    # Acrylonitrile
        "584-84-9",    # TDI
        "108-31-6",    # Maleic anhydride
        "110-63-4",    # 1,4-Butanediol
        "75-56-9",     # Propylene oxide
        "107-06-2",    # Ethylene dichloride
        "108-05-4",    # Vinyl acetate
        "98-82-8",     # Cumene
        "98-95-3",     # Nitrobenzene
        "100-42-5",    # Styrene
        "108-94-1",    # Cyclohexanone
        "7719-12-2",   # Phosphorus trichloride
    }
)

_COL_NUM_RE = re.compile(r"^\s*(\d+)\b")


def _index_columns_by_number(header: list[str]) -> dict[int, int]:
    """Map EPA Basic Plus leading column numbers (e.g., `92.  PRODUCE...`) to 0-based index."""
    mapping: dict[int, int] = {}
    for idx, col in enumerate(header):
        m = _COL_NUM_RE.match(col)
        if m:
            num = int(m.group(1))
            if num not in mapping:
                mapping[num] = idx
    return mapping


def _is_yes(val: str) -> bool:
    v = val.strip().lower()
    return v in {"yes", "y", "1", "true"}


def _infer_facility_type(naics: str, fac_name: str = "") -> str:
    lname = fac_name.lower()
    if naics.startswith("325110"):
        return "steam_cracker"
    if naics.startswith("324110"):
        return "petroleum_refinery"
    if naics.startswith("325120"):
        # Only cryogenic air separation / gas packaging plants are non-thermal ASUs;
        # fluorochemical/HF/syngas plants under 325120 (e.g. Honeywell Geismar) are thermal complexes!
        if any(k in lname for k in ("linde", "air liquide", "air products", "airgas", "messer", "praxair", "matheson")):
            return "air_separation_standalone"
        return "petrochemical_complex"
    if naics.startswith("325311"):
        return "ammonia_reformer"
    if naics.startswith(("325180", "325199", "325211", "325212")):
        return "petrochemical_complex"
    if naics.startswith("331"):
        return "smelter_refinery"
    if naics.startswith("334413"):
        return "semiconductor_fab"
    if naics.startswith("424690"):
        return "distributor_terminal"
    if naics.startswith(("3255", "3256")):
        return "formulator_blender"
    if naics.startswith("325412"):
        return "pharma_gmp_cleanroom"
    return "chemical_synthesis"


def _infer_sectors(naics: str, cas: str, chem_name: str) -> list[str]:
    tags: set[str] = set()
    lname = chem_name.lower()
    if naics.startswith("334413") or cas in {"7664-39-3", "7664-93-9", "7697-37-2", "7664-38-2", "872-50-4", "10025-78-2", "7803-62-5", "7783-54-2"}:
        tags.add("semiconductor")
    if naics.startswith("33591") or cas in {"872-50-4", "7664-39-3", "96-49-1", "616-38-6", "21324-40-3", "554-13-2", "1310-65-2"}:
        tags.add("battery")
    if naics.startswith("3254"):
        tags.add("pharma")
    if naics.startswith(("3252", "325110")) or cas in {"74-85-1", "115-07-1", "106-99-0", "100-42-5", "75-01-4", "101-68-8", "80-05-7", "106-89-8"}:
        tags.add("polymer")
    if naics.startswith("325120") or any(k in lname for k in ("chlorine", "ammonia", "ethylene", "propylene", "butadiene", "phosgene", "silane", "fluoride")):
        tags.add("industrial_gas")
    if not tags or naics.startswith(("3251", "3259")):
        tags.add("specialty_chem")
    return sorted(tags)


def download_tri_zip(
    url: str = EPA_TRI_2024_ZIP_URL,
    cache_path: Path = DEFAULT_TRI_CACHE_PATH,
    *,
    force_download: bool = False,
    timeout: float = 180.0,
) -> Path:
    """Download EPA TRI Basic Plus ZIP via IPv4+HTTP/1.1 streaming if not already cached."""
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    if cache_path.exists() and cache_path.stat().st_size > 10_000_000 and not force_download:
        return cache_path

    download_file_streaming(url, cache_path, timeout=timeout)
    return cache_path


def _is_valid_us_coord(lat: float, lon: float) -> bool:
    if abs(lat) < 1e-5 and abs(lon) < 1e-5:
        return False
    # US states + AK + HI + PR/VI/GU/AS territories
    if not (-15.0 <= lat <= 72.0):
        return False
    # Exclude clearly unsigned positive Western Hemisphere longitudes (except Guam/CNMI > 140E)
    return (-180.0 <= lon <= -64.0) or (144.0 <= lon <= 146.5)


def ingest_epa_tri_basic_plus(
    conn: sqlite3.Connection,
    *,
    zip_path: Path | None = None,
    url: str = EPA_TRI_2024_ZIP_URL,
    reporting_year_fallback: int = 2024,
    include_all_naics: bool = False,
    max_facilities: int | None = None,
    chokepoint_top_n: int = 65,
) -> dict[str, Any]:
    """Ingest real US EPA TRI 2024 Basic Plus records into SQLite.

    Reads `US_1a_2024.txt` for `109. MAXIMUM AMOUNT ON SITE` and `US_1b_2024.txt`
    for all 13 Form R Section 3 synthesis-vs-blending flags, facility coordinates,
    NAICS, FRS ID, parent company, and validated CAS numbers.
    """
    zpath = zip_path or download_tri_zip(url=url)
    ingested_at = utc_now_iso()

    # Step 1: Parse `US_1a_*.txt` to map doc_ctrl_num -> (max_amount_code, total_air_emissions)
    doc_max_amount: dict[str, str] = {}
    doc_air_releases: dict[str, float] = {}

    with zipfile.ZipFile(zpath, "r") as zf:
        names = zf.namelist()
        file_1a = next((n for n in names if "1a_" in n.lower() and n.lower().endswith(".txt")), None)
        file_1b = next((n for n in names if "1b_" in n.lower() and n.lower().endswith(".txt")), None)
        if not file_1a or not file_1b:
            raise RuntimeError(f"Expected US_1a and US_1b inside {zpath}, found: {names}")

        with zf.open(file_1a, "r") as raw_1a:
            text_1a = io.TextIOWrapper(raw_1a, encoding="cp1252", errors="replace", newline="")
            reader_1a = csv.reader(text_1a, delimiter="\t")
            header_1a = next(reader_1a)
            cols_1a = _index_columns_by_number(header_1a)
            idx_doc = cols_1a[78]
            idx_max_amt = cols_1a[109]
            idx_air = cols_1a.get(118)

            for row in reader_1a:
                if len(row) <= idx_max_amt:
                    continue
                dcn = row[idx_doc].strip()
                if not dcn:
                    continue
                amt = row[idx_max_amt].strip()
                if amt:
                    doc_max_amount[dcn] = amt.zfill(2) if amt.isdigit() else amt
                if idx_air is not None and len(row) > idx_air:
                    try:
                        val = float(row[idx_air].strip() or "0")
                        if val > 0:
                            doc_air_releases[dcn] = val
                    except ValueError:
                        pass

        # Step 2: Stream `US_1b_*.txt` and ingest validated molecules, facilities, and facility_chemicals
        seen_molecules: set[str] = set()
        seen_facilities: dict[str, dict[str, Any]] = {}
        fac_synthesis_score: dict[str, float] = {}
        stats: dict[str, Any] = {
            "rows_scanned": 0,
            "skipped_non_target_naics": 0,
            "skipped_non_cas_category": 0,
            "skipped_bad_coords": 0,
            "form_a_rows": 0,
            "molecules_upserted": 0,
            "facilities_upserted": 0,
            "facility_chemicals_upserted": 0,
            "roles": {},
        }

        with zf.open(file_1b, "r") as raw_1b:
            text_1b = io.TextIOWrapper(raw_1b, encoding="cp1252", errors="replace", newline="")
            reader_1b = csv.reader(text_1b, delimiter="\t")
            header_1b = next(reader_1b)
            cols = _index_columns_by_number(header_1b)

            def col(row: list[str], num: int) -> str:
                i = cols.get(num)
                if i is None or i >= len(row):
                    return ""
                return row[i].strip()

            for row in reader_1b:
                stats["rows_scanned"] += 1
                if len(row) < 90:
                    continue

                naics = col(row, 41)
                if not include_all_naics and not any(naics.startswith(p) for p in TARGET_NAICS_PREFIXES):
                    stats["skipped_non_target_naics"] += 1
                    continue

                raw_cas = col(row, 79) or col(row, 80)
                cas = normalize_cas(raw_cas)
                if not cas:
                    stats["skipped_non_cas_category"] += 1
                    continue

                trifid = col(row, 9)
                fac_name = col(row, 10)
                if not trifid or not fac_name:
                    continue

                try:
                    lat = float(col(row, 47))
                    lon = float(col(row, 48))
                except ValueError:
                    stats["skipped_bad_coords"] += 1
                    continue

                if not _is_valid_us_coord(lat, lon):
                    stats["skipped_bad_coords"] += 1
                    continue

                if max_facilities is not None and trifid not in seen_facilities and len(seen_facilities) >= max_facilities:
                    continue

                chem_name = col(row, 81) or cas
                dcn = col(row, 78) or f"{trifid}-{cas}-{reporting_year_fallback}"
                form_type = col(row, 1).upper()
                try:
                    rep_year = int(col(row, 2) or reporting_year_fallback)
                except ValueError:
                    rep_year = reporting_year_fallback

                # Upsert molecule if not seen yet in this pass
                if cas not in seen_molecules:
                    sectors = _infer_sectors(naics, cas, chem_name)
                    tier = 1 if cas in TIER1_CAS else (2 if naics.startswith(("3251", "3252", "334413")) else 3)
                    upsert_molecule(
                        conn,
                        {
                            "cas_number": cas,
                            "name": chem_name,
                            "sector_tags": sectors,
                            "storage_class": infer_storage_class(chem_name, sectors, cas),
                            "criticality_tier": tier,
                            "source_system": "epa_tri",
                            "source_record_id": col(row, 80) or cas,
                            "source_url": url,
                            "ingested_at": ingested_at,
                            "updated_at": ingested_at,
                        },
                    )
                    seen_molecules.add(cas)
                    stats["molecules_upserted"] += 1

                # Upsert facility if not seen yet
                ftype = _infer_facility_type(naics, fac_name)
                if trifid not in seen_facilities:
                    parent = (
                        col(row, 73)
                        or col(row, 71)
                        or col(row, 76)
                        or col(row, 74)
                        or None
                    )
                    if parent and parent.upper() in {"NA", "NONE", "N/A"}:
                        parent = None
                    frs_id = col(row, 77) or None
                    therm_exp = classify_thermal_expectation(primary_naics=naics, facility_type=ftype)
                    fac_rec = {
                        "facility_id": trifid,
                        "name": fac_name,
                        "parent_company": parent,
                        "country": "US",
                        "state_region": col(row, 14) or None,
                        "city": col(row, 12) or None,
                        "latitude": lat,
                        "longitude": lon,
                        "primary_naics": naics or None,
                        "facility_type": ftype,
                        "epa_frs_id": frs_id,
                        "echo_compliance_status": None,
                        "is_chokepoint_monitored": False,
                        "thermal_signature_expected": therm_exp,
                        "source_system": "epa_tri",
                        "source_record_id": trifid,
                        "source_url": f"https://echo.epa.gov/detailed-facility-report?fid={frs_id}"
                        if frs_id
                        else url,
                        "ingested_at": ingested_at,
                        "updated_at": ingested_at,
                    }
                    upsert_facility(conn, fac_rec)
                    seen_facilities[trifid] = fac_rec
                    stats["facilities_upserted"] += 1

                # Extract Section 3 activity flags
                if form_type == "A":
                    stats["form_a_rows"] += 1
                    produce = imp = on_site = sale_dist = byproduct = impurity = False
                    reactant = formulation = repackaging = ancillary = False
                    cls_role = "unknown"
                    cls_conf = 0.0
                else:
                    produce = _is_yes(col(row, 92))
                    imp = _is_yes(col(row, 93))
                    on_site = _is_yes(col(row, 94))
                    sale_dist = _is_yes(col(row, 95))
                    byproduct = _is_yes(col(row, 96))
                    impurity = _is_yes(col(row, 97))
                    reactant = _is_yes(col(row, 98))
                    formulation = _is_yes(col(row, 104)) or _is_yes(col(row, 117))
                    repackaging = _is_yes(col(row, 118))
                    ancillary = (
                        _is_yes(col(row, 121))
                        or _is_yes(col(row, 129))
                        or _is_yes(col(row, 136))
                    )
                    byproduct_only = (byproduct or impurity) and not sale_dist
                    cls = classify_facility_chemical(
                        produce_flag=produce,
                        import_flag=imp,
                        on_site_use_flag=on_site,
                        sale_dist_flag=sale_dist,
                        reactant_flag=reactant,
                        formulation_flag=formulation,
                        repackaging_flag=repackaging,
                        ancillary_flag=ancillary,
                        byproduct_only=byproduct_only,
                        primary_naics=naics,
                        facility_type=ftype,
                        cas_number=cas,
                    )
                    cls_role = cls.activity_role
                    cls_conf = cls.synthesis_confidence

                max_amt_code = doc_max_amount.get(dcn)
                weight = max_amount_code_to_weight(max_amt_code)

                upsert_facility_chemical(
                    conn,
                    {
                        "facility_id": trifid,
                        "cas_number": cas,
                        "reporting_year": rep_year,
                        "activity_role": cls_role,
                        "produce_flag": produce,
                        "import_flag": imp,
                        "on_site_use_flag": on_site,
                        "sale_dist_flag": sale_dist,
                        "reactant_flag": reactant,
                        "formulation_flag": formulation,
                        "repackaging_flag": repackaging,
                        "ancillary_flag": ancillary,
                        "max_amount_code": max_amt_code,
                        "estimated_capacity_weight": weight,
                        "synthesis_confidence": cls_conf,
                        "purity_grade": "industrial",
                        "source_system": "epa_tri_basic_plus",
                        "source_record_id": dcn,
                        "source_url": url,
                        "ingested_at": ingested_at,
                    },
                )
                stats["facility_chemicals_upserted"] += 1
                stats["roles"][cls_role] = stats["roles"].get(cls_role, 0) + 1

                # Score major US synthesis complexes for automatic Tier-3 chokepoint monitoring
                if cls_role == "synthesis_producer" and cls_conf >= 0.75:
                    tier_mult = 3.0 if cas in TIER1_CAS else 1.0
                    fac_synthesis_score[trifid] = fac_synthesis_score.get(trifid, 0.0) + (
                        weight * tier_mult * (1.2 if sale_dist else 0.8)
                    )

                if stats["facility_chemicals_upserted"] % 2000 == 0:
                    conn.commit()

        # Mark top US chemical synthesis mega-complexes as chokepoint-monitored for VIIRS tracking
        top_us_complexes = sorted(
            fac_synthesis_score.items(), key=lambda kv: (-kv[1], kv[0])
        )[:chokepoint_top_n]
        for fid, _score in top_us_complexes:
            conn.execute(
                "UPDATE facilities SET is_chokepoint_monitored = 1 WHERE facility_id = ?",
                (fid,),
            )
        stats["us_chokepoints_marked"] = len(top_us_complexes)

    conn.commit()
    return stats
