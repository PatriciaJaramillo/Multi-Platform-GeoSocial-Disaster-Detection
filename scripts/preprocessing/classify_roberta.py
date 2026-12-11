#!/usr/bin/env python3
"""Classify posts for disaster-relatedness and export Parquet and geocoded GeoJSON."""

import argparse
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
import torch

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.nlp.esda_classification import classify_disaster_relatedness  # noqa: E402


def extract_first_resolved_toponym(geocoded_dict):
    """Return the first toponym with valid coordinates."""
    if not isinstance(geocoded_dict, dict):
        return None
    toponyms = geocoded_dict.get("toponyms")
    if not toponyms:
        return None
    for topo in toponyms:
        if not isinstance(topo, dict):
            continue
        lat, lon = topo.get("latitude"), topo.get("longitude")
        if lat is not None and lon is not None:
            score = topo.get("score")
            return {
                "latitude": float(lat),
                "longitude": float(lon),
                "loc_name": topo.get("loc_name"),
                "country_name": topo.get("country_name"),
                "geocode_score": float(score) if score is not None else None,
            }
    return None


def to_geocoded_gdf(df: pd.DataFrame) -> gpd.GeoDataFrame:
    """Keep posts with a resolved toponym and create one point per post."""
    if "geocoded_dict" not in df.columns:
        raise KeyError("DataFrame is missing the required 'geocoded_dict' column")

    extracted = df["geocoded_dict"].apply(extract_first_resolved_toponym)
    keep_mask = extracted.notna()
    df_geo = df.loc[keep_mask].copy()
    extracted = extracted.loc[keep_mask]

    for field in ("latitude", "longitude", "loc_name", "country_name", "geocode_score"):
        df_geo[field] = extracted.apply(lambda item: item[field])

    df_geo = df_geo.drop(columns=["geocoded_dict"])
    for col in df_geo.columns:
        if pd.api.types.is_datetime64_any_dtype(df_geo[col]):
            df_geo[col] = df_geo[col].dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    return gpd.GeoDataFrame(
        df_geo,
        geometry=gpd.points_from_xy(df_geo["longitude"], df_geo["latitude"]),
        crs="EPSG:4326",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-file", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("Processed_Data") / "classified",
    )
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--max-length", type=int, default=512)
    parser.add_argument(
        "--tokenizer",
        default="cardiffnlp/twitter-xlm-roberta-base",
    )
    args = parser.parse_args()

    if not args.input_file.is_file():
        raise FileNotFoundError(args.input_file)
    if not args.model_dir.is_dir():
        raise FileNotFoundError(args.model_dir)

    df = pd.read_parquet(args.input_file)
    if "text" not in df.columns:
        raise KeyError("Input Parquet is missing the required 'text' column")

    df["disaster_related"] = classify_disaster_relatedness(
        texts=df["text"].fillna("").astype(str).tolist(),
        model_name=str(args.model_dir),
        tokenizer_name=args.tokenizer,
        batch_size=args.batch_size,
        max_length=args.max_length,
        device="cuda" if torch.cuda.is_available() else "cpu",
    )

    args.output_dir.mkdir(parents=True, exist_ok=True)
    output_parquet = (
        args.output_dir
        / f"{args.input_file.stem}_classified.parquet"
    )
    output_geojson = output_parquet.with_suffix(".geojson")

    df.to_parquet(output_parquet, index=False)
    print(f"Saved {len(df):,} classified rows to: {output_parquet}")

    geocoded = to_geocoded_gdf(df)
    geocoded.to_file(output_geojson, driver="GeoJSON")
    print(f"Saved {len(geocoded):,} geocoded features to: {output_geojson}")


if __name__ == "__main__":
    main()
