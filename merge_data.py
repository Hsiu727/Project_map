#!/usr/bin/env python3
"""Merge all probe/truth JSON samples by nearest timestamp and summarize accuracy."""

from __future__ import annotations

import argparse
import bisect
import csv
import json
import math
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


EARTH_RADIUS_M = 6_371_000.0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Merge all JSON samples in a probe directory with the nearest truth "
            "samples by recordedAtMillis."
        )
    )
    parser.add_argument(
        "--probe-dir",
        type=Path,
        default=Path("/root/Coding/probe"),
        help="Directory containing probe JSON files.",
    )
    parser.add_argument(
        "--truth-dir",
        type=Path,
        default=Path("/root/Coding/truth"),
        help="Directory containing truth JSON files.",
    )
    parser.add_argument(
        "--output-csv",
        type=Path,
        default=Path("/root/Coding/merged_probe_truth_by_timestamp.csv"),
        help="Path to write the merged CSV.",
    )
    parser.add_argument(
        "--summary-json",
        type=Path,
        default=Path("/root/Coding/merged_probe_truth_summary.json"),
        help="Path to write summary statistics as JSON.",
    )
    parser.add_argument(
        "--max-diff-ms",
        type=int,
        default=10_000,
        help="Maximum allowed timestamp difference between probe and truth samples.",
    )
    parser.add_argument(
        "--probe-prefix",
        default="probe",
        help="Column prefix for probe fields.",
    )
    parser.add_argument(
        "--truth-prefix",
        default="truth",
        help="Column prefix for truth fields.",
    )
    return parser.parse_args()


def list_json_files(directory: Path) -> List[Path]:
    if not directory.is_dir():
        raise ValueError(f"Directory does not exist: {directory}")
    return sorted(path for path in directory.iterdir() if path.is_file() and path.suffix == ".json")


def load_samples_from_file(json_path: Path, file_role: str) -> List[Dict[str, Any]]:
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{json_path} does not contain a top-level JSON object")

    samples = payload.get("samples")
    if not isinstance(samples, list):
        raise ValueError(f"{json_path} is missing a list at key 'samples'")

    session_id = payload.get("sessionId")
    records: List[Dict[str, Any]] = []
    for index, sample in enumerate(samples):
        if not isinstance(sample, dict):
            raise ValueError(f"{json_path} samples[{index}] is not a JSON object")
        timestamp = sample.get("recordedAtMillis")
        if not isinstance(timestamp, (int, float)):
            raise ValueError(f"{json_path} samples[{index}] is missing numeric 'recordedAtMillis'")

        row = dict(sample)
        row["_source_file"] = json_path.name
        row["_source_path"] = str(json_path)
        row["_session_id"] = session_id
        row["_file_role"] = file_role
        row["recordedAtMillis"] = int(round(float(timestamp)))
        records.append(row)

    records.sort(key=lambda item: item["recordedAtMillis"])
    return records


def load_samples_from_dir(directory: Path, file_role: str) -> Tuple[List[Path], List[Dict[str, Any]]]:
    files = list_json_files(directory)
    all_samples: List[Dict[str, Any]] = []
    for path in files:
        all_samples.extend(load_samples_from_file(path, file_role))
    all_samples.sort(key=lambda item: item["recordedAtMillis"])
    return files, all_samples


def collect_keys(samples: Iterable[Dict[str, Any]]) -> List[str]:
    keys = set()
    for sample in samples:
        keys.update(sample.keys())
    keys.discard("recordedAtMillis")
    return sorted(keys)


def nearest_truth_sample(
    probe_timestamp: int,
    truth_samples: Sequence[Dict[str, Any]],
    truth_timestamps: Sequence[int],
) -> Dict[str, Any]:
    insert_at = bisect.bisect_left(truth_timestamps, probe_timestamp)
    candidates: List[Dict[str, Any]] = []
    if insert_at < len(truth_samples):
        candidates.append(truth_samples[insert_at])
    if insert_at > 0:
        candidates.append(truth_samples[insert_at - 1])
    if not candidates:
        raise ValueError("truth samples are empty; cannot merge")
    return min(
        candidates,
        key=lambda sample: abs(int(sample["recordedAtMillis"]) - probe_timestamp),
    )


def parse_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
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
    c = 2.0 * math.asin(math.sqrt(a))
    return EARTH_RADIUS_M * c


def build_fieldnames(
    probe_keys: Sequence[str],
    truth_keys: Sequence[str],
    probe_prefix: str,
    truth_prefix: str,
) -> List[str]:
    return [
        "match_type",
        "timestamp_diff_ms",
        f"{probe_prefix}_recordedAtMillis",
        f"{truth_prefix}_recordedAtMillis",
        "distance_m",
        "within_probe_accuracy",
        *[f"{probe_prefix}_{key}" for key in probe_keys],
        *[f"{truth_prefix}_{key}" for key in truth_keys],
    ]


def summarize_numeric(values: List[float]) -> Dict[str, Optional[float]]:
    if not values:
        return {"count": 0, "min": None, "max": None, "avg": None}
    return {
        "count": len(values),
        "min": min(values),
        "max": max(values),
        "avg": sum(values) / len(values),
    }


