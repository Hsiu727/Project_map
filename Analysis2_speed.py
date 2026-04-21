#!/usr/bin/env python3
"""Movement-focused analysis for probe/truth JSON files."""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import statistics
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib")

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


EARTH_RADIUS_M = 6_371_000.0
TARGET_MOVEMENT_CLASSES = ["stationary", "slow_move", "medium_move"]


def parse_args() -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Analyze probe/truth data by truth movement class and speed."
    )
    parser.add_argument("--probe", type=Path, help="Path to the probe JSON file.")
    parser.add_argument("--truth", type=Path, help="Path to the truth JSON file.")
    parser.add_argument(
        "--merged-csv",
        type=Path,
        help="Path to merged_probe_truth_by_timestamp.csv style input.",
    )
    parser.add_argument("--outdir", required=True, type=Path, help="Output directory.")
    parser.add_argument(
        "--max-truth-bracket-gap-seconds",
        type=float,
        default=5.0,
        help="Maximum allowed total truth bracket gap for interpolation.",
    )
    args = parser.parse_args()
    if args.merged_csv is None and (args.probe is None or args.truth is None):
        parser.error("Provide either --merged-csv, or both --probe and --truth.")
    if args.merged_csv is not None and (args.probe is not None or args.truth is not None):
        parser.error("Use either --merged-csv or --probe/--truth, not both.")
    return args


def load_json_records(path: Path) -> List[Dict[str, Any]]:
    """Load records from a JSON array or a wrapper object with one array field."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"Input file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"Failed to parse JSON in {path}: {exc}") from exc

    if isinstance(payload, list):
        records = payload
    elif isinstance(payload, dict):
        records = None
        for key in ["samples", "records", "data", "items"]:
            if isinstance(payload.get(key), list):
                records = payload[key]
                break
        if records is None:
            list_keys = [key for key, value in payload.items() if isinstance(value, list)]
            if len(list_keys) == 1:
                records = payload[list_keys[0]]
            else:
                raise ValueError(f"Could not locate a records array in {path}.")
    else:
        raise ValueError(f"Unsupported JSON root in {path}: {type(payload).__name__}")

    normalized: List[Dict[str, Any]] = []
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise ValueError(f"Record {index} in {path} is not an object.")
        normalized.append(record)
    return normalized


def safe_numeric(value: Any) -> Optional[float]:
    """Convert a scalar to float when possible."""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def clean_probe_records(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Keep only valid probe rows required for analysis."""
    cleaned: List[Dict[str, Any]] = []
    for record in records:
        if record.get("geolocationStatus") != "success":
            continue
        values = {
            "recordedAtMillis": safe_numeric(record.get("recordedAtMillis")),
            "cid": safe_numeric(record.get("cid")),
            "estimatedLat": safe_numeric(record.get("estimatedLat")),
            "estimatedLon": safe_numeric(record.get("estimatedLon")),
            "estimatedAccuracyM": safe_numeric(record.get("estimatedAccuracyM")),
            "deltaMs": safe_numeric(record.get("deltaMs")),
        }
        if any(value is None for value in values.values()):
            continue
        if values["estimatedAccuracyM"] <= 0:
            continue

        cleaned.append(
            {
                "recordedAtMillis": int(round(values["recordedAtMillis"])),
                "cid": int(round(values["cid"])),
                "estimatedLat": float(values["estimatedLat"]),
                "estimatedLon": float(values["estimatedLon"]),
                "estimatedAccuracyM": float(values["estimatedAccuracyM"]),
                "deltaMs": float(values["deltaMs"]),
                "moving": record.get("moving"),
            }
        )

    cleaned.sort(key=lambda row: row["recordedAtMillis"])
    return cleaned


