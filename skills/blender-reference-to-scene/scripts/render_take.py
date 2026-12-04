#!/usr/bin/env python3
"""Render the saved Blender scene to PNGs, encode an MP4, and check the decoded take."""

import argparse
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
from statistics import median
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

from png_integrity import THUMBNAIL, png_contents


WORKER = Path(__file__).resolve().with_name('blender_frames.py')
FRAME_PATTERN = 'frame_%06d.png'
SCENE_RECORD = 'RENDER_TAKE_SCENE '
APP_BINARIES = {
    'blender': ['/Applications/Blender.app/Contents/MacOS/Blender'],
    'ffmpeg': ['/Applications/VideoFusion-macOS.app/Contents/Resources/ffmpeg'],
    'ffprobe': ['/Applications/CapCut.app/Contents/Resources/ffprobe'],
}


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError('Use an integer of at least 1.')
    return number


def frame_list(value):
    try:
        return list(dict.fromkeys(int(item.strip()) for item in value.split(',')))
    except ValueError as error:
        raise argparse.ArgumentTypeError('Use comma-separated Blender frame numbers in review order.') from error


def roi(value):
    name, _, coordinates = value.partition(':')
    try:
        left, top, right, bottom = map(float, coordinates.split(','))
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', name):
            raise ValueError
        if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
            raise ValueError
    except ValueError as error:
        raise argparse.ArgumentTypeError('Use name:left,top,right,bottom with coordinates from 0 to 1.') from error
    return name, (left, top, right, bottom)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='Saved .blend, or a clip in --qa-only mode.')
    parser.add_argument('take_dir', type=Path, help='New output directory, or an unfinished take with --resume.')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--qa-only', action='store_true', help='Decode and inspect an existing video.')
    modes.add_argument('--resume', action='store_true', help='Continue a take that has no final MP4.')
    parser.add_argument('--scene', help='Select a named Blender scene in the saved file (e.g. a linked clay scene).')
    parser.add_argument('--review-frames', type=frame_list, default=[], metavar='F1,F2,...',
                        help='Render these Blender frame numbers first, in order, then complete the take.')
    parser.add_argument('--review-only', action='store_true',
                        help='Stop after the requested review PNGs. Use --resume to finish the take.')
    parser.add_argument('--scale', type=positive_int, help='Override Blender resolution percentage (1–100).')
    parser.add_argument('--samples', type=positive_int, help='Override Cycles or Eevee render samples.')
    parser.add_argument('--batch-size', type=int, default=24, help='Frames per Blender process (default 24, 0 for no limit).')
    parser.add_argument('--loop', action='store_true', help='Check last-to-first continuity.')
    parser.add_argument('--roi', type=roi, action='append', default=[], help='Add a region as name:left,top,right,bottom (0–1).')
    for name in APP_BINARIES:
        parser.add_argument(f'--{name}', help=f'Override the {name} executable.')
    args = parser.parse_args()
    if args.scale is not None and args.scale > 100:
        parser.error('--scale must be between 1 and 100.')
    if args.batch_size < 0:
        parser.error('--batch-size cannot be negative.')
    if args.review_only and not args.review_frames:
        parser.error('--review-only requires --review-frames.')
    if args.qa_only and (args.scale is not None or args.samples is not None or args.scene is not None or args.review_frames):
        parser.error('--scale, --samples, --scene and --review-frames apply to Blender rendering.')
    return args


def find_executable(name, override):
    candidates = [str(Path(override).expanduser())] if override else [name, *APP_BINARIES[name]]
    if override and (os.sep in override or Path(override).exists()):
        candidates = [str(Path(override).expanduser().resolve())]
    for candidate in candidates:
        path = shutil.which(candidate)
        if path:
            return str(Path(path).absolute())
    raise ValueError(f'Could not find an executable {name}. Supply --{name} PATH.')