def merge_samples(
    probe_samples: Sequence[Dict[str, Any]],
    truth_samples: Sequence[Dict[str, Any]],
    output_csv: Path,
    max_diff_ms: int,
    probe_prefix: str,
    truth_prefix: str,
) -> Dict[str, Any]:
    if not probe_samples:
        raise ValueError("No probe samples found")
    if not truth_samples:
        raise ValueError("No truth samples found")

    probe_keys = collect_keys(probe_samples)
    truth_keys = collect_keys(truth_samples)
    truth_timestamps = [int(sample["recordedAtMillis"]) for sample in truth_samples]
    fieldnames = build_fieldnames(probe_keys, truth_keys, probe_prefix, truth_prefix)

    written_rows = 0
    skipped_rows = 0
    diffs: List[float] = []
    distances: List[float] = []
    within_accuracy_count = 0
    analysis_valid_rows = 0

    output_csv.parent.mkdir(parents=True, exist_ok=True)
    with output_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()

        for probe_sample in probe_samples:
            probe_ts = int(probe_sample["recordedAtMillis"])
            truth_sample = nearest_truth_sample(probe_ts, truth_samples, truth_timestamps)
            truth_ts = int(truth_sample["recordedAtMillis"])
            diff_ms = abs(truth_ts - probe_ts)
            if diff_ms > max_diff_ms:
                skipped_rows += 1
                continue

            probe_lat = parse_float(probe_sample.get("estimatedLat"))
            probe_lon = parse_float(probe_sample.get("estimatedLon"))
            probe_accuracy = parse_float(probe_sample.get("estimatedAccuracyM"))
            truth_lat = parse_float(truth_sample.get("lat"))
            truth_lon = parse_float(truth_sample.get("lon"))

            distance_m: Optional[float] = None
            within_accuracy: Optional[bool] = None
            if None not in (probe_lat, probe_lon, probe_accuracy, truth_lat, truth_lon):
                distance_m = haversine_m(probe_lat, probe_lon, truth_lat, truth_lon)
                within_accuracy = bool(distance_m <= float(probe_accuracy))
                distances.append(distance_m)
                analysis_valid_rows += 1
                within_accuracy_count += int(within_accuracy)

            row: Dict[str, Any] = {
                "match_type": "nearest_truth_for_probe",
                "timestamp_diff_ms": diff_ms,
                f"{probe_prefix}_recordedAtMillis": probe_ts,
                f"{truth_prefix}_recordedAtMillis": truth_ts,
                "distance_m": "" if distance_m is None else f"{distance_m:.6f}",
                "within_probe_accuracy": "" if within_accuracy is None else str(within_accuracy),
            }
            for key in probe_keys:
                row[f"{probe_prefix}_{key}"] = probe_sample.get(key)
            for key in truth_keys:
                row[f"{truth_prefix}_{key}"] = truth_sample.get(key)

            writer.writerow(row)
            written_rows += 1
            diffs.append(float(diff_ms))

    return {
        "written_rows": written_rows,
        "skipped_rows": skipped_rows,
        "timestamp_diff_ms": summarize_numeric(diffs),
        "distance_m": summarize_numeric(distances),
        "analysis_valid_rows": analysis_valid_rows,
        "within_probe_accuracy_count": within_accuracy_count,
        "within_probe_accuracy_rate": (
            within_accuracy_count / analysis_valid_rows if analysis_valid_rows else None
        ),
    }


def main() -> int:
    args = parse_args()

    probe_files, probe_samples = load_samples_from_dir(args.probe_dir, "probe")
    truth_files, truth_samples = load_samples_from_dir(args.truth_dir, "truth")

    summary = merge_samples(
        probe_samples=probe_samples,
        truth_samples=truth_samples,
        output_csv=args.output_csv,
        max_diff_ms=args.max_diff_ms,
        probe_prefix=args.probe_prefix,
        truth_prefix=args.truth_prefix,
    )

    summary_payload = {
        "probe_dir": str(args.probe_dir),
        "truth_dir": str(args.truth_dir),
        "probe_file_count": len(probe_files),
        "truth_file_count": len(truth_files),
        "probe_sample_count": len(probe_samples),
        "truth_sample_count": len(truth_samples),
        "max_diff_ms": args.max_diff_ms,
        **summary,
        "output_csv": str(args.output_csv),
    }
    args.summary_json.parent.mkdir(parents=True, exist_ok=True)
    args.summary_json.write_text(
        json.dumps(summary_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    print(f"Output CSV: {args.output_csv}")
    print(f"Summary JSON: {args.summary_json}")
    print(f"Probe files: {len(probe_files)} | Probe samples: {len(probe_samples)}")
    print(f"Truth files: {len(truth_files)} | Truth samples: {len(truth_samples)}")
    print(f"Written rows: {summary['written_rows']}")
    print(f"Skipped rows (> {args.max_diff_ms} ms): {summary['skipped_rows']}")
    if summary["timestamp_diff_ms"]["count"]:
        print(
            "Timestamp diff ms "
            f"(min/avg/max): {summary['timestamp_diff_ms']['min']:.0f} / "
            f"{summary['timestamp_diff_ms']['avg']:.2f} / "
            f"{summary['timestamp_diff_ms']['max']:.0f}"
        )
    if summary["analysis_valid_rows"]:
        print(
            "Distance m "
            f"(min/avg/max): {summary['distance_m']['min']:.3f} / "
            f"{summary['distance_m']['avg']:.3f} / "
            f"{summary['distance_m']['max']:.3f}"
        )
        print(
            "Within probe accuracy: "
            f"{summary['within_probe_accuracy_count']} / {summary['analysis_valid_rows']} "
            f"({summary['within_probe_accuracy_rate'] * 100:.2f}%)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
