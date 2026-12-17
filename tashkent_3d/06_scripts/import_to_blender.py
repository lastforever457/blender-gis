#!/usr/bin/env python3
"""Blender (bpy) script to build the initial white-box blockout scene
from processed local-meter GeoJSON files in tashkent_3d/02_processed/.

Usage (CLI):
    blender --background --python tashkent_3d/06_scripts/import_to_blender.py
    blender --background --python tashkent_3d/06_scripts/import_to_blender.py -- --export-glb

Can also be opened and run directly inside Blender's Scripting workspace.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any

import bmesh
import bpy


def resolve_script_dir() -> Path:
    if "__file__" in globals():
        p = Path(__file__).resolve()
        if p.exists() and (p.parent.parent / "02_processed").exists():
            return p.parent

    for text in bpy.data.texts:
        if text.filepath:
            p = Path(bpy.path.abspath(text.filepath)).resolve()
            if p.exists() and (p.parent.parent / "02_processed").exists():
                return p.parent

    cwd_scripts = Path.cwd() / "tashkent_3d" / "06_scripts"
    if cwd_scripts.exists():
        return cwd_scripts

    return Path(__file__).resolve().parent


SCRIPT_DIR = resolve_script_dir()
PROJECT_ROOT = SCRIPT_DIR.parent
PROCESSED_DIR = PROJECT_ROOT / "02_processed"
SCENES_DIR = PROJECT_ROOT / "07_scenes"
EXPORTS_DIR = PROJECT_ROOT / "08_exports"
CONFIG_PATH = SCRIPT_DIR / "config.json"

COLLECTIONS = [
    "00_REF_Satellite",
    "01_Terrain",
    "02_Roads_Sidewalks",
    "03_Buildings_Tier1_Hero",
    "04_Buildings_Tier2_Modular",
    "05_Buildings_Tier3_BG",
    "06_Water_Parks",
    "07_Props_Trees",
    "08_Lights_Cameras",
]


def load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def clear_default_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def setup_scene_units_and_clipping(cfg: dict[str, Any]) -> None:
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0
    scene.unit_settings.length_unit = "METERS"

    # Color management: AgX (Blender 4.x+)
    try:
        scene.view_settings.view_transform = "AgX"
    except Exception:
        pass

    blender_cfg = cfg.get("blender", {})
    clip_start = float(blender_cfg.get("clip_start_m", 0.5))
    clip_end = float(blender_cfg.get("clip_end_m", 5000.0))

    if bpy.context.screen:
        for area in bpy.context.screen.areas:
            if area.type == "VIEW_3D":
                for space in area.spaces:
                    if space.type == "VIEW_3D":
                        space.clip_start = clip_start
                        space.clip_end = clip_end


def create_collections() -> dict[str, bpy.types.Collection]:
    root = bpy.context.scene.collection
    col_map: dict[str, bpy.types.Collection] = {}
    for name in COLLECTIONS:
        col = bpy.data.collections.get(name)
        if col is None:
            col = bpy.data.collections.new(name)
            root.children.link(col)
        col_map[name] = col
    return col_map


def get_or_create_material(name: str, rgba: tuple[float, float, float, float], roughness: float = 0.85) -> bpy.types.Material:
    mat = bpy.data.materials.get(name)
    if mat is not None:
        return mat
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = rgba
        bsdf.inputs["Roughness"].default_value = roughness
    return mat


def create_ground_plane(
    name: str,
    size_x: float,
    size_y: float,
    z: float,
    collection: bpy.types.Collection,
    material: bpy.types.Material,
) -> bpy.types.Object:
    mesh = bpy.data.meshes.new(name)
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)

    hx, hy = size_x / 2.0, size_y / 2.0
    bm = bmesh.new()
    v1 = bm.verts.new((-hx, -hy, z))
    v2 = bm.verts.new((hx, -hy, z))
    v3 = bm.verts.new((hx, hy, z))
    v4 = bm.verts.new((-hx, hy, z))
    face = bm.faces.new((v1, v2, v3, v4))

    uv_layer = bm.loops.layers.uv.verify()
    uvs = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    for loop, uv in zip(face.loops, uvs):
        loop[uv_layer].uv = uv

    bm.to_mesh(mesh)
    bm.free()
    obj.data.materials.append(material)
    return obj


def _extract_polygon_rings(geometry: dict[str, Any]) -> list[list[list[float]]]:
    gtype = geometry.get("type")
    coords = geometry.get("coordinates", [])
    if gtype == "Polygon":
        return [coords[0]] if coords else []
    if gtype == "MultiPolygon":
        return [poly[0] for poly in coords if poly]
    return []


def build_polygon_mesh(
    name: str,
    rings: list[list[list[float]]],
    base_z: float,
    extrude_h: float,
    collection: bpy.types.Collection,
    material: bpy.types.Material,
) -> bpy.types.Object | None:
    bm = bmesh.new()
    created_faces = []

    for ring in rings:
        pts = ring[:-1] if len(ring) > 1 and ring[0] == ring[-1] else ring
        if len(pts) < 3:
            continue
        verts = [bm.verts.new((float(p[0]), float(p[1]), base_z)) for p in pts]
        try:
            face = bm.faces.new(verts)
            created_faces.append(face)
        except ValueError:
            continue

    if not created_faces:
        bm.free()
        return None

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)

    if extrude_h > 0.0:
        res = bmesh.ops.extrude_face_region(bm, geom=created_faces)
        extruded_verts = [e for e in res["geom"] if isinstance(e, bmesh.types.BMVert)]
        bmesh.ops.translate(bm, verts=extruded_verts, vec=(0.0, 0.0, extrude_h))
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)

    bmesh.ops.triangulate(bm, faces=bm.faces)

    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    obj.data.materials.append(material)
    return obj


def import_buildings(col: bpy.types.Collection, mat: bpy.types.Material) -> int:
    data = load_json(PROCESSED_DIR / "buildings_local.geojson")
    count = 0
    for idx, feat in enumerate(data.get("features", [])):
        props = feat.get("properties", {}) or {}
        rings = _extract_polygon_rings(feat.get("geometry", {}) or {})
        if not rings:
            continue
        height = float(props.get("estimated_height_m") or 6.4)
        bname = props.get("name") or f"Building_{idx:03d}"
        obj = build_polygon_mesh(f"Bldg_{idx:03d}_{bname[:24]}", rings, base_z=0.0, extrude_h=height, collection=col, material=mat)
        if obj:
            count += 1
    return count


def import_roads(col: bpy.types.Collection, mat_asphalt: bpy.types.Material, mat_walkway: bpy.types.Material) -> int:
    data = load_json(PROCESSED_DIR / "roads_polygons_local.geojson")
    pedestrian_types = {"footway", "pedestrian", "path", "steps", "cycleway"}
    count = 0
    for idx, feat in enumerate(data.get("features", [])):
        props = feat.get("properties", {}) or {}
        rings = _extract_polygon_rings(feat.get("geometry", {}) or {})
        if not rings:
            continue
        hw = str(props.get("highway") or "")
        is_ped = hw in pedestrian_types
        z_offset = 0.04 if is_ped else 0.02
        thickness = 0.08 if is_ped else 0.04
        mat = mat_walkway if is_ped else mat_asphalt
        obj = build_polygon_mesh(f"Road_{idx:03d}_{hw}", rings, base_z=z_offset, extrude_h=thickness, collection=col, material=mat)
        if obj:
            count += 1
    return count


def import_parks_and_water(col: bpy.types.Collection, mat_park: bpy.types.Material, mat_water: bpy.types.Material) -> int:
    count = 0
    parks = load_json(PROCESSED_DIR / "landuse_parks_local.geojson")
    for idx, feat in enumerate(parks.get("features", [])):
        rings = _extract_polygon_rings(feat.get("geometry", {}) or {})
        if not rings:
            continue
        obj = build_polygon_mesh(f"Park_{idx:03d}", rings, base_z=0.01, extrude_h=0.0, collection=col, material=mat_park)
        if obj:
            count += 1

    water = load_json(PROCESSED_DIR / "water_local.geojson")
    for idx, feat in enumerate(water.get("features", [])):
        rings = _extract_polygon_rings(feat.get("geometry", {}) or {})
        if not rings:
            continue
        obj = build_polygon_mesh(f"Water_{idx:03d}", rings, base_z=0.015, extrude_h=0.0, collection=col, material=mat_water)
        if obj:
            count += 1
    return count


def import_props(col: bpy.types.Collection, mat_tree: bpy.types.Material, mat_monument: bpy.types.Material) -> int:
    data = load_json(PROCESSED_DIR / "props_local.geojson")
    count = 0
    for idx, feat in enumerate(data.get("features", [])):
        geom = feat.get("geometry", {}) or {}
        props = feat.get("properties", {}) or {}
        if geom.get("type") != "Point":
            continue
        x, y = geom.get("coordinates", [0.0, 0.0])[:2]

        is_tree = props.get("natural") == "tree"
        bm = bmesh.new()
        if is_tree:
            bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=8, radius1=1.8, radius2=0.2, depth=5.5)
            bmesh.ops.translate(bm, verts=bm.verts, vec=(0.0, 0.0, 3.2))
            mat = mat_tree
            label = f"Tree_{idx:03d}"
        else:
            bmesh.ops.create_cube(bm, size=1.5)
            bmesh.ops.translate(bm, verts=bm.verts, vec=(0.0, 0.0, 0.75))
            mat = mat_monument
            label = f"Prop_{idx:03d}_{(props.get('historic') or props.get('amenity') or 'item')}"

        mesh = bpy.data.meshes.new(label)
        bm.to_mesh(mesh)
        bm.free()
        obj = bpy.data.objects.new(label, mesh)
        obj.location = (float(x), float(y), 0.0)
        col.objects.link(obj)
        obj.data.materials.append(mat)
        count += 1
    return count


def setup_lights_and_camera(col: bpy.types.Collection, radius_m: float) -> None:
    # Sun light
    sun_data = bpy.data.lights.new(name="Sun_Tashkent", type="SUN")
    sun_data.energy = 3.5
    sun_obj = bpy.data.objects.new(name="Sun_Tashkent", object_data=sun_data)
    sun_obj.rotation_euler = (math.radians(52.0), math.radians(15.0), math.radians(-35.0))
    col.objects.link(sun_obj)

    # Perspective overview camera
    cam_data = bpy.data.cameras.new(name="Cam_Overview")
    cam_data.clip_start = 0.5
    cam_data.clip_end = 5000.0
    cam_obj = bpy.data.objects.new(name="Cam_Overview", object_data=cam_data)
    dist = max(radius_m * 1.8, 80.0)
    cam_obj.location = (dist, -dist, dist * 0.85)
    direction = (-cam_obj.location).normalized()
    cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    col.objects.link(cam_obj)
    bpy.context.scene.camera = cam_obj


def export_glb_and_tileset(origin_meta: dict[str, Any], cfg: dict[str, Any]) -> None:
    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    glb_name = f"{origin_meta.get('project_name', 'tashkent_blockout')}_v01.glb"
    glb_path = EXPORTS_DIR / glb_name

    tileset_cfg = cfg.get("tileset", {})
    bpy.ops.export_scene.gltf(
        filepath=str(glb_path),
        export_format="GLB",
        export_yup=bool(tileset_cfg.get("y_up", True)),
        export_apply=True,
        export_draco_mesh_compression_enable=bool(tileset_cfg.get("draco_compression", True)),
    )

    radius_m = float(origin_meta.get("radius_m", 50.0))
    max_h = 40.0
    tileset = {
        "asset": {"version": "1.1"},
        "geometricError": float(tileset_cfg.get("geometric_error", 16.0)),
        "root": {
            "transform": origin_meta.get("tileset_root_transform_enu_to_ecef"),
            "boundingVolume": {
                "box": [
                    0.0, 0.0, max_h / 2.0,
                    radius_m, 0.0, 0.0,
                    0.0, radius_m, 0.0,
                    0.0, 0.0, max_h / 2.0,
                ]
            },
            "geometricError": 0.0,
            "refine": "REPLACE",
            "content": {"uri": glb_name},
        },
    }
    (EXPORTS_DIR / "tileset.json").write_text(json.dumps(tileset, indent=2), encoding="utf-8")
    print(f"[EXPORT] GLB: {glb_path}")
    print(f"[EXPORT] 3D Tiles: {EXPORTS_DIR / 'tileset.json'}")


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    do_export_glb = "--export-glb" in argv

    print(f"[INFO] PROJECT_ROOT = {PROJECT_ROOT}")
    print(f"[INFO] PROCESSED_DIR = {PROCESSED_DIR}")
    origin_path = PROCESSED_DIR / "scene_origin.json"
    if not origin_path.exists():
        raise FileNotFoundError(
            f"Missing {origin_path}. Run fetch_osm.py first so 02_processed/ contains GeoJSON files."
        )

    cfg = load_json(CONFIG_PATH)
    origin_meta = load_json(origin_path)
    radius_m = float(origin_meta.get("radius_m", cfg.get("radius_m", 50.0)))
    extent = radius_m * 2.0

    clear_default_scene()
    setup_scene_units_and_clipping(cfg)
    cols = create_collections()

    # Placeholder materials
    mat_sat = get_or_create_material("MAT_Ref_Satellite", (0.25, 0.25, 0.25, 1.0), roughness=1.0)
    mat_terrain = get_or_create_material("MAT_Terrain_Base", (0.45, 0.44, 0.40, 1.0), roughness=0.95)
    mat_asphalt = get_or_create_material("MAT_Road_Asphalt", (0.16, 0.16, 0.17, 1.0), roughness=0.85)
    mat_walkway = get_or_create_material("MAT_Sidewalk_Tile", (0.62, 0.60, 0.56, 1.0), roughness=0.8)
    mat_bldg = get_or_create_material("MAT_Building_Blockout", (0.82, 0.78, 0.72, 1.0), roughness=0.75)
    mat_park = get_or_create_material("MAT_Park_Grass", (0.22, 0.45, 0.20, 1.0), roughness=0.95)
    mat_water = get_or_create_material("MAT_Water", (0.12, 0.35, 0.55, 1.0), roughness=0.15)
    mat_tree = get_or_create_material("MAT_Tree_Proxy", (0.14, 0.38, 0.14, 1.0), roughness=0.9)
    mat_monument = get_or_create_material("MAT_Prop_Proxy", (0.72, 0.58, 0.32, 1.0), roughness=0.6)

    sat_z = float(cfg.get("blender", {}).get("satellite_z_m", -0.05))
    create_ground_plane("REF_Satellite_Plane", extent, extent, z=sat_z, collection=cols["00_REF_Satellite"], material=mat_sat)
    create_ground_plane("Terrain_Base", extent, extent, z=0.0, collection=cols["01_Terrain"], material=mat_terrain)

    n_bldg = import_buildings(cols["04_Buildings_Tier2_Modular"], mat_bldg)
    n_roads = import_roads(cols["02_Roads_Sidewalks"], mat_asphalt, mat_walkway)
    n_parks = import_parks_and_water(cols["06_Water_Parks"], mat_park, mat_water)
    n_props = import_props(cols["07_Props_Trees"], mat_tree, mat_monument)
    setup_lights_and_camera(cols["08_Lights_Cameras"], radius_m)

    SCENES_DIR.mkdir(parents=True, exist_ok=True)
    blend_path = SCENES_DIR / "v01_blockout.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
    print(
        f"[DONE] Saved {blend_path} | Buildings={n_bldg}, Roads={n_roads}, Parks/Water={n_parks}, Props={n_props}"
    )

    if do_export_glb:
        export_glb_and_tileset(origin_meta, cfg)


if __name__ == "__main__":
    main()
