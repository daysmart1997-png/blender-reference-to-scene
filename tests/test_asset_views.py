"""Regression tests for named design/model sets, historical manifests and PNG readback."""
import json
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/blender-reference-to-scene/scripts'))
from check_assets import validate
from png_integrity import png_contents

FACES = ('front', 'right', 'top')


def chunk(kind, body):
    return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind+body))


def png(raw=b'\x00\x88', compressed=None, size=(1, 1), interlace=0):
    header = struct.pack('>IIBBBBB', *size, 8, 0, 0, 0, interlace)
    return (b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR', header)+
            chunk(b'IDAT', zlib.compress(raw) if compressed is None else compressed)+chunk(b'IEND', b''))


class ViewChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.design, self.model = [{f: f'{kind}-{f}.png' for f in FACES} for kind in ('design', 'model')]
        for i, file in enumerate((*self.design.values(), *self.model.values())):
            (self.root / file).write_bytes(png(bytes((0, i))))
        (self.root/'brief.md').write_text('Stone joint', encoding='utf-8')
        (self.root/'asset.blend').write_bytes(b'fixture for file declaration only')
        self.base = dict(id='A', brief='brief.md', blend='asset.blend', collection='Stone')

    def errors(self, stage='model', strict=False, **views):
        manifest = self.root/'manifest.json'
        manifest.write_text(json.dumps({'assets': [{**self.base, **views}]}))
        return validate(manifest, stage, FACES, strict)[1]

    def test_explicit_pair_and_older_forms(self):
        self.assertEqual(self.errors(strict=True, design_views=self.design, model_views=self.model), [])
        for key in ('check_views', 'checks', 'check', 'model_views'):
            with self.subTest(key=key):
                self.assertEqual(self.errors(strict=True, views=self.design, **{key:self.model}), [])
        self.assertEqual(self.errors(views=self.design), [])
        self.assertTrue(self.errors(strict=True, views=self.design))

    def test_model_reads_cannot_fill_a_design_slot(self):
        self.assertTrue(self.errors(stage='design', views=self.model, views_role='model'))
        self.assertTrue(self.errors(stage='design', views=self.model, views_kind='Blender 成品局部正交回读'))
        self.assertEqual(self.errors(views=self.model, views_role='model'), [])
        self.assertTrue(self.errors(strict=True, design_views=self.design, model_views=self.design))
        self.assertTrue(self.errors(strict=True, design_views=self.design, model_views=dict(self.model, right=None)))

    def test_png_checks_full_pixel_stream(self):
        path = self.root/self.model['top']
        for broken in (png(b'\x00'), png(b'\x05\x88'), png(b'\0\x88extra'), png(compressed=zlib.compress(b'\0\x88')[:-2]),
                       png(compressed=b'not a zlib stream'), png()[:-1]):
            with self.subTest(broken=broken):
                path.write_bytes(broken)
                self.assertTrue(self.errors(strict=True, design_views=self.design, model_views=self.model))

    def test_interlaced_passes_and_multi_block_stream(self):
        path = self.root/'pixels.png'
        path.write_bytes(png(b'\x00\x11\x00\x22\x00\x33\x44', size=(2,2), interlace=1))
        self.assertEqual(png_contents(path, verify_pixels=True)[0][:2], (2,2))
        path.write_bytes(png((b'\0'+b'\x80'*513)*1024, size=(513,1024)))
        self.assertEqual(png_contents(path, verify_pixels=True)[0][:2], (513,1024))
