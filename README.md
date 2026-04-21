# Project Directory Reproduction Guide

本文件說明如何重建 data 以外的所有目錄：
- merged_analysis
- movement_analysis
- q2_diff
- q2_skip_same_tower
- merged_probe_truth_map.html

## 1) 前置需求

在專案根目錄執行：

```bash
python3 -m pip install --upgrade pip
python3 -m pip install numpy matplotlib
```

## 2) 先產生合併檔 (供多個分析目錄共用)

`merge_data.py` 會把 `data/probe` 與 `data/truth` 依時間戳最近點配對。

```bash
python3 merge_data.py \
  --probe-dir ./data/probe \
  --truth-dir ./data/truth \
  --output-csv ./merged_probe_truth_by_timestamp.csv \
  --summary-json ./merged_probe_truth_summary.json \
  --max-diff-ms 10000
```

## 3) 取得 merged_analysis

使用 `Analysis1.py` 讀取 merged CSV，輸出完整 Q1/Q2/Q3 分析。

```bash
python3 Analysis1.py \
  --merged-csv ./merged_probe_truth_by_timestamp.csv \
  --outdir ./merged_analysis \
  --pair-max-gap-seconds 60 \
  --max-truth-bracket-gap-seconds 60
```

## 4) 取得 movement_analysis

使用 `Analysis2_speed.py` 讀取 merged CSV，輸出以 movement class 與 speed 為主的分析。

```bash
python3 Analysis2_speed.py \
  --merged-csv ./merged_probe_truth_by_timestamp.csv \
  --outdir ./movement_analysis
```

## 5) 產生互動式地圖

使用 `plot_merged_map.py` 讀取 merged CSV，輸出包含 truth 路徑與 probe 預估範圍的 HTML 地圖。

```bash
python3 plot_merged_map.py \
  --merged-csv ./merged_probe_truth_by_timestamp.csv \
  --output-html ./merged_probe_truth_map.html
```

說明：
- truth path 預設依 `truth__session_id` 分段，避免不同 truth session 被硬連成同一條線。
- probe 預估範圍使用 `probe_estimatedLat` / `probe_estimatedLon` 作為圓心，`probe_estimatedAccuracyM` 作為半徑。
- HTML 使用 Leaflet 與 OpenStreetMap 圖資；開啟地圖時瀏覽器需可連線載入地圖資源。

## 6) 取得 q2_diff

`q2_diff` 可視為較嚴格的 Q2 條件版本。建議透過縮小連續點可接受時間差來重建。

```bash
cd /root/Coding/project
python3 Analysis1.py \
  --merged-csv ./merged_probe_truth_by_timestamp.csv \
  --outdir ./q2_diff \
  --pair-max-gap-seconds 5 \
  --max-truth-bracket-gap-seconds 60
```

說明：
- `pair-max-gap-seconds` 越小，保留的連續 pair 越少，會接近 q2_diff 的「valid different-site pairs」型態。

## 7) 取得 q2_skip_same_tower

此目錄可用單一 probe session 與對應 truth session 重跑 `Analysis1.py` 取得。

```bash
cd /root/Coding/project
python3 Analysis1.py \
  --probe ./data/probe/20260414_202046_259.json \
  --truth ./data/truth/20260414_201309_597.json \
  --outdir ./q2_skip_same_tower \
  --pair-max-gap-seconds 60 \
  --max-truth-bracket-gap-seconds 60
```

說明：
- `Analysis1.py` 的 Q2 本身已排除同基地台 (same tower) 連續 pair。
- 更換 `--probe` / `--truth` 檔案即可得到不同 session 的 skip-same-tower 結果。

## 8) 一次重建全部 (範例)

```bash
cd /root/Coding/project

python3 merge_data.py \
  --probe-dir ./data/probe \
  --truth-dir ./data/truth \
  --output-csv ./merged_probe_truth_by_timestamp.csv \
  --summary-json ./merged_probe_truth_summary.json

python3 Analysis1.py \
  --merged-csv ./merged_probe_truth_by_timestamp.csv \
  --outdir ./merged_analysis

python3 Analysis2_speed.py \
  --merged-csv ./merged_probe_truth_by_timestamp.csv \
  --outdir ./movement_analysis

python3 plot_merged_map.py \
  --merged-csv ./merged_probe_truth_by_timestamp.csv \
  --output-html ./merged_probe_truth_map.html

python3 Analysis1.py \
  --merged-csv ./merged_probe_truth_by_timestamp.csv \
  --outdir ./q2_diff \
  --pair-max-gap-seconds 5

python3 Analysis1.py \
  --probe ./data/probe/20260414_202046_259.json \
  --truth ./data/truth/20260414_201309_597.json \
  --outdir ./q2_skip_same_tower
```