def clean_truth_records(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Normalize truth rows and retain movement/speed information."""
    cleaned: List[Dict[str, Any]] = []
    for record in records:
        recorded_at = safe_numeric(record.get("recordedAtMillis"))
        lat = safe_numeric(record.get("lat"))
        lon = safe_numeric(record.get("lon"))
        movement_class = record.get("movementClass")
        if recorded_at is None or lat is None or lon is None or movement_class is None:
            continue

        cleaned.append(
            {
                "recordedAtMillis": int(round(recorded_at)),
                "lat": float(lat),
                "lon": float(lon),
                "movementClass": str(movement_class),
                "speedMps": safe_numeric(record.get("speedMps")),
                "accuracyM": safe_numeric(record.get("accuracyM")),
                "provider": record.get("provider"),
            }
        )

    cleaned.sort(key=lambda row: row["recordedAtMillis"])
    return cleaned


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return haversine distance in meters."""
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


def build_truth_interpolator(
    truth_records: List[Dict[str, Any]], max_bracket_gap_ms: float
) -> Callable[[int], Optional[Dict[str, Any]]]:
    """Build a linear interpolator for truth lat/lon/speed and a nearest movement label."""
    times = np.array([row["recordedAtMillis"] for row in truth_records], dtype=np.int64)
    lats = np.array([row["lat"] for row in truth_records], dtype=np.float64)
    lons = np.array([row["lon"] for row in truth_records], dtype=np.float64)
    speeds = [row["speedMps"] for row in truth_records]
    movement_classes = [row["movementClass"] for row in truth_records]

    def interpolate_speed(index_before: int, index_after: int, fraction: float) -> Optional[float]:
        speed_before = speeds[index_before]
        speed_after = speeds[index_after]
        if speed_before is not None and speed_after is not None:
            return float(speed_before + fraction * (speed_after - speed_before))
        if speed_before is not None:
            return float(speed_before)
        if speed_after is not None:
            return float(speed_after)
        return None

    def interpolate(target_time_ms: int) -> Optional[Dict[str, Any]]:
        if len(times) < 2:
            return None

        idx_after = int(np.searchsorted(times, target_time_ms, side="left"))
        if idx_after == 0 or idx_after >= len(times):
            return None

        idx_before = idx_after - 1
        t0 = int(times[idx_before])
        t1 = int(times[idx_after])
        if t0 == t1 or (t1 - t0) > max_bracket_gap_ms:
            return None

        fraction = (target_time_ms - t0) / (t1 - t0)
        lat = float(lats[idx_before] + fraction * (lats[idx_after] - lats[idx_before]))
        lon = float(lons[idx_before] + fraction * (lons[idx_after] - lons[idx_before]))
        speed_mps = interpolate_speed(idx_before, idx_after, fraction)

        if abs(target_time_ms - t0) <= abs(t1 - target_time_ms):
            movement_class = movement_classes[idx_before]
        else:
            movement_class = movement_classes[idx_after]

        return {
            "truth_interp_time_ms": int(target_time_ms),
            "truthLat": lat,
            "truthLon": lon,
            "truthSpeedMps": speed_mps,
            "truthMovementClass": movement_class,
            "truth_before_time_ms": t0,
            "truth_after_time_ms": t1,
        }

    return interpolate


def write_csv(path: Path, rows: List[Dict[str, Any]], fieldnames: List[str]) -> None:
    """Write rows to CSV."""
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def load_merged_csv_rows(path: Path) -> List[Dict[str, Any]]:
    """Load merged probe/truth rows from CSV."""
    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"Input CSV not found: {path}") from exc
    if not rows:
        return []
    required = [
        "probe_recordedAtMillis",
        "probe_cid",
        "probe_deltaMs",
        "probe_estimatedAccuracyM",
        "probe_estimatedLat",
        "probe_estimatedLon",
        "probe_geolocationStatus",
        "truth_recordedAtMillis",
        "truth_lat",
        "truth_lon",
        "truth_movementClass",
        "truth_speedMps",
    ]
    missing = [name for name in required if name not in rows[0]]
    if missing:
        raise ValueError(f"Merged CSV is missing required columns: {missing}")
    return rows


