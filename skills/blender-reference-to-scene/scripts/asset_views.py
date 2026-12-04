"""Render three orthographic inspection views of one collection in Blender.

Usage: Blender -b asset.blend --python-exit-code 1 -P asset_views.py --
       --collection 'Asset Collection' --out path/to/new-directory [--size 768]
"""

import argparse
from array import array
from itertools import product
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import bpy
from mathutils import Matrix, Vector


SURFACE_TYPES = {"MESH", "CURVE", "SURFACE", "FONT", "META"}
HELPER_TYPES = {"EMPTY", "LIGHT", "CAMERA", "ARMATURE", "LATTICE", "SPEAKER", "LIGHT_PROBE"}
# Camera position relative to the asset, then world direction at the top of the image.
VIEW_AXES = {
    "front": ((0, -1, 0), (0, 0, 1)),
    "right": ((1, 0, 0), (0, 0, 1)),
    "top": ((0, 0, 1), (0, 1, 0)),
}


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collection", required=True, help="Exact Blender collection name")
    parser.add_argument("--out", required=True, type=Path, help="New output directory")
    parser.add_argument("--size", type=int, default=768, help="Width and height in pixels")
    script_args = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    args = parser.parse_args(script_args)
    resolution = bpy.types.RenderSettings.bl_rna.properties["resolution_x"]
    if not resolution.hard_min <= args.size <= resolution.hard_max:
        parser.error(f"--size must be between {resolution.hard_min} and {resolution.hard_max}")
    args.out = args.out.expanduser().absolute()
    if args.out.exists() or args.out.is_symlink():
        raise FileExistsError(f"Choose a new output directory: {args.out}")
    return args


def asset_collection(name):
    matches = [collection for collection in bpy.data.collections if collection.name == name]
    if not matches:
        raise ValueError(f"No collection named {name!r} in {bpy.data.filepath}")
    if len(matches) > 1:
        raise ValueError(f"Collection name {name!r} is ambiguous across linked libraries")
    return matches[0]


def bounding_corners(mesh):
    coordinates = array("f", [0.0]) * (3 * len(mesh.vertices))
    mesh.vertices.foreach_get("co", coordinates)
    flat = memoryview(coordinates)
    bounds = [(min(flat[axis::3]), max(flat[axis::3])) for axis in range(3)]
    return tuple(Vector(corner) for corner in product(*bounds))


def render_hidden_members(root):
    pending = [root]
    visited = set()
    hidden = set()
    while pending:
        collection = pending.pop()
        if collection in visited:
            continue
        visited.add(collection)
        if collection.hide_render and not collection.hide_viewport:
            hidden.add(collection)
        pending.extend(collection.children)
        for obj in collection.objects:
            if obj.hide_render and not obj.hide_viewport:
                hidden.add(obj)
            if obj.instance_type == "COLLECTION" and obj.instance_collection is not None:
                pending.append(obj.instance_collection)
    return hidden


def snapshot_asset(source_scene, collection):
    evaluation_scene = bpy.data.scenes.new("Asset Inspection Evaluation")
    evaluation_scene.collection.children.link(collection)
    evaluation_scene.render.fps = source_scene.render.fps
    evaluation_scene.render.fps_base = source_scene.render.fps_base
    evaluation_scene.unit_settings.system = source_scene.unit_settings.system
    evaluation_scene.unit_settings.scale_length = source_scene.unit_settings.scale_length
    hidden = render_hidden_members(collection)
    try:
        # Preserve render exclusions when gathering the viewport-evaluated mesh surfaces.
        for member in hidden:
            member.hide_viewport = True
        layer = evaluation_scene.view_layers[0]
        with bpy.context.temp_override(scene=evaluation_scene, view_layer=layer):
            evaluation_scene.frame_set(source_scene.frame_current, subframe=source_scene.frame_subframe)
            surfaces, lower, upper, skipped_types = gather_surfaces(bpy.context.evaluated_depsgraph_get())
    finally:
        bpy.data.scenes.remove(evaluation_scene)
        for member in hidden:
            member.hide_viewport = False
    if not surfaces:
        raise ValueError(f"No visible mesh surfaces found in collection {collection.name!r}")
    return surfaces, lower, upper, skipped_types


