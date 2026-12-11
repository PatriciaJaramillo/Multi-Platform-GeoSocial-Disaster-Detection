# QGIS Processing Algorithms Guide

Hotspot generation and spatial ground-truth evaluation are implemented as two standalone **QGIS 3.x Processing Framework** algorithms in [`scripts/qgis/`](../scripts/qgis/). Keeping event detection separate from evaluation ensures clean modular reproducibility across single-platform and multi-platform experiments.

---

## 1. Installing the Scripts in QGIS

1. Ensure the `h3` Python library is installed inside QGIS's Python environment:
   - **Windows (OSGeo4W Shell):**
     ```bat
     python -m pip install h3
     ```
   - **macOS / Linux:** Install `h3` into the Python interpreter used by your QGIS build (`pip install h3`). Both `h3` v3 (`h3.k_ring`) and `h3` v4 (`h3.grid_disk`) APIs are detected and supported automatically.
2. Open **QGIS** → **Processing** menu → **Toolbox**.
3. Click the **Python icon** (*Scripts*) at the top of the Processing Toolbox → **Add Script to Toolbox...**
4. Select:
   - `scripts/qgis/event_detection_multiplatform.py`
   - `scripts/qgis/h3_evaluation_metrics.py`
5. Both algorithms will appear under **Social Media Analysis**:
   - **Event Detection - Method 3 (Getis-Ord Gi\* - Multi-Platform)**
   - **H3 Grid Layer Evaluation Metrics (K-Ring)**

---

## 2. Algorithm 1: Multi-Platform Getis-Ord Gi\* Event Detection

**File:** `scripts/qgis/event_detection_multiplatform.py`  
**Algorithm ID:** `socialmediaanalysis:event_detection_method3_multiplatform`

### Input Parameters

| Parameter | Default | Description |
| :--- | :--- | :--- |
| **Input Social Media Layer(s)** | *(Required)* | One or more post-level vector layers (`Point` or `Polygon`) from Twitter/X, Reddit, and/or Mastodon. |
| **H3 Grid Polygon Layer** | *(Recommended)* | Precomputed H3 polygon grid covering the study area (e.g., Navarra H3 Resolution 6, `352` cells). Performs automatic CRS transformation, polygon centroid extraction, and spatial join; points outside the grid are excluded. |
| **H3 Index Field Name** | `index` | H3 cell ID column name (auto-detects `index`, `h3_index`, `h3_id`, `h3`, `grid_id`). |
| **Date Field Candidate(s)** | `created_at, date, date_hour` | Comma-separated fields checked in order per feature (falls back to `period` = `baseline`/`event` if missing). |
| **Disaster Label Field Candidate(s)** | `classification_label, disaster_related, classification_status` | Comma-separated classification columns checked in order per feature. |
| **Positive Disaster Label Value(s)** | `LABEL_1, 1, true` | Case-insensitive values treated as positive disaster-related posts. |
| **Platform Field Name** | `platform` | Column identifying platform (`twitter`, `reddit`, `mastodon`); infers `twitter` from Twitter-specific attributes if omitted. |
| **Filter to Platform(s)** | *(Blank = all)* | Optional comma-separated filter (e.g., `twitter` or `reddit,mastodon`) for ablation experiments. |
| **Baseline Year** | `2021` | Historical baseline year (`base_total`). |
| **Event Year** | `2022` | Target disaster event year (`ev_total`, `ev_disaster`). |
| **Z-score Significance Threshold** | `1.65` | Minimum local Getis-Ord $G_i^*$ $z$-score ($z \ge 1.65$). |
| **P-value Significance Threshold** | `0.10` | Maximum one-sided normal-tail $p$-value ($p \le 0.10$). |
| **Deduplicate posts per H3 cell by post ID** | `False` | Optional deduplication by `(h3_id, year, platform, post_id)` for multi-toponym exports. |

### Output Layers & Attribute Schema

