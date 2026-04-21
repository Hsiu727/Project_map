# Movement-Focused Probe/Truth Analysis

- input mode: merged_csv

## 1. Truth movement counts
- stationary: 311
- slow_move: 87
- medium_move: 25
- all movement classes: {'fast_move': 6, 'medium_move': 25, 'slow_move': 87, 'stationary': 311, 'unknown': 2}

## 2. Question 1 by truth movement class
### stationary
- matched probes: 304
- hit rate: 100.00%
- mean error_m: 392.067
- median error_m: 466.957
- mean estimatedAccuracyM: 1572.174
- median estimatedAccuracyM: 1833.000
- mean error_radius_ratio: 0.276
- median error_radius_ratio: 0.215
- mean deltaMs: 846.674
- mean truthSpeedMps: 0.243

### slow_move
- matched probes: 74
- hit rate: 100.00%
- mean error_m: 349.287
- median error_m: 456.917
- mean estimatedAccuracyM: 1513.014
- median estimatedAccuracyM: 1602.500
- mean error_radius_ratio: 0.261
- median error_radius_ratio: 0.260
- mean deltaMs: 1129.095
- mean truthSpeedMps: 0.809

### medium_move
- matched probes: 25
- hit rate: 100.00%
- mean error_m: 238.111
- median error_m: 166.412
- mean estimatedAccuracyM: 1686.720
- median estimatedAccuracyM: 1834.000
- mean error_radius_ratio: 0.137
- median error_radius_ratio: 0.118
- mean deltaMs: 1136.560
- mean truthSpeedMps: 2.353

## 3. Speed impact on deltaMs
- matched rows in target movement classes: 403
- rows with usable interpolated speed: 403
- Pearson correlation(speed, deltaMs): 0.214
- linear-fit slope (deltaMs per m/s): 193.382
- overall target-class hit rate: 100.00%

## 4. Notes
- Question 1 is re-run after assigning each matched probe the nearest interpolated truth movementClass.
- Truth lat/lon and speed are aligned by linear interpolation with the configured bracket-gap limit.
- Speed analysis uses interpolated truth speedMps when available.
