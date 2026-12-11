# Multi-Platform Geo-Social Media Analysis for Disaster Detection: A Case Study of the 2022 Navarra Wildfires

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](environment.yml)
[![QGIS 3.x](https://img.shields.io/badge/QGIS-3.x%20Processing-589632.svg)](docs/qgis_processing_guide.md)
[![H3 Resolution 6](https://img.shields.io/badge/Spatial%20Grid-Uber%20H3%20Res%206-orange.svg)](docs/methodology_and_pipeline.md)

**Authors:** Patricia Jaramillo Jimenez & Evelina Serbin  
**Affiliation:** IT:U Interdisciplinary Transformation University, Linz, Austria  
**Full Report:** [`docs/Navarra_Multi_Platform_Report.pdf`](docs/Navarra_Multi_Platform_Report.pdf)

---

## Overview

Integrating non-geotagged social media into geo-social disaster detection remains challenging due to platform noise, differing location semantics, and spatial uncertainty. This repository provides the complete analysis codebase and QGIS Processing algorithms accompanying our study evaluating whether integrating **Reddit** and **Mastodon** (`R+M`) into a **Twitter/X** workflow improves spatial wildfire hotspot detection for the **June 2022 Navarra, Spain wildfires** across **523,863 social media records** (using June 2021 as a historical baseline).

The study compares:
1. **Standard Supervised Pipeline:** Text geoparsing with the **IRCHEL Geoparser** (`xx_ent_wiki_sm` + `dguzh/geo-all-distilroberta-v1` + GeoNames) combined with **XLM-RoBERTa** disaster-relatedness classification (`hannybal/disaster-twitter-xlm-roberta-al`).
2. **Exploratory LLM Preprocessing Trial:** Zero-shot joint event-specific relevance classification and contextual location inference on raw Reddit/Mastodon posts.
3. **Spatial Event Detection & Satellite Evaluation:** **Getis-Ord Gi\*** hotspot detection on an **Uber H3 Resolution 6** hexagonal grid (`352` Navarra cells), evaluated independently against **Copernicus EMS (EMSR579)** satellite burnt-area reference cells (`26` burnt cells) using exact and **K-Ring = 1** neighbor-tolerant metrics.

---

## Methodological Workflow

```mermaid
flowchart LR
    subgraph Prep["1. Data Preparation & Semantic Classification"]
        TW["Twitter/X Parquet<br/>(177,959 records, WKB geom)"] --> NORM["normalize_datasets.py<br/>Schema & CRS Harmonization"]
        RM["Reddit + Mastodon Parquet<br/>(345,904 records, text-only)"] --> NORM
        NORM -->|"Twitter/X Points<br/>(EPSG:4326)"| TW_CLS["classify_roberta.py<br/>XLM-RoBERTa"]
        NORM -->|"R+M Normalized"| GEO["geoparse_parquet.py<br/>IRCHEL Geoparser (GeoNames)"]
        GEO --> RM_CLS["classify_roberta.py<br/>XLM-RoBERTa + First Toponym"]
        RM -.->|"Exploratory Trial"| LLM["Exploratory LLM Preprocessing<br/>(Joint Relevance + Geolocation)"]
    end

    subgraph Spatial["2. QGIS Spatial Event Detection"]
        H3["Navarra H3 Res 6 Grid<br/>(352 Hexagon Cells)"] --> GI["event_detection_multiplatform.py<br/>Getis-Ord Gi* on Event Ratios<br/>(Queen Contiguity, z >= 1.65, p <= 0.10)"]
        TW_CLS --> GI
        RM_CLS --> GI
        LLM -.-> GI
    end

    subgraph Eval["3. Post-Detection Evaluation"]
        EMS["Copernicus EMSR579<br/>Burnt Reference (26 H3 Cells)"] --> EVAL["h3_evaluation_metrics.py<br/>Exact & K-Ring = 1 Evaluation<br/>Overlay Layer + HTML Report"]
        H3 --> EVAL
        GI -->|"Detected Hotspots"| EVAL
    end
```

---

## Repository Structure

```text
Multi-Platform-GeoSocial-Disaster-Detection/
├── README.md                                     # Project overview, setup, workflow, results & citation
├── CITATION.cff                                  # Citation metadata (GitHub citation widget)
├── LICENSE                                       # MIT License & third-party attribution notices
├── environment.yml                               # Conda environment specification (Python 3.10)
├── requirements.txt                              # pip package requirements
├── docs/
│   ├── Navarra_Multi_Platform_Report.pdf         # Full 4-page formatted & cited IEEE-style project report
│   ├── methodology_and_pipeline.md               # Detailed data schemas, methodology & preprocessing specs
│   └── qgis_processing_guide.md                  # Parameter & reproduction guide for QGIS Processing scripts
├── scripts/
│   ├── preprocessing/
│   │   ├── normalize_datasets.py                 # Step 1: Harmonize Twitter/X and Reddit/Mastodon schemas
│   │   ├── geoparse_parquet.py                   # Step 2: Batch text geoparsing with IRCHEL Geoparser
│   │   └── classify_roberta.py                   # Step 3: XLM-RoBERTa classification & GeoJSON point export
│   └── qgis/
│       ├── event_detection_multiplatform.py      # Step 4: QGIS Algorithm — Multi-Platform Getis-Ord Gi*
│       └── h3_evaluation_metrics.py              # Step 5: QGIS Algorithm — H3 Exact & K-Ring Evaluation
└── src/
    └── nlp/
        └── esda_classification.py                # Transformer classification helpers (XLM-RoBERTa)
```

---

## Installation & Setup

### 1. Python Environment (Preprocessing, Geoparsing & Classification)

Create the Conda environment (recommended for geospatial libraries and CUDA-enabled PyTorch):

```bash
conda env create -f environment.yml
conda activate multiplatform-disaster-detection
```

Or install via `pip` in Python 3.10+:

```bash
pip install -r requirements.txt
```

### 2. Geoparser Models & Gazetteer Setup

Download the multilingual spaCy NER model and initialize the **GeoNames** gazetteer used by the IRCHEL Geoparser:

```bash
python -m spacy download xx_ent_wiki_sm
python -m geoparser download geonames
```

### 3. Disaster-Relatedness Classifier Weights

Download the [`hannybal/disaster-twitter-xlm-roberta-al`](https://huggingface.co/hannybal/disaster-twitter-xlm-roberta-al) model locally before running `classify_roberta.py`:

```bash
huggingface-cli download hannybal/disaster-twitter-xlm-roberta-al \
  --local-dir ./models/disaster-twitter-xlm-roberta-al
```

### 4. QGIS Environment (Spatial Event Detection & H3 Evaluation)

- Install **QGIS 3.28+** (LTR or newer) with the **Processing** plugin enabled.
- Ensure the [`h3`](https://pypi.org/project/h3/) Python library (`v3.x` or `v4.x`, both supported automatically) is installed in QGIS's Python environment (via OSGeo4W Shell on Windows: `pip install h3`).
- Register both scripts under `scripts/qgis/` in **QGIS Processing Toolbox → Scripts → Add Script to Toolbox...** (see [`docs/qgis_processing_guide.md`](docs/qgis_processing_guide.md)).

---

## End-to-End Pipeline Execution

> **Note:** Raw and processed social media files are excluded from this repository due to platform redistribution terms and privacy protections (see [Data Availability](#data-availability--privacy)). Supply your own permitted Parquet datasets matching the expected input columns documented in [`docs/methodology_and_pipeline.md`](docs/methodology_and_pipeline.md).

### Step 1 — Normalize Source Datasets

Harmonize Reddit/Mastodon and Twitter/X Parquet files into a shared schema (`post_id`, `platform`, `dataset`, `period`, `created_at` in UTC, `text`, `language`). All source rows are preserved (`keyword_match` is not filtered); Twitter/X WKB geometries are decoded as `EPSG:4326` and polygon footprints are represented by a single interior point (`representative_point()`).

```bash
python scripts/preprocessing/normalize_datasets.py \
  --reddit-mastodon-input "PATH/TO/navarra_reddit_mastodon_v2_13-29June.parquet" \
  --tweets-input "PATH/TO/Tweets_NavarraSpain_Wildfire_2022.parquet" \
  --output-dir "./Processed_Data/normalized"
```

### Step 2 — Geoparse Reddit & Mastodon Text

Run toponym recognition and GeoNames resolution on the normalized Reddit/Mastodon dataset (Twitter/X records already carry native spatial geometries and skip text geoparsing):

```bash
python scripts/preprocessing/geoparse_parquet.py \
  --batch-size 5000 \
  --spacy-model "xx_ent_wiki_sm" \
  --transformer-model "dguzh/geo-all-distilroberta-v1" \
  --gazetteer "geonames" \
  "./Processed_Data/normalized/navarra_reddit_mastodon_normalized.parquet"
```

### Step 3 — Semantic Disaster-Relatedness Classification

Classify posts with `disaster-twitter-xlm-roberta-al` (`cardiffnlp/twitter-xlm-roberta-base` tokenizer, `batch_size=8`, `max_length=512`, automatic CUDA selection). Exports:
1. Full classified Parquet (`disaster_related = 1` for `LABEL_1`, else `0`), retaining all rows.
2. Point GeoJSON (`EPSG:4326`) containing geocoded posts, selecting the first resolved toponym with valid coordinates.

```bash
python scripts/preprocessing/classify_roberta.py \
  --input-file "./Processed_Data/normalized/navarra_reddit_mastodon_normalized_geocoded.parquet" \
  --model-dir "./models/disaster-twitter-xlm-roberta-al" \
  --output-dir "./Processed_Data/classified"
```

### Step 4 — Spatial Event Detection in QGIS (`Getis-Ord Gi*`)

Open **Processing Toolbox → Social Media Analysis → Event Detection - Method 3 (Getis-Ord Gi\* - Multi-Platform)** (`scripts/qgis/event_detection_multiplatform.py`):
- **Input Social Media Layer(s):** Classified Twitter/X and/or Reddit/Mastodon layers.
- **H3 Grid Polygon Layer:** Navarra H3 Resolution 6 polygon grid (`352` cells, index field `index`).
- **Parameters:** `Baseline Year = 2021`, `Event Year = 2022`, `Z-score >= 1.65`, `P-value <= 0.10`.
- **Platform Filter:** Leave blank for combined multi-platform runs (`ALL` / `LLM_ALL`), or set `twitter` or `reddit,mastodon` for single-group ablation runs.

### Step 5 — Post-Detection Evaluation Against Copernicus EMSR579

Open **Processing Toolbox → Social Media Analysis → H3 Grid Layer Evaluation Metrics (K-Ring)** (`scripts/qgis/h3_evaluation_metrics.py`):
- **Event Detection Layer:** Detected Hotspot Alerts layer from Step 4 (`h3_index`).
- **Ground Reference Layer:** `wildfire_h3_burnt_only` (`26` burnt cells from Copernicus EMSR579).
- **Base Grid Layer:** Complete `352`-cell Navarra H3 Resolution 6 grid (supplies true negatives `TN`).
- **Grid Tolerance (K-Ring):** `1` (evaluates both exact cell matches and 1-ring hexagonal adjacency).
- **Outputs:** Categorized `TP / FP / FN / TN` vector overlay layer + styled HTML evaluation report.

---

## Key Results (2022 Navarra Wildfires Case Study)

Across **523,863** input records (`177,959` Twitter/X; `345,904` Reddit/Mastodon) during the **13–29 June 2021** baseline and **13–29 June 2022** wildfire periods, five platform/preprocessing configurations were evaluated on the **352-cell H3 Resolution 6** Navarra grid against **26 Copernicus EMSR579 burnt-area cells**:

| Configuration | Hotspots | Exact P / R / F1 (%) | K-Ring = 1 Soft P / R / F1 (%) | TP / FP / FN / TN |
| :--- | :---: | :---: | :---: | :---: |
| **`00 Only Tweets`** | 10 | 50.00 / 19.23 / **27.78** | 90.00 / 69.23 / **78.26** | 5 / 5 / 21 / 321 |
| **`01 Only RM (original)`** | 2 | 0.00 / 0.00 / **0.00** | 0.00 / 0.00 / **0.00** | 0 / 2 / 26 / 324 |
| **`02 ALL (original)`** | 10 | 50.00 / 19.23 / **27.78** | 90.00 / 69.23 / **78.26** | 5 / 5 / 21 / 321 |
| **`03 LLM only RM`** | 5 | 40.00 / 7.69 / **12.90** | 80.00 / 38.46 / **51.95** | 2 / 3 / 24 / 323 |
| **`04 LLM_ALL`** | 11 | 54.55 / 23.08 / **32.43** | 100.00 / 84.62 / **91.67** | 6 / 5 / 20 / 321 |

### Main Findings & Methodological Takeaways

- **Standard Supervised Integration (`01 Only RM`, `02 ALL`):** Out of `345,904` Reddit/Mastodon records, IRCHEL recognized toponyms in `132,465` posts and resolved coordinates for `124,215` posts, yet most textual mentions resolved outside Navarra (`only 57` event-period posts fell inside the Navarra grid, `8` classified as disaster-related). Consequently, `R+M` alone yielded zero exact or 1-ring matches, and combining all platforms (`02 ALL`) produced the exact same 10 hotspots as Twitter/X alone.
- **Exploratory LLM Preprocessing (`03 LLM only RM`, `04 LLM_ALL`):** Joint event-specific relevance filtering and contextual location inference retained `145` event-period posts (`44` wildfire-related) in ~10 minutes (compared with ~4h 15m for IRCHEL + XLM-RoBERTa), increasing combined exact F1 from **27.78% to 32.43%** and 1-ring soft F1 from **78.26% to 91.67%**.
- **Interpretive Caution:** Because the exploratory LLM trial modified semantic classification (general disaster-relatedness → Navarra-wildfire relevance) and geolocation (explicit gazetteer lookup → contextual location inference) simultaneously—and inferred coordinates were not independently validated beyond topical human review—these gains are **suggestive rather than causal** and motivate controlled factorial ablations in future work.

---

## Data Availability & Privacy

- **Social Media Datasets:** Raw and processed Twitter/X, Reddit, and Mastodon datasets are **not distributed** in this repository in compliance with platform terms of service and data-protection requirements. In our analysis, Reddit and Mastodon records were pre-pseudonymised (hashed user/post identifiers, masked personal data, and timestamps rounded to the hour in UTC).
- **Satellite Ground Truth:** Copernicus Emergency Management Service reference data for activation **EMSR579** (*Wildfire in Navarra, Spain*, June 2022) are publicly accessible at <https://mapping.emergency.copernicus.eu/activations/EMSR579/>.
- **Model Weights:** [`hannybal/disaster-twitter-xlm-roberta-al`](https://huggingface.co/hannybal/disaster-twitter-xlm-roberta-al) and [`dguzh/geo-all-distilroberta-v1`](https://huggingface.co/dguzh/geo-all-distilroberta-v1) are publicly hosted on Hugging Face.

---

## References

1. **Schmidt, S., Friedemann, M., Hanny, D., Resch, B., Riedlinger, T., & Mühlbauer, M. (2025).** Enhancing satellite-based emergency mapping: Identifying wildfires through geo-social media analysis. *Big Earth Data*, 9(3), 389–411. <https://doi.org/10.1080/20964471.2025.2454526>
2. **Gandhi, S., Badici, M. C., Hanny, D., Schmidt, S., Ahmad, A., & Resch, B. (2026).** Geo-social media beyond Twitter: Comparing retrieval strategies for Reddit, TikTok, Telegram, Mastodon, and Bluesky during the 2024 Central European floods. IT:U Interdisciplinary Transformation University. <https://github.com/IT-U/GSAI_PUBLIC_Multi_Social_Media_Platforms_Flood_Analysis>
3. **Gomes, D., & Purves, R. S. (2026).** *Irchel Geoparser Documentation*. Department of Geography, University of Zurich. <https://docs.geoparser.app/en/latest/index.html>
4. **Hanny, D., Schmidt, S., & Resch, B. (2024).** *Disaster-Twitter-XLM-RoBERTa-AL*. Hugging Face. <https://huggingface.co/hannybal/disaster-twitter-xlm-roberta-al>
5. **Copernicus Emergency Management Service (2022).** *EMSR579: Wildfire in Navarra, Spain*. European Commission, Joint Research Centre. <https://mapping.emergency.copernicus.eu/activations/EMSR579/>

---

## Citation

If you build upon this repository or report, please cite:

```bibtex
@techreport{JaramilloJimenez2026Navarra,
  title       = {Multi-Platform Geo-Social Media Analysis for Disaster Detection: A Case Study of the 2022 Navarra Wildfires},
  author      = {Jaramillo Jimenez, Patricia and Serbin, Evelina},
  institution = {IT:U Interdisciplinary Transformation University},
  address     = {Linz, Austria},
  year        = {2026},
  url         = {https://github.com/PatriciaJaramillo/Multi-Platform-GeoSocial-Disaster-Detection}
}
```
