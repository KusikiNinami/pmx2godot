"""rename only some bones of a GLB: python3 -I partial.py WORKDIR IN.glb OUT.glb KIND   (KIND: fingers | leftarm | toes | allbutbody)"""
import sys, re, os
TOOLS = os.environ.get('P2G_TOOLS') or os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')   # folder with pmx2godot.py + bake_animations.py (default: repo root)
W, src, dst, kind = sys.argv[1:5]
sys.path.insert(0, TOOLS)
import bake_animations as B
j, b = B.load_glb(src)
joints = j['skins'][0]['joints']
pat = {'fingers': r'(Finger|Thumb)', 'leftarm': r'_L$', 'toes': r'(LegTip|Toe)'}
n = 0
for k, i in enumerate(joints):
    nm = j['nodes'][i].get('name', '')
    hit = False
    if kind == 'fingers':
        hit = re.search(pat['fingers'], nm) is not None
    elif kind == 'leftarm':
        hit = nm in ('Shoulder_L', 'Arm_L', 'Elbow_L', 'Wrist_L')
    elif kind == 'toes':
        hit = re.search(pat['toes'], nm) is not None
    if hit:
        j['nodes'][i]['name'] = 'x%04d' % k
        n += 1
print('renamed', n)
B.Writer(j, b).save(dst)
