# Probe/Truth Analysis Summary

## 1. Dataset overview
- number of raw probes: 431
- number of cleaned probes: 407
- number of raw truth records: 431
- number of truth records after stationary/slow_move filtering: 407
- number of probes successfully matched by interpolation: 407
- number of consecutive pairs retained for Question 2: 363

## 2. Question 1 results
- containment hit rate: 100.00%
- mean error_m: 372.738
- median error_m: 465.790
- mean estimatedAccuracyM: 1568.265
- median estimatedAccuracyM: 1827.000
- mean error_radius_ratio: 0.264
- median error_radius_ratio: 0.213
- short interpretation: Most estimate circles contain the interpolated truth point.

## 3. Question 2 results
- overlap frequency: 363 / 363 (100.00%)
- single-circle midpoint hit rate for A: 100.00%
- single-circle midpoint hit rate for B: 100.00%
- average single-circle midpoint hit rate across both circles: 100.00%
- intersection midpoint hit rate across all valid pairs: 100.00%
- intersection midpoint hit rate restricted to overlap_exists == True: 100.00%
- mean area_ratio_to_smaller for overlap pairs: 0.988
- median area_ratio_to_smaller for overlap pairs: 1.000
- mean area_shrinkage_vs_smaller for overlap pairs: 0.012
- median area_shrinkage_vs_smaller for overlap pairs: 0.000
- short interpretation of the tradeoff: The area-vs-hit tradeoff looks modest or inconsistent.

## 4. Question 3 results
- counts of tower_changed vs tower_unchanged: 25 vs 381
- tower_changed deltaMs stats: count=25, mean=1092.160, median=1018.000, std=392.477, min=517.000, max=1901.000
- tower_unchanged deltaMs stats: count=381, mean=906.559, median=809.000, std=530.366, min=431.000, max=6002.000
- short interpretation: deltaMs appears higher when tower_changed happens.

## 5. Limitations
- truth is interpolated from mobile fused-location samples, not survey-grade ground truth
- only stationary / slow_move truth segments are analyzed
- consecutive-pair intersection uses midpoint truth, which is a simplifying assumption
- current dataset may be small
