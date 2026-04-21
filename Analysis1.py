#!/usr/bin/env python3
"""Analyze probe/truth JSON files or a merged probe-truth CSV."""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import statistics
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib")

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


EARTH_RADIUS_M = 6_371_000.0
ALLOWED_MOVEMENT_CLASSES = {"stationary", "slow_move"}


def parse_args() -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Analyze probe/truth JSON files or a merged CSV for containment, overlap, and handoff behavior."
    )
    parser.add_argument("--probe", type=Path, help="Path to the probe JSON file.")
    parser.add_argument("--truth", type=Path, help="Path to the truth JSON file.")
    parser.add_argument(
        "--merged-csv",
        type=Path,
        help="Path to merged_probe_truth_by_timestamp.csv.",
    )
    parser.add_argument("--outdir", required=True, type=Path, help="Output directory.")
    parser.add_argument(
        "--pair-max-gap-seconds",
        type=float,
        default=60.0,
        help="Maximum allowed gap between consecutive probes for pair analysis.",
    )
    parser.add_argument(
        "--max-truth-bracket-gap-seconds",
        type=float,
        default=60.0,
        help="Maximum allowed total truth bracket gap for interpolation.",
    )
    return parser.parse_args()


def load_json_records(path: Path) -> List[Dict[str, Any]]:
    """Load records from a JSON array or wrapper object containing a record array."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"Input file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"Failed to parse JSON in {path}: {exc}") from exc

    if isinstance(payload, list):
        records = payload
    elif isinstance(payload, dict):
        preferred_keys = ["samples", "records", "data", "items"]
        records = None
        for key in preferred_keys:
            value = payload.get(key)
            if isinstance(value, list):
                records = value
                break
        if records is None:
            list_keys = [key for key, value in payload.items() if isinstance(value, list)]
            if len(list_keys) == 1:
                records = payload[list_keys[0]]
            else:
                raise ValueError(
                    f"Could not find a single record array in {path}. List-valued keys: {list_keys or 'none'}"
                )
    else:
        raise ValueError(f"Unsupported JSON root in {path}: {type(payload).__name__}")

    normalized: List[Dict[str, Any]] = []
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise ValueError(f"Record {index} in {path} is not a JSON object.")
        normalized.append(record)
    return normalized


def load_csv_records(path: Path) -> List[Dict[str, Any]]:
    """Load rows from a CSV file."""
    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"Input file not found: {path}") from exc


def safe_numeric(value: Any) -> Optional[float]:
    """Convert a scalar value to float if possible."""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_bool(value: Any) -> Optional[bool]:
    """Convert a scalar value to bool if possible."""
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes"}:
            return True
        if lowered in {"false", "0", "no"}:
            return False
    return None


def clean_probe_records(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Filter and normalize probe records per the required rules."""
    cleaned: List[Dict[str, Any]] = []
    for record in records:
        if record.get("geolocationStatus") != "success":
            continue

        row = {
            "recordedAtMillis": safe_numeric(record.get("recordedAtMillis")),
            "cid": safe_numeric(record.get("cid")),
            "estimatedLat": safe_numeric(record.get("estimatedLat")),
            "estimatedLon": safe_numeric(record.get("estimatedLon")),
            "estimatedAccuracyM": safe_numeric(record.get("estimatedAccuracyM")),
            "deltaMs": safe_numeric(record.get("deltaMs")),
        }
        if any(value is None for value in row.values()):
            continue
        if row["estimatedAccuracyM"] <= 0:
            continue

        cleaned.append(
            {
                "recordedAtMillis": int(round(row["recordedAtMillis"])),
                "cid": int(round(row["cid"])),
                "estimatedLat": float(row["estimatedLat"]),
                "estimatedLon": float(row["estimatedLon"]),
                "estimatedAccuracyM": float(row["estimatedAccuracyM"]),
                "deltaMs": float(row["deltaMs"]),
                "geolocationStatus": record.get("geolocationStatus"),
                "moving": record.get("moving"),
                "mcc": record.get("mcc"),
                "mnc": record.get("mnc"),
                "lac": record.get("lac"),
            }
        )

    cleaned.sort(key=lambda row: row["recordedAtMillis"])
    return cleaned


