#!/usr/bin/env python3
"""Check presentation timestamps of two editing plates, including their final frame ends."""

import argparse
from dataclasses import dataclass
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import List, Optional, Tuple

from render_take import find_executable


@dataclass
class VideoTiming:
    path: Path
    size: Tuple[int, int]
    sar: Fraction
    time_base: Fraction
    rate: str
    pts: List[Fraction]
    end: Fraction
    stream_end: Optional[Fraction]

    def summary(self):
        return {
            'path': str(self.path), 'size': self.size, 'sample_aspect_ratio': str(self.sar),
            'time_base': str(self.time_base), 'reported_fps': self.rate, 'frames': len(self.pts),
            'first_pts_s': str(self.pts[0]), 'last_pts_s': str(self.pts[-1]),
            'end_s': str(self.end), 'duration_s': str(self.end - self.pts[0]),
            'effective_fps': str(len(self.pts) / (self.end - self.pts[0])),
            'stream_end_s': str(self.stream_end) if self.stream_end is not None else None,
        }


def integer_field(record, *names):
    for name in names:
        value = record.get(name)
        if value not in (None, 'N/A'):
            return int(value)
    return None


def probe(executable, path):
    entries = ('stream=width,height,sample_aspect_ratio,time_base,avg_frame_rate,start_pts,duration_ts'
               ':frame=pts,pkt_pts,duration,pkt_duration')
    result = subprocess.run([executable, '-v', 'error', '-select_streams', 'V:0', '-show_streams',
                             '-show_frames', '-show_entries', entries, '-of', 'json', str(path)],
                            capture_output=True, text=True)
    if result.returncode or result.stderr.strip():
        raise ValueError(f'{path}: {result.stderr.strip() or "ffprobe could not decode the video."}')
    data = json.loads(result.stdout)
    frames = data.get('frames', [])
    if not data.get('streams') or not frames:
        raise ValueError(f'{path}: no decoded frames in the first video stream.')
    stream = data['streams'][0]
    base = Fraction(stream['time_base'])
    if base <= 0:
        raise ValueError(f'{path}: invalid stream time base {base}.')
    pts = []
    for index, frame in enumerate(frames, 1):
        tick = integer_field(frame, 'pts', 'pkt_pts')
        if tick is None:
            raise ValueError(f'{path}: display frame {index} has no recorded presentation timestamp.')
        seconds = tick * base
        if pts and seconds <= pts[-1]:
            raise ValueError(f'{path}: PTS is not strictly increasing at display frame {index} ({seconds} s).')
        pts.append(seconds)

    start = integer_field(stream, 'start_pts')
    duration = integer_field(stream, 'duration_ts')
    stream_end = (start + duration) * base if start is not None and duration is not None else None
    last_duration = integer_field(frames[-1], 'duration') or integer_field(frames[-1], 'pkt_duration')
    end = pts[-1] + last_duration * base if last_duration and last_duration > 0 else stream_end
    if end is None or end <= pts[-1]:
        raise ValueError(f'{path}: cannot establish the end of the last displayed frame.')
    sar = stream.get('sample_aspect_ratio')
    # An unspecified sample aspect in ordinary editing plates is displayed as square.
    pixel_aspect = Fraction(1) if sar in (None, 'N/A', '0:1') else Fraction(sar.replace(':', '/'))
    return VideoTiming(path, (stream['width'], stream['height']), pixel_aspect, base,
                       stream.get('avg_frame_rate', 'N/A'), pts, end, stream_end)


def compare(first, second):
    report = {'first': first.summary(), 'second': second.summary(), 'matching_prefix_frames': 0}
    differences = []
    for index, (left, right) in enumerate(zip(first.pts, second.pts), 1):
        if left != right:
            differences.append({'field': 'pts_s', 'display_frame': index, 'first': str(left), 'second': str(right)})
            break
        report['matching_prefix_frames'] = index
    if len(first.pts) != len(second.pts):
        differences.append({'field': 'frame_count', 'display_frame': min(len(first.pts), len(second.pts)) + 1,
                            'first': len(first.pts), 'second': len(second.pts)})
    for field in ('end_s', 'stream_end_s', 'size', 'sample_aspect_ratio'):
        left, right = report['first'][field], report['second'][field]
        if left is not None and right is not None and left != right:
            differences.append({'field': field, 'first': left, 'second': right})
    report.update(status='mismatch' if differences else 'pass', differences=differences)
    return report


def write_report(path, report):
    with TemporaryDirectory(dir=path.parent) as directory:
        pending = Path(directory) / 'report.json'
        pending.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        pending.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('first', type=Path)
    parser.add_argument('second', type=Path)
    parser.add_argument('--ffprobe', help='Override the ffprobe executable.')
    parser.add_argument('--json', type=Path, metavar='FILE', help='Also save a machine-readable report.')
    args = parser.parse_args()
    try:
        paths = [path.expanduser().resolve() for path in (args.first, args.second)]
        output = args.json.expanduser().absolute() if args.json else None
        if output and any(output.resolve() == path or
                          (output.exists() and path.exists() and output.samefile(path)) for path in paths):
            parser.error('The JSON report must be separate from both input movies.')
        executable = find_executable('ffprobe', args.ffprobe)
        first, second = (probe(executable, path) for path in paths)
        report = compare(first, second)
    except (OSError, ValueError, ArithmeticError, KeyError) as error:
        report = {'status': 'error', 'error': str(error)}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.json:
        try:
            write_report(args.json.expanduser(), report)
        except OSError as error:
            print(f'Could not write timing report: {error}', file=sys.stderr)
            return 2
    return {'pass': 0, 'mismatch': 1, 'error': 2}[report['status']]


if __name__ == '__main__':
    sys.exit(main())
