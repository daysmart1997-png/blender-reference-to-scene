"""Exercise the shipped Blender CLI, including the two ways to describe the same turn."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / 'skills/blender-reference-to-scene/scripts/check_routes.py'
BLENDER = os.environ.get('BLENDER') or shutil.which('blender')
NODES = {'start': [-4.3, 0, 0], 'turn': [0, 0, 0], 'north': [0, 4, 0], 'exit': [3.5, 4, 0]}
SPLIT = {'bridge': ['start', 'turn'], 'passage': ['turn', 'north'], 'exit': ['north', 'exit']}


@unittest.skipUnless(BLENDER, 'set BLENDER or put blender on PATH to run geometry tests')
class WalkChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.out = Path(cls.temp.name)
        result = subprocess.run([BLENDER, '-b', '--factory-startup', '-t', '1', '--python-exit-code', '1',
                                 '-P', str(HERE / 'bridge_fixture.py'), '--', str(cls.out)], capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(result.stdout + result.stderr)

    def sample(self, scene, segments=SPLIT, nodes=NODES, frame=12, closed=False, succeeds=True):
        spec = {'nodes': nodes, 'segments': segments,
                'routes': {'walk': {'segments': list(segments), 'closed': closed}}}
        plan, report = self.out/'plan.json', self.out/'result.json'
        plan.write_text(json.dumps(spec), encoding='utf-8')
        if report.exists():
            report.unlink()
        blend = self.out/(scene+'.blend')
        original = hashlib.sha256(blend.read_bytes()).hexdigest()
        cmd = [BLENDER, '-b', '--factory-startup', str(blend), '-t', '1', '--python-exit-code', '1',
               '-P', str(SCRIPT), '--', str(plan), '--report', str(report), '--frame', str(frame),
               '--spacing', '.10', '--half-width', '.30', '--height', '1.75', '--max-step', '.18',
               '--floor-window', '.20', '--foot-radius', '.025', '--max-slope', '35']
        result = subprocess.run(cmd, capture_output=True, text=True)
        self.assertTrue(report.exists(), result.stdout + result.stderr)
        data = json.loads(report.read_text())
        self.assertEqual((result.returncode, data['passed']), (0 if succeeds else 1, succeeds), data)
        self.assertEqual(data['source_sha256'], original)
        self.assertEqual(hashlib.sha256(blend.read_bytes()).hexdigest(), original)
        self.assertEqual(data['plan_sha256'], hashlib.sha256(plan.read_bytes()).hexdigest())
        self.assertEqual(data['frame'], frame)
        return data

    def test_open_closed_and_broken(self):
        self.assertTrue(self.sample('open')['routes']['walk'])
        for source, frame, segment in [('open', 1, 'passage'), ('gap', 12, 'bridge'), ('beam', 12, 'exit')]:
            with self.subTest(source=source, frame=frame):
                self.assertFalse(self.sample(source, frame=frame, succeeds=False)['segments'][segment]['passed'])

    def test_graph_connections_and_return(self):
        broken = dict(SPLIT, passage=['near', 'north'])
        found = self.sample('open', broken, dict(NODES, near=[0, .24, 0]), succeeds=False)
        self.assertFalse(found['joins'][0]['passed'])
        self.assertFalse(self.sample('open', closed=True, succeeds=False)['joins'][-1]['passed'])
        both = {**SPLIT, **{'back_'+key: nodes[::-1] for key, nodes in reversed(list(SPLIT.items()))}}
        self.assertTrue(self.sample('open', both, closed=True)['joins'][-1]['passed'])

    def test_turn_is_independent_of_segment_boundaries(self):
        whole = self.sample('corner', {'line': list(NODES)}, succeeds=False)
        split = self.sample('corner', succeeds=False)
        self.assertTrue(all(d['passed'] for d in split['segments'].values()))
        detail = next(f for f in split['joins'][0]['findings'] if f['object'] == 'Corner fragment')
        self.assertIn(detail, whole['segments']['line']['first_findings'])
        self.assertEqual(whole['segments']['line']['samples'], sum(s['samples'] for s in split['segments'].values()))

    def test_between_lane_post_demonstrates_sampling_limit(self):
        # Deliberate blind spot. A swept character volume must be checked separately.
        self.assertTrue(self.sample('between')['passed'])