def clean_merged_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Keep valid merged rows and normalize field names to the analysis schema."""
    cleaned: List[Dict[str, Any]] = []
    for row in rows:
        if row.get("probe_geolocationStatus") != "success":
            continue
        movement_class = row.get("truth_movementClass")
        if movement_class not in TARGET_MOVEMENT_CLASSES:
            continue

        probe_time = safe_numeric(row.get("probe_recordedAtMillis"))
        cid = safe_numeric(row.get("probe_cid"))
        delta_ms = safe_numeric(row.get("probe_deltaMs"))
        radius_m = safe_numeric(row.get("probe_estimatedAccuracyM"))
        est_lat = safe_numeric(row.get("probe_estimatedLat"))
        est_lon = safe_numeric(row.get("probe_estimatedLon"))
        truth_time = safe_numeric(row.get("truth_recordedAtMillis"))
        truth_lat = safe_numeric(row.get("truth_lat"))
        truth_lon = safe_numeric(row.get("truth_lon"))
        truth_speed = safe_numeric(row.get("truth_speedMps"))

        needed = [probe_time, cid, delta_ms, radius_m, est_lat, est_lon, truth_time, truth_lat, truth_lon]
        if any(value is None for value in needed):
            continue
        if radius_m <= 0:
            continue

        error_m = haversine_m(float(est_lat), float(est_lon), float(truth_lat), float(truth_lon))
        cleaned.append(
            {
                "probe_time_ms": int(round(probe_time)),
                "cid": int(round(cid)),
                "enbId": int(round(cid)) >> 8,
                "estimatedLat": float(est_lat),
                "estimatedLon": float(est_lon),
                "estimatedAccuracyM": float(radius_m),
                "deltaMs": float(delta_ms),
                "moving": row.get("probe_moving"),
                "truth_interp_time_ms": int(round(truth_time)),
                "truthLat": float(truth_lat),
                "truthLon": float(truth_lon),
                "truthMovementClass": movement_class,
                "truthSpeedMps": truth_speed,
                "error_m": error_m,
                "hit": error_m <= float(radius_m),
                "error_radius_ratio": error_m / float(radius_m),
            }
        )

    cleaned.sort(key=lambda row: row["probe_time_ms"])
    return cleaned


def numeric_values(rows: List[Dict[str, Any]], key: str) -> List[float]:
    """Extract numeric values from rows."""
    values: List[float] = []
    for row in rows:
        value = row.get(key)
        if value is not None:
            values.append(float(value))
    return values


def summarize_numeric(values: List[float]) -> Dict[str, Optional[float]]:
    """Summarize numeric values."""
    if not values:
        return {"count": 0, "mean": None, "median": None, "std": None, "min": None, "max": None}
    return {
        "count": len(values),
        "mean": float(statistics.mean(values)),
        "median": float(statistics.median(values)),
        "std": float(statistics.stdev(values)) if len(values) > 1 else 0.0,
        "min": float(min(values)),
        "max": float(max(values)),
    }


def format_number(value: Optional[float], digits: int = 3) -> str:
    """Format a numeric value."""
    if value is None:
        return "n/a"
    if math.isnan(value) or math.isinf(value):
        return "n/a"
    return f"{value:.{digits}f}"


def analyze_question_1_by_movement(
    probe_records: List[Dict[str, Any]], truth_at: Callable[[int], Optional[Dict[str, Any]]]
) -> List[Dict[str, Any]]:
    """Re-run original question 1 metrics and attach interpolated truth movement/speed."""
    rows: List[Dict[str, Any]] = []
    for probe in probe_records:
        truth = truth_at(probe["recordedAtMillis"])
        if truth is None:
            continue
        if truth["truthMovementClass"] not in TARGET_MOVEMENT_CLASSES:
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
                "cid": probe["cid"],
                "enbId": probe["cid"] >> 8,
                "estimatedLat": probe["estimatedLat"],
                "estimatedLon": probe["estimatedLon"],
                "estimatedAccuracyM": radius_m,
                "deltaMs": probe["deltaMs"],
                "moving": probe["moving"],
                "truth_interp_time_ms": truth["truth_interp_time_ms"],
                "truthLat": truth["truthLat"],
                "truthLon": truth["truthLon"],
                "truthMovementClass": truth["truthMovementClass"],
                "truthSpeedMps": truth["truthSpeedMps"],
                "error_m": error_m,
                "hit": error_m <= radius_m,
                "error_radius_ratio": error_m / radius_m,
            }
        )
    return rows


def build_q1_metrics_by_movement(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Aggregate Q1 metrics by truth movement class."""
    metrics: List[Dict[str, Any]] = []
    for movement_class in TARGET_MOVEMENT_CLASSES:
        subset = [row for row in rows if row["truthMovementClass"] == movement_class]
        hit_rate = (sum(1 for row in subset if row["hit"]) / len(subset)) if subset else None
        error_stats = summarize_numeric(numeric_values(subset, "error_m"))
        radius_stats = summarize_numeric(numeric_values(subset, "estimatedAccuracyM"))
        ratio_stats = summarize_numeric(numeric_values(subset, "error_radius_ratio"))
        delta_stats = summarize_numeric(numeric_values(subset, "deltaMs"))
        speed_stats = summarize_numeric(numeric_values(subset, "truthSpeedMps"))

        metrics.append(
            {
                "truthMovementClass": movement_class,
                "count": len(subset),
                "hit_rate": hit_rate,
                "mean_error_m": error_stats["mean"],
                "median_error_m": error_stats["median"],
                "mean_estimatedAccuracyM": radius_stats["mean"],
                "median_estimatedAccuracyM": radius_stats["median"],
                "mean_error_radius_ratio": ratio_stats["mean"],
                "median_error_radius_ratio": ratio_stats["median"],
                "mean_deltaMs": delta_stats["mean"],
                "median_deltaMs": delta_stats["median"],
                "mean_truthSpeedMps": speed_stats["mean"],
                "median_truthSpeedMps": speed_stats["median"],
            }
        )

    overall_hit = (sum(1 for row in rows if row["hit"]) / len(rows)) if rows else None
    overall_error = summarize_numeric(numeric_values(rows, "error_m"))
    overall_radius = summarize_numeric(numeric_values(rows, "estimatedAccuracyM"))
    overall_ratio = summarize_numeric(numeric_values(rows, "error_radius_ratio"))
    overall_delta = summarize_numeric(numeric_values(rows, "deltaMs"))
    overall_speed = summarize_numeric(numeric_values(rows, "truthSpeedMps"))
    metrics.append(
        {
            "truthMovementClass": "overall_target_classes",
            "count": len(rows),
            "hit_rate": overall_hit,
            "mean_error_m": overall_error["mean"],
            "median_error_m": overall_error["median"],
            "mean_estimatedAccuracyM": overall_radius["mean"],
            "median_estimatedAccuracyM": overall_radius["median"],
            "mean_error_radius_ratio": overall_ratio["mean"],
            "median_error_radius_ratio": overall_ratio["median"],
            "mean_deltaMs": overall_delta["mean"],
            "median_deltaMs": overall_delta["median"],
            "mean_truthSpeedMps": overall_speed["mean"],
            "median_truthSpeedMps": overall_speed["median"],
        }
    )
    return metrics