1. **Disaster Alerts (Hotspots)** (`OUTPUT`): H3 polygon cells passing `ev_total > median(base_total)`, `z_score >= 1.65`, and `p_value <= 0.10`.
2. **All Aggregated H3 Cells (with Gi\* Stats)** (`OUTPUT_ALL_CELLS`, optional): Every active H3 cell with full statistics.
3. **All Event Posts** (`OUTPUT_EVENT_ALL`, optional) & **Disaster Event Posts** (`OUTPUT_EVENT_DISASTER`, optional): Unified post-level point layers across platforms.

**Cell Output Fields:**
- Core Gi\* fields: `h3_index`, `base_total`, `ev_disaster`, `ev_total`, `ratio_event`, `z_score`, `p_value`, `med_base`, `alert`
- Per-platform breakdown: `tw_base`, `tw_ev_tot`, `tw_ev_dis` (Twitter/X); `rd_base`, `rd_ev_tot`, `rd_ev_dis` (Reddit); `ms_base`, `ms_ev_tot`, `ms_ev_dis` (Mastodon); `oth_base`, `oth_ev_tot`, `oth_ev_dis` (Other); `platforms`, `dis_plats`, `n_plats`

---

## 3. Algorithm 2: H3 Grid Layer Evaluation Metrics (K-Ring)

**File:** `scripts/qgis/h3_evaluation_metrics.py`  
**Algorithm ID:** `socialmediaanalysis:h3_grid_evaluation_metrics_kring`

### Input Parameters

| Parameter | Study Setting | Description |
| :--- | :--- | :--- |
| **Event Detection Layer (Prediction)** | Step 4 `Disaster Alerts` | Detected hotspot H3 layer. |
| **H3 Index Field (Detection Layer)** | `h3_index` | H3 cell identifier field in the prediction layer. |
| **Ground Reference Layer (Reference)** | `wildfire_h3_burnt_only` | Copernicus EMSR579 burnt H3 cells (`26` cells at Res 6). |
| **H3 Index Field (Ground Reference Layer)** | `index` | H3 cell identifier field in the ground-truth layer. |
| **Base Grid Layer (Universe - Optional)** | Navarra H3 Res 6 (`352` cells) | Full study-area H3 grid used to compute True Negatives (`TN`), Specificity, Accuracy, MCC, and Cohen's Kappa. |
| **H3 Index Field (Base Grid Layer)** | `index` | H3 cell identifier field in the base grid. |
| **Grid Tolerance (K-Ring radius)** | `1` | Hexagonal step tolerance (`0` = exact only; `1` = exact + 1-ring soft metrics). |
| **Use Case Name / Disaster Type / Date** | `Navarra Wildfires 2022` / `Wildfire` / `2022-06-13` | Metadata headers rendered in the HTML report. |

### Outputs

- **Classified Overlay Layer (`OUTPUT_LAYER`):** Vector layer containing one record per universe H3 cell with `eval_status` (`TP`, `FP`, `FN`, `TN`), `in_det`, `in_gt`, `in_base`, and `is_soft_tp`.
- **Evaluation Report (`OUTPUT_REPORT`):** Self-contained styled HTML report presenting exact match metrics, universe metrics, K-Ring soft metrics, confusion counts, and metric equations.

---

## 4. Reproducing the Five Report Configurations

All five configurations in Table I of the report use the same Navarra H3 Resolution 6 grid (`352` cells), `Baseline Year = 2021`, `Event Year = 2022`, `z >= 1.65`, `p <= 0.10`, and `K-Ring = 1`:

| Configuration | Input Layers Supplied to Algorithm 1 | `Filter to Platform(s)` |
| :--- | :--- | :--- |
| **`00 Only Tweets`** | `NavarraSpain_Wildfire_2022_classified.geojson` | `twitter` |
| **`01 Only RM (original)`** | `navarra_reddit_mastodon_normalized_geocoded_classified.geojson` | `reddit,mastodon` |
| **`02 ALL (original)`** | Both layers from `00` and `01` | *(blank — all platforms)* |
| **`03 LLM only RM`** | `navarra_reddit_mastodon_raw_llm_classified_geoparsed.geojson` | `reddit,mastodon` |
| **`04 LLM_ALL`** | `NavarraSpain_Wildfire_2022_classified.geojson` + `navarra_reddit_mastodon_raw_llm_classified_geoparsed.geojson` | *(blank — all platforms)* |
