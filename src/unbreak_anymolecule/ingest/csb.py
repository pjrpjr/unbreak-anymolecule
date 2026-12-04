"""Live US Chemical Safety Board (CSB) accidental release events & investigations ingester.

Parses the official US CSB Accidental Release Events Excel dataset (677+ real US
chemical release events under 40 CFR Part 1604) using stdlib `zipfile` + `xml.etree.ElementTree`,
converting Excel serial dates (`1899-12-30` epoch) and cross-linking companies/states to
existing `facilities` rows where unambiguous.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

from unbreak_anymolecule.db import upsert_incident, utc_now_iso
from unbreak_anymolecule.ingest.http_client import get_with_retries, make_http_client

CSB_XLSX_URL = "https://www.csb.gov/assets/1/6/copy_of_accidental_release_events_2026-09-01.xlsx"
CSB_CURRENT_URL = "https://www.csb.gov/investigations/current-investigations/?Type=1"
CSB_COMPLETED_URL = "https://www.csb.gov/investigations/completed-investigations/?Type=2"
DEFAULT_CSB_CACHE = (
    Path(__file__).resolve().parents[3]
    / "data"
    / "raw_cache"
    / "csb_accidental_releases_2026-09-01.xlsx"
)

US_STATE_TO_ABBR: dict[str, str] = {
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

_EXCEL_EPOCH = date(1899, 12, 30)
_CELL_COL_RE = re.compile(r"^([A-Z]+)")


def _col_letters_to_index(letters: str) -> int:
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def _excel_serial_to_iso(raw: str) -> str | None:
    s = raw.strip()
    if not s:
        return None
    if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return s
    try:
        serial = int(float(s))
        if 30000 <= serial <= 65000:
            return (_EXCEL_EPOCH + timedelta(days=serial)).isoformat()
    except ValueError:
        pass
    return None


def parse_csb_xlsx(xlsx_bytes: bytes) -> list[dict[str, Any]]:
    """Parse CSB Accidental Release Events `.xlsx` bytes via stdlib zipfile + ElementTree."""
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    events: list[dict[str, Any]] = []

    with zipfile.ZipFile(Path(xlsx_bytes) if isinstance(xlsx_bytes, (str, Path)) else _BytesIO(xlsx_bytes)) as zf:
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in ss_root.findall("s:si", ns):
                shared_strings.append("".join(t.text or "" for t in si.findall(".//s:t", ns)))

        sheet_root = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
        for row_el in sheet_root.findall(".//s:row", ns):
            r_num = int(row_el.attrib.get("r", "0"))
            if r_num < 3:
                continue
            cells: dict[int, str] = {}
            for c_el in row_el.findall("s:c", ns):
                ref = c_el.attrib.get("r", "")
                m = _CELL_COL_RE.match(ref)
                if not m:
                    continue
                col_idx = _col_letters_to_index(m.group(1))
                cell_type = c_el.attrib.get("t", "")
                v_el = c_el.find("s:v", ns)
                if v_el is None or v_el.text is None:
                    # Inline string fallback
                    is_el = c_el.find("s:is", ns)
                    if is_el is not None:
                        cells[col_idx] = "".join(t.text or "" for t in is_el.findall(".//s:t", ns)).strip()
                    continue
                if cell_type == "s":
                    s_idx = int(v_el.text)
                    cells[col_idx] = shared_strings[s_idx].strip() if s_idx < len(shared_strings) else ""
                else:
                    cells[col_idx] = v_el.text.strip()

            event_num = cells.get(0, "").strip()
            inc_date = _excel_serial_to_iso(cells.get(1, ""))
            company = cells.get(2, "").strip()
            city = cells.get(3, "").strip()
            state_raw = cells.get(4, "").strip()
            if not company or not inc_date:
                continue

            fatality = bool(cells.get(5, "").strip() and cells.get(5, "").strip() not in {"—", "-", "0", "No"})
            injury = bool(cells.get(6, "").strip() and cells.get(6, "").strip() not in {"—", "-", "0", "No"})
            prop_dmg = bool(cells.get(7, "").strip() and cells.get(7, "").strip() not in {"—", "-", "0", "No"})
            has_report = cells.get(8, "").strip()

            if fatality:
                severity = "critical_fatality"
            elif injury and prop_dmg:
                severity = "high_injury_damage"
            elif injury or prop_dmg:
                severity = "moderate_release"
            else:
                severity = "reported_release"

            state_abbr = US_STATE_TO_ABBR.get(state_raw.lower(), state_raw.upper()[:2] if state_raw else None)
            events.append(
                {
                    "event_number": event_num or f"row{r_num}",
                    "incident_date": inc_date,
                    "company": company,
                    "city": city,
                    "state": state_abbr,
                    "state_raw": state_raw,
                    "fatality": fatality,
                    "injury": injury,
                    "property_damage": prop_dmg,
                    "severity": severity,
                    "report_label": has_report,
                }
            )
    return events


class _BytesIO:
    """Thin wrapper helper for zipfile on raw bytes."""

    def __new__(cls, data: bytes):
        import io
        return io.BytesIO(data)


def _build_facility_matcher(conn: sqlite3.Connection) -> tuple[dict[tuple[str, str], list[tuple[str, str, float, float]]], dict[str, list[str]]]:
    by_state_city: dict[tuple[str, str], list[tuple[str, str, float, float]]] = {}
    for r in conn.execute(
        "SELECT facility_id, name, state_region, city, latitude, longitude FROM facilities WHERE country = 'US'"
    ):
        st = (r["state_region"] or "").strip().upper()
        cty = (r["city"] or "").strip().lower()
        by_state_city.setdefault((st, cty), []).append(
            (r["facility_id"], r["name"].lower(), float(r["latitude"]), float(r["longitude"]))
        )

    cas_by_fac: dict[str, list[str]] = {}
    for r in conn.execute(
        """
        SELECT DISTINCT facility_id, cas_number FROM facility_chemicals
        WHERE activity_role IN ('synthesis_producer', 'on_site_reactant')
        """
    ):
        cas_by_fac.setdefault(r["facility_id"], []).append(r["cas_number"])
    return by_state_city, cas_by_fac


# Generic corporate & industrial stopwords that MUST NOT trigger CSB -> TRI facility links
COMPANY_STOPWORDS: frozenset[str] = frozenset(
    {
        "inc", "llc", "ltd", "corp", "corporation", "company", "co", "lp", "llp", "plc",
        "usa", "us", "u.s", "american", "america", "north", "south", "east", "west",
        "national", "international", "global", "worldwide", "united", "general",
        "industrial", "industries", "chemical", "chemicals", "chem", "products", "product",
        "materials", "material", "energy", "gas", "gases", "oil", "petrochemical",
        "petrochemicals", "petroleum", "refining", "refinery", "manufacturing", "mfg",
        "solutions", "technologies", "technology", "tech", "services", "service",
        "group", "holdings", "partners", "plant", "facility", "works", "operations",
        "terminal", "distribution", "electric", "power", "pacific", "central", "gulf",
        "coast", "specialty", "specialties", "advanced", "performance", "functional",
        "resources", "systems", "enterprises", "supply", "air", "water", "alloy",
        "steel", "metal", "metals", "plastics", "polymers", "polymer", "packaging",
        "processing", "food", "foods", "farms", "and", "the", "of", "for", "new",
    }
)


def _distinctive_company_tokens(name: str) -> list[str]:
    raw_tokens = re.findall(r"[a-z0-9]+", name.lower())
    return [t for t in raw_tokens if len(t) >= 3 and t not in COMPANY_STOPWORDS]


def _normalize_company_phrase(name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
    cleaned = re.sub(r"\b(inc|llc|ltd|corp|corporation|company|co|lp|llp)\b", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _match_facility(
    company: str,
    city: str,
    state_abbr: str | None,
    by_state_city: dict[tuple[str, str], list[tuple[str, str, float, float]]],
) -> tuple[str | None, float | None, float | None]:
    """Match a CSB company/city/state onto an existing EPA TRI facility with zero stopword drift."""
    if not state_abbr or not city:
        return None, None, None
    candidates = by_state_city.get((state_abbr.upper(), city.strip().lower()), [])
    if not candidates:
        return None, None, None

    norm_phrase = _normalize_company_phrase(company)
    if len(norm_phrase) < 3:
        return None, None, None

    # 1. Exact phrase substring match (e.g. "air products", "chemical products", "dow", "valero")
    for fid, fname, lat, lon in candidates:
        norm_fname = _normalize_company_phrase(fname)
        if re.search(rf"\b{re.escape(norm_phrase)}\b", norm_fname):
            return fid, lat, lon

    # 2. Distinctive non-stopword operator token match (whole-word only!)
    distinctive = _distinctive_company_tokens(company)
    if not distinctive:
        # Company name consists ONLY of generic words (e.g. "Air Products", "TS USA", "Chemical Products")
        # and failed exact-phrase match above -> do NOT risk false stopword link!
        return None, None, None

    # Require ALL distinctive tokens (up to first 2) to match as whole words in the candidate TRI name
    required = distinctive[:2]
    for fid, fname, lat, lon in candidates:
        fac_words = set(re.findall(r"[a-z0-9]+", fname.lower()))
        if all(tok in fac_words for tok in required):
            return fid, lat, lon
    return None, None, None


def scrape_csb_investigations_html(
    html_text: str,
    status_label: str,
) -> list[dict[str, Any]]:
    """Extract real CSB investigation titles and links from CSB listing pages."""
    soup = BeautifulSoup(html_text, "lxml")
    items: list[dict[str, Any]] = []
    seen_hrefs: set[str] = set()
    for a in soup.select("a[href]"):
        href = (a.get("href") or "").strip()
        title = a.get_text(" ", strip=True)
        if not href.startswith("/") or len(title) < 12:
            continue
        # Exclude site navigation links
        if any(
            href.startswith(skip)
            for skip in (
                "/about", "/news", "/videos", "/recommendations", "/safety",
                "/investigations", "/members", "/career", "/contact", "/foia",
                "/board", "/business", "/previous-csb", "/cms/", "/assets/",
            )
        ):
            continue
        if href in seen_hrefs:
            continue
        if any(k in title.lower() for k in ("fire", "explosion", "release", "leak", "incident", "refinery", "chemical", "plant", "facility", "fatal", "vapor", "furnace", "toxic")):
            seen_hrefs.add(href)
            items.append(
                {
                    "title": title,
                    "url": f"https://www.csb.gov{href}",
                    "status": status_label,
                }
            )
    return items


def ingest_csb_incidents(
    conn: sqlite3.Connection,
    *,
    xlsx_url: str = CSB_XLSX_URL,
    cache_path: Path = DEFAULT_CSB_CACHE,
    use_cache_if_present: bool = True,
    include_investigations_html: bool = True,
    max_events: int | None = None,
    timeout: float = 45.0,
) -> dict[str, int]:
    """Download and ingest real US CSB accidental chemical release events into `incidents`."""
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    if use_cache_if_present and cache_path.exists() and cache_path.stat().st_size > 10_000:
        raw_xlsx = cache_path.read_bytes()
    else:
        with make_http_client(timeout=timeout) as client:
            resp = get_with_retries(client, xlsx_url)
            resp.raise_for_status()
            raw_xlsx = resp.content
        cache_path.write_bytes(raw_xlsx)

    events = parse_csb_xlsx(raw_xlsx)
    if max_events is not None:
        events = events[:max_events]

    by_state_city, cas_by_fac = _build_facility_matcher(conn)
    now = utc_now_iso()
    inserted = 0
    matched_facilities = 0

    for ev in events:
        fid, lat, lon = _match_facility(ev["company"], ev["city"], ev["state"], by_state_city)
        if fid:
            matched_facilities += 1
            affected_cas = cas_by_fac.get(fid, [])[:10]
        else:
            affected_cas = []

        flags = []
        if ev["fatality"]:
            flags.append("fatality")
        if ev["injury"]:
            flags.append("serious_injury")
        if ev["property_damage"]:
            flags.append("substantial_property_damage")
        flag_desc = ", ".join(flags) if flags else "accidental_chemical_release"

        inc_id = f"CSB-REL-{ev['event_number']}"
        summary = (
            f"US CSB 40 CFR 1604 Accidental Chemical Release #{ev['event_number']}: "
            f"{ev['company']} ({ev['city']}, {ev['state_raw']}) on {ev['incident_date']} — {flag_desc}."
        )
        upsert_incident(
            conn,
            {
                "incident_id": inc_id,
                "facility_id": fid,
                "facility_name": f"{ev['company']} ({ev['city']}, {ev['state'] or ev['state_raw']})",
                "country": "US",
                "state_region": ev["state"],
                "latitude": lat,
                "longitude": lon,
                "incident_date": ev["incident_date"],
                "severity": ev["severity"],
                "status": "reported" if ev["report_label"] in {"—", "-", ""} else "incident_report_filed",
                "affected_cas_list": affected_cas,
                "summary": summary,
                "source_system": "csb",
                "source_record_id": str(ev["event_number"]),
                "source_url": xlsx_url,
                "ingested_at": now,
            },
        )
        inserted += 1

    investigations_added = 0
    if include_investigations_html:
        with make_http_client(timeout=timeout) as client:
            for url, status_lbl in [(CSB_CURRENT_URL, "active_investigation"), (CSB_COMPLETED_URL, "completed_investigation")]:
                try:
                    resp = get_with_retries(client, url)
                    if resp.status_code != 200:
                        continue
                    for idx, item in enumerate(scrape_csb_investigations_html(resp.text, status_lbl)[:20]):
                        slug = re.sub(r"[^a-z0-9]+", "-", item["title"].lower()).strip("-")[:40]
                        inc_id = f"CSB-INV-{status_lbl[:4].upper()}-{slug}"
                        upsert_incident(
                            conn,
                            {
                                "incident_id": inc_id,
                                "facility_id": None,
                                "facility_name": item["title"],
                                "country": "US",
                                "state_region": None,
                                "latitude": None,
                                "longitude": None,
                                "incident_date": now[:10],
                                "severity": "csb_formal_investigation",
                                "status": status_lbl,
                                "affected_cas_list": [],
                                "summary": f"US CSB Formal Investigation ({status_lbl}): {item['title']}",
                                "source_system": "csb",
                                "source_record_id": f"{status_lbl}-{idx}-{slug}",
                                "source_url": item["url"],
                                "ingested_at": now,
                            },
                        )
                        investigations_added += 1
                except (httpx.HTTPError, ValueError) as exc:
                    logger.warning("CSB HTML fetch skipped for %s: %s", url, exc)

    conn.commit()
    return {
        "csb_release_events_ingested": inserted,
        "matched_to_tri_facilities": matched_facilities,
        "csb_investigations_ingested": investigations_added,
    }
