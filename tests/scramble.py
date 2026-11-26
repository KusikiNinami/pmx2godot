import sys, os
TOOLS = os.environ.get('P2G_TOOLS') or os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')   # folder with pmx2godot.py + bake_animations.py (default: repo root)
sys.path.insert(0, TOOLS)
import bake_animations as B
src, dst = sys.argv[2], sys.argv[3]
j, b = B.load_glb(src)
joints = set()
for sk in j['skins']:
    joints.update(sk['joints'])
for k, i in enumerate(sorted(joints)):
    j['nodes'][i]['name'] = 'b%04d' % k
B.Writer(j, b).save(dst)
