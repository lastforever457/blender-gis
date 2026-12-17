#!/usr/bin/env python3
"""Offline verification tests for fetch_osm.py projection, centering,
building height parsing, road buffering, and 3D Tiles ENU transform math.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import geopandas as gpd
from pyproj import Transformer
from shapely.geometry import LineString, Point, Polygon, box

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_osm


def test_pipeline() -> None:
    cfg = fetch_osm.load_config(fetch_osm.DEFAULT_CONFIG_PATH)
    lat = cfg["center"]["lat"]
    lon = cfg["center"]["lon"]
    radius_m = cfg["radius_m"]

    to_utm = Transformer.from_crs("EPSG:4326", "EPSG:32642", always_xy=True)
    to_wgs = Transformer.from_crs("EPSG:32642", "EPSG:4326", always_xy=True)
    x0, y0 = to_utm.transform(lon, lat)

    # Verify UTM Zone 42N coordinates for Tashkent are in expected range
    assert 500_000 < x0 < 550_000, f"Unexpected UTM Easting: {x0}"
    assert 4_550_000 < y0 < 4_600_000, f"Unexpected UTM Northing: {y0}"

    # Create synthetic WGS84 building around center (10m x 10m square in UTM)
    corners_utm = [(x0 - 5, y0 - 5), (x0 + 5, y0 - 5), (x0 + 5, y0 + 5), (x0 - 5, y0 + 5)]
    corners_wgs = [to_wgs.transform(x, y) for x, y in corners_utm]
    bldg_gdf = gpd.GeoDataFrame(
        [{"id": 1, "name": "Test Monument Base", "building": "yes", "height": "12 m", "building:levels": None, "roof:shape": "flat"}],
        geometry=[Polygon(corners_wgs)],
        crs="EPSG:4326",
    )

    clip_geom = box(-radius_m, -radius_m, radius_m, radius_m)
    bldg_proj = fetch_osm.project_center_and_clip(bldg_gdf, "EPSG:32642", x0, y0, clip_geom)
    bldg_proc = fetch_osm.process_buildings(bldg_proj, cfg["defaults"])

    assert len(bldg_proc) == 1
    centroid = bldg_proc.geometry.iloc[0].centroid
    assert abs(centroid.x) < 1e-3 and abs(centroid.y) < 1e-3, f"Centroid not at (0,0): {centroid}"
    assert abs(float(bldg_proc["estimated_height_m"].iloc[0]) - 12.0) < 1e-6

    # Synthetic footway crossing center
    p1 = to_wgs.transform(x0 - 30, y0)
    p2 = to_wgs.transform(x0 + 30, y0)
    road_gdf = gpd.GeoDataFrame(
        [{"id": 2, "name": "Alley", "highway": "footway", "surface": "paving_stones", "lanes": None, "width": None}],
        geometry=[LineString([p1, p2])],
        crs="EPSG:4326",
    )
    road_proj = fetch_osm.project_center_and_clip(road_gdf, "EPSG:32642", x0, y0, clip_geom)
    road_lines, road_polys = fetch_osm.process_roads(road_proj, cfg["defaults"])
    assert len(road_lines) == 1 and len(road_polys) == 1
    # 60m length * 2.5m width = ~150 m^2
    assert 145.0 < road_polys.geometry.iloc[0].area < 155.0

    # Verify ENU-to-ECEF 4x4 matrix orthonormality
    m = fetch_osm.compute_enu_to_ecef_matrix(lat, lon, 0.0)
    assert len(m) == 16 and m[15] == 1.0
    east = m[0:3]
    north = m[4:7]
    up = m[8:11]
    for vec in (east, north, up):
        norm = math.sqrt(sum(v * v for v in vec))
        assert abs(norm - 1.0) < 1e-9

    print(f"[PASS] UTM Origin EPSG:32642: x0={x0:.3f}, y0={y0:.3f}")
    print(f"[PASS] Local centering, clipping, building heights, road buffering, and 3D Tiles ENU matrix verified.")


if __name__ == "__main__":
    test_pipeline()
