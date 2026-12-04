"""Tiny native-resolution PNG series, including a changing patch and a static control."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

from test_asset_views import png

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/blender-reference-to-scene/scripts'))
from check_region_motion import input_info, measure
from render_take import find_executable

try:
    FFMPEG = find_executable('ffmpeg', os.environ.get('FFMPEG'))
    FFPROBE = find_executable('ffprobe', os.environ.get('FFPROBE'))
except ValueError:
    FFMPEG = FFPROBE = None


class RegionChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pattern = self.root/'frame_%04d.png'
        for frame, val in [(9, 30), (10, 220), (11, 220)]:
            row = bytes([0, 40, 40, 40, 40, val, val, val, val])
            (self.root/('frame_%04d.png' % frame)).write_bytes(png(row*4, size=(8, 4)))

    def test_gap_and_number_origins(self):
        _, _, start, count = input_info(self.pattern)
        self.assertEqual((start,count), (9,3))
        (self.root/'frame_0010.png').unlink()
        with self.assertRaisesRegex(ValueError, 'gap'):
            input_info(self.pattern)

    @unittest.skipUnless(FFMPEG and FFPROBE, 'requires ffmpeg and ffprobe with signalstats')
    def test_motion_localizes_to_original_pixels(self):
        dynamic = measure(self.pattern, [5,0,7,4], None, FFMPEG, FFPROBE)
        static = measure(self.pattern, [1,0,3,4], 22, FFMPEG, FFPROBE)
        self.assertEqual(dynamic['frame_count'], 3)
        for key in ('abs_mean_delta_y','mean_abs_pixel_delta_y'):
            self.assertEqual(dynamic['peaks'][key]['to_frame'], 10)
            self.assertGreater(dynamic['peaks'][key]['value'], 100)
            self.assertEqual(static['peaks'][key]['value'], 0)
        self.assertEqual(static['frames'][0]['frame'], 22)
        with self.assertRaisesRegex(ValueError, 'inside'):
            measure(self.pattern, [6,0,10,4], None, FFMPEG, FFPROBE)
