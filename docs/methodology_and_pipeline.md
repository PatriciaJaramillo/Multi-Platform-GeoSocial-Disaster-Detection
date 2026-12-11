# Detailed Methodology & Data Processing Pipeline

This document specifies the data schemas, preprocessing rules, semantic classification settings, exploratory LLM setup, spatial event-detection equations, and post-detection evaluation metrics implemented in this repository and reported in [`Navarra_Multi_Platform_Report.pdf`](Navarra_Multi_Platform_Report.pdf).

---

## 1. Study Design & Corpus Summary

The workflow evaluates multi-platform geo-social wildfire detection for the **June 2022 Navarra, Spain wildfires**, comparing an event period against a prior-year baseline window:

- **Baseline Window:** 13–29 June 2021
- **Event Window:** 13–29 June 2022
- **Total Records Processed:** `523,863`
  - **Twitter/X (`177,959` rows):** `89,762` baseline + `88,197` event records carrying source WKB `Point` or `Polygon` geometries.
  - **Reddit & Mastodon (`345,904` rows):** `163,886` baseline + `182,018` event text records without native coordinates.
    - *Reddit:* Collected via the Arctic Shift archive across 22 national and regional subreddits (including `r/spain`, `r/Navarra`, `r/Pamplona`, `r/Madrid`, and `r/zaragoza`).
    - *Mastodon:* Retrieved from public local timelines (`mastodon.eus`, `tkz.one`) and hashtag feeds on `mastodon.social`.
    - *Multilingual Retrieval Vocabulary:* Spanish (`incendio`, `incendios forestales`, `humo`, `bomberos`, `desalojo`), Basque (`sute`, `basoko sute`), English (`wildfire`, `wildfires`, `forest fire`), and affected Navarra landmarks (`Sierra de la Culebra`, `San Martín de Unx`, `Sierra de Leyre`, `Sierra de Leire`). Generic terms such as `fuego` were excluded to limit noise.
    - *Pseudonymisation:* Usernames and post IDs were replaced with hashed identifiers, PII was masked, and timestamps were rounded to the hour in UTC prior to analysis.

---

## 2. Dataset Normalization (`scripts/preprocessing/normalize_datasets.py`)

`normalize_datasets.py` harmonizes heterogeneous source Parquet files into a unified schema without dropping non-keyword rows (`keyword_match` is **not** filtered) or imposing extra day-level filters.

### Required Input Columns

| Dataset | Required Source Columns |
| :--- | :--- |
| **Reddit / Mastodon** (`--reddit-mastodon-input`) | `post_code`, `platform`, `period`, `date_hour`, `text` |
| **Twitter / X** (`--tweets-input`) | `message_id`, `date`, `text`, `tweet_lang`, `geom` (hex-encoded WKB) |

### Harmonized Output Schema

| Output Field | Reddit / Mastodon Mapping | Twitter / X Mapping |
| :--- | :--- | :--- |
| `post_id` | `post_code` cast to string | `message_id` cast to string |
| `platform` | Lowercased `platform` (`reddit` / `mastodon`) | Constant `"twitter"` |
| `dataset` | `"navarra_reddit_mastodon"` | `"navarra_tweets"` |
| `period` | Preserved string (`baseline` / `event`) | `NA` (resolved from `created_at` year in QGIS) |
| `created_at` | `date_hour` parsed directly as `UTC` | Naive `date` localized to `Europe/Madrid` and converted to `UTC` |
| `text` | Nulls filled with `""` | Nulls filled with `""` |
| `language` | `NA` (not supplied in source) | Mapped from `tweet_lang` |
| `geometry` | None (geoparsed from text in Step 2) | Decoded WKB (`EPSG:4326`); `Point` kept, `Polygon`/`MultiPolygon` converted via `representative_point()` |

> **Spatial Semantics Note:** Converting Twitter/X polygon place footprints via `representative_point()` assigns one guaranteed-interior point per tweet rather than enumerating or distributing a post across multiple overlapping H3 cells. Original WKB strings (`source_geom_wkb`) and geometry types (`source_geom_type`) are preserved for traceability.

---

