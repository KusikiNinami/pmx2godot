"""build a synthetic PMX 2.0 from a skinned GLB (same skeleton + mesh + weights) to test mode 1.
usage: python3 -I gen_pmx.py WORKDIR IN.glb OUT.pmx orig|scrambled   (PMX space: z flipped, 1 unit = 8 cm)"""
import sys, os, struct
TOOLS = os.environ.get('P2G_TOOLS') or os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')   # folder with pmx2godot.py + bake_animations.py (default: repo root)
import numpy as np
W, src, dst, mode = sys.argv[1:5]
sys.path.insert(0, TOOLS)
import bake_animations as B
j, b = B.load_glb(src)
rig = B.Rig(j, b)
joints = j['skins'][0]['joints']
nb = len(joints)
where = {n: k for k, n in enumerate(joints)}
SC = 1 / 0.08
P, N, J, Wt, T, off = [], [], [], [], [], 0
for me in j['meshes']:
    for pr in me['primitives']:
        a = pr['attributes']
        if 'JOINTS_0' not in a:
            continue
        pos = B.read_accessor(j, b, a['POSITION']); nrm = B.read_accessor(j, b, a['NORMAL'])
        P.append(pos); N.append(nrm)
        J.append(B.read_accessor(j, b, a['JOINTS_0']).astype(int)); Wt.append(B.read_accessor(j, b, a['WEIGHTS_0']))
        T.append(B.read_accessor(j, b, pr['indices'])[:, 0].astype(np.int64) + off)
        off += len(pos)
P, N, J, Wt, T = np.vstack(P), np.vstack(N), np.vstack(J), np.vstack(Wt), np.concatenate(T)
flip = np.array([1, 1, -1.0])
P = P * flip * SC; N = N * flip
T = T.reshape(-1, 3)[:, [0, 2, 1]].reshape(-1)          # the z flip reverses the winding
print('vertices', len(P), 'faces', len(T) // 3, 'bones', nb)

def txt(s):
    e = s.encode('utf-16-le')
    return struct.pack('<i', len(e)) + e
o = bytearray(b'PMX ' + struct.pack('<f', 2.0) + bytes([8]) + bytes([0, 0, 4, 1, 1, 2, 2, 4]))
for s in (os.path.basename(dst), '', 'synthetic test model', ''):
    o += txt(s)
o += struct.pack('<i', len(P))
for v in range(len(P)):
    o += struct.pack('<8f', *P[v], *N[v], 0.0, 0.0)
    o += bytes([2]) + struct.pack('<4h4f', *[int(x) for x in J[v]], *[float(x) for x in Wt[v]]) + struct.pack('<f', 1.0)
o += struct.pack('<i', len(T)) + T.astype('<i4').tobytes()
o += struct.pack('<i', 0)                                # textures
o += struct.pack('<i', 1) + txt('mat') + txt('mat')
o += struct.pack('<11fB5f', 0.8, 0.8, 0.8, 1, 0, 0, 0, 5, 0.5, 0.5, 0.5, 1, 0, 0, 0, 1, 1.0)
o += struct.pack('<bb', -1, -1) + bytes([0, 1, 0]) + txt('') + struct.pack('<i', len(T))
o += struct.pack('<i', nb)
for k, n in enumerate(joints):
    nm = j['nodes'][n].get('name', 'n%d' % k) if mode == 'orig' else 'b%04d' % k
    pw = rig.P0[n] * flip * SC
    par = -1
    p = rig.parent[n] if hasattr(rig, 'parent') else None
    o += txt(nm) + txt('') + struct.pack('<3f', *pw)
    o += b'PARENT'
    o += struct.pack('<i', 0) + struct.pack('<H', 0x001F) + struct.pack('<h', -1)
buf = bytes(o)
# fill the parent placeholders (needs the joint parents)
par = []
parent = {}
for i, nd in enumerate(j['nodes']):
    for c in nd.get('children', []):
        parent[c] = i
for n in joints:
    p = parent.get(n)
    while p is not None and p not in where:
        p = parent.get(p)
    par.append(where[p] if p is not None else -1)
parts = buf.split(b'PARENT')
assert len(parts) == nb + 1, (len(parts), nb)
out = bytearray(parts[0])
for k in range(nb):
    out += struct.pack('<h', par[k]) + parts[k + 1]
out += struct.pack('<i', 0)                              # morphs
open(dst, 'wb').write(bytes(out))
print('wrote', dst, len(out) // 1000, 'kB')
