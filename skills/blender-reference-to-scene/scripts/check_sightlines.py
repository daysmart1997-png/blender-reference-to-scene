"""Probe a Blender camera for geometric occlusion by named opaque meshes."""
import argparse
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector
from mathutils.bvhtree import BVHTree


def read_mesh(name, view_layer, depsgraph):
    obj = view_layer.objects.get(name)
    if obj is None or obj.type != "MESH":
        raise ValueError(f"Expected a direct mesh object in the active view layer: {name}")
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        vertices = [evaluated.matrix_world @ p.co for p in mesh.vertices]
        mesh.calc_loop_triangles()
        faces = [tuple(t.vertices) for t in mesh.loop_triangles]
        if not faces:
            raise ValueError(f"No evaluated faces on {name}")
        surface_indices = {index for triangle in faces for index in triangle}
        surface_vertices = [vertices[index] for index in sorted(surface_indices)]
        return surface_vertices, BVHTree.FromPolygons(vertices, faces, all_triangles=True)
    finally:
        evaluated.to_mesh_clear()


def camera_ray(camera, frame, u, v):
    left, right, bottom, top, plane_depth = frame
    x = left + (right - left) * u
    y = bottom + (top - bottom) * v
    lens = camera.data
    if lens.type == "PERSP":
        line = Vector((x, y, -plane_depth)) / plane_depth
        near, far = line * lens.clip_start, line * lens.clip_end
    else:
        near = Vector((x, y, -lens.clip_start))
        far = Vector((x, y, -lens.clip_end))
    matrix = camera.matrix_world.normalized()
    origin = matrix @ near
    ray = matrix @ far - origin
    return origin, ray.normalized(), ray.length


def inspect_target(scene, camera, frame, bounds, target, blockers, grid):
    vertices, tree = target
    projected = [world_to_camera_view(scene, camera, p) for p in vertices]
    near, far = camera.data.clip_start, camera.data.clip_end
    left, right, bottom, top = bounds
    outside = sum(not (left <= p.x <= right and bottom <= p.y <= top and near <= p.z <= far)
                  for p in projected)
    # A triangle crossing the near plane can cover more pixels than its projected corners suggest.
    depths = [p.z for p in projected]
    nearest, farthest = min(depths), max(depths)
    extent = margins = None
    if nearest >= near:
        x0, x1 = min(p.x for p in projected), max(p.x for p in projected)
        y0, y1 = min(p.y for p in projected), max(p.y for p in projected)
        extent = dict(left=x0, right=x1, bottom=y0, top=y1)
        settings = scene.render
        width = settings.resolution_x * settings.resolution_percentage // 100
        height = settings.resolution_y * settings.resolution_percentage // 100
        margins = dict(left=(x0-left)*width, right=(right-x1)*width,
                       bottom=(y0-bottom)*height, top=(top-y1)*height)
        left, right = max(left, x0), min(right, x1)
        bottom, top = max(bottom, y0), min(top, y1)
    hits = {name: 0 for name in blockers}
    target_hits = 0
    if left < right and bottom < top and nearest <= far and farthest >= near:
        for row in range(grid):
            v = bottom + (top - bottom) * (row + .5) / grid
            for col in range(grid):
                u = left + (right - left) * (col + .5) / grid
                origin, ray, limit = camera_ray(camera, frame, u, v)
                distance = tree.ray_cast(origin, ray, limit)[3]
                if distance is None:
                    continue
                target_hits += 1
                # Ignore touching or coplanar contacts when looking for a nearer surface.
                closest = max(0., distance - max(1e-6, distance * 1e-7))
                first = None
                for name, blocker in blockers.items():
                    depth = blocker.ray_cast(origin, ray, closest)[3]
                    if depth is not None and depth < closest:
                        closest, first = depth, name
                if first is not None:
                    hits[first] += 1
    clear = target_hits - sum(hits.values())
    return {
        "fully_in_camera_frame_and_clip_range": outside == 0,
        "evaluated_surface_vertices": len(vertices),
        "vertices_outside_frame_or_clip_range": outside,
        "projected_bounds_ndc": extent,
        "signed_render_edge_margins_px": margins,
        "target_silhouette_samples": target_hits,
        "first_named_blocker_samples": hits,
        "clear_of_named_blockers_samples": clear,
        "sampled_clear_fraction": clear / target_hits if target_hits and blockers else None,
    }


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", help="Scene name. Defaults to the active scene.")
    parser.add_argument("--camera", help="Camera object name. Defaults to the scene's camera.")
    parser.add_argument("--frame", type=int, help="Evaluate at this frame in memory.")
    parser.add_argument("--target", required=True, action="append", help="Direct target mesh; repeat for distinct parts.")
    parser.add_argument("--blocker", action="append", default=[],
                        help="Named opaque foreground mesh; omit for a framing-only check.")
    parser.add_argument("--grid", type=int, default=48, help="Sample rows/columns per target's visible bounds.")
    parser.add_argument("--json", type=Path, help="Optional JSON output. The blend file is read-only.")
    args = parser.parse_args(argv)
    if args.grid < 1 or set(args.target) & set(args.blocker):
        parser.error("Use a positive grid and disjoint target and blocker names.")
    if args.json and args.json.suffix.lower() != ".json":
        parser.error("--json needs a .json output file.")
    if args.scene:
        bpy.context.window.scene = bpy.data.scenes[args.scene]
    scene = bpy.context.scene
    if args.frame is not None:
        scene.frame_set(args.frame)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    selected = scene.objects.get(args.camera) if args.camera else scene.camera
    if selected is None or selected.type != "CAMERA" or selected.data.type not in {"ORTHO", "PERSP"}:
        parser.error("Select a perspective or orthographic camera in the scene.")
    camera = selected.evaluated_get(depsgraph)
    corners = camera.data.view_frame(scene=scene)
    frame = (min(p.x for p in corners), max(p.x for p in corners),
             min(p.y for p in corners), max(p.y for p in corners), -corners[0].z)
    render = scene.render
    bounds = (0., 1., 0., 1.)
    if render.use_border:
        bounds = (render.border_min_x, render.border_max_x, render.border_min_y, render.border_max_y)
    blockers = {name: read_mesh(name, bpy.context.view_layer, depsgraph)[1] for name in dict.fromkeys(args.blocker)}
    targets = {}
    for name in dict.fromkeys(args.target):
        mesh = read_mesh(name, bpy.context.view_layer, depsgraph)
        targets[name] = inspect_target(scene, camera, frame, bounds, mesh, blockers, args.grid)
    report = {"source": bpy.data.filepath, "scene": scene.name, "camera": camera.name,
              "scope": "named_opaque_meshes" if blockers else "framing_only",
              "frame": scene.frame_current, "camera_type": camera.data.type, "grid": args.grid,
              "full_frame_resolution_px": [render.resolution_x * render.resolution_percentage // 100,
                                           render.resolution_y * render.resolution_percentage // 100],
              "camera_border_left_right_bottom_top": bounds, "targets": targets}
    result = json.dumps(report, indent=2, ensure_ascii=False)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        output = NamedTemporaryFile(mode="w", encoding="utf-8", dir=args.json.parent, delete=False)
        temporary = Path(output.name)
        try:
            with output:
                output.write(result + "\n")
            temporary.replace(args.json)
        finally:
            temporary.unlink(missing_ok=True)
    print(result)


if __name__ == "__main__":
    main(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
