"""Compatibility alias re-exporting NASA FIRMS NOAA-20/NOAA-21 VIIRS thermal ingester."""

from .viirs import (
    DEFAULT_CACHE_DIR,
    DEFAULT_SNAPSHOT_DIR,
    VIIRS_FEEDS,
    ViirsDetection,
    determine_baseline_status,
    haversine_km,
    ingest_viirs_thermal_heartbeats,
    parse_viirs_csv,
)

__all__ = [
    "DEFAULT_CACHE_DIR",
    "DEFAULT_SNAPSHOT_DIR",
    "VIIRS_FEEDS",
    "ViirsDetection",
    "determine_baseline_status",
    "haversine_km",
    "ingest_viirs_thermal_heartbeats",
    "parse_viirs_csv",
]
