"""structure-only detection vs the name-based result.  usage: python3 -I test_struct.py WORKDIR [block.py]"""
import sys, os, math, importlib.util
TOOLS = os.environ.get('P2G_TOOLS') or os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')   # folder with pmx2godot.py + bake_animations.py (default: repo root)
import numpy as np

W = sys.argv[1]
BLOCK = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(os.path.abspath(__file__)), 'structural_block.py')
sys.path.insert(0, TOOLS)
import bake_animations as B

spec = importlib.util.spec_from_file_location('p2g', os.path.join(TOOLS, 'pmx2godot.py'))
p2g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p2g)
ns = {'np': np, 'math': math}
exec(compile(open(BLOCK).read(), 'block', 'exec'), ns)
detect_structural = ns['detect_structural']


def arrays(path):
    names, par, wc = p2g.read_glb_bones(path)
    j, b = B.load_glb(path)
    rig = B.Rig(j, b)
    joints = j['skins'][0]['joints']
    pos = np.array([rig.P0[k] for k in joints])
    return names, par, wc, pos


def truth(names, par, wc):
    bones = [{'name': n, 'name_e': '', 'parent': p} for n, p in zip(names, par)]
    sb, _ = p2g.detect_slots(bones, wc)
    hips, root = p2g.find_hips_root(bones, sb)
    if hips is not None:
        sb['Hips'] = hips
    if root is not None:
        sb['Root'] = root
    p2g.refine_spine(bones, sb, hips, wc)
    return sb


def compare(label, names, par, wc, pos, tr, strip_weights=False, verbose=True):
    st, notes = detect_structural(par, pos, None if strip_weights else wc, 'right')
    skip = {'LeftEye', 'RightEye', 'Jaw'}
    keys = [k for k in tr if k not in skip]
    ok = [k for k in keys if st.get(k) == tr[k]]
    bad = [k for k in keys if st.get(k) != tr[k]]
    extra = [k for k in st if k not in tr]
    print('%-34s truth slots %3d | structure matches %3d | wrong/missing %2d | extra %d' % (label, len(keys), len(ok), len(bad), len(extra)))
    if verbose:
        for k in bad:
            print('     %-22s truth=%-18s structure=%s' % (k, names[tr[k]], names[st[k]] if k in st else '-'))
        for k in extra:
            print('     extra %-17s structure=%s' % (k, names[st[k]]))
        for nt in notes:
            print('     note:', nt)
    return st


def truth_baker(path):
    # the baker knows UE / Mixamo / VRoid names: slot -> node index -> joint index
    j, b = B.load_glb(path)
    rig = B.Rig(j, b)
    sm = B.map_skeleton(rig)
    joints = j['skins'][0]['joints']
    where = {node: k for k, node in enumerate(joints)}
    return {s: where[i] for s, i in sm.items() if i in where}


if __name__ == '__main__':
    for label, path in (('Carlotta', 'model/Carlotta.glb'), ('UAL1', 'anims/UAL1_Standard.glb'), ('UAL2', 'anims/UAL2_Standard.glb')):
        names, par, wc, pos = arrays(os.path.join(W, path))
        tr = truth(names, par, wc) if label == 'Carlotta' else truth_baker(os.path.join(W, path))
        compare(label + ' (with weights)', names, par, wc, pos, tr)
        compare(label + ' (weights removed)', names, par, wc, pos, tr, strip_weights=True)
