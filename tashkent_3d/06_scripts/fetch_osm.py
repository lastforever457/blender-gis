#!/usr/bin/env python3
"""Fetch OpenStreetMap layers for the Tashkent 3D test area, reproject to
EPSG:32642 (UTM Zone 42N), center around local (0, 0, 0), and save raw +
processed GeoJSON files along with 3D Tiles ENU transform metadata.
"""

from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path
from typing import Any

import geopandas as gpd
import matplotlib
import numpy as np
import osmnx as ox
from pyproj import Transformer
from shapely.affinity import translate
from shapely.geometry import Point, box
from shapely.ops import unary_union

matplotlib.use("Agg")
import matplotlib.pyplot as plt


SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
RAW_DIR = PROJECT_ROOT / "01_raw_data"
PROCESSED_DIR = PROJECT_ROOT / "02_processed"
DEFAULT_CONFIG_PATH = SCRIPT_DIR / "config.json"


def load_config(config_path: Path) -> dict[str, Any]:
    with config_path.open("r", encoding="utf-8") as f:
        return json.load(f)


def compute_enu_to_ecef_matrix(lat_deg: float, lon_deg: float, alt_m: float = 0.0) -> list[float]:
    """Compute column-major 4x4 ENU-to-ECEF transform matrix for 3D Tiles root.transform."""
    transformer = Transformer.from_crs("EPSG:4979", "EPSG:4978", always_xy=True)
    tx, ty, tz = transformer.transform(lon_deg, lat_deg, alt_m)

    lat = math.radians(lat_deg)
    lon = math.radians(lon_deg)
    sin_lat, cos_lat = math.sin(lat), math.cos(lat)
    sin_lon, cos_lon = math.sin(lon), math.cos(lon)

    # Local East, North, Up unit vectors in ECEF
    east = (-sin_lon, cos_lon, 0.0)
    north = (-sin_lat * cos_lon, -sin_lat * sin_lon, cos_lat)
    up = (cos_lat * cos_lon, cos_lat * sin_lon, sin_lat)

    # Column-major 4x4 matrix as required by 3D Tiles specification
    return [
        east[0], east[1], east[2], 0.0,
        north[0], north[1], north[2], 0.0,
        up[0], up[1], up[2], 0.0,
        tx, ty, tz, 1.0,
    ]


def parse_float(value: Any) -> float | None:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = re.search(r"[-+]?\d*\.?\d+", str(value).replace(",", "."))
    return float(match.group(0)) if match else None


def sanitize_gdf_for_geojson(gdf: gpd.GeoDataFrame, keep_columns: list[str]) -> gpd.GeoDataFrame:
    """Keep selected columns and stringify complex values (lists/dicts) for clean GeoJSON."""
    cols = [c for c in keep_columns if c in gdf.columns]
    out = gdf[cols + ["geometry"]].copy()
    for col in cols:
        out[col] = out[col].apply(
            lambda v: None
            if v is None or (isinstance(v, float) and math.isnan(v))
            else (json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else str(v))
        )
    return out


DEFAULT_OVERPASS_MIRRORS = [
    "https://maps.mail.ru/osm/tools/overpass/api",
    "https://overpass.kumi.systems/api",
    "https://lz4.overpass-api.de/api",
    "https://overpass-api.de/api",
]


def fetch_layer(
    lat: float,
    lon: float,
    dist_m: float,
    tags: dict[str, Any],
    name: str,
    mirrors: list[str],
) -> gpd.GeoDataFrame:
    print(f"[OSM] Fetching layer '{name}' (dist={dist_m:.1f} m)...", flush=True)
    last_exc: Exception | None = None
    for url in mirrors:
        ox.settings.overpass_url = url
        try:
            gdf = ox.features_from_point((lat, lon), tags=tags, dist=dist_m)
            if gdf.empty:
                print(f"  -> 0 features found for '{name}' (via {url}).", flush=True)
                return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
            gdf = gdf.reset_index()
            if gdf.crs is None:
                gdf = gdf.set_crs("EPSG:4326")
            print(f"  -> Retrieved {len(gdf)} raw features for '{name}' (via {url}).", flush=True)
            return gdf
        except Exception as exc:
            msg = str(exc)
            # osmnx raises InsufficientResponseError when 0 features exist in AOI (not a network error)
            if "InsufficientResponseError" in type(exc).__name__ or "No matching features" in msg:
                print(f"  -> 0 features found for '{name}' (via {url}).", flush=True)
                return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
            last_exc = exc
            print(f"  -> Mirror {url} failed for '{name}': {exc}", flush=True)

    print(f"  -> All mirrors failed for '{name}'. Last error: {last_exc}", flush=True)
    return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")


