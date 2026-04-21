# Probe/Truth Analysis Summary

## 1. Dataset overview
- number of raw probes: 18
- number of cleaned probes: 18
- number of raw truth records: 2708
- number of truth records after stationary/slow_move filtering: 1382
- number of probes successfully matched by interpolation: 12
- number of consecutive pairs retained for Question 2: 4

## 2. Question 1 results
- containment hit rate: 100.00%
- mean error_m: 295.930
- median error_m: 237.711
- mean estimatedAccuracyM: 1613.917
- median estimatedAccuracyM: 1351.000
- mean error_radius_ratio: 0.175
- median error_radius_ratio: 0.183
- short interpretation: Most estimate circles contain the interpolated truth point.

## 3. Question 2 results
- overlap frequency: 4 / 4 (100.00%)
- single-circle midpoint hit rate for A: 100.00%
- single-circle midpoint hit rate for B: 100.00%
- average single-circle midpoint hit rate across both circles: 100.00%
- intersection midpoint hit rate across all valid pairs: 100.00%
- intersection midpoint hit rate restricted to overlap_exists == True: 100.00%
- mean area_ratio_to_smaller for overlap pairs: 0.952
- median area_ratio_to_smaller for overlap pairs: 0.948
- mean area_shrinkage_vs_smaller for overlap pairs: 0.048
- median area_shrinkage_vs_smaller for overlap pairs: 0.052
- short interpretation of the tradeoff: The area-vs-hit tradeoff looks modest or inconsistent.

## 4. Question 3 results
- counts of tower_changed vs tower_unchanged: 9 vs 8
- tower_changed deltaMs stats: count=9, mean=1077.111, median=1086.000, std=211.513, min=815.000, max=1520.000
- tower_unchanged deltaMs stats: count=8, mean=1043.875, median=956.500, std=434.842, min=685.000, max=2040.000
- short interpretation: deltaMs appears higher when tower_changed happens.

## 5. Limitations
- truth is interpolated from mobile fused-location samples, not survey-grade ground truth
- only stationary / slow_move truth segments are analyzed
- consecutive-pair intersection uses midpoint truth, which is a simplifying assumption
- current dataset may be small