def run(command, log, *, capture=False, cwd=None):
    print(f'\n$ {shlex.join(command)}', file=log, flush=True)
    result = subprocess.run(
        command, cwd=cwd, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE if capture else log, stderr=log, text=True,
    )
    if capture:
        print(result.stdout, file=log, flush=True)
    if result.returncode:
        tool = Path(command[0]).name
        raise RuntimeError(f'{tool} exited with status {result.returncode}. See {log.name}.')
    return result.stdout


def save_json(path, value):
    pending = path.with_name(f'.{path.name}.pending')
    pending.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    pending.replace(path)


def file_stamp(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def source_hash(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for data in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            digest.update(data)
    return digest.hexdigest()


def check_stamp(path, stamp):
    if file_stamp(path) != stamp:
        raise ValueError(f'{path} changed during this run. Use a new output directory for the new source.')


def blender_command(blender, source, overrides):
    command = [blender, '-b', str(source)]
    if 'scene' in overrides:
        command.extend(['-S', overrides['scene']])
    command.extend(['--python-exit-code', '1', '--python', str(WORKER), '--'])
    for flag, value in overrides.items():
        if flag != 'scene' and value is not None:
            command.extend([f'--{flag}', str(value)])
    return command


def initialize_take(args, source, output, blender, log):
    path = output / 'take.json'
    previous = json.loads(path.read_text(encoding='utf-8')) if args.resume else None
    stamp = file_stamp(source)
    digest = source_hash(source)
    check_stamp(source, stamp)
    if previous and (previous['source'] != str(source) or previous['source_sha256'] != digest):
        raise ValueError('This take was rendered from a different Blender file or revision.')

    overrides = {'scale': None, 'samples': None}
    if previous:
        overrides.update(previous['overrides'])
    for key in ('scale', 'samples', 'scene'):
        value = getattr(args, key)
        if value is not None:
            overrides[key] = value
    command = blender_command(blender, source, overrides)
    metadata = run(command, log, capture=True)
    record = next((line for line in metadata.splitlines() if line.startswith(SCENE_RECORD)), '')
    if not record:
        raise ValueError('Blender did not describe an active scene. See render.log.')
    scene = json.loads(record[len(SCENE_RECORD):])
    if 'scene' in overrides and scene['scene'] != overrides['scene']:
        raise ValueError(f"Requested scene {overrides['scene']!r}, but Blender opened {scene['scene']!r}.")
    manifest = {
        'version': 1,
        'source': str(source),
        'source_sha256': digest,
        'overrides': overrides,
        'scene': scene,
    }
    check_stamp(source, stamp)
    if previous and previous != manifest:
        raise ValueError('The Blender version or render settings differ from the take manifest.')
    if not previous:
        save_json(path, manifest)
    return manifest, command, stamp


def frame_name(index):
    return FRAME_PATTERN % index


def render_priority(source, stamp, command, directory, start, count, frames, batch_size, log):
    end = start + count - 1
    outside = [frame for frame in frames if not start <= frame <= end]
    if outside:
        raise ValueError(f'Review frames {outside} fall outside the Blender timeline [{start}, {end}].')
    missing = [frame for frame in frames if not (directory / frame_name(frame - start + 1)).is_file()]
    batch_size = batch_size or count
    for offset in range(0, len(missing), batch_size):
        batch = missing[offset:offset + batch_size]
        print(f'Rendering review frames {batch}', flush=True)
        check_stamp(source, stamp)
        run([*command, '--frames-dir', str(directory), '--frames', *map(str, batch)], log)
        check_stamp(source, stamp)


def render_missing(source, stamp, command, directory, start, count, batch_size, log):
    batch_size = batch_size or count
    index = 1
    while index <= count:
        if (directory / frame_name(index)).exists():
            index += 1
            continue
        first = index
        while index <= count and index - first < batch_size:
            if (directory / frame_name(index)).exists():
                break
            index += 1
        first_frame, last_frame = start + first - 1, start + index - 2
        print(f'Rendering Blender frames {first_frame}–{last_frame}', flush=True)
        check_stamp(source, stamp)
        run([*command, '--frames-dir', str(directory), '--start', str(first_frame), '--end', str(last_frame)], log)
        check_stamp(source, stamp)


def sequence_check(directory, count, scene):
    expected = [frame_name(index) for index in range(1, count + 1)]
    actual = {path.name for path in directory.glob('frame_*.png')}
    missing = sorted(set(expected) - actual)
    extra = sorted(actual - set(expected))
    if missing or extra:
        raise ValueError(f'Frame sequence has {len(missing)} missing and {len(extra)} extra files. '
                         f'First missing: {missing[:6]}; first extra: {extra[:6]}.')
    return check_png_images(directory, expected, scene)


def check_png_images(directory, names, scene):
    hashes = set()
    first = None
    for name in names:
        path = directory / name
        header, digest = png_contents(path, verify_pixels=True)
        if first is None:
            first = header
        if header != first or header[2:] != (scene['png_depth'], 6 if scene['film_transparent'] else 2):
            raise ValueError(f'{path}: image format or dimensions differ from the take.')
        hashes.add(digest)
    full_size = tuple(size * scene['resolution_percentage'] // 100 for size in scene['resolution'])
    if not scene['crop_to_border'] and first[:2] != full_size:
        raise ValueError(f'PNG size {first[:2]} in {directory} differs from the render settings {full_size}.')
    return {'frames': len(names), 'width': first[0], 'height': first[1], 'bit_depth': first[2],
            'unique_png_image_payloads': len(hashes)}


def blender_fraction(value):
    """Recover rates such as 1.001 from Blender's single-precision fields."""
    packed = struct.pack('f', value)
    exact = Fraction(value)
    for denominator in (10, 100, 1000, 10_000, 100_000):
        candidate = exact.limit_denominator(denominator)
        if struct.pack('f', float(candidate)) == packed:
            return candidate
    for digits in range(1, 10):
        decimal = format(value, f'.{digits}g')
        if struct.pack('f', float(decimal)) == packed:
            return Fraction(decimal)
    return exact


def ffmpeg_base(executable):
    return [executable, '-nostdin', '-hide_banner', '-loglevel', 'error', '-xerror', '-err_detect', 'explode']


def encode(ffmpeg, directory, movie, expected, transparent, log):
    width, height = expected['size']
    rate = expected['rate']
    sar = expected['sar']
    encoders = run([ffmpeg, '-hide_banner', '-encoders'], log, capture=True)
    choices = {line.split()[1] for line in encoders.splitlines() if re.match(r'^\s*V\S{5}\s+\S', line)}
    if 'libx264' in choices:
        codec = ['-c:v', 'libx264', '-preset', 'medium', '-crf', '17']
    elif 'h264_videotoolbox' in choices:
        bitrate = round(max(1_000_000, min(120_000_000, width * height * float(rate) * 0.55)))
        codec = ['-c:v', 'h264_videotoolbox', '-allow_sw', '1', '-profile:v', 'high', '-b:v', str(bitrate)]
    else:
        raise ValueError('FFmpeg needs the libx264 or h264_videotoolbox encoder.')

    filters = ['format=gbrap16le', 'premultiply=inplace=1'] if transparent else ['format=rgb48le']
    if expected['size'] != expected['png_size']:
        filters.append(f'pad={width}:{height}:0:0:black')
    filters += ['scale=out_color_matrix=bt709:in_range=full:out_range=tv',
                'format=yuv420p', f'setsar={sar.numerator}/{sar.denominator}:max=65535']
    print(f'Encoding {expected["count"]} frames at {rate} fps with {codec[1]}', flush=True)
    run([
        *ffmpeg_base(ffmpeg), '-y', '-framerate', str(rate), '-start_number', '1',
        '-start_number_range', '1', '-pattern_type', 'sequence', '-i', FRAME_PATTERN,
        '-map', '0:v:0', '-an', '-vf', ','.join(filters), '-fps_mode', 'passthrough',
        *codec, '-video_track_timescale', str(rate.numerator), '-tag:v', 'avc1',
        '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'iec61966-2-1',
        '-color_range', 'tv', '-movflags', '+faststart', str(movie),
    ], log, cwd=directory)
    return codec[1]


def probe_movie(ffprobe, movie, log):
    response = run([
        ffprobe, '-v', 'error', '-select_streams', 'v:0', '-count_frames',
        '-show_entries', 'stream=codec_name,profile,width,height,avg_frame_rate,r_frame_rate,nb_frames,nb_read_frames,'
        'duration,duration_ts,time_base,pix_fmt,sample_aspect_ratio,color_range,color_space,color_transfer,color_primaries',
        '-of', 'json', str(movie),
    ], log, capture=True)
    streams = json.loads(response).get('streams', [])
    if not streams:
        raise ValueError('No video stream was found.')
    return streams[0]


def video_check(stream, decoded_count, expected):
    count = int(stream.get('nb_read_frames', 0))
    rate = Fraction(stream['avg_frame_rate'])
    if count < 1 or rate <= 0 or count != decoded_count:
        raise ValueError(f'Invalid video cadence or decoded count: fps {rate}, ffprobe {count}, FFmpeg {decoded_count}.')
    if 'nb_frames' in stream and stream['nb_frames'] != 'N/A' and int(stream['nb_frames']) != count:
        raise ValueError('The MP4 frame count disagrees with the decoded frame count.')
    if expected is None:
        return
    duration = int(stream['duration_ts']) * Fraction(stream['time_base'])
    sar = Fraction(stream.get('sample_aspect_ratio', '1:1').replace(':', '/'))
    checks = {
        'decoded frame count': (count, expected['count']),
        'frame rate': (rate, expected['rate']),
        'duration': (duration, expected['count'] / expected['rate']),
        'dimensions': ((stream['width'], stream['height']), expected['size']),
        'pixel aspect': (sar, expected['sar']),
        'codec': (stream['codec_name'], 'h264'),
        'pixel format': (stream['pix_fmt'], 'yuv420p'),
        'color matrix': (stream.get('color_space'), 'bt709'),
        'color primaries': (stream.get('color_primaries'), 'bt709'),
        'color transfer': (stream.get('color_transfer'), 'iec61966-2-1'),
        'color range': (stream.get('color_range'), 'tv'),
    }
    differences = [f'{key} got {actual}, expected {target}' for key, (actual, target) in checks.items() if actual != target]
    if differences:
        raise ValueError('Video readback differed from the take: ' + ', '.join(differences))


def review_regions(custom):
    regions = {'whole': (0, 0, 1, 1), 'foreground': (0, 2 / 3, 1, 1),
               'top_left': (0, 0, .5, .5), 'top_right': (.5, 0, 1, .5),
               'bottom_left': (0, .5, .5, 1), 'bottom_right': (.5, .5, 1, 1)}
    for row in range(4):
        for column in range(4):
            regions[f'grid_{row + 1}_{column + 1}'] = (column / 4, row / 4, (column + 1) / 4, (row + 1) / 4)
    for name, bounds in custom:
        if name in regions:
            raise ValueError(f'Duplicate region name: {name}.')
        regions[name] = bounds
    return regions


def region_spans(regions):
    width, height = THUMBNAIL
    spans = {}
    for name, (left, top, right, bottom) in regions.items():
        x0, y0 = math.floor(left * width), math.floor(top * height)
        x1, y1 = math.ceil(right * width), math.ceil(bottom * height)
        spans[name] = [(y * width + x0, y * width + x1) for y in range(y0, y1)]
    return spans


def region_means(pixels, spans):
    return {name: round(sum(sum(pixels[a:b]) for a, b in slices) / sum(b - a for a, b in slices), 4)
            for name, slices in spans.items()}


def change(current, previous, spans):
    deltas = bytes(abs(value - prior) for value, prior in zip(current, previous))
    return region_means(deltas, spans)


def region_statistics(rows, regions):
    result = {}
    for name in regions:
        levels = [row['mean_luma'][name] for row in rows]
        steps = [abs(second - first) for first, second in zip(levels, levels[1:])]
        pixel_steps = [row['pixel_change'][name] for row in rows[1:]]
        typical = median(steps) if steps else 0
        deviation = median(abs(step - typical) for step in steps) if steps else 0
        result[name] = {
            'luma_min': min(levels), 'luma_max': max(levels),
            'max_luma_step': round(max(steps, default=0), 4),
            'median_luma_step': round(typical, 4),
            'median_pixel_change': median(pixel_steps) if pixel_steps else 0,
            'luma_step_threshold': round(max(2.0, 4 * typical + 1.0, typical + 8 * deviation), 4),
        }
    return result


def review_frames(paths, rate, start, regions, loop):
    spans = region_spans(regions)
    rows, hashes = [], set()
    first = previous = None
    for index, path in enumerate(paths, 1):
        pixels = png_contents(path, thumbnail=True)
        hashes.add(hashlib.sha256(pixels).digest())
        if first is None:
            first = pixels
        rows.append({
            'index': index, 'source_frame': start + index - 1 if start is not None else None,
            'time_seconds': round(float((index - 1) / rate), 6),
            'mean_luma': region_means(pixels, spans),
            'pixel_change': change(pixels, previous, spans) if previous is not None else None,
            'near_black': sum(pixel <= 7 for pixel in pixels) / len(pixels) >= 0.985,
        })
        previous = pixels
    return rows, len(hashes), change(first, previous, spans) if loop else None


def continuity_checks(rows, stats, rate, seam_change):
    flags = []
    black = [row['index'] for row in rows if row['near_black']]
    if black:
        flags.append({'kind': 'near_black', 'indices': black})

    hold_start = None
    freeze_steps = max(2, math.ceil(float(rate) * 0.35))
    freeze_limit = 0.28
    for left, right in zip(rows, rows[1:]):
        index = right['index']
        shifted = {name: round(right['mean_luma'][name] - left['mean_luma'][name], 4) for name in stats}
        jumps = {name: step for name, step in shifted.items() if abs(step) >= stats[name]['luma_step_threshold']}
        if jumps:
            flags.append({'kind': 'luma_step', 'from_index': index - 1, 'to_index': index, 'delta_by_region': jumps})

        holding = max(right['pixel_change'].values()) <= freeze_limit
        if holding and hold_start is None:
            hold_start = left['index']
        if not holding and hold_start is not None:
            if left['index'] - hold_start >= freeze_steps:
                flags.append({'kind': 'near_freeze', 'from_index': hold_start, 'to_index': left['index']})
            hold_start = None
    if hold_start is not None and rows[-1]['index'] - hold_start >= freeze_steps:
        flags.append({'kind': 'near_freeze', 'from_index': hold_start, 'to_index': rows[-1]['index']})

    seam = None
    if seam_change is not None and len(rows) > 1:
        start, after_start, before_end, end = rows[0], rows[1], rows[-2], rows[-1]
        adjacent = [row['pixel_change'] for row in rows[1:5] + rows[max(1, len(rows) - 4):]]
        shifted = {name: round(start['mean_luma'][name] - end['mean_luma'][name], 4) for name in stats}
        first_luma = {name: round(after_start['mean_luma'][name] - start['mean_luma'][name], 4) for name in stats}
        last_luma = {name: round(end['mean_luma'][name] - before_end['mean_luma'][name], 4) for name in stats}
        first_pixels, last_pixels = after_start['pixel_change'], end['pixel_change']
        envelope_scale, envelope_margin = 1.35, 0.75
        limits = {}
        luma_limits = {}
        for name in stats:
            # Moving features can cross a grid boundary in just one of the three steps.
            local_pixels = envelope_scale * max(first_pixels[name], last_pixels[name]) + envelope_margin
            local_luma = envelope_scale * max(abs(first_luma[name]), abs(last_luma[name])) + envelope_margin
            limits[name] = round(max(1.5, 3 * median(row[name] for row in adjacent) + 0.75, local_pixels), 4)
            luma_limits[name] = round(max(stats[name]['luma_step_threshold'], local_luma), 4)
        unusual = [name for name in stats if seam_change[name] >= limits[name]
                   or abs(shifted[name]) >= luma_limits[name]]
        duplicated = max(seam_change.values()) == 0 and max(max(row.values()) for row in adjacent) > 0.75
        seam = {'from_index': end['index'], 'to_index': 1, 'pixel_change': seam_change,
                'first_step': first_pixels, 'last_step': last_pixels,
                'luma_delta': shifted, 'pixel_change_threshold': limits,
                'first_luma_step': first_luma, 'last_luma_step': last_luma, 'luma_delta_threshold': luma_limits,
                'adjacent_step_envelope': {'scale': envelope_scale, 'margin': envelope_margin},
                'unusual_regions': unusual, 'duplicate_endpoint_in_motion': duplicated}
        if unusual or duplicated:
            flags.append({'kind': 'loop_seam', 'from_index': end['index'], 'to_index': 1, 'regions': unusual,
                          'duplicate_endpoint_in_motion': duplicated})
    return flags, seam, {'mean_pixel_change_limit': freeze_limit, 'minimum_steps': freeze_steps}


def inspect_movie(ffmpeg, ffprobe, movie, output, report, expected, regions, loop, log):
    stream = probe_movie(ffprobe, movie, log)
    report['video'] = {'stream': stream}
    rate = Fraction(stream['avg_frame_rate'])
    if not rate > 0:
        raise ValueError('The video stream has no positive frame rate.')
    with TemporaryDirectory(prefix='.decode-', dir=output) as temporary:
        width, height = THUMBNAIL
        run([*ffmpeg_base(ffmpeg), '-i', str(movie), '-map', '0:v:0', '-an', '-fps_mode', 'passthrough',
             '-vf', f'scale={width}:{height}:flags=area:out_range=full,format=gray', '-c:v', 'png',
             '-pred', 'none', '-pix_fmt', 'gray', '-start_number', '1', FRAME_PATTERN], log, cwd=temporary)
        thumbnails = sorted(Path(temporary).glob('frame_*.png'))
        video_check(stream, len(thumbnails), expected)
        if any(path.name != frame_name(index) for index, path in enumerate(thumbnails, 1)):
            raise ValueError('Decoded thumbnails are missing frames.')
        start = expected['start'] if expected else None
        rows, unique, seam_change = review_frames(thumbnails, rate, start, regions, loop)

    stats = region_statistics(rows, regions)
    flags, seam, freeze = continuity_checks(rows, stats, rate, seam_change)
    report['video']['decoded_frames'] = len(rows)
    report['continuity'] = {
        'thumbnail_size': THUMBNAIL, 'luma_scale': [0, 255], 'regions': regions, 'region_statistics': stats,
        'unique_luma_thumbnails': unique, 'freeze_heuristic': freeze, 'loop_seam': seam, 'flags': flags, 'frames': rows,
    }
    report['status'] = 'review' if flags else 'pass'


def render_take(args, source, output, executables, regions, report, log):
    report['stage'] = 'scene_probe'
    manifest, command, stamp = initialize_take(args, source, output, executables['blender'], log)
    report['take'] = manifest
    scene = manifest['scene']
    start = scene['frame_start']
    count = scene['frame_end'] - start + 1
    rate = scene['fps'] / blender_fraction(scene['fps_base'])
    sar = (blender_fraction(scene['pixel_aspect'][0]) / blender_fraction(scene['pixel_aspect'][1])).limit_denominator(4096)
    if rate.numerator >= 2**31 or rate.denominator >= 2**31:
        raise ValueError(f'Frame rate {rate} is outside the supported MP4 timescale range.')

    directory = output / 'frames'
    directory.mkdir(exist_ok=True)
    if args.review_frames:
        report['stage'] = 'render_review_frames'
        report['review_frames'] = args.review_frames
        render_priority(source, stamp, command, directory, start, count, args.review_frames, args.batch_size, log)
        if args.review_only:
            report['mode'] = 'review_frames'
            images = {frame: frame_name(frame - start + 1) for frame in args.review_frames}
            report['image_sequence'] = check_png_images(directory, images.values(), scene)
            check_stamp(source, stamp)
            report.update(status='review_frames_ready',
                          review_images={frame: f'frames/{name}' for frame, name in images.items()})
            return
    report['stage'] = 'render_frames'
    render_missing(source, stamp, command, directory, start, count, args.batch_size, log)
    report['stage'] = 'verify_png_sequence'
    sequence = sequence_check(directory, count, scene)
    report['image_sequence'] = sequence
    width, height = sequence['width'], sequence['height']
    expected = {'size': (width + width % 2, height + height % 2), 'png_size': (width, height),
                'rate': rate, 'sar': sar, 'count': count, 'start': start}
    report['encoding_target'] = {'size': expected['size'], 'fps': str(rate), 'pixel_aspect': str(sar),
                                 'duration_seconds': float(count / rate), 'alpha_matte': 'black' if scene['film_transparent'] else None}
    pending = output / 'take.pending.mp4'
    report['stage'] = 'encode'
    report['encoder'] = encode(executables['ffmpeg'], directory, pending, expected, scene['film_transparent'], log)
    report['stage'] = 'video_readback'
    inspect_movie(executables['ffmpeg'], executables['ffprobe'], pending, output, report, expected, regions, args.loop, log)
    check_stamp(source, stamp)
    report['stage'] = 'publish'
    movie = output / 'take.mp4'
    os.link(pending, movie)
    pending.unlink()
    report['video']['path'] = str(movie)


def execute(args, source, output, executables, regions):
    if not args.resume:
        output.mkdir(parents=True, exist_ok=False)
    elif not (output / 'take.json').is_file():
        raise ValueError('--resume requires an existing take.json in an unfinished directory.')
    with (output / '.take.lock').open('a') as lock:
        try:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError(f'A process is already working in {output}.') from error
        if (output / 'take.mp4').exists():
            raise ValueError('This take already has a final MP4. Choose a new output directory.')
        report = {'version': 1, 'mode': 'qa_only' if args.qa_only else 'render', 'input': str(source), 'loop_requested': args.loop}
        result = 0
        with (output / 'render.log').open('a', encoding='utf-8') as log:
            try:
                if args.qa_only:
                    report['stage'] = 'video_readback'
                    stamp = file_stamp(source)
                    inspect_movie(executables['ffmpeg'], executables['ffprobe'], source, output, report, None, regions, args.loop, log)
                    check_stamp(source, stamp)
                    report['video']['path'] = str(source)
                else:
                    render_take(args, source, output, executables, regions, report, log)
                report['stage'] = 'review_frames_ready' if args.review_only else 'complete'
            except (OSError, ValueError, RuntimeError, ArithmeticError, KeyError, KeyboardInterrupt) as error:
                report['status'] = 'failed'
                report['error'] = str(error) or type(error).__name__
                print(report['error'], file=sys.stderr)
                result = 130 if isinstance(error, KeyboardInterrupt) else 1
            save_json(output / 'qa.json', report)
        print(f'{report["status"]}: {output / "qa.json"}', flush=True)
        return result


def main():
    args = parse_args()
    try:
        source = args.source.expanduser().resolve(strict=True)
        if not source.is_file() or (not args.qa_only and source.suffix.lower() != '.blend'):
            raise ValueError('Input must be a saved .blend file or a video with --qa-only.')
        output = args.take_dir.expanduser().resolve()
        names = APP_BINARIES
        if args.qa_only:
            names = ('ffmpeg', 'ffprobe')
        elif args.review_only:
            names = ('blender',)
        executables = {name: find_executable(name, getattr(args, name)) for name in names}
        return execute(args, source, output, executables, review_regions(args.roi))
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
