#!/usr/bin/env python3
"""Normalize Reddit/Mastodon and Tweets Parquet files to a shared analysis schema."""

import argparse
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely import wkb


def require_columns(frame: pd.DataFrame, required: set[str], name: str) -> None:
    missing = required.difference(frame.columns)
    if missing:
        raise ValueError(f"{name} is missing required columns: {sorted(missing)}")


def normalize_reddit_mastodon(input_path: Path) -> pd.DataFrame:
    """Prepare every Reddit/Mastodon row for text geoparsing."""
    frame = pd.read_parquet(input_path)
    require_columns(
        frame,
        {"post_code", "platform", "period", "date_hour", "text"},
        input_path.name,
    )

    frame["post_id"] = frame["post_code"].astype("string")
    frame["platform"] = frame["platform"].astype("string").str.lower()
    frame["dataset"] = "navarra_reddit_mastodon"
    frame["period"] = frame["period"].astype("string")
    frame["created_at"] = pd.to_datetime(
        frame["date_hour"], errors="raise", utc=True
    )
    frame["text"] = frame["text"].fillna("").astype("string")
    frame["language"] = pd.Series(pd.NA, index=frame.index, dtype="string")
    return frame


def decode_wkb_hex(value: object):
    if pd.isna(value):
        return None
    if not isinstance(value, str):
        raise TypeError(f"Expected WKB hex text, got {type(value).__name__}")
    if not value.strip():
        return None
    return wkb.loads(bytes.fromhex(value))


def to_analysis_point(geom):
    """Keep points; represent polygon footprints by a point inside each polygon."""
    if geom is None or geom.is_empty:
        return None
    if geom.geom_type == "Point":
        return geom
    if geom.geom_type in {"Polygon", "MultiPolygon"}:
        return geom.representative_point()
    raise ValueError(f"Unexpected source geometry type: {geom.geom_type}")


def normalize_tweets(input_path: Path) -> gpd.GeoDataFrame:
    """Normalize Tweets fields and convert existing WKB geometry to points."""
    frame = pd.read_parquet(input_path)
    require_columns(
        frame,
        {"message_id", "date", "text", "tweet_lang", "geom"},
        input_path.name,
    )

    frame = frame.rename(columns={"geom": "source_geom_wkb"})
    frame["source_geom_wkb"] = frame["source_geom_wkb"].astype("string")
    frame["post_id"] = frame["message_id"].astype("string")
    frame["platform"] = "twitter"
    frame["dataset"] = "navarra_tweets"
    frame["language"] = frame["tweet_lang"].astype("string")
    frame["period"] = pd.Series(pd.NA, index=frame.index, dtype="string")
    frame["text"] = frame["text"].fillna("").astype("string")

    frame["created_at"] = (
        pd.to_datetime(frame["date"], errors="raise")
        .dt.tz_localize(
            "Europe/Madrid",
            ambiguous="raise",
            nonexistent="raise",
        )
        .dt.tz_convert("UTC")
    )

    decoded = frame["source_geom_wkb"].map(decode_wkb_hex)
    frame["source_geom_type"] = decoded.map(
        lambda geom: pd.NA if geom is None else geom.geom_type
    ).astype("string")
    decoded.name = "geometry"

    gdf = gpd.GeoDataFrame(frame, geometry=decoded, crs="EPSG:4326")
    gdf["geometry"] = gdf.geometry.map(to_analysis_point)

    if gdf.geometry.isna().any():
        raise ValueError("Tweets contain missing or undecodable geometries.")
    if gdf.geometry.is_empty.any():
        raise ValueError("Tweets contain empty geometries.")
    if gdf.geometry.geom_type.ne("Point").any():
        raise ValueError("Expected only Point geometries after conversion.")
    return gdf


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reddit-mastodon-input", type=Path, required=True)
    parser.add_argument("--tweets-input", type=Path, required=True)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("Processed_Data") / "normalized",
    )
    args = parser.parse_args()

    for input_path in (args.reddit_mastodon_input, args.tweets_input):
        if not input_path.is_file():
            raise FileNotFoundError(input_path)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    reddit_mastodon = normalize_reddit_mastodon(args.reddit_mastodon_input)
    reddit_mastodon_output = (
        args.output_dir / "navarra_reddit_mastodon_normalized.parquet"
    )
    reddit_mastodon.to_parquet(reddit_mastodon_output, index=False)

    tweets = normalize_tweets(args.tweets_input)
    tweets_output = args.output_dir / "navarra_tweets_normalized.parquet"
    tweets.to_parquet(tweets_output, index=False)

    print(f"Reddit/Mastodon: {len(reddit_mastodon):,} rows -> {reddit_mastodon_output}")
    print(f"Tweets:          {len(tweets):,} rows -> {tweets_output}")
    print("Tweets source geometry types:")
    print(tweets["source_geom_type"].value_counts(dropna=False))
    print(f"Tweets output CRS: {tweets.crs}")


if __name__ == "__main__":
    main()