def clean_truth_records(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Filter and normalize truth records per the required rules."""
    cleaned: List[Dict[str, Any]] = []
    for record in records:
        recorded_at = safe_numeric(record.get("recordedAtMillis"))
        lat = safe_numeric(record.get("lat"))
        lon = safe_numeric(record.get("lon"))
        movement_class = record.get("movementClass")
        if recorded_at is None or lat is None or lon is None or movement_class is None:
            continue
        if movement_class not in ALLOWED_MOVEMENT_CLASSES:
            continue

        cleaned.append(
            {
                "recordedAtMillis": int(round(recorded_at)),
                "lat": float(lat),
                "lon": float(lon),
                "movementClass": movement_class,
                "accuracyM": safe_numeric(record.get("accuracyM")),
                "provider": record.get("provider"),
            }
        )

    cleaned.sort(key=lambda row: row["recordedAtMillis"])
    return cleaned


def clean_merged_probe_rows(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Extract probe-like rows from merged CSV records."""
    cleaned: List[Dict[str, Any]] = []
    for record in records:
        row = {
            "recordedAtMillis": safe_numeric(record.get("probe_recordedAtMillis")),
            "cid": safe_numeric(record.get("probe_cid")),
            "estimatedLat": safe_numeric(record.get("probe_estimatedLat")),
            "estimatedLon": safe_numeric(record.get("probe_estimatedLon")),
            "estimatedAccuracyM": safe_numeric(record.get("probe_estimatedAccuracyM")),
            "deltaMs": safe_numeric(record.get("probe_deltaMs")),
        }
        if any(value is None for value in row.values()):
            continue
        if row["estimatedAccuracyM"] <= 0:
            continue

        cleaned.append(
            {
                "recordedAtMillis": int(round(row["recordedAtMillis"])),
                "cid": int(round(row["cid"])),
                "estimatedLat": float(row["estimatedLat"]),
                "estimatedLon": float(row["estimatedLon"]),
                "estimatedAccuracyM": float(row["estimatedAccuracyM"]),
                "deltaMs": float(row["deltaMs"]),
                "geolocationStatus": record.get("probe_geolocationStatus"),
                "moving": parse_bool(record.get("probe_moving")),
                "mcc": safe_numeric(record.get("probe_mcc")),
                "mnc": safe_numeric(record.get("probe_mnc")),
                "lac": safe_numeric(record.get("probe_lac")),
            }
        )

    cleaned.sort(key=lambda row: row["recordedAtMillis"])
    return cleaned


def build_matched_rows_from_merged_csv(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Normalize merged CSV rows into the matched_probe_truth schema."""
    rows: List[Dict[str, Any]] = []
    for record in records:
        probe_time_ms = safe_numeric(record.get("probe_recordedAtMillis"))
        truth_time_ms = safe_numeric(record.get("truth_recordedAtMillis"))
        cid = safe_numeric(record.get("probe_cid"))
        estimated_lat = safe_numeric(record.get("probe_estimatedLat"))
        estimated_lon = safe_numeric(record.get("probe_estimatedLon"))
        estimated_accuracy_m = safe_numeric(record.get("probe_estimatedAccuracyM"))
        truth_lat = safe_numeric(record.get("truth_lat"))
        truth_lon = safe_numeric(record.get("truth_lon"))
        delta_ms = safe_numeric(record.get("probe_deltaMs"))
        if None in (
            probe_time_ms,
            truth_time_ms,
            cid,
            estimated_lat,
            estimated_lon,
            estimated_accuracy_m,
            truth_lat,
            truth_lon,
            delta_ms,
        ):
            continue

        error_m = safe_numeric(record.get("distance_m"))
        if error_m is None:
            error_m = haversine_m(estimated_lat, estimated_lon, truth_lat, truth_lon)
        hit = parse_bool(record.get("within_probe_accuracy"))
        if hit is None:
            hit = error_m <= estimated_accuracy_m

        rows.append(
            {
                "probe_time_ms": int(round(probe_time_ms)),
                "truth_interp_time_ms": int(round(truth_time_ms)),
                "cid": int(round(cid)),
                "enbId": int(round(cid)) >> 8,
                "estimatedLat": float(estimated_lat),
                "estimatedLon": float(estimated_lon),
                "estimatedAccuracyM": float(estimated_accuracy_m),
                "truthLat": float(truth_lat),
                "truthLon": float(truth_lon),
                "error_m": float(error_m),
                "hit": bool(hit),
                "error_radius_ratio": float(error_m) / float(estimated_accuracy_m),
                "deltaMs": float(delta_ms),
                "moving": parse_bool(record.get("probe_moving")),
            }
        )

    rows.sort(key=lambda row: row["probe_time_ms"])
    return rows


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute point-to-point distance in meters with the haversine formula."""
    lat1_rad = math.radians(lat1)
    lon1_rad = math.radians(lon1)
    lat2_rad = math.radians(lat2)
    lon2_rad = math.radians(lon2)
    dlat = lat2_rad - lat1_rad
    dlon = lon2_rad - lon1_rad

    a = (
        math.sin(dlat / 2.0) ** 2
        + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(dlon / 2.0) ** 2
    )
    a = max(0.0, min(1.0, a))
    return EARTH_RADIUS_M * 2.0 * math.asin(math.sqrt(a))


def circle_intersection_area(r1: float, r2: float, d: float) -> float:
    """Compute the intersection area of two circles in square meters."""
    r1 = max(0.0, float(r1))
    r2 = max(0.0, float(r2))
    d = max(0.0, float(d))

    if r1 == 0.0 or r2 == 0.0:
        return 0.0
    if math.isclose(d, 0.0, abs_tol=1e-12) and math.isclose(r1, r2, rel_tol=1e-12, abs_tol=1e-12):
        return math.pi * r1 * r1
    if d >= r1 + r2:
        return 0.0
    if d <= abs(r1 - r2):
        return math.pi * min(r1, r2) ** 2

    cos_arg1 = (d * d + r1 * r1 - r2 * r2) / (2.0 * d * r1)
    cos_arg2 = (d * d + r2 * r2 - r1 * r1) / (2.0 * d * r2)
    cos_arg1 = max(-1.0, min(1.0, cos_arg1))
    cos_arg2 = max(-1.0, min(1.0, cos_arg2))

    part1 = r1 * r1 * math.acos(cos_arg1)
    part2 = r2 * r2 * math.acos(cos_arg2)
    radicand = (-d + r1 + r2) * (d + r1 - r2) * (d - r1 + r2) * (d + r1 + r2)
    part3 = 0.5 * math.sqrt(max(0.0, radicand))
    return max(0.0, part1 + part2 - part3)


def build_truth_interpolator(
    truth_records: List[Dict[str, Any]], max_bracket_gap_ms: float
) -> Callable[[int], Optional[Dict[str, Any]]]:
    """Build a linear interpolator over filtered truth samples."""
    times = np.array([row["recordedAtMillis"] for row in truth_records], dtype=np.int64)
    lats = np.array([row["lat"] for row in truth_records], dtype=np.float64)
    lons = np.array([row["lon"] for row in truth_records], dtype=np.float64)
    classes = [row["movementClass"] for row in truth_records]

    def interpolate(target_time_ms: int) -> Optional[Dict[str, Any]]:
        if len(times) < 2:
            return None
        idx_after = int(np.searchsorted(times, target_time_ms, side="left"))
        if idx_after == 0 or idx_after >= len(times):
            return None

        idx_before = idx_after - 1
        t0 = int(times[idx_before])
        t1 = int(times[idx_after])
        if t0 == t1:
            return None
        if (t1 - t0) > max_bracket_gap_ms:
            return None

        cls0 = classes[idx_before]
        cls1 = classes[idx_after]
        if cls0 not in ALLOWED_MOVEMENT_CLASSES or cls1 not in ALLOWED_MOVEMENT_CLASSES:
            return None

        fraction = (target_time_ms - t0) / (t1 - t0)
        lat = float(lats[idx_before] + fraction * (lats[idx_after] - lats[idx_before]))
        lon = float(lons[idx_before] + fraction * (lons[idx_after] - lons[idx_before]))
        return {
            "truth_interp_time_ms": int(target_time_ms),
            "truthLat": lat,
            "truthLon": lon,
            "truth_before_time_ms": t0,
            "truth_after_time_ms": t1,
        }

    return interpolate


def write_csv(path: Path, rows: List[Dict[str, Any]], fieldnames: List[str]) -> None:
    """Write a list of dict rows to CSV with a stable header."""
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def numeric_values(rows: List[Dict[str, Any]], key: str) -> List[float]:
    """Extract non-null numeric values for one column."""
    values: List[float] = []
    for row in rows:
        value = row.get(key)
        if value is not None:
            values.append(float(value))
    return values


def boolean_rate(rows: List[Dict[str, Any]], key: str) -> Optional[float]:
    """Compute the fraction of truthy values in a row list."""
    if not rows:
        return None
    return sum(1 for row in rows if bool(row.get(key))) / len(rows)


def summarize_numeric(values: List[float]) -> Dict[str, Optional[float]]:
    """Return count, mean, median, std, min, max for numeric values."""
    if not values:
        return {"count": 0, "mean": None, "median": None, "std": None, "min": None, "max": None}

    std_value = statistics.stdev(values) if len(values) > 1 else 0.0
    return {
        "count": len(values),
        "mean": float(statistics.mean(values)),
        "median": float(statistics.median(values)),
        "std": float(std_value),
        "min": float(min(values)),
        "max": float(max(values)),
    }


def format_number(value: Optional[float], digits: int = 3) -> str:
    """Format a numeric value for terminal and markdown output."""
    if value is None:
        return "n/a"
    if math.isnan(value) or math.isinf(value):
        return "n/a"
    return f"{value:.{digits}f}"


def analyze_question_1(
    probe_records: List[Dict[str, Any]], interpolate_truth: Callable[[int], Optional[Dict[str, Any]]]
) -> List[Dict[str, Any]]:
    """Compute single-estimate containment metrics."""
    rows: List[Dict[str, Any]] = []
    for probe in probe_records:
        truth = interpolate_truth(probe["recordedAtMillis"])
        if truth is None:
            continue

        error_m = haversine_m(
            probe["estimatedLat"],
            probe["estimatedLon"],
            truth["truthLat"],
            truth["truthLon"],
        )
        radius_m = probe["estimatedAccuracyM"]
        rows.append(
            {
                "probe_time_ms": probe["recordedAtMillis"],
                "truth_interp_time_ms": truth["truth_interp_time_ms"],
                "cid": probe["cid"],
                "enbId": probe["cid"] >> 8,
                "estimatedLat": probe["estimatedLat"],
                "estimatedLon": probe["estimatedLon"],
                "estimatedAccuracyM": radius_m,
                "truthLat": truth["truthLat"],
                "truthLon": truth["truthLon"],
                "error_m": error_m,
                "hit": error_m <= radius_m,
                "error_radius_ratio": error_m / radius_m,
                "deltaMs": probe["deltaMs"],
                "moving": probe["moving"],
            }
        )
    return rows


def analyze_question_2(
    probe_records: List[Dict[str, Any]],
    interpolate_truth: Callable[[int], Optional[Dict[str, Any]]],
    pair_max_gap_ms: float,
) -> List[Dict[str, Any]]:
    """Analyze consecutive-circle intersection behavior, excluding same-tower pairs."""
    rows: List[Dict[str, Any]] = []
    for idx in range(len(probe_records) - 1):
        probe_a = probe_records[idx]
        probe_b = probe_records[idx + 1]
        pair_gap_ms = probe_b["recordedAtMillis"] - probe_a["recordedAtMillis"]
        if pair_gap_ms < 0 or pair_gap_ms > pair_max_gap_ms:
            continue
        if (probe_a["cid"] >> 8) == (probe_b["cid"] >> 8):
            continue

        t_mid = (probe_a["recordedAtMillis"] + probe_b["recordedAtMillis"]) // 2
        truth = interpolate_truth(t_mid)
        if truth is None:
            continue

        radius_a = probe_a["estimatedAccuracyM"]
        radius_b = probe_b["estimatedAccuracyM"]
        d_ab = haversine_m(
            probe_a["estimatedLat"],
            probe_a["estimatedLon"],
            probe_b["estimatedLat"],
            probe_b["estimatedLon"],
        )
        area_a = math.pi * radius_a * radius_a
        area_b = math.pi * radius_b * radius_b
        intersection_area = circle_intersection_area(radius_a, radius_b, d_ab)
        overlap_exists = intersection_area > 0.0
        smaller_area = min(area_a, area_b)
        area_ratio_to_smaller = intersection_area / smaller_area if smaller_area > 0 else None
        area_shrinkage_vs_smaller = 1.0 - area_ratio_to_smaller if area_ratio_to_smaller is not None else None

        error_a_mid = haversine_m(
            probe_a["estimatedLat"],
            probe_a["estimatedLon"],
            truth["truthLat"],
            truth["truthLon"],
        )
        error_b_mid = haversine_m(
            probe_b["estimatedLat"],
            probe_b["estimatedLon"],
            truth["truthLat"],
            truth["truthLon"],
        )
        hit_a_mid = error_a_mid <= radius_a
        hit_b_mid = error_b_mid <= radius_b

        rows.append(
            {
                "probe_a_time_ms": probe_a["recordedAtMillis"],
                "probe_b_time_ms": probe_b["recordedAtMillis"],
                "pair_gap_ms": pair_gap_ms,
                "cid_a": probe_a["cid"],
                "cid_b": probe_b["cid"],
                "enbId_a": probe_a["cid"] >> 8,
                "enbId_b": probe_b["cid"] >> 8,
                "center_distance_m": d_ab,
                "radius_a_m": radius_a,
                "radius_b_m": radius_b,
                "area_a": area_a,
                "area_b": area_b,
                "intersection_area": intersection_area,
                "overlap_exists": overlap_exists,
                "area_ratio_to_smaller": area_ratio_to_smaller,
                "area_shrinkage_vs_smaller": area_shrinkage_vs_smaller,
                "truth_mid_lat": truth["truthLat"],
                "truth_mid_lon": truth["truthLon"],
                "hit_a_mid": hit_a_mid,
                "hit_b_mid": hit_b_mid,
                "hit_intersection_mid": hit_a_mid and hit_b_mid,
            }
        )
    return rows


def analyze_question_2_from_matched_rows(
    matched_rows: List[Dict[str, Any]],
    pair_max_gap_ms: float,
) -> List[Dict[str, Any]]:
    """Analyze consecutive-circle intersection behavior using matched CSV rows, excluding same-tower pairs."""
    rows: List[Dict[str, Any]] = []
    for idx in range(len(matched_rows) - 1):
        probe_a = matched_rows[idx]
        probe_b = matched_rows[idx + 1]
        pair_gap_ms = probe_b["probe_time_ms"] - probe_a["probe_time_ms"]
        if pair_gap_ms < 0 or pair_gap_ms > pair_max_gap_ms:
            continue
        if probe_a["enbId"] == probe_b["enbId"]:
            continue

        radius_a = probe_a["estimatedAccuracyM"]
        radius_b = probe_b["estimatedAccuracyM"]
        d_ab = haversine_m(
            probe_a["estimatedLat"],
            probe_a["estimatedLon"],
            probe_b["estimatedLat"],
            probe_b["estimatedLon"],
        )
        area_a = math.pi * radius_a * radius_a
        area_b = math.pi * radius_b * radius_b
        intersection_area = circle_intersection_area(radius_a, radius_b, d_ab)
        overlap_exists = intersection_area > 0.0
        smaller_area = min(area_a, area_b)
        area_ratio_to_smaller = intersection_area / smaller_area if smaller_area > 0 else None
        area_shrinkage_vs_smaller = 1.0 - area_ratio_to_smaller if area_ratio_to_smaller is not None else None

        # In merged-CSV mode only one truth point is available per probe, so use the
        # midpoint of adjacent matched truth locations as the pair reference point.
        truth_mid_lat = (probe_a["truthLat"] + probe_b["truthLat"]) / 2.0
        truth_mid_lon = (probe_a["truthLon"] + probe_b["truthLon"]) / 2.0

        error_a_mid = haversine_m(
            probe_a["estimatedLat"],
            probe_a["estimatedLon"],
            truth_mid_lat,
            truth_mid_lon,
        )
        error_b_mid = haversine_m(
            probe_b["estimatedLat"],
            probe_b["estimatedLon"],
            truth_mid_lat,
            truth_mid_lon,
        )
        hit_a_mid = error_a_mid <= radius_a
        hit_b_mid = error_b_mid <= radius_b

        rows.append(
            {
                "probe_a_time_ms": probe_a["probe_time_ms"],
                "probe_b_time_ms": probe_b["probe_time_ms"],
                "pair_gap_ms": pair_gap_ms,
                "cid_a": probe_a["cid"],
                "cid_b": probe_b["cid"],
                "enbId_a": probe_a["enbId"],
                "enbId_b": probe_b["enbId"],
                "center_distance_m": d_ab,
                "radius_a_m": radius_a,
                "radius_b_m": radius_b,
                "area_a": area_a,
                "area_b": area_b,
                "intersection_area": intersection_area,
                "overlap_exists": overlap_exists,
                "area_ratio_to_smaller": area_ratio_to_smaller,
                "area_shrinkage_vs_smaller": area_shrinkage_vs_smaller,
                "truth_mid_lat": truth_mid_lat,
                "truth_mid_lon": truth_mid_lon,
                "hit_a_mid": hit_a_mid,
                "hit_b_mid": hit_b_mid,
                "hit_intersection_mid": hit_a_mid and hit_b_mid,
            }
        )
    return rows


def analyze_question_3(probe_records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Analyze deltaMs behavior around site handoffs using all cleaned probes."""
    rows: List[Dict[str, Any]] = []
    for idx in range(1, len(probe_records)):
        current = probe_records[idx]
        previous = probe_records[idx - 1]
        current_enbid = current["cid"] >> 8
        previous_enbid = previous["cid"] >> 8
        rows.append(
            {
                "probe_time_ms": current["recordedAtMillis"],
                "cid": current["cid"],
                "enbId": current_enbid,
                "prev_cid": previous["cid"],
                "prev_enbId": previous_enbid,
                "handoff_class": "tower_changed" if current_enbid != previous_enbid else "tower_unchanged",
                "deltaMs": current["deltaMs"],
            }
        )
    return rows


def question_1_stats(rows: List[Dict[str, Any]]) -> Dict[str, Optional[float]]:
    """Compute question 1 summary statistics."""
    error_values = numeric_values(rows, "error_m")
    radius_values = numeric_values(rows, "estimatedAccuracyM")
    ratio_values = numeric_values(rows, "error_radius_ratio")
    return {
        "valid_probes": len(rows),
        "hit_rate": boolean_rate(rows, "hit"),
        "mean_error_m": summarize_numeric(error_values)["mean"],
        "median_error_m": summarize_numeric(error_values)["median"],
        "mean_estimated_accuracy_m": summarize_numeric(radius_values)["mean"],
        "median_estimated_accuracy_m": summarize_numeric(radius_values)["median"],
        "mean_error_radius_ratio": summarize_numeric(ratio_values)["mean"],
        "median_error_radius_ratio": summarize_numeric(ratio_values)["median"],
    }


def question_2_stats(rows: List[Dict[str, Any]]) -> Dict[str, Optional[float]]:
    """Compute question 2 summary statistics."""
    overlap_rows = [row for row in rows if row["overlap_exists"]]
    hit_rate_a = boolean_rate(rows, "hit_a_mid")
    hit_rate_b = boolean_rate(rows, "hit_b_mid")
    ratio_values = numeric_values(overlap_rows, "area_ratio_to_smaller")
    shrink_values = numeric_values(overlap_rows, "area_shrinkage_vs_smaller")
    return {
        "valid_pairs": len(rows),
        "overlap_pairs": len(overlap_rows),
        "overlap_fraction": len(overlap_rows) / len(rows) if rows else None,
        "hit_rate_a_mid": hit_rate_a,
        "hit_rate_b_mid": hit_rate_b,
        "avg_single_hit_rate": ((hit_rate_a + hit_rate_b) / 2.0) if hit_rate_a is not None and hit_rate_b is not None else None,
        "intersection_hit_rate_all": boolean_rate(rows, "hit_intersection_mid"),
        "intersection_hit_rate_overlap_only": boolean_rate(overlap_rows, "hit_intersection_mid"),
        "mean_area_ratio_to_smaller": summarize_numeric(ratio_values)["mean"],
        "median_area_ratio_to_smaller": summarize_numeric(ratio_values)["median"],
        "mean_area_shrinkage_vs_smaller": summarize_numeric(shrink_values)["mean"],
        "median_area_shrinkage_vs_smaller": summarize_numeric(shrink_values)["median"],
    }


def question_3_stats(rows: List[Dict[str, Any]]) -> Dict[str, Dict[str, Optional[float]]]:
    """Compute per-class deltaMs summary statistics."""
    stats: Dict[str, Dict[str, Optional[float]]] = {}
    for handoff_class in ["tower_changed", "tower_unchanged"]:
        values = [float(row["deltaMs"]) for row in rows if row["handoff_class"] == handoff_class]
        stats[handoff_class] = summarize_numeric(values)
    return stats


def save_plot_question_1_scatter(rows: List[Dict[str, Any]], output_path: Path) -> None:
    """Save error vs radius scatter plot."""
    fig, ax = plt.subplots(figsize=(8, 6))
    if rows:
        x = np.array(numeric_values(rows, "estimatedAccuracyM"))
        y = np.array(numeric_values(rows, "error_m"))
        ax.scatter(x, y, alpha=0.8, edgecolors="none")
        max_val = max(float(np.max(x)), float(np.max(y)), 1.0)
        ax.plot([0.0, max_val], [0.0, max_val], linestyle="--", color="black", linewidth=1)
        ax.set_xlim(left=0.0)
        ax.set_ylim(bottom=0.0)
    else:
        ax.text(0.5, 0.5, "No matched probes", ha="center", va="center", transform=ax.transAxes)
    ax.set_xlabel("estimatedAccuracyM (m)")
    ax.set_ylabel("error_m (m)")
    ax.set_title("Single-estimate containment")
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)


def save_plot_question_1_hist(rows: List[Dict[str, Any]], output_path: Path) -> None:
    """Save histogram of error-radius ratio."""
    fig, ax = plt.subplots(figsize=(8, 6))
    if rows:
        ratios = np.array(numeric_values(rows, "error_radius_ratio"))
        bins = min(20, max(5, int(math.sqrt(len(ratios)))))
        ax.hist(ratios, bins=bins, color="#4C78A8", alpha=0.85)
        ax.axvline(1.0, linestyle="--", color="black", linewidth=1, label="hit boundary")
        ax.legend()
    else:
        ax.text(0.5, 0.5, "No matched probes", ha="center", va="center", transform=ax.transAxes)
    ax.set_xlabel("error_radius_ratio")
    ax.set_ylabel("Count")
    ax.set_title("Error vs radius ratio")
    ax.grid(True, axis="y", alpha=0.3)
    fig.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)


def save_plot_question_2(rows: List[Dict[str, Any]], output_path: Path) -> None:
    """Save area shrinkage vs intersection hit plot."""
    fig, ax = plt.subplots(figsize=(8, 6))
    if rows:
        x = np.array(
            [
                row["area_shrinkage_vs_smaller"] if row["area_shrinkage_vs_smaller"] is not None else np.nan
                for row in rows
            ]
        )
        y = np.array([1 if row["hit_intersection_mid"] else 0 for row in rows], dtype=float)
        y = y + np.where(y > 0.5, 0.03, -0.03)
        colors = ["#59A14F" if row["overlap_exists"] else "#E15759" for row in rows]
        ax.scatter(x, y, c=colors, alpha=0.8, edgecolors="none")
        ax.set_ylim(-0.15, 1.15)
        ax.set_yticks([0, 1])
        ax.set_yticklabels(["miss", "hit"])
    else:
        ax.text(0.5, 0.5, "No valid consecutive pairs", ha="center", va="center", transform=ax.transAxes)
    ax.set_xlabel("area_shrinkage_vs_smaller")
    ax.set_ylabel("Intersection midpoint coverage")
    ax.set_title("Pair overlap tradeoff")
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)


def save_plot_question_3(rows: List[Dict[str, Any]], output_path: Path) -> None:
    """Save deltaMs scatter plot by handoff class."""
    fig, ax = plt.subplots(figsize=(9, 6))
    if rows:
        color_map = {"tower_changed": "#E15759", "tower_unchanged": "#4C78A8"}
        for handoff_class in ["tower_changed", "tower_unchanged"]:
            class_rows = [row for row in rows if row["handoff_class"] == handoff_class]
            if not class_rows:
                continue
            x = np.array([idx for idx, row in enumerate(rows) if row["handoff_class"] == handoff_class], dtype=float)
            y = np.array([row["deltaMs"] for row in class_rows], dtype=float)
            ax.scatter(x, y, c=color_map[handoff_class], alpha=0.8, edgecolors="none", label=handoff_class)
    else:
        ax.text(0.5, 0.5, "No handoff rows", ha="center", va="center", transform=ax.transAxes)
    ax.set_xlabel("Matched probe sample index")
    ax.set_ylabel("deltaMs")
    ax.set_title("deltaMs by handoff class")
    ax.grid(True, alpha=0.3)
    ax.legend()
    fig.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)


def render_summary_markdown(
    output_path: Path,
    raw_probe_count: int,
    cleaned_probe_count: int,
    raw_truth_count: int,
    filtered_truth_count: int,
    q1_rows: List[Dict[str, Any]],
    q2_rows: List[Dict[str, Any]],
    q3_rows: List[Dict[str, Any]],
) -> None:
    """Write the final markdown summary report."""
    q1 = question_1_stats(q1_rows)
    q2 = question_2_stats(q2_rows)
    q3 = question_3_stats(q3_rows)

    if q1["hit_rate"] is None:
        q1_interpretation = "No probes could be matched to interpolated truth."
    elif q1["hit_rate"] >= 0.8:
        q1_interpretation = "Most estimate circles contain the interpolated truth point."
    elif q1["hit_rate"] >= 0.5:
        q1_interpretation = "Containment is mixed, with substantial hits and misses."
    else:
        q1_interpretation = "Containment is weak in this dataset."

    if q2["valid_pairs"] == 0:
        q2_interpretation = "No consecutive pairs satisfied the timing and interpolation rules."
    else:
        shrink = q2["mean_area_shrinkage_vs_smaller"]
        single = q2["avg_single_hit_rate"]
        inter = q2["intersection_hit_rate_overlap_only"]
        if shrink is None or single is None or inter is None:
            q2_interpretation = "The pair-overlap tradeoff could not be fully evaluated."
        elif shrink >= 0.4 and inter >= single - 0.1:
            q2_interpretation = "The intersection tends to shrink area substantially while retaining most midpoint hits."
        elif shrink >= 0.4 and inter < single - 0.2:
            q2_interpretation = "The intersection shrinks area a lot, but hit rate drops materially relative to a single circle."
        else:
            q2_interpretation = "The area-vs-hit tradeoff looks modest or inconsistent."

    changed_mean = q3["tower_changed"]["mean"]
    unchanged_mean = q3["tower_unchanged"]["mean"]
    if q3["tower_changed"]["count"] == 0 or q3["tower_unchanged"]["count"] == 0:
        q3_interpretation = "Only one handoff class is present after filtering."
    elif changed_mean is not None and unchanged_mean is not None and changed_mean > unchanged_mean:
        q3_interpretation = "deltaMs appears higher when tower_changed happens."
    elif changed_mean is not None and unchanged_mean is not None and changed_mean < unchanged_mean:
        q3_interpretation = "deltaMs appears lower when tower_changed happens."
    else:
        q3_interpretation = "deltaMs appears similar between the two handoff classes."

    lines = [
        "# Probe/Truth Analysis Summary",
        "",
        "## 1. Dataset overview",
        f"- number of raw probes: {raw_probe_count}",
        f"- number of cleaned probes: {cleaned_probe_count}",
        f"- number of raw truth records: {raw_truth_count}",
        f"- number of truth records after stationary/slow_move filtering: {filtered_truth_count}",
        f"- number of probes successfully matched by interpolation: {len(q1_rows)}",
        f"- number of consecutive pairs retained for Question 2: {len(q2_rows)}",
        "",
        "## 2. Question 1 results",
        f"- containment hit rate: {format_number(q1['hit_rate'] * 100 if q1['hit_rate'] is not None else None, 2)}%",
        f"- mean error_m: {format_number(q1['mean_error_m'])}",
        f"- median error_m: {format_number(q1['median_error_m'])}",
        f"- mean estimatedAccuracyM: {format_number(q1['mean_estimated_accuracy_m'])}",
        f"- median estimatedAccuracyM: {format_number(q1['median_estimated_accuracy_m'])}",
        f"- mean error_radius_ratio: {format_number(q1['mean_error_radius_ratio'])}",
        f"- median error_radius_ratio: {format_number(q1['median_error_radius_ratio'])}",
        f"- short interpretation: {q1_interpretation}",
        "",
        "## 3. Question 2 results",
        f"- overlap frequency: {q2['overlap_pairs']} / {q2['valid_pairs']} ({format_number(q2['overlap_fraction'] * 100 if q2['overlap_fraction'] is not None else None, 2)}%)",
        f"- single-circle midpoint hit rate for A: {format_number(q2['hit_rate_a_mid'] * 100 if q2['hit_rate_a_mid'] is not None else None, 2)}%",
        f"- single-circle midpoint hit rate for B: {format_number(q2['hit_rate_b_mid'] * 100 if q2['hit_rate_b_mid'] is not None else None, 2)}%",
        f"- average single-circle midpoint hit rate across both circles: {format_number(q2['avg_single_hit_rate'] * 100 if q2['avg_single_hit_rate'] is not None else None, 2)}%",
        f"- intersection midpoint hit rate across all valid pairs: {format_number(q2['intersection_hit_rate_all'] * 100 if q2['intersection_hit_rate_all'] is not None else None, 2)}%",
        f"- intersection midpoint hit rate restricted to overlap_exists == True: {format_number(q2['intersection_hit_rate_overlap_only'] * 100 if q2['intersection_hit_rate_overlap_only'] is not None else None, 2)}%",
        f"- mean area_ratio_to_smaller for overlap pairs: {format_number(q2['mean_area_ratio_to_smaller'])}",
        f"- median area_ratio_to_smaller for overlap pairs: {format_number(q2['median_area_ratio_to_smaller'])}",
        f"- mean area_shrinkage_vs_smaller for overlap pairs: {format_number(q2['mean_area_shrinkage_vs_smaller'])}",
        f"- median area_shrinkage_vs_smaller for overlap pairs: {format_number(q2['median_area_shrinkage_vs_smaller'])}",
        f"- short interpretation of the tradeoff: {q2_interpretation}",
        "",
        "## 4. Question 3 results",
        f"- counts of tower_changed vs tower_unchanged: {q3['tower_changed']['count']} vs {q3['tower_unchanged']['count']}",
        f"- tower_changed deltaMs stats: count={q3['tower_changed']['count']}, mean={format_number(q3['tower_changed']['mean'])}, median={format_number(q3['tower_changed']['median'])}, std={format_number(q3['tower_changed']['std'])}, min={format_number(q3['tower_changed']['min'])}, max={format_number(q3['tower_changed']['max'])}",
        f"- tower_unchanged deltaMs stats: count={q3['tower_unchanged']['count']}, mean={format_number(q3['tower_unchanged']['mean'])}, median={format_number(q3['tower_unchanged']['median'])}, std={format_number(q3['tower_unchanged']['std'])}, min={format_number(q3['tower_unchanged']['min'])}, max={format_number(q3['tower_unchanged']['max'])}",
        f"- short interpretation: {q3_interpretation}",
        "",
        "## 5. Limitations",
        "- truth is interpolated from mobile fused-location samples, not survey-grade ground truth",
        "- only stationary / slow_move truth segments are analyzed",
        "- consecutive-pair intersection uses midpoint truth, which is a simplifying assumption",
        "- current dataset may be small",
        "",
    ]
    output_path.write_text("\n".join(lines), encoding="utf-8")


def print_terminal_summary(q1_rows: List[Dict[str, Any]], q2_rows: List[Dict[str, Any]], q3_rows: List[Dict[str, Any]], outdir: Path) -> None:
    """Print a concise terminal summary."""
    q1 = question_1_stats(q1_rows)
    q2 = question_2_stats(q2_rows)
    q3 = question_3_stats(q3_rows)
    print("Analysis complete.")
    print(f"Matched probes: {len(q1_rows)}")
    print(
        f"Q1 hit rate: {format_number(q1['hit_rate'] * 100 if q1['hit_rate'] is not None else None, 2)}% | "
        f"mean error: {format_number(q1['mean_error_m'])} m"
    )
    print(
        f"Q2 valid pairs: {q2['valid_pairs']} | "
        f"overlap fraction: {format_number(q2['overlap_fraction'] * 100 if q2['overlap_fraction'] is not None else None, 2)}% | "
        f"intersection hit rate: {format_number(q2['intersection_hit_rate_all'] * 100 if q2['intersection_hit_rate_all'] is not None else None, 2)}%"
    )
    print(
        f"Q3 handoff counts: changed={q3['tower_changed']['count']}, "
        f"unchanged={q3['tower_unchanged']['count']}"
    )
    print(f"Outputs written to: {outdir}")


def main() -> None:
    """Run the full analysis pipeline."""
    args = parse_args()
    outdir = args.outdir
    outdir.mkdir(parents=True, exist_ok=True)
    if args.merged_csv is not None and (args.probe is not None or args.truth is not None):
        raise ValueError("Use either --merged-csv or --probe/--truth, not both.")
    if args.merged_csv is None and (args.probe is None or args.truth is None):
        raise ValueError("Provide --merged-csv, or provide both --probe and --truth.")

    if args.merged_csv is not None:
        merged_records = load_csv_records(args.merged_csv)
        raw_probe_records = merged_records
        raw_truth_records = merged_records
        probe_records = clean_merged_probe_rows(merged_records)
        truth_records = [
            {
                "recordedAtMillis": int(round(row["truth_interp_time_ms"])),
                "lat": row["truthLat"],
                "lon": row["truthLon"],
                "movementClass": "matched",
                "accuracyM": None,
                "provider": "merged_csv",
            }
            for row in build_matched_rows_from_merged_csv(merged_records)
        ]
        matched_rows = build_matched_rows_from_merged_csv(merged_records)
        pair_rows = analyze_question_2_from_matched_rows(
            matched_rows,
            pair_max_gap_ms=args.pair_max_gap_seconds * 1000.0,
        )
        same_site_baseline_rows = []
        handoff_rows = analyze_question_3(probe_records)
    else:
        raw_probe_records = load_json_records(args.probe)
        raw_truth_records = load_json_records(args.truth)
        probe_records = clean_probe_records(raw_probe_records)
        truth_records = clean_truth_records(raw_truth_records)

        interpolate_truth = build_truth_interpolator(
            truth_records,
            max_bracket_gap_ms=args.max_truth_bracket_gap_seconds * 1000.0,
        )

        matched_rows = analyze_question_1(probe_records, interpolate_truth)
        pair_rows = analyze_question_2(
            probe_records,
            interpolate_truth,
            pair_max_gap_ms=args.pair_max_gap_seconds * 1000.0,
        )
        handoff_rows = analyze_question_3(probe_records)

    write_csv(
        outdir / "matched_probe_truth.csv",
        matched_rows,
        [
            "probe_time_ms",
            "truth_interp_time_ms",
            "cid",
            "enbId",
            "estimatedLat",
            "estimatedLon",
            "estimatedAccuracyM",
            "truthLat",
            "truthLon",
            "error_m",
            "hit",
            "error_radius_ratio",
            "deltaMs",
            "moving",
        ],
    )
    write_csv(
        outdir / "consecutive_pairs.csv",
        pair_rows,
        [
            "probe_a_time_ms",
            "probe_b_time_ms",
            "pair_gap_ms",
            "cid_a",
            "cid_b",
            "enbId_a",
            "enbId_b",
            "center_distance_m",
            "radius_a_m",
            "radius_b_m",
            "area_a",
            "area_b",
            "intersection_area",
            "overlap_exists",
            "area_ratio_to_smaller",
            "area_shrinkage_vs_smaller",
            "truth_mid_lat",
            "truth_mid_lon",
            "hit_a_mid",
            "hit_b_mid",
            "hit_intersection_mid",
        ],
    )
    write_csv(
        outdir / "handoff_delta.csv",
        handoff_rows,
        [
            "probe_time_ms",
            "cid",
            "enbId",
            "prev_cid",
            "prev_enbId",
            "handoff_class",
            "deltaMs",
        ],
    )

    save_plot_question_1_scatter(matched_rows, outdir / "fig_coverage_scatter.png")
    save_plot_question_1_hist(matched_rows, outdir / "fig_error_vs_radius_ratio_hist.png")
    save_plot_question_2(pair_rows, outdir / "fig_pair_overlap_area_reduction.png")
    save_plot_question_3(handoff_rows, outdir / "fig_deltaMs_handoff_scatter.png")

    render_summary_markdown(
        outdir / "summary.md",
        raw_probe_count=len(raw_probe_records),
        cleaned_probe_count=len(probe_records),
        raw_truth_count=len(raw_truth_records),
        filtered_truth_count=len(truth_records),
        q1_rows=matched_rows,
        q2_rows=pair_rows,
        q3_rows=handoff_rows,
    )

    print_terminal_summary(matched_rows, pair_rows, handoff_rows, outdir)


if __name__ == "__main__":
    main()
