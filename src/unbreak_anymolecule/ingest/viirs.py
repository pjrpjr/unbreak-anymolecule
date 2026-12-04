"""Live NASA FIRMS / NOAA VIIRS orbital thermal heartbeat ingester.

Ingests real open-access NASA FIRMS NRT VIIRS active-fire/thermal-anomaly CSVs
(Suomi-NPP, NOAA-20 / J1, NOAA-21 / J2) without fabrication, spatially matches
detections within 2.5 km of monitored chemical complexes using exact Haversine
distance, and enforces strict baseline logic so non-thermal facilities and
cloud/swath gaps never trigger false `thermally_dark` alarms.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from unbreak_anymolecule.db import upsert_thermal_observation, utc_now_iso
from unbreak_anymolecule.ingest.http_client import download_file_streaming

# Public no-key NASA FIRMS NRT VIIRS Global CSV endpoints
# Note: Suomi-NPP C2 NRT CSVs became stale/empty on 2026-11-12; default to NOAA-20 (J1) + NOAA-21 (J2).
VIIRS_FEEDS: dict[str, dict[str, str]] = {
    "SUOMI-NPP": {
        "24h": "https://firms.modaps.eosdis.nasa.gov/data/active_fire/suomi-npp-viirs-c2/csv/SUOMI_VIIRS_C2_Global_24h.csv",
        "7d": "https://firms.modaps.eosdis.nasa.gov/data/active_fire/suomi-npp-viirs-c2/csv/SUOMI_VIIRS_C2_Global_7d.csv",
    },
    "NOAA-20": {
        "24h": "https://firms.modaps.eosdis.nasa.gov/data/active_fire/noaa-20-viirs-c2/csv/J1_VIIRS_C2_Global_24h.csv",
        "7d": "https://firms.modaps.eosdis.nasa.gov/data/active_fire/noaa-20-viirs-c2/csv/J1_VIIRS_C2_Global_7d.csv",
    },
    "NOAA-21": {
        "24h": "https://firms.modaps.eosdis.nasa.gov/data/active_fire/noaa-21-viirs-c2/csv/J2_VIIRS_C2_Global_24h.csv",
        "7d": "https://firms.modaps.eosdis.nasa.gov/data/active_fire/noaa-21-viirs-c2/csv/J2_VIIRS_C2_Global_7d.csv",
    },
}

DEFAULT_CACHE_DIR = Path(__file__).resolve().parents[3] / "data" / "raw_cache" / "firms"
DEFAULT_SNAPSHOT_DIR = Path(__file__).resolve().parents[3] / "data" / "viirs_snapshots"


@dataclass(frozen=True)
class ViirsDetection:
    latitude: float
    longitude: float
    bright_ti4: float
    frp: float
    acq_date: str
    acq_time: str
    satellite: str
    confidence: str
    daynight: str


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in kilometers between two WGS84 coordinates."""
    r = 6371.0088
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def parse_viirs_csv(raw_bytes: bytes, satellite_label: str) -> list[ViirsDetection]:
    """Parse NASA FIRMS VIIRS CSV bytes into structured detections."""
    text = raw_bytes.decode("utf-8", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    detections: list[ViirsDetection] = []
    for row in reader:
        try:
            lat = float(row["latitude"])
            lon = float(row["longitude"])
            bright = float(row.get("bright_ti4") or 0.0)
            frp = float(row.get("frp") or 0.0)
            acq_date = (row.get("acq_date") or "").strip()
            if not acq_date:
                continue
            detections.append(
                ViirsDetection(
                    latitude=lat,
                    longitude=lon,
                    bright_ti4=bright,
                    frp=frp,
                    acq_date=acq_date,
                    acq_time=(row.get("acq_time") or "").strip(),
                    satellite=satellite_label,
                    confidence=(row.get("confidence") or "").strip(),
                    daynight=(row.get("daynight") or "").strip(),
                )
            )
        except (KeyError, ValueError):
            continue
    return detections


def determine_baseline_status(
    *,
    thermal_signature_expected: bool,
    detections_count: int,
    prior_days_observed: int,
    prior_active_days: int,
    consecutive_zero_days: int,
) -> str:
    """Classify VIIRS thermal status without false `thermally_dark` alarms.

    Rules:
    - Non-thermal facilities (cleanrooms, ambient batch units, warehouses, fabs) are
      tagged `non_thermal_facility` when zero detections occur — never `thermally_dark`.
    - High-temperature thermal facilities need >= 7 distinct historical observation days
      with >= 50% historical active detection rate AND >= 3 consecutive zero days before
      escalating to `thermally_dark`. Otherwise zero detections are `baseline_building`
      or `low_thermal`.
    """
    if detections_count > 0:
        return "active_thermal"
    if not thermal_signature_expected:
        return "non_thermal_facility"
    if prior_days_observed < 7:
        return "baseline_building"
    active_ratio = prior_active_days / max(1, prior_days_observed)
    if active_ratio >= 0.5 and consecutive_zero_days >= 3:
        return "thermally_dark"
    if active_ratio >= 0.3:
        return "low_thermal"
    return "baseline_building"


def ingest_viirs_thermal_heartbeats(
    conn: sqlite3.Connection,
    *,
    window: str = "7d",
    satellites: tuple[str, ...] = ("NOAA-20", "NOAA-21"),
    match_radius_km: float = 2.5,
    chokepoint_only: bool = True,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    snapshot_dir: Path = DEFAULT_SNAPSHOT_DIR,
    use_cache_if_present: bool = False,
    timeout: float = 90.0,
) -> dict[str, Any]:
    """Download real NASA FIRMS VIIRS CSVs, spatially cross-link to monitored facilities,
    persist `thermal_observations`, and emit a deterministic Rekor-ready snapshot JSON.
    """
    cache_dir.mkdir(parents=True, exist_ok=True)
    snapshot_dir.mkdir(parents=True, exist_ok=True)

    where_sql = "WHERE is_chokepoint_monitored = 1" if chokepoint_only else ""
    fac_rows = conn.execute(
        f"SELECT facility_id, name, country, latitude, longitude, thermal_signature_expected FROM facilities {where_sql}"
    ).fetchall()
    if not fac_rows:
        return {"facilities_evaluated": 0, "observations_written": 0, "snapshot_path": None}

    # Build 0.1-degree spatial grid index (~11 km cells) over monitored facilities
    cell_size = 0.1
    grid: dict[tuple[int, int], list[sqlite3.Row]] = defaultdict(list)
    for f in fac_rows:
        gx = math.floor(float(f["latitude"]) / cell_size)
        gy = math.floor(float(f["longitude"]) / cell_size)
        grid[(gx, gy)].append(f)

    # Fetch live VIIRS CSVs and match detections
    # Key: (facility_id, acq_date, satellite) -> list[(ViirsDetection, dist_km)]
    matched: dict[tuple[str, str, str], list[tuple[ViirsDetection, float]]] = defaultdict(list)
    feed_hashes: dict[str, str] = {}
    feed_urls: dict[str, str] = {}
    all_dates_seen: set[str] = set()
    total_raw_detections = 0

    for sat in satellites:
        url = VIIRS_FEEDS[sat][window]
        feed_urls[sat] = url
        cache_file = cache_dir / f"{sat}_{window}.csv"
        if not (use_cache_if_present and cache_file.exists() and cache_file.stat().st_size > 120):
            download_file_streaming(url, cache_file, timeout=timeout)
        raw_bytes = cache_file.read_bytes()

        feed_hashes[sat] = hashlib.sha256(raw_bytes).hexdigest()
        dets = parse_viirs_csv(raw_bytes, sat)
        total_raw_detections += len(dets)

        for d in dets:
            all_dates_seen.add(d.acq_date)
            gx = math.floor(d.latitude / cell_size)
            gy = math.floor(d.longitude / cell_size)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    bucket = grid.get((gx + dx, gy + dy))
                    if not bucket:
                        continue
                    for f in bucket:
                        dist = haversine_km(
                            d.latitude, d.longitude, float(f["latitude"]), float(f["longitude"])
                        )
                        if dist <= match_radius_km:
                            matched[(f["facility_id"], d.acq_date, sat)].append((d, dist))

    if not all_dates_seen:
        latest_date = utc_now_iso()[:10]
        dates_sorted = [latest_date]
    else:
        dates_sorted = sorted(all_dates_seen)
        latest_date = dates_sorted[-1]

    # Query existing baseline stats per facility before inserting new observations
    prior_stats: dict[str, tuple[int, int]] = {}
    for row in conn.execute(
        """
        SELECT facility_id,
               COUNT(DISTINCT observed_date) AS days_obs,
               COUNT(DISTINCT CASE WHEN detections_count > 0 THEN observed_date END) AS active_days
        FROM thermal_observations
        GROUP BY facility_id
        """
    ):
        prior_stats[row["facility_id"]] = (int(row["days_obs"]), int(row["active_days"]))

    observations_written = 0
    active_facility_ids: set[str] = set()
    snapshot_facilities: list[dict[str, Any]] = []
    combined_hash = hashlib.sha256(
        "|".join(f"{k}:{v}" for k, v in sorted(feed_hashes.items())).encode("utf-8")
    ).hexdigest()

    for f in fac_rows:
        fid = f["facility_id"]
        therm_expected = bool(f["thermal_signature_expected"])
        prior_days, prior_active = prior_stats.get(fid, (0, 0))

        # Aggregate across all satellites per facility for latest_date (and per-day for 7d window)
        fac_window_dets: list[tuple[ViirsDetection, float]] = []
        fac_active_dates: set[str] = set()
        for dt in dates_sorted:
            day_hits: list[tuple[ViirsDetection, float]] = []
            for sat in satellites:
                hits = matched.get((fid, dt, sat), [])
                if hits:
                    day_hits.extend(hits)
                    fac_window_dets.extend(hits)
                    fac_active_dates.add(dt)
            # Gen-2 F-06 Guard 1: Non-thermal sites (cleanrooms, cryogenic ASUs, ambient batch units)
            # NEVER get labeled `active_thermal` from neighboring blast-furnace/cracker flare bleed!
            if day_hits and therm_expected and dt != latest_date:
                sats_hit = sorted({h[0].satellite for h in day_hits})
                sat_label = "+".join(sats_hit)
                obs_id = f"VIIRS-{fid}-{dt}"
                max_frp = round(max(h[0].frp for h in day_hits), 3)
                mean_ti4 = round(sum(h[0].bright_ti4 for h in day_hits) / len(day_hits), 2)
                min_dist = round(min(h[1] for h in day_hits), 3)
                upsert_thermal_observation(
                    conn,
                    {
                        "obs_id": obs_id,
                        "facility_id": fid,
                        "observed_date": dt,
                        "satellite": sat_label,
                        "detections_count": len(day_hits),
                        "max_frp_mw": max_frp,
                        "mean_bright_ti4_k": mean_ti4,
                        "min_distance_km": min_dist,
                        "baseline_status": "active_thermal",
                        "raw_hash": combined_hash,
                        "source_system": "nasa_firms_viirs",
                        "source_record_id": obs_id,
                        "source_url": feed_urls[sats_hit[0]],
                        "ingested_at": utc_now_iso(),
                    },
                )
                observations_written += 1

        # Always write a single-day observation for `latest_date` (ZERO 7d cumulative overwrite!)
        latest_hits = [
            h
            for sat in satellites
            for h in matched.get((fid, latest_date, sat), [])
        ]

        if not therm_expected:
            # Ambient/cleanroom/ASU site: strictly non_thermal_facility (record off-site bleed only in snapshot!)
            status = "non_thermal_facility"
            daily_det_count = 0
            sats_used = "+".join(satellites)
            max_frp = None
            mean_ti4 = None
            min_dist = None
            corridor_bleed_hits = len(fac_window_dets)
        else:
            corridor_bleed_hits = 0
            # Count consecutive zero days ending at latest_date within this window
            consec_zeros = 0
            for dt in reversed(dates_sorted):
                if dt in fac_active_dates:
                    break
                consec_zeros += 1

            total_window_days = max(prior_days, len(dates_sorted))
            total_active_days = max(prior_active, len(fac_active_dates))

            # Status reflects recent 7d liveness (preventing single cloudy-day false alarms),
            # while detections_count strictly reflects ONLY `latest_date`'s single-day detections!
            if latest_hits:
                status = "active_thermal"
            elif fac_window_dets:
                status = "active_thermal" if consec_zeros <= 2 else "low_thermal"
            else:
                status = determine_baseline_status(
                    thermal_signature_expected=True,
                    detections_count=0,
                    prior_days_observed=total_window_days,
                    prior_active_days=total_active_days,
                    consecutive_zero_days=consec_zeros,
                )

            if fac_window_dets:
                active_facility_ids.add(fid)

            # Gen-2 F-06 Guard 2: Store ONLY single-day `len(latest_hits)` on `latest_date`!
            daily_det_count = len(latest_hits)
            sats_used = (
                "+".join(sorted({h[0].satellite for h in latest_hits}))
                if latest_hits
                else "+".join(satellites)
            )
            max_frp = round(max(h[0].frp for h in latest_hits), 3) if latest_hits else None
            mean_ti4 = (
                round(sum(h[0].bright_ti4 for h in latest_hits) / len(latest_hits), 2)
                if latest_hits
                else None
            )
            min_dist = round(min(h[1] for h in latest_hits), 3) if latest_hits else None

        obs_id = f"VIIRS-{fid}-{latest_date}"
        upsert_thermal_observation(
            conn,
            {
                "obs_id": obs_id,
                "facility_id": fid,
                "observed_date": latest_date,
                "satellite": sats_used,
                "detections_count": daily_det_count,
                "max_frp_mw": max_frp,
                "mean_bright_ti4_k": mean_ti4,
                "min_distance_km": min_dist,
                "baseline_status": status,
                "raw_hash": combined_hash,
                "source_system": "nasa_firms_viirs",
                "source_record_id": obs_id,
                "source_url": feed_urls[satellites[0]],
                "ingested_at": utc_now_iso(),
            },
        )
        observations_written += 1

        snapshot_facilities.append(
            {
                "facility_id": fid,
                "name": f["name"],
                "country": f["country"],
                "latitude": float(f["latitude"]),
                "longitude": float(f["longitude"]),
                "thermal_signature_expected": therm_expected,
                "latest_day_detections": daily_det_count,
                "window_detections": len(fac_window_dets) if therm_expected else 0,
                "nearby_corridor_flare_bleed_hits": corridor_bleed_hits,
                "active_days_in_window": len(fac_active_dates) if therm_expected else 0,
                "max_frp_mw": max_frp,
                "mean_bright_ti4_k": mean_ti4,
                "min_distance_km": min_dist,
                "baseline_status": status,
            }
        )

    conn.commit()

    snapshot_payload = {
        "schema_version": "1.0",
        "generated_at_utc": utc_now_iso(),
        "observed_date": latest_date,
        "window": window,
        "match_radius_km": match_radius_km,
        "satellites": list(satellites),
        "feed_urls": feed_urls,
        "feed_sha256": feed_hashes,
        "combined_feed_sha256": combined_hash,
        "total_raw_global_detections_parsed": total_raw_detections,
        "facilities_monitored": len(fac_rows),
        "facilities_with_active_thermal_hits": len(active_facility_ids),
        "facilities": sorted(snapshot_facilities, key=lambda x: x["facility_id"]),
    }
    snapshot_path = snapshot_dir / f"viirs_heartbeat_{latest_date}_{window}.json"
    snapshot_path.write_text(
        json.dumps(snapshot_payload, indent=2, sort_keys=True), encoding="utf-8"
    )

    return {
        "observed_date": latest_date,
        "total_raw_detections": total_raw_detections,
        "facilities_evaluated": len(fac_rows),
        "facilities_with_thermal_hits": len(active_facility_ids),
        "observations_written": observations_written,
        "snapshot_path": str(snapshot_path),
        "combined_feed_sha256": combined_hash,
    }
