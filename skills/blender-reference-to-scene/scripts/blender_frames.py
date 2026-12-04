"""Blender background worker for render_take.py."""

import argparse
import json
import os
from pathlib import Path
import sys

import bpy


SCENE_RECORD = 'RENDER_TAKE_SCENE '


def set_output(scene, scale, samples):
    render = scene.render
    image = render.image_settings
    if scale is not None:
        render.resolution_percentage = scale
    if samples is not None:
        if render.engine == 'CYCLES':
            scene.cycles.samples = samples
        elif render.engine in {'BLENDER_EEVEE', 'BLENDER_EEVEE_NEXT'}:
            scene.eevee.taa_render_samples = samples
        else:
            raise ValueError(f'--samples does not apply to {render.engine}.')

    depth = image.color_depth
    if hasattr(image, 'media_type'):
        image.media_type = 'IMAGE'
    image.file_format = 'PNG'
    image.color_depth = '16' if depth == '16' else '8'
    image.color_mode = 'RGBA' if render.film_transparent else 'RGB'
    render.use_file_extension = True
    render.use_overwrite = True
    render.use_placeholder = False
    render.use_persistent_data = False


def mute_file_outputs(tree, visited):
    if tree is None or tree in visited:
        return
    visited.add(tree)
    for node in tree.nodes:
        if node.type == 'OUTPUT_FILE':
            node.mute = True
        elif node.type == 'GROUP':
            mute_file_outputs(node.node_tree, visited)


def describe(scene):
    render = scene.render
    image = render.image_settings
    color = image if image.color_management == 'OVERRIDE' else scene
    display = color.display_settings.display_device
    if display != 'sRGB':
        raise ValueError(f'This SDR take requires an sRGB display. The scene uses {display!r}.')
    if render.use_multiview:
        raise ValueError('This take requires a single camera view. Multi-view is enabled.')

    scene.frame_set(scene.frame_start)
    if scene.camera is None:
        raise ValueError(f'Scene {scene.name!r} needs a camera at frame {scene.frame_start}.')
    view = color.view_settings
    return {
        'blender_version': bpy.app.version_string,
        'scene': scene.name,
        'camera_at_start': scene.camera.name,
        'camera_markers': [
            {'frame': marker.frame, 'camera': marker.camera.name}
            for marker in sorted(scene.timeline_markers, key=lambda item: item.frame)
            if marker.camera is not None
        ],
        'engine': render.engine,
        'frame_start': scene.frame_start,
        'frame_end': scene.frame_end,
        'scene_frame_step': scene.frame_step,
        'fps': render.fps,
        'fps_base': render.fps_base,
        'resolution': [render.resolution_x, render.resolution_y],
        'resolution_percentage': render.resolution_percentage,
        'pixel_aspect': [render.pixel_aspect_x, render.pixel_aspect_y],
        'crop_to_border': render.use_border and render.use_crop_to_border,
        'film_transparent': render.film_transparent,
        'png_depth': int(image.color_depth),
        'color': {
            'display_device': display,
            'view_transform': view.view_transform,
            'look': view.look,
            'exposure': view.exposure,
            'gamma': view.gamma,
        },
    }


def check_script_drivers():
    if bpy.app.autoexec_fail:
        raise RuntimeError(f'Blender blocked a scripted dependency: {bpy.app.autoexec_fail_message}')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--scale', type=int)
    parser.add_argument('--samples', type=int)
    parser.add_argument('--frames-dir', type=Path)
    parser.add_argument('--start', type=int)
    parser.add_argument('--end', type=int)
    parser.add_argument('--frames', nargs='+', type=int, help='Explicit Blender frame order for a review batch.')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    scene = bpy.context.scene
    set_output(scene, args.scale, args.samples)
    check_script_drivers()

    if args.frames_dir is None:
        print(SCENE_RECORD + json.dumps(describe(scene)), flush=True)
        check_script_drivers()
        return

    # Keep the compositor image, but avoid writing other takes' File Output paths.
    visited = set()
    for item in bpy.data.scenes:
        tree = getattr(item, 'compositing_node_group', None) or getattr(item, 'node_tree', None)
        mute_file_outputs(tree, visited)

    frames = args.frames if args.frames is not None else range(args.start, args.end + 1)
    for frame in frames:
        index = frame - scene.frame_start + 1
        target = args.frames_dir / f'frame_{index:06d}.png'
        pending = target.with_name(f'.{target.stem}.pending.png')
        pending.unlink(missing_ok=True)
        scene.frame_set(frame)
        check_script_drivers()
        if scene.camera is None:
            raise ValueError(f'Scene {scene.name!r} has no camera at frame {frame}.')
        print(f'Blender frame {frame} -> {target.name} [{scene.camera.name}]', flush=True)
        scene.render.filepath = str(pending)
        result = bpy.ops.render.render(write_still=True)
        check_script_drivers()
        if 'FINISHED' not in result or not pending.is_file() or not pending.stat().st_size:
            raise RuntimeError(f'Blender did not write frame {frame}.')
        os.link(pending, target)
        pending.unlink()


if __name__ == '__main__':
    main()