def project_center_and_clip(
    gdf: gpd.GeoDataFrame,
    target_crs: str,
    x0: float,
    y0: float,
    clip_geom: Any,
) -> gpd.GeoDataFrame:
    if gdf.empty:
        return gpd.GeoDataFrame(geometry=[])

    proj = gdf.to_crs(target_crs).copy()
    proj["geometry"] = proj["geometry"].apply(
        lambda geom: translate(geom, xoff=-x0, yoff=-y0) if geom is not None and not geom.is_empty else geom
    )
    proj = proj[proj.geometry.notna() & ~proj.geometry.is_empty].copy()
    proj = proj.set_crs(None, allow_override=True)

    # Clip to local AOI
    proj["geometry"] = proj["geometry"].intersection(clip_geom)
    proj = proj[proj.geometry.notna() & ~proj.geometry.is_empty].copy()
    return proj


def write_local_geojson(gdf: gpd.GeoDataFrame, path: Path) -> None:
    """Write a local-coordinate GeoDataFrame as standard GeoJSON (meters around 0,0)."""
    if gdf.empty:
        data = {"type": "FeatureCollection", "features": []}
    else:
        data = json.loads(gdf.to_json(drop_id=True))
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def process_buildings(gdf: gpd.GeoDataFrame, defaults: dict[str, Any]) -> gpd.GeoDataFrame:
    if gdf.empty:
        return gdf

    poly_gdf = gdf[gdf.geometry.geom_type.isin(["Polygon", "MultiPolygon"])].copy()
    if poly_gdf.empty:
        return poly_gdf

    floor_h = float(defaults.get("floor_height_m", 3.2))
    default_levels = int(defaults.get("default_building_levels", 2))

    heights: list[float] = []
    levels_list: list[int | None] = []
    for _, row in poly_gdf.iterrows():
        raw_h = parse_float(row.get("height"))
        raw_lvl = parse_float(row.get("building:levels"))
        if raw_h is not None and raw_h > 0:
            est_h = raw_h
        elif raw_lvl is not None and raw_lvl > 0:
            est_h = raw_lvl * floor_h
        else:
            est_h = default_levels * floor_h
        heights.append(round(est_h, 2))
        levels_list.append(int(round(raw_lvl)) if raw_lvl is not None else None)

    poly_gdf["estimated_height_m"] = heights
    poly_gdf["parsed_levels"] = levels_list
    keep = ["id", "name", "building", "height", "building:levels", "roof:shape", "estimated_height_m", "parsed_levels"]
    return sanitize_gdf_for_geojson(poly_gdf, keep)


def process_roads(gdf: gpd.GeoDataFrame, defaults: dict[str, Any]) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    if gdf.empty:
        return gdf, gdf

    widths_map: dict[str, float] = defaults.get("road_widths_m", {})
    default_w = float(widths_map.get("default", 3.0))

    lines_gdf = gdf[gdf.geometry.geom_type.isin(["LineString", "MultiLineString"])].copy()
    polys_existing = gdf[gdf.geometry.geom_type.isin(["Polygon", "MultiPolygon"])].copy()

    def get_width(row: Any) -> float:
        explicit = parse_float(row.get("width"))
        if explicit is not None and explicit > 0:
            return explicit
        hw = row.get("highway")
        if isinstance(hw, list) and hw:
            hw = hw[0]
        return float(widths_map.get(str(hw), default_w))

    road_poly_rows = []
    if not lines_gdf.empty:
        lines_gdf["road_width_m"] = [round(get_width(row), 2) for _, row in lines_gdf.iterrows()]
        for _, row in lines_gdf.iterrows():
            buf = row.geometry.buffer(row["road_width_m"] / 2.0, cap_style=2, join_style=2)
            if buf is not None and not buf.is_empty:
                road_poly_rows.append(
                    {
                        "highway": row.get("highway"),
                        "name": row.get("name"),
                        "surface": row.get("surface"),
                        "road_width_m": row["road_width_m"],
                        "geometry": buf,
                    }
                )

    if not polys_existing.empty:
        for _, row in polys_existing.iterrows():
            road_poly_rows.append(
                {
                    "highway": row.get("highway"),
                    "name": row.get("name"),
                    "surface": row.get("surface"),
                    "road_width_m": None,
                    "geometry": row.geometry,
                }
            )

    road_polys = gpd.GeoDataFrame(road_poly_rows) if road_poly_rows else gpd.GeoDataFrame(geometry=[])
    keep_lines = ["id", "name", "highway", "surface", "lanes", "road_width_m"]
    keep_polys = ["highway", "name", "surface", "road_width_m"]
    return (
        sanitize_gdf_for_geojson(lines_gdf, keep_lines) if not lines_gdf.empty else lines_gdf,
        sanitize_gdf_for_geojson(road_polys, keep_polys) if not road_polys.empty else road_polys,
    )


