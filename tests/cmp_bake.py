import sys, os, numpy as np
TOOLS = os.environ.get('P2G_TOOLS') or os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')   # folder with pmx2godot.py + bake_animations.py (default: repo root)
sys.path.insert(0, TOOLS)
import bake_animations as B
def load(p):
    j, b = B.load_glb(p); return B.Rig(j, b)
a, b = load(sys.argv[1]), load(sys.argv[2])
A, Bn = a.animations(), b.animations()
print('animations', len(A), len(Bn))
worst = 0; wp = 0; wn = ''
for (n1, d1), (n2, d2) in zip(A, Bn):
    assert n1 == n2, (n1, n2)
    T1, W1 = a.sample(d1); T2, W2 = b.sample(d2)
    assert W1.shape == W2.shape
    dr = np.abs(W1[:, :, :3, :3] - W2[:, :, :3, :3]).max()
    dp = np.abs(W1[:, :, :3, 3] - W2[:, :, :3, 3]).max()
    if dr > worst: worst, wn = dr, n1
    wp = max(wp, dp)
print('max |rotation matrix diff| = %.3g (%s), max |position diff| = %.3g' % (worst, wn, wp))
