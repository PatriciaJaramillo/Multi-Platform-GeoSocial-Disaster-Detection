# -*- coding: utf-8 -*-

"""
QGIS Processing Algorithm: Event Detection - Method 3 (Getis-Ord Gi* - Multi-Platform)
Author: Antigravity
Description: Multi-platform extension of Event Detection Method 3 (Getis-Ord Gi*)
supporting heterogeneous social media datasets (Tweets, Reddit, Mastodon, and other
platforms) with differing schemas.

Key enhancements over the original single-platform Tweets script:
1. Multi-layer input: accepts one or more classified social media layers directly
   (e.g., Tweets Point + Tweets Polygon + Reddit/Mastodon Point) OR a single
   pre-merged / pre-joined layer.
2. Optional H3 Grid Polygon Layer: performs automatic centroid extraction (for
   polygon posts) and spatial joining to H3 cells inside the algorithm, avoiding
   manual spatial-join errors and automatically filtering out geoparsed points
   outside the study area.
3. Multi-schema field mapping: resolves date fields (e.g., created_at, date,
   date_hour, plus optional period fallback) and disaster classification fields
   (e.g., classification_label='LABEL_1', disaster_related=1, classification_status=1)
   per feature so mixed-schema layers work together seamlessly.
4. Platform tracking & optional filtering: tracks per-platform counts (Twitter,
   Reddit, Mastodon, Other) per H3 cell and optionally filters to specific
   platforms for single- vs multi-platform comparison experiments.
5. Backward-compatible alert schema: preserves all original Method 3 output fields
   (h3_index, base_total, ev_disaster, ev_total, ratio_event, z_score, p_value,
   med_base, alert) for Phase 5 evaluation compatibility, plus platform breakdown
   attributes and an optional full H3 grid statistics output.
"""

import math
import re
import statistics

from qgis.PyQt.QtCore import QCoreApplication, QVariant
from qgis.core import (
    NULL,
    QgsCoordinateTransform,
    QgsFeature,
    QgsFeatureSink,
    QgsField,
    QgsFields,
    QgsGeometry,
    QgsProcessing,
    QgsProcessingAlgorithm,
    QgsProcessingException,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterFeatureSink,
    QgsProcessingParameterFeatureSource,
    QgsProcessingParameterMultipleLayers,
    QgsProcessingParameterNumber,
    QgsProcessingParameterString,
    QgsSpatialIndex,
    QgsWkbTypes,
)

YEAR_PATTERN = re.compile(r"(?<!\d)(20\d{2}|19\d{2})(?!\d)")
DEFAULT_H3_CANDIDATES = ("index", "h3_index", "h3_id", "h3", "grid_id")
POST_ID_CANDIDATES = ("post_id", "post_code", "message_id", "id")
SOURCE_CANDIDATES = ("source", "dataset", "data_source")
TEXT_CANDIDATES = ("text", "message", "body")
TWITTER_HINT_FIELDS = ("message_id", "tweet_lang", "retweets", "tweet_favorites")


def is_null_value(val):
    """Return True if a QGIS attribute value is null, None, or NaN."""
    if val is None or val == NULL:
        return True
    if isinstance(val, float) and math.isnan(val):
        return True
    return False


def parse_csv_tokens(raw_text):
    """Split a comma-separated parameter string into stripped non-empty tokens."""
    if not raw_text:
        return []
    return [tok.strip() for tok in str(raw_text).split(",") if tok.strip()]


def normalize_label_token(val):
    """Normalize a classification value (int, float, bool, string) for matching."""
    if is_null_value(val):
        return ""
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if val.is_integer():
            return str(int(val))
        return str(val).strip().lower()
    s = str(val).strip().lower()
    if s in ("1.0", "0.0"):
        return s[0]
    return s


def extract_year(date_val):
    """Robust 4-digit year extraction from QDateTime/QDate/datetime/int/string."""
    if is_null_value(date_val):
        return None

    # 1. Try QDateTime / QDate / Python datetime objects directly
    try:
        if hasattr(date_val, "isValid") and callable(date_val.isValid):
            if not date_val.isValid():
                return None
        if hasattr(date_val, "date") and callable(date_val.date):
            qdate = date_val.date()
            if hasattr(qdate, "year") and callable(qdate.year):
                yr = qdate.year()
                if 1900 <= yr <= 2099:
                    return int(yr)
        elif hasattr(date_val, "year"):
            yr = date_val.year() if callable(date_val.year) else date_val.year
            if isinstance(yr, int) and 1900 <= yr <= 2099:
                return int(yr)
    except Exception:
        pass

    # 2. Handle pure numeric year values
    if isinstance(date_val, (int, float)):
        yr = int(date_val)
        if 1900 <= yr <= 2099:
            return yr

    # 3. String regex fallback (ISO strings, QDateTime strings, etc.)
    try:
        date_str = str(date_val).strip()
        if not date_str:
            return None
        match = YEAR_PATTERN.search(date_str)
        if match:
            return int(match.group(1))
    except Exception:
        pass

    return None


def resolve_first_value(feat, field_map_lower, candidate_names):
    """Return (value, matched_field_name) for the first non-null candidate field."""
    for cand in candidate_names:
        actual = field_map_lower.get(cand.lower())
        if actual is None:
            continue
        val = feat[actual]
        if is_null_value(val):
            continue
        if isinstance(val, str) and not val.strip():
            continue
        return val, actual
    return None, None


