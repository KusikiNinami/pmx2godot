"""compare a bonemap of a scrambled GLB with the bonemap of the original: python3 -I cmp_scr.py ORIG.glb SCR_BONEMAP.tres REF_BONEMAP.tres"""
import sys, json, os
TOOLS = os.environ.get('P2G_TOOLS') or os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')   # folder with pmx2godot.py + bake_animations.py (default: repo root)
sys.path.insert(0, TOOLS)
import bake_animations as B
j, b = B.load_glb(sys.argv[1])
joints = set()
for sk in j['skins']:
    joints.update(sk['joints'])
back = {'b%04d' % k: j['nodes'][i]['name'] for k, i in enumerate(sorted(joints))}
def rd(p):
    import re
    out = {}
    for line in open(p):
        m = re.match(r'^bone_map/(\w+)\s*=\s*&"(.*)"\s*$', line.strip())
        if m:
            out[m.group(1)] = m.group(2)
    return out
scr, ref = rd(sys.argv[2]), rd(sys.argv[3])
bad = 0
for s in sorted(set(scr) | set(ref)):
    a = back.get(scr.get(s, ''), scr.get(s, ''))
    r = ref.get(s, '')
    if a != r:
        bad += 1
        print('  DIFF %-22s scrambled->%-18s reference=%s' % (s, a or '-', r or '-'))
print('slots: scrambled %d, reference %d, differing %d' % (sum(1 for v in scr.values() if v), sum(1 for v in ref.values() if v), bad))
