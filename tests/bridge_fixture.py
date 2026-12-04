"""Build a small bridge, two turns and an animated gate for Blender integration tests."""
import math
import sys
from pathlib import Path

import bpy

out = Path(sys.argv[sys.argv.index('--') + 1])
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.name = 'Bridge'
scene.unit_settings.system = 'METRIC'
bpy.context.preferences.filepaths.save_version = 0


def block(name, centre, size):
    bpy.ops.mesh.primitive_cube_add(size=1, location=centre)
    obj = bpy.context.object
    obj.name = name
    obj.dimensions = size
    return obj


def save(name):
    scene.frame_set(12)
    bpy.ops.wm.save_as_mainfile(filepath=str(out / (name + '.blend')))


slabs = [block('Slab %d' % i, (-4.5 + i * .5, 0, -.1), (.5, 1.5, .2)) for i in range(8)]
block('Corner landing', (0, 0, -.1), (1.5, 1.5, .2))
block('Passage floor', (0, 2.75, -.1), (1.5, 4, .2))
block('Exit floor', (2.375, 4, -.1), (3.25, 1.5, .2))
gate = block('Lifting gate', (0, 2.1, 1), (1.5, .12, 1.94))
gate.keyframe_insert(data_path='location', frame=1)
gate.location.z = 3.5
gate.keyframe_insert(data_path='location', frame=12)
save('open')
slabs[3].location.y = -6
save('gap')
slabs[3].location.y = 0
beam = block('Low beam', (1.8, 4, 1.5), (.24, 1.5, .14))
save('beam')
bpy.data.objects.remove(beam, do_unlink=True)
post = block('Corner fragment', (-.15, .15, .75), (.08, .08, 1.5))
save('corner')
bpy.data.objects.remove(post, do_unlink=True)
block('Post between sample lanes', (-2.64, .155, .74), (.32, .11, 1.48))
save('between')