def detect_platform(feat, field_map_lower, platform_field, layer_name):
    """Determine normalized social media platform name for a feature."""
    # 1. Explicit platform attribute
    if platform_field:
        actual = field_map_lower.get(platform_field.lower())
        if actual is not None:
            val = feat[actual]
            if not is_null_value(val):
                p = str(val).strip().lower()
                if p:
                    if p in ("x", "tweet", "tweets"):
                        return "twitter"
                    return p

    # 2. Twitter-specific schema fields populated on this feature
    for hint in TWITTER_HINT_FIELDS:
        actual = field_map_lower.get(hint)
        if actual is not None and not is_null_value(feat[actual]):
            return "twitter"

    # 3. Source field heuristics (e.g. r/spain, mastodon.eus)
    src_val, _ = resolve_first_value(feat, field_map_lower, SOURCE_CANDIDATES)
    if src_val is not None:
        src_low = str(src_val).strip().lower()
        if src_low.startswith("r/"):
            return "reddit"
        if "mastodon" in src_low:
            return "mastodon"
        if "twitter" in src_low:
            return "twitter"

    # 4. Layer name fallback
    lname = (layer_name or "").lower()
    has_tw = "tweet" in lname or "twitter" in lname
    has_rd = "reddit" in lname
    has_ms = "mastodon" in lname
    if has_tw and not has_rd and not has_ms:
        return "twitter"
    if has_rd and not has_tw and not has_ms:
        return "reddit"
    if has_ms and not has_tw and not has_rd:
        return "mastodon"

    return "unknown"


def to_match_point(geom):
    """Convert a feature geometry to a single point for H3 polygon lookup."""
    if geom is None or geom.isEmpty():
        return None
    gtype = QgsWkbTypes.geometryType(geom.wkbType())
    if gtype == QgsWkbTypes.PointGeometry:
        if QgsWkbTypes.isMultiType(geom.wkbType()):
            c = geom.centroid()
            return c if not c.isEmpty() else geom
        return geom
    # Polygon / Line -> centroid (matches Phase 3 methodology), fallback to pointOnSurface
    c = geom.centroid()
    if c is not None and not c.isEmpty():
        return c
    p = geom.pointOnSurface()
    if p is not None and not p.isEmpty():
        return p
    return None


def try_h3_to_polygon(h3_id):
    """Optional fallback: reconstruct an H3 hexagon QgsGeometry if h3 is installed."""
    try:
        import h3
    except ImportError:
        return None

    try:
        if hasattr(h3, "cell_to_boundary"):
            # h3 v4 returns list of (lat, lng) tuples
            boundary = h3.cell_to_boundary(h3_id)
            ring = [(lng, lat) for lat, lng in boundary]
        elif hasattr(h3, "h3_to_geo_boundary"):
            # h3 v3
            ring = list(h3.h3_to_geo_boundary(h3_id, geo_json=True))
        else:
            return None
        if not ring:
            return None
        if ring[0] != ring[-1]:
            ring.append(ring[0])
        coords = ", ".join(f"{x} {y}" for x, y in ring)
        return QgsGeometry.fromWkt(f"POLYGON(({coords}))")
    except Exception:
        return None


def make_field(name, qvariant_type, length=0, precision=0):
    """Create a QgsField cleanly across QGIS 3.x builds."""
    if length > 0 or precision > 0:
        return QgsField(name, qvariant_type, len=length, prec=precision)
    return QgsField(name, qvariant_type)


