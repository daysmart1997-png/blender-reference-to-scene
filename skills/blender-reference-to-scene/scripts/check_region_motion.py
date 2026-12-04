"""Measure adjacent-frame luma changes in one native-resolution crop of a movie or PNG sequence."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

from render_take import find_executable


def input_info(path):
    if path.is_file():
        return [], path, 1, None
    match = re.fullmatch(r'([^%]*)%(?:0([1-9][0-9]*))?d([^%]*\.png)', path.name, re.I)
    if not match or not path.parent.is_dir():
        raise ValueError('Use an existing movie or a numbered PNG pattern such as frame_%04d.png.')
    prefix, width, suffix = match.groups()
    width = int(width or 1)
    digits = re.compile(re.escape(prefix) + r'([0-9]{' + str(width) + r',})' + re.escape(suffix))
    numbers = sorted(int(m[1]) for p in path.parent.iterdir()
                     if p.is_file() and (m := digits.fullmatch(p.name)) and path.name % int(m[1]) == p.name)
    if not numbers or any(b != a+1 for a,b in zip(numbers,numbers[1:])):
        raise ValueError('The PNG pattern is empty or has a frame-number gap.')
    return ['-start_number', str(numbers[0])], path.with_name(path.name % numbers[0]), numbers[0], len(numbers)


def measure(path, rect, first_frame, ffmpeg, ffprobe):
    opts, first_file, first_number, expected = input_info(path)
    info = subprocess.run([ffprobe, '-v', 'error', '-select_streams', 'V:0', '-show_entries', 'stream=width,height,nb_frames',
                           '-of', 'json', str(first_file)], check=True, capture_output=True, text=True)
    streams = json.loads(info.stdout)['streams']
    if not streams:
        raise ValueError('No regular video stream.')
    width, height = streams[0]['width'], streams[0]['height']
    if expected is None and str(streams[0].get('nb_frames', '')).isdigit():
        expected = int(streams[0]['nb_frames'])
    left, top, right, bottom = rect
    if not 0 <= left < right <= width or not 0 <= top < bottom <= height:
        raise ValueError(f'Crop must be inside the source raster ({width} × {height}).')
    filt = (f'format=yuv444p,crop={right-left}:{bottom-top}:{left}:{top},'
            'metadata=mode=delete,signalstats,metadata=mode=print:file=-')
    cmd = [ffmpeg, '-v', 'error', '-nostdin', '-xerror', '-noautorotate', *opts, '-i', str(path),
           '-map', '0:V:0', '-an', '-sn', '-dn', '-vf', filt, '-f', 'null', '-']
    measured = subprocess.run(cmd, check=True, capture_output=True, encoding='utf-8', errors='replace')
    frames = []
    origin = first_number if first_frame is None else first_frame
    for line in measured.stdout.splitlines():
        if line.startswith('frame:'):
            index = int(line.split()[0][6:])
            if index != len(frames):
                raise ValueError('Unexpected decoded frame order.')
            frames.append({'frame': origin + index})
        elif line.startswith('lavfi.signalstats.YAVG='):
            frames[-1]['mean_y'] = float(line.split('=', 1)[1])
        elif line.startswith('lavfi.signalstats.YDIF='):
            frames[-1]['mean_abs_pixel_delta_y'] = float(line.split('=', 1)[1])
    if len(frames) < 2 or (expected is not None and expected != len(frames)):
        raise ValueError(f'Incomplete frame series ({len(frames)} measured, at least two required).')
    if any('mean_y' not in f or 'mean_abs_pixel_delta_y' not in f for f in frames):
        raise ValueError('Missing signalstats fields on decoded frames.')
    frames[0]['mean_abs_pixel_delta_y'] = None
    frames[0]['abs_mean_delta_y'] = None
    for previous, current in zip(frames, frames[1:]):
        current['abs_mean_delta_y'] = round(abs(current['mean_y'] - previous['mean_y']), 6)
    peaks = {}
    for field in ('abs_mean_delta_y', 'mean_abs_pixel_delta_y'):
        peak = max(frames[1:], key=lambda f: f[field])
        peaks[field] = {'from_frame': peak['frame']-1, 'to_frame': peak['frame'], 'value': peak[field]}
    return {'source': path.name, 'raster': [width, height], 'xyxy_right_bottom_exclusive': rect,
            'metric': 'FFmpeg signalstats, 8-bit Y plane after yuv444p conversion; coded pixel coordinates',
            'frame_count': len(frames), 'peaks': peaks, 'frames': frames}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--roi', type=int, nargs=4, required=True, metavar=('LEFT','TOP','RIGHT','BOTTOM'))
    parser.add_argument('--first-frame', type=int, help='Label the first decoded image (default: first PNG number or 1 for a movie).')
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--ffmpeg')
    parser.add_argument('--ffprobe')
    args = parser.parse_args()
    if args.report.suffix.lower() != '.json' or args.report.resolve() == args.source.resolve():
        parser.error('Choose a separate .json report.')
    try:
        data = measure(args.source, args.roi, args.first_frame, find_executable('ffmpeg', args.ffmpeg),
                       find_executable('ffprobe', args.ffprobe))
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        print(json.dumps(data['peaks'], ensure_ascii=False))
    except (OSError, ValueError, subprocess.CalledProcessError) as e:
        print(getattr(e, 'stderr', None) or str(e), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