def build_speed_delta_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Summarize the relationship between truth speed and probe deltaMs."""
    usable = [row for row in rows if row["truthSpeedMps"] is not None]
    if len(usable) < 2:
        return {"matched_rows": len(rows), "usable_speed_rows": len(usable), "pearson_corr": None, "slope_ms_per_mps": None}

    speed = np.array([row["truthSpeedMps"] for row in usable], dtype=float)
    delta = np.array([row["deltaMs"] for row in usable], dtype=float)
    corr = float(np.corrcoef(speed, delta)[0, 1]) if np.std(speed) > 0 and np.std(delta) > 0 else None
    slope, intercept = np.polyfit(speed, delta, 1)
    return {
        "matched_rows": len(rows),
        "usable_speed_rows": len(usable),
        "pearson_corr": corr,
        "slope_ms_per_mps": float(slope),
        "intercept_ms": float(intercept),
    }


def save_plot_movement_counts(counts: Dict[str, int], output_path: Path) -> None:
    """Save a movement-class count bar chart."""
    ordered_labels = sorted(counts.keys())
    values = [counts[label] for label in ordered_labels]
    fig, ax = plt.subplots(figsize=(8, 5))
    ax.bar(ordered_labels, values, color="#4C78A8")
    ax.set_xlabel("truth movementClass")
    ax.set_ylabel("Count")
    ax.set_title("Truth movementClass counts")
    ax.grid(True, axis="y", alpha=0.3)
    fig.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)


def save_plot_q1_hit_rate(metrics_rows: List[Dict[str, Any]], output_path: Path) -> None:
    """Save Q1 hit rate by movement class."""
    rows = [row for row in metrics_rows if row["truthMovementClass"] in TARGET_MOVEMENT_CLASSES]
    labels = [row["truthMovementClass"] for row in rows]
    values = [0.0 if row["hit_rate"] is None else row["hit_rate"] * 100.0 for row in rows]
    fig, ax = plt.subplots(figsize=(8, 5))
    ax.bar(labels, values, color="#59A14F")
    ax.set_ylim(0, 100)
    ax.set_xlabel("truth movementClass")
    ax.set_ylabel("Hit rate (%)")
    ax.set_title("Question 1 hit rate by movement class")
    ax.grid(True, axis="y", alpha=0.3)
    fig.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)


def save_plot_speed_vs_delta(rows: List[Dict[str, Any]], output_path: Path) -> None:
    """Save speed vs deltaMs scatter plot."""
    usable = [row for row in rows if row["truthSpeedMps"] is not None]
    fig, ax = plt.subplots(figsize=(8, 6))
    if usable:
        color_map = {"stationary": "#4C78A8", "slow_move": "#F28E2B", "medium_move": "#E15759"}
        for movement_class in TARGET_MOVEMENT_CLASSES:
            subset = [row for row in usable if row["truthMovementClass"] == movement_class]
            if not subset:
                continue
            ax.scatter(
                [row["truthSpeedMps"] for row in subset],
                [row["deltaMs"] for row in subset],
                label=movement_class,
                alpha=0.8,
                c=color_map[movement_class],
                edgecolors="none",
            )
        if len(usable) >= 2:
            speed = np.array([row["truthSpeedMps"] for row in usable], dtype=float)
            delta = np.array([row["deltaMs"] for row in usable], dtype=float)
            slope, intercept = np.polyfit(speed, delta, 1)
            x = np.linspace(float(speed.min()), float(speed.max()), 100)
            y = slope * x + intercept
            ax.plot(x, y, linestyle="--", color="black", linewidth=1)
    else:
        ax.text(0.5, 0.5, "No rows with interpolated truth speed", ha="center", va="center", transform=ax.transAxes)
    ax.set_xlabel("Interpolated truth speed (m/s)")
    ax.set_ylabel("deltaMs")
    ax.set_title("Speed vs deltaMs")
    ax.grid(True, alpha=0.3)
    handles, labels = ax.get_legend_handles_labels()
    if handles:
        ax.legend()
    fig.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)


def render_summary(
    output_path: Path,
    input_mode: str,
    truth_counts: Dict[str, int],
    q1_metrics: List[Dict[str, Any]],
    speed_summary: Dict[str, Any],
) -> None:
    """Write a markdown summary."""
    metric_lookup = {row["truthMovementClass"]: row for row in q1_metrics}
    lines = [
        "# Movement-Focused Probe/Truth Analysis",
        "",
        f"- input mode: {input_mode}",
        "",
        "## 1. Truth movement counts",
        f"- stationary: {truth_counts.get('stationary', 0)}",
        f"- slow_move: {truth_counts.get('slow_move', 0)}",
        f"- medium_move: {truth_counts.get('medium_move', 0)}",
        f"- all movement classes: {dict(sorted(truth_counts.items()))}",
        "",
        "## 2. Question 1 by truth movement class",
    ]

    for movement_class in TARGET_MOVEMENT_CLASSES:
        row = metric_lookup[movement_class]
        lines.extend(
            [
                f"### {movement_class}",
                f"- matched probes: {row['count']}",
                f"- hit rate: {format_number(row['hit_rate'] * 100.0 if row['hit_rate'] is not None else None, 2)}%",
                f"- mean error_m: {format_number(row['mean_error_m'])}",
                f"- median error_m: {format_number(row['median_error_m'])}",
                f"- mean estimatedAccuracyM: {format_number(row['mean_estimatedAccuracyM'])}",
                f"- median estimatedAccuracyM: {format_number(row['median_estimatedAccuracyM'])}",
                f"- mean error_radius_ratio: {format_number(row['mean_error_radius_ratio'])}",
                f"- median error_radius_ratio: {format_number(row['median_error_radius_ratio'])}",
                f"- mean deltaMs: {format_number(row['mean_deltaMs'])}",
                f"- mean truthSpeedMps: {format_number(row['mean_truthSpeedMps'])}",
                "",
            ]
        )

    overall = metric_lookup["overall_target_classes"]
    lines.extend(
        [
            "## 3. Speed impact on deltaMs",
            f"- matched rows in target movement classes: {speed_summary['matched_rows']}",
            f"- rows with usable interpolated speed: {speed_summary['usable_speed_rows']}",
            f"- Pearson correlation(speed, deltaMs): {format_number(speed_summary['pearson_corr'])}",
            f"- linear-fit slope (deltaMs per m/s): {format_number(speed_summary['slope_ms_per_mps'])}",
            f"- overall target-class hit rate: {format_number(overall['hit_rate'] * 100.0 if overall['hit_rate'] is not None else None, 2)}%",
            "",
            "## 4. Notes",
            "- Question 1 is re-run after assigning each matched probe the nearest interpolated truth movementClass.",
            "- Truth lat/lon and speed are aligned by linear interpolation with the configured bracket-gap limit.",
            "- Speed analysis uses interpolated truth speedMps when available.",
            "",
        ]
    )
    output_path.write_text("\n".join(lines), encoding="utf-8")


def print_terminal_summary(
    input_mode: str,
    truth_counts: Dict[str, int],
    q1_metrics: List[Dict[str, Any]],
    speed_summary: Dict[str, Any],
    outdir: Path,
) -> None:
    """Print a concise terminal summary."""
    metric_lookup = {row["truthMovementClass"]: row for row in q1_metrics}
    print("Movement analysis complete.")
    print(f"Input mode: {input_mode}")
    print(
        "Truth counts: "
        f"stationary={truth_counts.get('stationary', 0)}, "
        f"slow_move={truth_counts.get('slow_move', 0)}, "
        f"medium_move={truth_counts.get('medium_move', 0)}"
    )
    for movement_class in TARGET_MOVEMENT_CLASSES:
        row = metric_lookup[movement_class]
        print(
            f"{movement_class}: matched={row['count']}, "
            f"hit_rate={format_number(row['hit_rate'] * 100.0 if row['hit_rate'] is not None else None, 2)}%"
        )
    print(
        "Speed vs deltaMs: "
        f"usable_rows={speed_summary['usable_speed_rows']}, "
        f"corr={format_number(speed_summary['pearson_corr'])}, "
        f"slope={format_number(speed_summary['slope_ms_per_mps'])}"
    )
    print(f"Outputs written to: {outdir}")


def main() -> None:
    """Run the movement-focused analysis."""
    args = parse_args()
    args.outdir.mkdir(parents=True, exist_ok=True)

    if args.merged_csv is not None:
        input_mode = "merged_csv"
        merged_rows = load_merged_csv_rows(args.merged_csv)
        matched_rows = clean_merged_rows(merged_rows)
        truth_counts = dict(Counter(row.get("truth_movementClass") for row in merged_rows if row.get("truth_movementClass")))
    else:
        input_mode = "json_interpolation"
        probe_records = clean_probe_records(load_json_records(args.probe))
        truth_records = clean_truth_records(load_json_records(args.truth))
        truth_counts = dict(Counter(row["movementClass"] for row in truth_records))
        truth_at = build_truth_interpolator(
            truth_records,
            max_bracket_gap_ms=args.max_truth_bracket_gap_seconds * 1000.0,
        )
        matched_rows = analyze_question_1_by_movement(probe_records, truth_at)

    q1_metrics = build_q1_metrics_by_movement(matched_rows)
    speed_summary = build_speed_delta_summary(matched_rows)

    write_csv(
        args.outdir / "movement_counts.csv",
        [{"movementClass": key, "count": value} for key, value in sorted(truth_counts.items())],
        ["movementClass", "count"],
    )
    write_csv(
        args.outdir / "matched_probe_truth_by_movement.csv",
        matched_rows,
        [
            "probe_time_ms",
            "cid",
            "enbId",
            "estimatedLat",
            "estimatedLon",
            "estimatedAccuracyM",
            "deltaMs",
            "moving",
            "truth_interp_time_ms",
            "truthLat",
            "truthLon",
            "truthMovementClass",
            "truthSpeedMps",
            "error_m",
            "hit",
            "error_radius_ratio",
        ],
    )
    write_csv(
        args.outdir / "q1_metrics_by_movement.csv",
        q1_metrics,
        [
            "truthMovementClass",
            "count",
            "hit_rate",
            "mean_error_m",
            "median_error_m",
            "mean_estimatedAccuracyM",
            "median_estimatedAccuracyM",
            "mean_error_radius_ratio",
            "median_error_radius_ratio",
            "mean_deltaMs",
            "median_deltaMs",
            "mean_truthSpeedMps",
            "median_truthSpeedMps",
        ],
    )

    save_plot_movement_counts(truth_counts, args.outdir / "fig_movement_counts.png")
    save_plot_q1_hit_rate(q1_metrics, args.outdir / "fig_q1_hit_rate_by_movement.png")
    save_plot_speed_vs_delta(matched_rows, args.outdir / "fig_speed_vs_deltaMs.png")
    render_summary(args.outdir / "summary.md", input_mode, truth_counts, q1_metrics, speed_summary)
    print_terminal_summary(input_mode, truth_counts, q1_metrics, speed_summary, args.outdir)


if __name__ == "__main__":
    main()