class EventDetectionMethod3MultiPlatform(QgsProcessingAlgorithm):
    # Parameter identifiers
    INPUT_LAYERS = "INPUT_LAYERS"
    H3_GRID = "H3_GRID"
    H3_INDEX_FIELD = "H3_INDEX_FIELD"
    DATE_FIELDS = "DATE_FIELDS"
    LABEL_FIELDS = "LABEL_FIELDS"
    DISASTER_VALUES = "DISASTER_VALUES"
    PLATFORM_FIELD = "PLATFORM_FIELD"
    PLATFORM_FILTER = "PLATFORM_FILTER"
    BASELINE_YEAR = "BASELINE_YEAR"
    EVENT_YEAR = "EVENT_YEAR"
    Z_THRESHOLD = "Z_THRESHOLD"
    P_THRESHOLD = "P_THRESHOLD"
    DEDUPLICATE_POSTS = "DEDUPLICATE_POSTS"

    OUTPUT = "OUTPUT"
    OUTPUT_ALL_CELLS = "OUTPUT_ALL_CELLS"
    OUTPUT_EVENT_ALL = "OUTPUT_EVENT_ALL"
    OUTPUT_EVENT_DISASTER = "OUTPUT_EVENT_DISASTER"

    def tr(self, string):
        return QCoreApplication.translate("Processing", string)

    def createInstance(self):
        return EventDetectionMethod3MultiPlatform()

    def name(self):
        return "event_detection_method3_multiplatform"

    def displayName(self):
        return self.tr("Event Detection - Method 3 (Getis-Ord Gi* - Multi-Platform)")

    def group(self):
        return self.tr("Social Media Analysis")

    def groupId(self):
        return "socialmediaanalysis"

    def shortHelpString(self):
        return self.tr(
            "Implements Method 3 (Getis-Ord Gi*) for disaster event detection across "
            "multiple social media platforms (Tweets, Reddit, Mastodon, etc.).\n\n"
            "HOW TO RUN:\n"
            "Option A (Recommended — no manual spatial join needed):\n"
            "  1. In 'Input Social Media Layer(s)', select one or more classified post layers "
            "(e.g., Tweets Point + Tweets Polygon + Reddit/Mastodon Point).\n"
            "  2. In 'H3 Grid Polygon Layer', select your H3 hexagon grid layer (e.g., the H3 "
            "grid with field 'index'). Polygon posts are automatically converted to centroids "
            "and spatially matched to H3 cells; points outside the H3 grid are ignored.\n\n"
            "Option B (Pre-joined layer, same workflow as original script):\n"
            "  Leave 'H3 Grid Polygon Layer' empty and pass a layer that already has an H3 "
            "index field plus post date and disaster label fields.\n\n"
            "AUTOMATIC MULTI-SCHEMA SUPPORT:\n"
            "- Date fields checked per feature (default): created_at, date, date_hour "
            "(with fallback to 'period' = baseline/event if date is missing).\n"
            "- Disaster label fields checked per feature (default): classification_label, "
            "disaster_related, classification_status.\n"
            "- Positive disaster values (default): LABEL_1, 1, true.\n"
            "- Platform detection: reads 'platform' field if present, else infers 'twitter' "
            "from Twitter fields/layer name.\n\n"
            "OUTPUTS:\n"
            "1. Disaster Alerts (Hotspots): H3 cells passing ev_total > median(base_total), "
            "z_score >= threshold, and p_value <= threshold, with per-platform counts.\n"
            "2. All Aggregated H3 Cells (optional): every active H3 cell with Gi* statistics.\n"
            "3. All Event Posts (optional): unified post layer for the event year.\n"
            "4. Disaster Event Posts (optional): unified disaster-labeled posts for the event year."
        )

    def initAlgorithm(self, config=None):
        self.addParameter(
            QgsProcessingParameterMultipleLayers(
                self.INPUT_LAYERS,
                self.tr("Input Social Media Layer(s) (Tweets / Reddit / Mastodon)"),
                layerType=QgsProcessing.TypeVectorAnyGeometry,
            )
        )
        self.addParameter(
            QgsProcessingParameterFeatureSource(
                self.H3_GRID,
                self.tr("H3 Grid Polygon Layer (optional — recommended if inputs lack H3 index)"),
                [QgsProcessing.TypeVectorPolygon],
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.H3_INDEX_FIELD,
                self.tr("H3 Index Field Name (blank = auto-detect index / h3_index)"),
                defaultValue="index",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.DATE_FIELDS,
                self.tr("Date Field Candidate(s) (comma-separated, checked in order)"),
                defaultValue="created_at, date, date_hour",
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.LABEL_FIELDS,
                self.tr("Disaster Label Field Candidate(s) (comma-separated, checked in order)"),
                defaultValue="classification_label, disaster_related, classification_status",
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.DISASTER_VALUES,
                self.tr("Positive Disaster Label Value(s) (comma-separated, case-insensitive)"),
                defaultValue="LABEL_1, 1, true",
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.PLATFORM_FIELD,
                self.tr("Platform Field Name (optional — auto-infers twitter if missing)"),
                defaultValue="platform",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.PLATFORM_FILTER,
                self.tr("Filter to Platform(s) (optional, e.g. twitter,reddit,mastodon; blank = all)"),
                defaultValue="",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.BASELINE_YEAR,
                self.tr("Baseline Year"),
                type=QgsProcessingParameterNumber.Integer,
                defaultValue=2021,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.EVENT_YEAR,
                self.tr("Event Year"),
                type=QgsProcessingParameterNumber.Integer,
                defaultValue=2022,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.Z_THRESHOLD,
                self.tr("Z-score Significance Threshold (z >=)"),
                type=QgsProcessingParameterNumber.Double,
                defaultValue=1.65,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.P_THRESHOLD,
                self.tr("P-value Significance Threshold (p <=)"),
                type=QgsProcessingParameterNumber.Double,
                defaultValue=0.10,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.DEDUPLICATE_POSTS,
                self.tr("Deduplicate posts per H3 cell by post ID (recommended for multi-toponym layers)"),
                defaultValue=False,
            )
        )

        # Outputs
        self.addParameter(
            QgsProcessingParameterFeatureSink(
                self.OUTPUT,
                self.tr("Disaster Alerts (Hotspots)"),
            )
        )
        self.addParameter(
            QgsProcessingParameterFeatureSink(
                self.OUTPUT_ALL_CELLS,
                self.tr("All Aggregated H3 Cells (with Gi* Stats)"),
                optional=True,
                createByDefault=False,
            )
        )
        self.addParameter(
            QgsProcessingParameterFeatureSink(
                self.OUTPUT_EVENT_ALL,
                self.tr("All Event Posts (Event Year)"),
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterFeatureSink(
                self.OUTPUT_EVENT_DISASTER,
                self.tr("Disaster Event Posts (Event Year)"),
                optional=True,
            )
        )

    def _build_cell_output_fields(self):
        """Schema for Disaster Alerts and All Aggregated H3 Cells layers."""
        fields = QgsFields()
        # Core Method 3 fields (exact compatibility with Phase 5 evaluation)
        fields.append(make_field("h3_index", QVariant.String))
        fields.append(make_field("base_total", QVariant.Int))
        fields.append(make_field("ev_disaster", QVariant.Int))
        fields.append(make_field("ev_total", QVariant.Int))
        fields.append(make_field("ratio_event", QVariant.Double, 10, 6))
        fields.append(make_field("z_score", QVariant.Double, 10, 4))
        fields.append(make_field("p_value", QVariant.Double, 10, 4))
        fields.append(make_field("med_base", QVariant.Double, 10, 2))
        fields.append(make_field("alert", QVariant.Int))
        # Multi-platform breakdown fields
        fields.append(make_field("tw_base", QVariant.Int))
        fields.append(make_field("tw_ev_tot", QVariant.Int))
        fields.append(make_field("tw_ev_dis", QVariant.Int))
        fields.append(make_field("rd_base", QVariant.Int))
        fields.append(make_field("rd_ev_tot", QVariant.Int))
        fields.append(make_field("rd_ev_dis", QVariant.Int))
        fields.append(make_field("ms_base", QVariant.Int))
        fields.append(make_field("ms_ev_tot", QVariant.Int))
        fields.append(make_field("ms_ev_dis", QVariant.Int))
        fields.append(make_field("oth_base", QVariant.Int))
        fields.append(make_field("oth_ev_tot", QVariant.Int))
        fields.append(make_field("oth_ev_dis", QVariant.Int))
        fields.append(make_field("platforms", QVariant.String))
        fields.append(make_field("dis_plats", QVariant.String))
        fields.append(make_field("n_plats", QVariant.Int))
        return fields

    def _build_unified_post_fields(self):
        """Unified schema for exported event posts across heterogeneous platforms."""
        fields = QgsFields()
        fields.append(make_field("h3_index", QVariant.String))
        fields.append(make_field("platform", QVariant.String))
        fields.append(make_field("post_id", QVariant.String))
        fields.append(make_field("date_str", QVariant.String))
        fields.append(make_field("year", QVariant.Int))
        fields.append(make_field("is_disaster", QVariant.Int))
        fields.append(make_field("label_raw", QVariant.String))
        fields.append(make_field("source", QVariant.String))
        fields.append(make_field("text", QVariant.String))
        fields.append(make_field("src_layer", QVariant.String))
        return fields

    def _find_h3_field_in_fields(self, field_map_lower, preferred_name):
        """Find H3 index field name using preferred name then standard candidates."""
        candidates = []
        if preferred_name:
            candidates.append(preferred_name.strip())
        for c in DEFAULT_H3_CANDIDATES:
            if c.lower() not in [x.lower() for x in candidates]:
                candidates.append(c)
        for cand in candidates:
            actual = field_map_lower.get(cand.lower())
            if actual is not None:
                return actual
        return None

    def processAlgorithm(self, parameters, context, feedback):
        # 1. Retrieve parameters
        input_layers = self.parameterAsLayerList(parameters, self.INPUT_LAYERS, context)
        if not input_layers:
            raise QgsProcessingException(
                "No input social media layers were selected. Please select at least one "
                "classified Tweets, Reddit, or Mastodon layer."
            )

        h3_grid_source = self.parameterAsSource(parameters, self.H3_GRID, context)
        h3_index_pref = self.parameterAsString(parameters, self.H3_INDEX_FIELD, context).strip()
        date_candidates = parse_csv_tokens(
            self.parameterAsString(parameters, self.DATE_FIELDS, context)
        )
        label_candidates = parse_csv_tokens(
            self.parameterAsString(parameters, self.LABEL_FIELDS, context)
        )
        disaster_values_raw = parse_csv_tokens(
            self.parameterAsString(parameters, self.DISASTER_VALUES, context)
        )
        disaster_values_norm = {normalize_label_token(v) for v in disaster_values_raw}
        platform_field = self.parameterAsString(parameters, self.PLATFORM_FIELD, context).strip()
        platform_filter_set = {
            tok.lower()
            for tok in parse_csv_tokens(
                self.parameterAsString(parameters, self.PLATFORM_FILTER, context)
            )
        }
        baseline_year = self.parameterAsInt(parameters, self.BASELINE_YEAR, context)
        event_year = self.parameterAsInt(parameters, self.EVENT_YEAR, context)
        z_threshold = self.parameterAsDouble(parameters, self.Z_THRESHOLD, context)
        p_threshold = self.parameterAsDouble(parameters, self.P_THRESHOLD, context)
        deduplicate_posts = self.parameterAsBool(parameters, self.DEDUPLICATE_POSTS, context)

        if not date_candidates:
            date_candidates = ["created_at", "date", "date_hour"]
        if not label_candidates:
            label_candidates = ["classification_label", "disaster_related", "classification_status"]
        if not disaster_values_norm:
            disaster_values_norm = {"label_1", "1", "true"}

        # 2. Validate input layers early and catch common H3-count-grid mistake
        for layer in input_layers:
            if layer is None:
                raise QgsProcessingException("One of the selected input layers is invalid.")
            fnames = [f.name() for f in layer.fields()]
            fmap_lower = {f.lower(): f for f in fnames}

            has_date = any(c.lower() in fmap_lower for c in date_candidates) or ("period" in fmap_lower)
            has_label = any(c.lower() in fmap_lower for c in label_candidates)

            if not has_date or not has_label:
                if "count" in fmap_lower and any(c in fmap_lower for c in DEFAULT_H3_CANDIDATES):
                    raise QgsProcessingException(
                        f"Input layer '{layer.name()}' appears to be an aggregated H3 grid/count "
                        f"layer (available fields: {', '.join(fnames)}) without post-level dates "
                        f"or disaster labels. Put this H3 grid in the 'H3 Grid Polygon Layer' "
                        f"parameter, and put your classified Tweets / Reddit / Mastodon layer(s) "
                        f"in 'Input Social Media Layer(s)'."
                    )
                missing_parts = []
                if not has_date:
                    missing_parts.append(
                        f"none of the date fields ({', '.join(date_candidates)}) or 'period'"
                    )
                if not has_label:
                    missing_parts.append(
                        f"none of the disaster label fields ({', '.join(label_candidates)})"
                    )
                raise QgsProcessingException(
                    f"Input layer '{layer.name()}' is missing required fields: "
                    f"{' and '.join(missing_parts)}. Available fields: {', '.join(fnames)}"
                )

            if h3_grid_source is None:
                found_h3 = self._find_h3_field_in_fields(fmap_lower, h3_index_pref)
                if found_h3 is None:
                    raise QgsProcessingException(
                        f"Input layer '{layer.name()}' does not contain an H3 index field "
                        f"(checked '{h3_index_pref or 'index'}' and {', '.join(DEFAULT_H3_CANDIDATES)}). "
                        f"Either provide the 'H3 Grid Polygon Layer' parameter so the algorithm "
                        f"spatially joins posts to H3 cells automatically, or pre-join your layer "
                        f"to an H3 grid first. Available fields: {', '.join(fnames)}"
                    )

        # 3. Prepare H3 grid spatial index if H3_GRID is provided
        grid_cells = {}  # fid -> (h3_id, QgsGeometry)
        grid_spatial_index = None
        if h3_grid_source is not None:
            feedback.setProgressText("Indexing H3 Grid Polygon Layer...")
            grid_fnames = [f.name() for f in h3_grid_source.fields()]
            grid_fmap_lower = {f.lower(): f for f in grid_fnames}
            grid_h3_field = self._find_h3_field_in_fields(grid_fmap_lower, h3_index_pref)
            if grid_h3_field is None:
                raise QgsProcessingException(
                    f"H3 Grid Polygon Layer does not contain an H3 index field "
                    f"(checked '{h3_index_pref or 'index'}' and {', '.join(DEFAULT_H3_CANDIDATES)}). "
                    f"Available fields: {', '.join(grid_fnames)}"
                )

            grid_spatial_index = QgsSpatialIndex()
            grid_fid = 0
            for gfeat in h3_grid_source.getFeatures():
                if feedback.isCanceled():
                    return {}
                raw_h3 = gfeat[grid_h3_field]
                if is_null_value(raw_h3):
                    continue
                h3_id = str(raw_h3).strip()
                if not h3_id:
                    continue
                geom = gfeat.geometry()
                if geom is None or geom.isEmpty():
                    continue
                idx_feat = QgsFeature(grid_fid)
                idx_feat.setGeometry(geom)
                grid_spatial_index.addFeature(idx_feat)
                grid_cells[grid_fid] = (h3_id, QgsGeometry(geom))
                grid_fid += 1

            if not grid_cells:
                raise QgsProcessingException(
                    "The H3 Grid Polygon Layer contains no valid polygon features with H3 IDs."
                )

            feedback.pushInfo(
                f"Indexed {len(grid_cells):,} H3 grid cells using field '{grid_h3_field}'."
            )
            target_crs = h3_grid_source.sourceCrs()
            cell_out_wkb = h3_grid_source.wkbType()
            post_out_wkb = QgsWkbTypes.Point
        else:
            target_crs = input_layers[0].crs()
            cell_out_wkb = input_layers[0].wkbType()
            post_out_wkb = input_layers[0].wkbType()

        # 4. Prepare output sinks
        out_cell_fields = self._build_cell_output_fields()
        (sink_alert, dest_id_alert) = self.parameterAsSink(
            parameters,
            self.OUTPUT,
            context,
            out_cell_fields,
            cell_out_wkb,
            target_crs,
        )
        if sink_alert is None:
            raise QgsProcessingException("Failed to create the Disaster Alerts output sink.")

        (sink_all_cells, dest_id_all_cells) = self.parameterAsSink(
            parameters,
            self.OUTPUT_ALL_CELLS,
            context,
            out_cell_fields,
            cell_out_wkb,
            target_crs,
        )

        # For event post exports, use unified schema when combining layers or using H3_GRID
        use_unified_post_schema = (len(input_layers) > 1) or (h3_grid_source is not None)
        post_fields = (
            self._build_unified_post_fields()
            if use_unified_post_schema
            else input_layers[0].fields()
        )

        (sink_event_all, dest_id_event_all) = self.parameterAsSink(
            parameters,
            self.OUTPUT_EVENT_ALL,
            context,
            post_fields,
            post_out_wkb,
            target_crs,
        )
        (sink_event_disaster, dest_id_event_disaster) = self.parameterAsSink(
            parameters,
            self.OUTPUT_EVENT_DISASTER,
            context,
            post_fields,
            post_out_wkb,
            target_crs,
        )

        # 5. Aggregate records across all input layers
        total_features_est = sum(max(0, lyr.featureCount()) for lyr in input_layers)
        processed_count = 0

        h3_cells = {}
        seen_post_keys = set()  # (h3_id, year, platform, post_id) if deduplicate_posts is True
        platform_stats = {}  # platform -> {'base': 0, 'ev_tot': 0, 'ev_dis': 0}

        stats_skipped_outside = 0
        stats_skipped_no_date = 0
        stats_skipped_other_year = 0
        stats_skipped_platform = 0
        stats_skipped_dup = 0
        stats_skipped_no_h3 = 0
        warned_point_cells = False

        feedback.setProgressText("Aggregating social media posts across input layer(s)...")

        for layer in input_layers:
            if feedback.isCanceled():
                return {}

            layer_name = layer.name()
            fnames = [f.name() for f in layer.fields()]
            fmap_lower = {f.lower(): f for f in fnames}
            layer_h3_field = (
                None
                if h3_grid_source is not None
                else self._find_h3_field_in_fields(fmap_lower, h3_index_pref)
            )
            period_field = fmap_lower.get("period")

            xform = None
            if layer.crs() != target_crs and layer.crs().isValid() and target_crs.isValid():
                xform = QgsCoordinateTransform(
                    layer.crs(), target_crs, context.transformContext()
                )

            layer_matched = 0
            layer_total = 0

            for feat in layer.getFeatures():
                if feedback.isCanceled():
                    return {}

                layer_total += 1
                processed_count += 1
                if total_features_est > 0 and processed_count % 5000 == 0:
                    feedback.setProgress(min(45, int((processed_count / total_features_est) * 45)))

                # Platform detection & optional filtering
                platform = detect_platform(feat, fmap_lower, platform_field, layer_name)
                if platform_filter_set and platform not in platform_filter_set:
                    stats_skipped_platform += 1
                    continue

                # Resolve year from date candidates, falling back to 'period' if needed
                date_val, _ = resolve_first_value(feat, fmap_lower, date_candidates)
                year = extract_year(date_val)
                if year is None and period_field is not None:
                    per_val = feat[period_field]
                    if not is_null_value(per_val):
                        per_str = str(per_val).strip().lower()
                        if per_str == "baseline":
                            year = baseline_year
                        elif per_str == "event":
                            year = event_year

                if year is None:
                    stats_skipped_no_date += 1
                    continue
                if year != baseline_year and year != event_year:
                    stats_skipped_other_year += 1
                    continue

                # Geometry preparation & CRS alignment
                geom = QgsGeometry(feat.geometry()) if feat.hasGeometry() else QgsGeometry()
                if xform is not None and not geom.isEmpty():
                    try:
                        geom.transform(xform)
                    except Exception:
                        continue

                # Determine H3 cell ID and polygon geometry
                h3_id = None
                cell_geom = None
                export_post_geom = geom

                if h3_grid_source is not None:
                    pt_geom = to_match_point(geom)
                    if pt_geom is None or pt_geom.isEmpty():
                        stats_skipped_outside += 1
                        continue
                    export_post_geom = pt_geom

                    cand_fids = grid_spatial_index.intersects(pt_geom.boundingBox())
                    for fid in cand_fids:
                        cand_h3, cand_poly = grid_cells[fid]
                        if cand_poly.intersects(pt_geom):
                            h3_id = cand_h3
                            cell_geom = cand_poly
                            break
                    if h3_id is None:
                        stats_skipped_outside += 1
                        continue
                else:
                    raw_h3 = feat[layer_h3_field]
                    if is_null_value(raw_h3):
                        stats_skipped_no_h3 += 1
                        continue
                    h3_id = str(raw_h3).strip()
                    if not h3_id:
                        stats_skipped_no_h3 += 1
                        continue
                    if h3_id not in h3_cells:
                        if QgsWkbTypes.geometryType(geom.wkbType()) == QgsWkbTypes.PolygonGeometry:
                            cell_geom = geom
                        else:
                            # Attempt H3 polygon reconstruction if input was Points without H3_GRID
                            poly_from_h3 = try_h3_to_polygon(h3_id)
                            if poly_from_h3 is not None:
                                cell_geom = poly_from_h3
                            else:
                                cell_geom = geom
                                if not warned_point_cells:
                                    warned_point_cells = True
                                    feedback.pushWarning(
                                        "Input layer has Point geometries and no H3 Grid Polygon Layer "
                                        "was provided (and Python 'h3' is unavailable to rebuild hexagons). "
                                        "Queen contiguity may not detect neighbors properly — please "
                                        "supply the H3 Grid Polygon Layer parameter."
                                    )

                # Optional post deduplication per H3 cell (useful for multi-toponym geocoding)
                post_id_val, _ = resolve_first_value(feat, fmap_lower, POST_ID_CANDIDATES)
                post_id_str = "" if post_id_val is None else str(post_id_val).strip()
                if deduplicate_posts and post_id_str:
                    dedup_key = (h3_id, year, platform, post_id_str)
                    if dedup_key in seen_post_keys:
                        stats_skipped_dup += 1
                        continue
                    seen_post_keys.add(dedup_key)

                # Initialize cell entry if first seen
                if h3_id not in h3_cells:
                    h3_cells[h3_id] = {
                        "geom": QgsGeometry(cell_geom),
                        "base_total": 0,
                        "ev_disaster": 0,
                        "ev_total": 0,
                        "tw_base": 0,
                        "tw_ev_tot": 0,
                        "tw_ev_dis": 0,
                        "rd_base": 0,
                        "rd_ev_tot": 0,
                        "rd_ev_dis": 0,
                        "ms_base": 0,
                        "ms_ev_tot": 0,
                        "ms_ev_dis": 0,
                        "oth_base": 0,
                        "oth_ev_tot": 0,
                        "oth_ev_dis": 0,
                        "ev_platforms": set(),
                        "dis_platforms": set(),
                    }

                cell = h3_cells[h3_id]
                if platform not in platform_stats:
                    platform_stats[platform] = {"base": 0, "ev_tot": 0, "ev_dis": 0}

                if platform == "twitter":
                    p_prefix = "tw"
                elif platform == "reddit":
                    p_prefix = "rd"
                elif platform == "mastodon":
                    p_prefix = "ms"
                else:
                    p_prefix = "oth"

                layer_matched += 1

                if year == baseline_year:
                    cell["base_total"] += 1
                    cell[f"{p_prefix}_base"] += 1
                    platform_stats[platform]["base"] += 1
                elif year == event_year:
                    cell["ev_total"] += 1
                    cell[f"{p_prefix}_ev_tot"] += 1
                    cell["ev_platforms"].add(platform)
                    platform_stats[platform]["ev_tot"] += 1

                    # Evaluate disaster label
                    lbl_val, _ = resolve_first_value(feat, fmap_lower, label_candidates)
                    lbl_norm = normalize_label_token(lbl_val)
                    is_disaster = lbl_norm in disaster_values_norm

                    if is_disaster:
                        cell["ev_disaster"] += 1
                        cell[f"{p_prefix}_ev_dis"] += 1
                        cell["dis_platforms"].add(platform)
                        platform_stats[platform]["ev_dis"] += 1

                    # Export raw/unified event post features if sinks requested
                    need_all = sink_event_all is not None
                    need_dis = is_disaster and (sink_event_disaster is not None)
                    if need_all or need_dis:
                        if use_unified_post_schema:
                            out_p = QgsFeature(post_fields)
                            out_p.setGeometry(export_post_geom)
                            src_val, _ = resolve_first_value(feat, fmap_lower, SOURCE_CANDIDATES)
                            txt_val, _ = resolve_first_value(feat, fmap_lower, TEXT_CANDIDATES)
                            out_p.setAttribute("h3_index", h3_id)
                            out_p.setAttribute("platform", platform)
                            out_p.setAttribute("post_id", post_id_str)
                            out_p.setAttribute(
                                "date_str", "" if date_val is None else str(date_val)
                            )
                            out_p.setAttribute("year", int(year))
                            out_p.setAttribute("is_disaster", 1 if is_disaster else 0)
                            out_p.setAttribute(
                                "label_raw", "" if lbl_val is None else str(lbl_val)
                            )
                            out_p.setAttribute(
                                "source", "" if src_val is None else str(src_val)
                            )
                            out_p.setAttribute(
                                "text", "" if txt_val is None else str(txt_val)[:500]
                            )
                            out_p.setAttribute("src_layer", layer_name)
                        else:
                            out_p = QgsFeature(feat)
                            if xform is not None and not export_post_geom.isEmpty():
                                out_p.setGeometry(export_post_geom)

                        if need_all:
                            sink_event_all.addFeature(out_p, QgsFeatureSink.FastInsert)
                        if need_dis:
                            sink_event_disaster.addFeature(out_p, QgsFeatureSink.FastInsert)

            feedback.pushInfo(
                f"Layer '{layer_name}': scanned {layer_total:,} features, "
                f"matched {layer_matched:,} posts in baseline/event years."
            )

        # 6. Summary logging & validation
        n = len(h3_cells)
        if n == 0:
            raise QgsProcessingException(
                "No H3 cells were aggregated. Please verify:\n"
                f"  - Baseline Year ({baseline_year}) and Event Year ({event_year}) match your data\n"
                f"  - Date fields ({', '.join(date_candidates)}) contain valid dates\n"
                "  - If using an H3 Grid Polygon Layer, that the grid overlaps your posts' CRS/extent\n"
                f"  (Skipped: outside grid={stats_skipped_outside:,}, no date={stats_skipped_no_date:,}, "
                f"other year={stats_skipped_other_year:,}, platform filter={stats_skipped_platform:,}, "
                f"missing H3={stats_skipped_no_h3:,})"
            )

        feedback.pushInfo(f"Aggregated {n:,} unique active H3 cells.")
        if stats_skipped_outside:
            feedback.pushInfo(
                f"Skipped {stats_skipped_outside:,} posts outside the H3 Grid extent."
            )
        if stats_skipped_dup:
            feedback.pushInfo(f"Skipped {stats_skipped_dup:,} duplicate posts within H3 cells.")
        if stats_skipped_no_date or stats_skipped_other_year:
            feedback.pushInfo(
                f"Skipped {stats_skipped_no_date:,} posts with missing date and "
                f"{stats_skipped_other_year:,} posts outside years {baseline_year}/{event_year}."
            )
        for plat, pstats in sorted(platform_stats.items()):
            feedback.pushInfo(
                f"  Platform [{plat}]: baseline={pstats['base']:,}, "
                f"event_total={pstats['ev_tot']:,}, event_disaster={pstats['ev_dis']:,}"
            )

        # 7. Compute disaster ratios & global statistics (exact Method 3 formulation)
        ratios = {}
        baseline_counts = []
        for h3_id, data in h3_cells.items():
            base_t = float(data["base_total"])
            ev_d = float(data["ev_disaster"])
            ev_t = float(data["ev_total"])
            baseline_counts.append(base_t)
            ratios[h3_id] = (ev_d / ev_t) if ev_t > 0.0 else 0.0

        median_baseline = statistics.median(baseline_counts)
        ratio_values = list(ratios.values())
        mean_ratio = statistics.mean(ratio_values)
        std_ratio = statistics.pstdev(ratio_values)

        feedback.pushInfo(f"Calculated baseline median post count: {median_baseline:.2f}")
        feedback.pushInfo(f"Global mean disaster ratio: {mean_ratio:.4f}")
        feedback.pushInfo(f"Global standard deviation of disaster ratio: {std_ratio:.4f}")

        if std_ratio == 0.0:
            feedback.pushWarning(
                "Warning: The standard deviation of the event ratio is 0. "
                "Getis-Ord Gi* z-scores will all be 0."
            )

        # 8. Build spatial index for Queen contiguity on unique H3 cell geometries
        feedback.setProgressText("Building Queen contiguity neighborhood for unique H3 cells...")
        feedback.setProgress(55)

        h3_id_list = list(h3_cells.keys())
        index_features = []
        spatial_index = QgsSpatialIndex()
        for idx, h3_id in enumerate(h3_id_list):
            t_feat = QgsFeature(idx)
            t_feat.setGeometry(h3_cells[h3_id]["geom"])
            index_features.append(t_feat)
            spatial_index.addFeature(t_feat)

        neighbors = {}
        for idx, t_feat in enumerate(index_features):
            if feedback.isCanceled():
                return {}
            h3_id = h3_id_list[idx]
            geom = t_feat.geometry()
            if geom is None or geom.isEmpty():
                neighbors[h3_id] = [h3_id]
                continue

            candidates = spatial_index.intersects(geom.boundingBox())
            cell_neighbors = [h3_id]
            for cid in candidates:
                if cid == idx:
                    continue
                if geom.intersects(index_features[cid].geometry()):
                    cell_neighbors.append(h3_id_list[cid])
            neighbors[h3_id] = cell_neighbors

        # 9. Compute Getis-Ord Gi* and export outputs
        feedback.setProgressText("Computing Getis-Ord Gi* and exporting hotspots...")

        num_cells = float(n)
        alerts_generated = 0
        alert_platform_cells = {}

        for idx, h3_id in enumerate(h3_id_list):
            if feedback.isCanceled():
                return {}

            data = h3_cells[h3_id]
            ratio = ratios[h3_id]
            k_i = float(len(neighbors[h3_id]))  # includes self (w_ii = 1)

            z_score = 0.0
            p_value = 1.0
            if std_ratio > 0.0 and num_cells > 1.0:
                sum_neighbors = sum(ratios[nid] for nid in neighbors[h3_id])
                numerator = sum_neighbors - (mean_ratio * k_i)
                denom_inner = (num_cells * k_i - k_i * k_i) / (num_cells - 1.0)
                if denom_inner > 0.0:
                    denominator = std_ratio * math.sqrt(denom_inner)
                    if denominator > 0.0:
                        z_score = numerator / denominator
                        try:
                            p_value = 0.5 * (1.0 - math.erf(z_score / math.sqrt(2.0)))
                        except Exception:
                            p_value = 1.0

            post_count = float(data["ev_total"])
            is_alert = (
                post_count > median_baseline
                and z_score >= z_threshold
                and p_value <= p_threshold
            )

            if is_alert or sink_all_cells is not None:
                out_feat = QgsFeature(out_cell_fields)
                out_feat.setGeometry(data["geom"])

                ev_plats_sorted = sorted(data["ev_platforms"])
                dis_plats_sorted = sorted(data["dis_platforms"])

                out_feat.setAttribute("h3_index", h3_id)
                out_feat.setAttribute("base_total", data["base_total"])
                out_feat.setAttribute("ev_disaster", data["ev_disaster"])
                out_feat.setAttribute("ev_total", data["ev_total"])
                out_feat.setAttribute("ratio_event", ratio)
                out_feat.setAttribute("z_score", z_score)
                out_feat.setAttribute("p_value", p_value)
                out_feat.setAttribute("med_base", median_baseline)
                out_feat.setAttribute("alert", 1 if is_alert else 0)

                out_feat.setAttribute("tw_base", data["tw_base"])
                out_feat.setAttribute("tw_ev_tot", data["tw_ev_tot"])
                out_feat.setAttribute("tw_ev_dis", data["tw_ev_dis"])
                out_feat.setAttribute("rd_base", data["rd_base"])
                out_feat.setAttribute("rd_ev_tot", data["rd_ev_tot"])
                out_feat.setAttribute("rd_ev_dis", data["rd_ev_dis"])
                out_feat.setAttribute("ms_base", data["ms_base"])
                out_feat.setAttribute("ms_ev_tot", data["ms_ev_tot"])
                out_feat.setAttribute("ms_ev_dis", data["ms_ev_dis"])
                out_feat.setAttribute("oth_base", data["oth_base"])
                out_feat.setAttribute("oth_ev_tot", data["oth_ev_tot"])
                out_feat.setAttribute("oth_ev_dis", data["oth_ev_dis"])
                out_feat.setAttribute("platforms", ",".join(ev_plats_sorted))
                out_feat.setAttribute("dis_plats", ",".join(dis_plats_sorted))
                out_feat.setAttribute("n_plats", len(ev_plats_sorted))

                if is_alert:
                    sink_alert.addFeature(out_feat, QgsFeatureSink.FastInsert)
                    alerts_generated += 1
                    for p in dis_plats_sorted:
                        alert_platform_cells[p] = alert_platform_cells.get(p, 0) + 1
                if sink_all_cells is not None:
                    sink_all_cells.addFeature(out_feat, QgsFeatureSink.FastInsert)

            feedback.setProgress(60 + int(((idx + 1) / num_cells) * 40))

        feedback.pushInfo(f"Successfully processed. Alerts generated: {alerts_generated:,}")
        if alert_platform_cells:
            summary = ", ".join(
                f"{p}={cnt}" for p, cnt in sorted(alert_platform_cells.items())
            )
            feedback.pushInfo(f"Alert cells containing disaster posts by platform: {summary}")

        outputs = {self.OUTPUT: dest_id_alert}
        if dest_id_all_cells is not None:
            outputs[self.OUTPUT_ALL_CELLS] = dest_id_all_cells
        if dest_id_event_all is not None:
            outputs[self.OUTPUT_EVENT_ALL] = dest_id_event_all
        if dest_id_event_disaster is not None:
            outputs[self.OUTPUT_EVENT_DISASTER] = dest_id_event_disaster

        return outputs
