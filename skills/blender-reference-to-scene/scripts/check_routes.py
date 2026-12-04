"""Sample authored walking lines in the evaluated geometry of an open Blender scene."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Vector

UP = Vector((0, 0, 1))


def route_plan(path):
    spec = json.loads(path.read_text(encoding='utf-8'))
    for key in ('nodes', 'segments', 'routes'):
        if not isinstance(spec.get(key), dict) or not spec[key]:
            raise ValueError(f'Provide a non-empty {key} object.')
    nodes, segments, routes = (spec[k] for k in ('nodes', 'segments', 'routes'))
    for name, xyz in nodes.items():
        if not isinstance(xyz, list) or len(xyz) != 3 or not all(type(v) in (int, float) and math.isfinite(v) for v in xyz):
            raise ValueError(f'{name}: expected a finite [x, y, z] in metres.')
    for name, chain in segments.items():
        if not isinstance(chain, list) or len(chain) < 2 or not all(isinstance(k, str) and k in nodes for k in chain):
            raise ValueError(f'{name}: a segment needs at least two defined node IDs.')
        if any(nodes[a][:2] == nodes[b][:2] for a, b in zip(chain, chain[1:])):
            raise ValueError(f'{name}: consecutive nodes need horizontal separation.')
    joins = []
    for name, route in routes.items():
        chain = route.get('segments') if isinstance(route, dict) else None
        if not isinstance(chain, list) or not chain or not all(isinstance(s, str) and s in segments for s in chain):
            raise ValueError(f'{name}: use an ordered list of defined segment IDs.')
        if type(route.get('closed', False)) is not bool:
            raise ValueError(f'{name}: closed must be a boolean.')
        following = chain[1:] + ([chain[0]] if route.get('closed') else [])
        for prev, nxt in zip(chain, following):
            a, b = segments[prev][-1], segments[nxt][0]
            joins.append({'route': name, 'segments': [prev, nxt], 'nodes': [a, b], 'passed': a == b})
    return nodes, segments, routes, joins


def transition_findings(scene, graph, previous, foot, max_step, height, unit_scale):
    """Use the same floor-step and body rays on legs, turns and segment joins."""
    epsilon = .0001 / unit_scale
    if abs(foot.z - previous.z) > max_step + epsilon:
        yield 'step_exceeds_limit', foot, None
    travel = foot - previous
    if travel.length <= epsilon:
        return
    direction = travel.normalized()
    skin = min(.025 / unit_scale, height * .02)
    for lift in (max_step + skin, height * .54, height * .90):
        hit, pos, _, _, obj, _ = scene.ray_cast(
            graph, previous + UP * lift, direction, distance=travel.length)
        if hit:
            yield 'obstruction', pos, obj
            return


def describe(kind, at, obj, unit_scale):
    return {'issue': kind, 'position_m': [round(v * unit_scale, 4) for v in at],
            'object': obj.name if obj is not None else None}


def sample_segment(scene, graph, points, settings, metres_per_unit):
    spacing, half_width, window, height, max_step, foot_radius = (
        getattr(settings, field) / metres_per_unit for field in
        ('spacing', 'half_width', 'floor_window', 'height', 'max_step', 'foot_radius'))
    min_normal = math.cos(math.radians(settings.max_slope))
    samples = 0
    issue_count = 0
    examples = []
    endpoints = {}

    def finding(kind, at, obj=None):
        nonlocal issue_count
        issue_count += 1
        if len(examples) < 16:
            examples.append(describe(kind, at, obj, metres_per_unit))

    def floor(point):
        hit, pos, normal, _, _, _ = scene.ray_cast(graph, point + UP * window, -UP, distance=2 * window)
        if hit and normal.z >= min_normal:
            return pos.z
        return None

    lanes = (-half_width, 0., half_width) if half_width else (0.,)
    for lane in lanes:
        endpoints[lane] = [None, None]
        previous = None
        for leg_index, (start, end) in enumerate(zip(points, points[1:])):
            forward = Vector((end.x-start.x, end.y-start.y, 0))
            leg_length = forward.length
            forward.normalize()
            side = UP.cross(forward)
            steps = max(1, math.ceil(leg_length / spacing))
            for i in range(steps + 1):
                point = start.lerp(end, i/steps) + side * lane
                samples += 1
                offsets = (Vector((0, 0, 0)),)
                if foot_radius:
                    offsets += tuple(axis * sign * foot_radius for axis in (forward, side) for sign in (-1, 1))
                nearby = [z for offset in offsets if (z := floor(point + offset)) is not None]
                if not nearby:
                    finding('missing_walkable_surface', point)
                    previous = None
                    continue
                foot = Vector((point.x, point.y, max(nearby)))
                if leg_index == 0 and i == 0:
                    endpoints[lane][0] = foot
                if leg_index == len(points)-2 and i == steps:
                    endpoints[lane][1] = foot
                skin = min(.025 / metres_per_unit, height * .02)
                hit, pos, _, _, obj, _ = scene.ray_cast(graph, foot + UP*skin, UP, distance=height-skin)
                if hit:
                    finding('low_clearance', pos, obj)
                if previous is not None:
                    for issue in transition_findings(scene, graph, previous, foot, max_step, height, metres_per_unit):
                        finding(*issue)
                previous = foot
    heights = [p.z * metres_per_unit if p is not None else None for p in endpoints[0.]]
    result = {'passed': issue_count == 0, 'samples': samples, 'endpoint_floor_m': heights,
              'finding_count': issue_count, 'first_findings': examples}
    return result, endpoints


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('plan', type=Path)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--scene', help='Default: active scene in the file.')
    parser.add_argument('--frame', type=int, help='Use the saved frame when omitted.')
    parser.add_argument('--spacing', type=float, default=.12, help='Maximum horizontal sample spacing in metres.')
    parser.add_argument('--half-width', type=float, default=.25, help='Left/right lane offset; zero samples the centre only.')
    parser.add_argument('--height', type=float, default=1.8, help='Required headroom in metres.')
    parser.add_argument('--max-step', type=float, default=.25, help='Maximum floor-height change between samples in metres.')
    parser.add_argument('--floor-window', type=float, default=.45, help='Search distance above and below the planned surface in metres.')
    parser.add_argument('--foot-radius', type=float, default=.036, help='Support probe offset near paving joints in metres.')
    parser.add_argument('--max-slope', type=float, default=60., help='Maximum supporting face angle from horizontal in degrees.')
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
    source = Path(bpy.data.filepath)
    if not source.is_file():
        parser.error('Open a saved .blend first.')
    if args.report.suffix.lower() != '.json' or args.report.resolve() in {args.plan.resolve(), source.resolve()}:
        parser.error('Use a separate .json path for the report.')
    positive = (args.spacing, args.height, args.max_step, args.floor_window)
    nonnegative = (args.foot_radius, args.half_width)
    if not all(math.isfinite(v) and v>0 for v in positive) or not all(math.isfinite(v) and v>=0 for v in nonnegative):
        parser.error('Invalid probe dimensions.')
    if args.max_step >= args.height or not 0 <= args.max_slope < 90:
        parser.error('Require max-step < height and a slope angle in [0, 90).')
    nodes, segments, routes, joins = route_plan(args.plan)
    scene = bpy.context.scene
    if args.scene:
        scene = bpy.data.scenes[args.scene]
        bpy.context.window.scene = scene
    if args.frame is not None:
        scene.frame_set(args.frame)
    graph = bpy.context.evaluated_depsgraph_get()
    scale = scene.unit_settings.scale_length if scene.unit_settings.system != 'NONE' else 1.
    coords = {key: Vector(xyz) / scale for key, xyz in nodes.items()}
    results, endpoints = {}, {}
    for name in dict.fromkeys(s for route in routes.values() for s in route['segments']):
        points = [coords[k] for k in segments[name]]
        results[name], endpoints[name] = sample_segment(scene, graph, points, args, scale)
    for joint in joins:
        before, after = joint['segments']
        z0, z1 = results[before]['endpoint_floor_m'][1], results[after]['endpoint_floor_m'][0]
        joint['surface_delta_m'] = None if z0 is None or z1 is None else abs(z0-z1)
        findings = []
        if joint['passed']:
            for lane, (_, incoming) in endpoints[before].items():
                outgoing = endpoints[after][lane][0]
                if incoming is None or outgoing is None:
                    findings.append({'issue': 'missing_join_support', 'lane_offset_m': lane * scale})
                    continue
                for issue, at, obj in transition_findings(scene, graph, incoming, outgoing,
                                                         args.max_step / scale, args.height / scale, scale):
                    findings.append(describe(issue, at, obj, scale))
        joint['findings'] = findings
        joint['passed'] = joint['passed'] and not findings
    passed = {name: all(results[s]['passed'] for s in route['segments']) and
              all(joint['passed'] for joint in joins if joint['route'] == name) for name, route in routes.items()}
    digest = hashlib.sha256()
    with source.open("rb") as source_stream:
        for block in iter(lambda: source_stream.read(1024 * 1024), b""):
            digest.update(block)
    source_hash = digest.hexdigest()
    report = {'passed': all(passed.values()), 'routes': passed, 'scene': scene.name, 'frame': scene.frame_current,
              'source_file': source.name, 'source_sha256': source_hash,
              'plan_sha256': hashlib.sha256(args.plan.read_bytes()).hexdigest(), 'metres_per_unit': scale,
              'settings': {k:v for k,v in vars(args).items() if k not in ('report','plan','scene','frame')},
              'segments': results, 'joins': joins}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf-8')
    print(json.dumps(passed, ensure_ascii=False), flush=True)
    if not report['passed']:
        raise RuntimeError('Walking line or route join failed. See the JSON report.')


if __name__ == '__main__':
    run()