def save_preview_plot(
    radius_m: float,
    buildings: gpd.GeoDataFrame,
    road_polys: gpd.GeoDataFrame,
    parks: gpd.GeoDataFrame,
    water: gpd.GeoDataFrame,
    props: gpd.GeoDataFrame,
    out_path: Path,
) -> None:
    fig, ax = plt.subplots(figsize=(8, 8), dpi=150)
    ax.set_facecolor("#f4f4f2")

    if not parks.empty:
        park_polys = parks[parks.geometry.geom_type.isin(["Polygon", "MultiPolygon"])]
        if not park_polys.empty:
            park_polys.plot(ax=ax, color="#cde6c7", edgecolor="#9bc494", linewidth=0.5, label="Parks/Landuse")

    if not water.empty:
        water.plot(ax=ax, color="#9ecae1", edgecolor="#4292c6", linewidth=0.8, label="Water")

    if not road_polys.empty:
        road_polys.plot(ax=ax, color="#9e9e9e", edgecolor="#616161", linewidth=0.4, alpha=0.85, label="Roads/Paths")

    if not buildings.empty:
        buildings.plot(ax=ax, color="#d99b66", edgecolor="#7f4f24", linewidth=0.8, alpha=0.9, label="Buildings")

    if not props.empty:
        pts = props[props.geometry.geom_type == "Point"]
        if not pts.empty:
            pts.plot(ax=ax, color="#2e7d32", markersize=18, marker="o", label="Props/Trees/Monuments")

    # Origin crosshair
    ax.axhline(0, color="#c62828", linewidth=0.7, linestyle="--", alpha=0.7)
    ax.axvline(0, color="#c62828", linewidth=0.7, linestyle="--", alpha=0.7)
    ax.scatter([0], [0], color="#c62828", s=40, zorder=10, label="Origin (0, 0)")

    pad = radius_m * 1.05
    ax.set_xlim(-pad, pad)
    ax.set_ylim(-pad, pad)
    ax.set_aspect("equal")
    ax.set_xlabel("Local East X (m) — EPSG:32642")
    ax.set_ylabel("Local North Y (m) — EPSG:32642")
    ax.set_title(f"Tashkent Local Blockout Preview (±{radius_m:.0f} m)")
    ax.grid(True, linestyle=":", alpha=0.4)
    ax.legend(loc="upper right", fontsize=8)
    fig.tight_layout()
    fig.savefig(out_path)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch OSM data and center in EPSG:32642 local meters.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH, help="Path to config.json")
    parser.add_argument("--lat", type=float, default=None, help="Override center latitude (WGS84)")
    parser.add_argument("--lon", type=float, default=None, help="Override center longitude (WGS84)")
    parser.add_argument("--radius", type=float, default=None, help="Override half-extent / radius in meters")
    parser.add_argument(
        "--shape",
        choices=["square", "circle"],
        default="square",
        help="AOI clip shape: 'square' (recommended for 3D Tiles) or 'circle'",
    )
    parser.add_argument(
        "--overpass-url",
        type=str,
        default=None,
        help="Optional custom Overpass API URL (default: osmnx default)",
    )
    args = parser.parse_args()

    cfg = load_config(args.config)
    lat = args.lat if args.lat is not None else float(cfg["center"]["lat"])
    lon = args.lon if args.lon is not None else float(cfg["center"]["lon"])
    radius_m = args.radius if args.radius is not None else float(cfg["radius_m"])
    src_crs = cfg["crs"]["source"]
    target_crs = cfg["crs"]["target"]
    defaults = cfg.get("defaults", {})

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)

    to_utm = Transformer.from_crs(src_crs, target_crs, always_xy=True)
    to_wgs = Transformer.from_crs(target_crs, src_crs, always_xy=True)

    x0, y0 = to_utm.transform(lon, lat)
    west, south = to_wgs.transform(x0 - radius_m, y0 - radius_m)
    east, north = to_wgs.transform(x0 + radius_m, y0 + radius_m)

    print(f"Center WGS84: ({lat:.6f}, {lon:.6f})")
    print(f"Origin {target_crs}: ({x0:.3f}, {y0:.3f})")
    print(f"AOI: {args.shape}, radius={radius_m:.1f} m (bbox: S={south:.6f}, W={west:.6f}, N={north:.6f}, E={east:.6f})")

    clip_geom = box(-radius_m, -radius_m, radius_m, radius_m) if args.shape == "square" else Point(0.0, 0.0).buffer(radius_m, resolution=64)

    # Fetch slightly larger radius so edge geometries clip cleanly
    fetch_dist = radius_m * 1.5

    ox.settings.use_cache = True
    ox.settings.log_console = False
    ox.settings.requests_timeout = 90
    mirrors = [args.overpass_url] if args.overpass_url else DEFAULT_OVERPASS_MIRRORS

    layers_spec = {
        "buildings": {"building": True},
        "roads": {"highway": True},
        "landuse_parks": {"landuse": True, "leisure": True},
        "water": {"waterway": True, "natural": ["water", "wetland"]},
        "props": {
            "natural": "tree",
            "historic": True,
            "tourism": "artwork",
            "amenity": ["bench", "fountain"],
        },
    }

    raw_layers: dict[str, gpd.GeoDataFrame] = {}
    for name, tags in layers_spec.items():
        gdf = fetch_layer(lat, lon, fetch_dist, tags, name, mirrors)
        raw_layers[name] = gdf
        if not gdf.empty:
            raw_keep = [c for c in gdf.columns if c != "geometry"][:12]
            raw_clean = sanitize_gdf_for_geojson(gdf, raw_keep)
            raw_clean.to_file(RAW_DIR / f"osm_{name}_raw.geojson", driver="GeoJSON")

    # Project, center to (0, 0), and clip
    bldg_local = process_buildings(
        project_center_and_clip(raw_layers["buildings"], target_crs, x0, y0, clip_geom),
        defaults,
    )
    road_lines_local, road_polys_local = process_roads(
        project_center_and_clip(raw_layers["roads"], target_crs, x0, y0, clip_geom),
        defaults,
    )
    parks_local = sanitize_gdf_for_geojson(
        project_center_and_clip(raw_layers["landuse_parks"], target_crs, x0, y0, clip_geom),
        ["id", "name", "landuse", "leisure", "surface"],
    )
    water_local = sanitize_gdf_for_geojson(
        project_center_and_clip(raw_layers["water"], target_crs, x0, y0, clip_geom),
        ["id", "name", "waterway", "natural"],
    )
    props_local = sanitize_gdf_for_geojson(
        project_center_and_clip(raw_layers["props"], target_crs, x0, y0, clip_geom),
        ["id", "name", "natural", "historic", "tourism", "amenity"],
    )

    write_local_geojson(bldg_local, PROCESSED_DIR / "buildings_local.geojson")
    write_local_geojson(road_lines_local, PROCESSED_DIR / "roads_lines_local.geojson")
    write_local_geojson(road_polys_local, PROCESSED_DIR / "roads_polygons_local.geojson")
    write_local_geojson(parks_local, PROCESSED_DIR / "landuse_parks_local.geojson")
    write_local_geojson(water_local, PROCESSED_DIR / "water_local.geojson")
    write_local_geojson(props_local, PROCESSED_DIR / "props_local.geojson")

    # Save scene origin & 3D Tiles transform metadata
    origin_meta = {
        "project_name": cfg.get("project_name", "tashkent_3d"),
        "center_name": cfg["center"].get("name", ""),
        "center_wgs84": {"lat": lat, "lon": lon},
        "target_crs": target_crs,
        "origin_utm": {"x0": round(x0, 4), "y0": round(y0, 4)},
        "radius_m": radius_m,
        "aoi_shape": args.shape,
        "bbox_wgs84": {
            "south": round(south, 7),
            "west": round(west, 7),
            "north": round(north, 7),
            "east": round(east, 7),
        },
        "local_bounds_m": {
            "min_x": -radius_m,
            "min_y": -radius_m,
            "max_x": radius_m,
            "max_y": radius_m,
        },
        "counts": {
            "buildings": int(len(bldg_local)),
            "road_lines": int(len(road_lines_local)),
            "road_polygons": int(len(road_polys_local)),
            "landuse_parks": int(len(parks_local)),
            "water": int(len(water_local)),
            "props": int(len(props_local)),
        },
        "tileset_root_transform_enu_to_ecef": compute_enu_to_ecef_matrix(lat, lon, alt_m=0.0),
    }
    (PROCESSED_DIR / "scene_origin.json").write_text(
        json.dumps(origin_meta, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    save_preview_plot(
        radius_m=radius_m,
        buildings=bldg_local,
        road_polys=road_polys_local,
        parks=parks_local,
        water=water_local,
        props=props_local,
        out_path=PROCESSED_DIR / "preview_local_map.png",
    )

    print("\n[DONE] Processed local-meter GeoJSON saved to:", PROCESSED_DIR)
    print(json.dumps(origin_meta["counts"], indent=2))


if __name__ == "__main__":
    main()