## 3. Text Geoparsing (`scripts/preprocessing/geoparse_parquet.py`)

Because Reddit and Mastodon posts lack native coordinates, `geoparse_parquet.py` extracts and resolves textual place mentions using the **IRCHEL Geoparser**:

- **NER Model:** spaCy `xx_ent_wiki_sm`
- **Candidate Reranker:** SentenceTransformer `dguzh/geo-all-distilroberta-v1`
- **Gazetteer:** `geonames`
- **Batch Size:** `5,000` documents per batch (with explicit Python GC and `torch.cuda.empty_cache()` between batches)

For every row, the output Parquet (`*_geocoded.parquet`) appends `geocoded_dict`:

```json
{
  "text": "Post text...",
  "toponyms": [
    {
      "text": "San Martín de Unx",
      "start_char": 14,
      "end_char": 31,
      "loc_name": "San Martín de Unx",
      "country_name": "Spain",
      "latitude": 42.525,
      "longitude": -1.561,
      "score": 0.94
    }
  ]
}
```

### Corpus Geoparsing Breakdown (Reddit & Mastodon)

- **Total input posts:** `345,904`
- **Posts with >= 1 recognized toponym:** `132,465` (`213,439` had no recognized place mention)
- **Posts with >= 1 resolved coordinate pair:** `124,215` (`8,250` had recognized toponyms without resolved coordinates)
- **2022 Event-Period Posts Falling Inside Navarra H3 Grid:** `57` (`8` classified as disaster-related)

---

## 4. Semantic Classification & Point Export (`scripts/preprocessing/classify_roberta.py`)

`classify_roberta.py` invokes `classify_disaster_relatedness()` from `src/nlp/esda_classification.py`:

- **Model:** `hannybal/disaster-twitter-xlm-roberta-al` (supplied via local `--model-dir`)
- **Tokenizer:** `cardiffnlp/twitter-xlm-roberta-base`
- **Inference Settings:** `batch_size = 8`, `max_length = 512`, `padding = "max_length"`, `truncation = "longest_first"`, automatic `cuda` / `cpu` selection.
- **Label Rule:** Highest-scoring class `LABEL_1` maps to `disaster_related = 1`; otherwise `0`. Note that `clean_bert` is not applied in this runner, and emotion/sentiment helpers in `esda_classification.py` are not invoked.

### Dual Export Behavior

1. **Full Classified Parquet (`*_classified.parquet`):** Preserves all `345,904` rows (including un-geocoded posts) with the `disaster_related` column.
2. **Geocoded Point GeoJSON (`*_classified.geojson`, `EPSG:4326`):** Retains rows with at least one resolved toponym and assigns each post a single point using **first-resolved-toponym extraction** (`extract_first_resolved_toponym`)—selecting the first toponym entry in `geocoded_dict["toponyms"]` that contains non-null `latitude` and `longitude`, without confidence ranking or score thresholding.

---

## 5. Exploratory LLM Preprocessing Trial

To investigate whether the absence of Reddit/Mastodon hotspot matches under the standard pipeline stemmed from the underlying posts or from general-disaster classification + literal toponym geoparsing, an exploratory zero-shot trial was conducted on `navarra_reddit_mastodon_v2_13-29June.parquet` using **Gemini 4 Neon (High)** in Antigravity (~10 minutes total runtime vs. ~4 hours 15 minutes for IRCHEL + XLM-RoBERTa).

The zero-shot prompt instructed the agent to jointly:
1. Identify posts specifically relevant to the **2022 Navarra wildfires** (`1` vs `0`), and
2. Resolve explicit place mentions or infer the most probable wildfire geolocation when an explicit toponym was absent.

The resulting GeoJSON (`navarra_reddit_mastodon_raw_llm_classified_geoparsed.geojson`) contained `145` event-period posts inside the study area (`44` labeled wildfire-related). Manual human review verified topical relevance to the Navarra wildfires, though inferred coordinates were **not** independently validated against ground-truth post origins. Because classification scope and geolocation strategy changed simultaneously, this trial is reported strictly as an exploratory benchmark.

---