def gather_surfaces(depsgraph):
    surfaces = []
    skipped_types = set()
    meshes = {}
    lower = [math.inf] * 3
    upper = [-math.inf] * 3

    for instance in depsgraph.object_instances:
        evaluated = instance.object
        if not instance.show_self or evaluated.original.hide_render:
            continue
        if evaluated.type not in SURFACE_TYPES:
            if evaluated.type not in HELPER_TYPES:
                skipped_types.add(evaluated.type)
            continue

        key = evaluated.as_pointer()
        if key not in meshes:
            mesh = bpy.data.meshes.new_from_object(evaluated, depsgraph=depsgraph)
            meshes[key] = (mesh, bounding_corners(mesh)) if len(mesh.polygons) else (None, ())
        mesh, corners = meshes[key]
        if mesh is None:
            continue

        transform = instance.matrix_world.copy()
        for corner in corners:
            for axis, coordinate in enumerate(transform @ corner):
                if not math.isfinite(coordinate):
                    raise ValueError(f"Non-finite bounds for {evaluated.name!r}")
                lower[axis] = min(lower[axis], coordinate)
                upper[axis] = max(upper[axis], coordinate)
        surfaces.append((evaluated.name, mesh, transform))
    return surfaces, lower, upper, sorted(skipped_types)


def inspection_scene(surfaces, center, size):
    scene = bpy.data.scenes.new("Asset Inspection Render")
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x = size
    scene.render.resolution_y = size
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.film_transparent = True
    scene.view_settings.view_transform = "Standard"

    shading = scene.display.shading
    shading.light = "STUDIO"
    shading.color_type = "MATERIAL"
    shading.show_shadows = False
    shading.show_cavity = True
    shading.cavity_type = "BOTH"
    shading.show_backface_culling = False

    anchor = bpy.data.objects.new("Inspection Origin", None)
    scene.collection.objects.link(anchor)
    recenter = Matrix.Translation(-center)
    for name, mesh, transform in surfaces:
        obj = bpy.data.objects.new(name, mesh)
        scene.collection.objects.link(obj)
        obj.parent = anchor
        # Keep the full affine transform, including shear from scaled parents or instances.
        obj.matrix_parent_inverse = recenter @ transform

    camera = bpy.data.objects.new("Orthographic Inspection", bpy.data.cameras.new("Orthographic Inspection"))
    scene.collection.objects.link(camera)
    scene.camera = camera
    camera.rotation_mode = "QUATERNION"
    camera.data.type = "ORTHO"
    return scene, camera


def render_views(scene, camera, scale, directory):
    distance = max(0.01, 2.0 * scale)
    camera.data.ortho_scale = scale
    camera.data.clip_start = distance * 0.01
    camera.data.clip_end = distance * 2.0

    views = {}
    for name, (toward_camera, image_up) in VIEW_AXES.items():
        offset, up = Vector(toward_camera), Vector(image_up)
        right = up.cross(offset)
        camera.location = offset * distance
        camera.rotation_quaternion = Matrix((right, up, offset)).transposed().to_quaternion()
        filename = f"{name}.png"
        output = directory / filename
        scene.render.filepath = str(output)
        result = bpy.ops.render.render(scene=scene.name, write_still=True)
        if result != {"FINISHED"} or not output.is_file() or not output.stat().st_size:
            raise RuntimeError(f"Blender did not save {output}")
        views[name] = {
            "file": filename,
            "camera_side": list(toward_camera),
            "image_up": list(image_up),
            "image_right": list(right),
        }
    return views


def main():
    args = parse_args()
    if not bpy.app.background or not bpy.data.filepath:
        raise RuntimeError("Run Blender in background mode with an existing .blend file")
    source_scene = bpy.context.scene
    collection = asset_collection(args.collection)
    surfaces, lower, upper, skipped_types = snapshot_asset(source_scene, collection)
    center = Vector([(low + high) * 0.5 for low, high in zip(lower, upper)])
    span = max(high - low for low, high in zip(lower, upper))
    scale = span * 1.15
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError(f"Collection {collection.name!r} has a degenerate framing extent")
    scene, camera = inspection_scene(surfaces, center, args.size)

    # Stage the whole set before claiming the output path. Publish metadata last.
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".asset-views-", dir=args.out.parent) as temp:
        stage = Path(temp)
        views = render_views(scene, camera, scale, stage)
        metadata = {
            "source_blend": bpy.data.filepath,
            "source_scene": source_scene.name,
            "collection": collection.name,
            "frame": source_scene.frame_current,
            "subframe": source_scene.frame_subframe,
            "evaluation": "isolated viewport mesh surfaces",
            "render_engine": scene.render.engine,
            "resolution_px": [args.size, args.size],
            "framing_bounds_world": {"min": lower, "max": upper},
            "image_center_world": list(center),
            "ortho_scale_world": camera.data.ortho_scale,
            "pixels_per_blender_unit": args.size / camera.data.ortho_scale,
            "scene_units": {
                "system": source_scene.unit_settings.system,
                "scale_length": source_scene.unit_settings.scale_length,
            },
            "surface_instances": len(surfaces),
            "skipped_object_types": skipped_types,
            "views": views,
        }
        (stage / "metadata.json").write_text(json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

        args.out.mkdir()
        for filename in [view["file"] for view in views.values()] + ["metadata.json"]:
            (stage / filename).rename(args.out / filename)
    print(f"Rendered {collection.name!r} to {args.out}")


if __name__ == "__main__":
    main()