## 6. Spatial Aggregation & Getis-Ord Gi\* Event Detection (`scripts/qgis/event_detection_multiplatform.py`)

1. **H3 Spatial Lookup:** Eligible baseline (2021) and event-year (2022) posts are projected to the CRS of the **Uber H3 Resolution 6** polygon grid (`352` cells covering Navarra) and assigned to one H3 cell via spatial point-in-polygon lookup (using centroids if polygon features are supplied directly).
2. **Event Ratio Computation:** For every active H3 cell $i$ with `ev_total` $> 0$:
   $$r_i = \frac{\text{ev\_disaster}_i}{\text{ev\_total}_i}$$
3. **Queen Contiguity Neighborhood:** Each cell's spatial weight $w_{ij} \in \{0, 1\}$ equals `1` for the focal cell itself ($i = j$) and all H3 cells sharing an edge or vertex with cell $i$.
4. **Local Getis-Ord $G_i^*$ Statistic:** Computed over cell event ratios $r_j$ across all active event cells $N$, yielding a local $z$-score and one-sided normal-tail $p$-value.
5. **Hotspot Alert Rule:** Cell $i$ is flagged as a wildfire hotspot (`alert = 1`) if and only if:
   - $\text{ev\_total}_i > \text{median}(\text{base\_total})$ across active cells,
   - $z_i \ge 1.65$, and
   - $p_i \le 0.10$.

---

## 7. Ground Truth & Post-Detection Evaluation (`scripts/qgis/h3_evaluation_metrics.py`)

### Copernicus EMSR579 Reference Layer

Grading products (`areaOfInterestA`, `observedEventA`, `naturalLandUseA`, `imageFootprintA`, `_source_`) from Copernicus EMS activation **EMSR579** were projected to **ETRS89-LAEA Europe (`EPSG:3035`)** and intersected with Uber H3 grids over Navarra. At **H3 Resolution 6** (`navarra_wildfire_2022_h3_res6_gt.gpkg`):
- **Universe Base Grid:** `352` H3 cells covering Navarra
- **Positive Burnt Reference (`wildfire_h3_burnt_only`):** `26` H3 cells with `burnt_area_ha > 0` (`is_burnt = True`)

### Exact & K-Ring = 1 Soft Metrics

Let $D$ denote the set of detected hotspot H3 indices, $G$ the set of burnt ground-truth H3 indices (`|G| = 26`), and $U$ the 352-cell base grid universe:

- **Exact Match Counts:**
  - $\text{TP} = |D \cap G|$, $\quad \text{FP} = |D \setminus G|$, $\quad \text{FN} = |G \setminus D|$, $\quad \text{TN} = |U \setminus (D \cup G)|$
  - $\text{Precision} = \frac{\text{TP}}{\text{TP} + \text{FP}}$, $\quad \text{Recall} = \frac{\text{TP}}{\text{TP} + \text{FN}}$, $\quad \text{F1} = \frac{2 \cdot \text{Precision} \cdot \text{Recall}}{\text{Precision} + \text{Recall}}$
- **K-Ring = 1 Soft Metrics (`GRID_TOLERANCE = 1`):**
  - Let $\text{Disk}_1(S) = \bigcup_{c \in S} \text{grid\_disk}(c, 1)$ expand an H3 cell set by one hexagonal ring step.
  - $\text{Soft Precision} = \frac{|D \cap \text{Disk}_1(G)|}{|D|}$ (share of detected hotspots within 1 H3 step of burnt area)
  - $\text{Soft Recall} = \frac{|G \cap \text{Disk}_1(D)|}{|G|}$ (share of burnt cells within 1 H3 step of a detected hotspot)
  - $\text{Soft F1} = \frac{2 \cdot \text{Soft Precision} \cdot \text{Soft Recall}}{\text{Soft Precision} + \text{Soft Recall}}$

In addition to Precision, Recall, and F1, the generated HTML evaluation report computes **Jaccard Index (IoU)**, **Accuracy**, **Specificity**, **False Positive Rate (FPR)**, **Matthews Correlation Coefficient (MCC)**, and **Cohen's Kappa ($\kappa$)**.
