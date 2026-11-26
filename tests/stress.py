"""stress tests for detect_structural on mutated real rigs.  usage: python3 -I stress.py WORKDIR [block.py]"""
import sys, os, math, copy
import numpy as np
sys.argv = sys.argv[:1] + sys.argv[1:]
W = sys.argv[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_struct as T

SKIP = {'LeftEye', 'RightEye', 'Jaw'}
N = {}


class R:
    def __init__(s, names, par, wc, pos):
        s.names = list(names)
        s.par = [int(p) for p in par]
        s.wc = [float(x) for x in wc]
        s.pos = [np.array(p, float) for p in pos]
        s.dead = set()

    def i(s, nm):
        return s.names.index(nm)

    def add(s, nm, parent, pos, w=0.0):
        s.names.append(nm); s.par.append(parent); s.wc.append(float(w)); s.pos.append(np.array(pos, float))
        return len(s.names) - 1

    def insert_above(s, i, nm, pos=None, w=0.0):
        new = s.add(nm, s.par[i], s.pos[i] if pos is None else pos, w)
        s.par[i] = new
        return new

    def remove(s, i):
        p = s.par[i]
        for c in range(len(s.par)):
            if s.par[c] == i:
                s.par[c] = p
        if p >= 0:
            s.wc[p] += s.wc[i]
        s.dead.add(i)

    def kids(s, i):
        return [c for c in range(len(s.par)) if s.par[c] == i and c not in s.dead]

    def subtree(s, i):
        out, st = [], [i]
        while st:
            k = st.pop(); out.append(k); st.extend(s.kids(k))
        return out

    def build(s):
        keep = [k for k in range(len(s.names)) if k not in s.dead]
        new = {o: n for n, o in enumerate(keep)}
        return ([s.names[k] for k in keep], [new.get(s.par[k], -1) if s.par[k] >= 0 else -1 for k in keep],
                np.array([s.wc[k] for k in keep]), np.array([s.pos[k] for k in keep]))


def base(path, truth_fn):
    names, par, wc, pos = T.arrays(os.path.join(W, path))
    if 'Head' in names and wc[names.index('Head')] < 2000:
        wc = np.array(wc, float)
        wc[names.index('Head')] = 6000                       # the mannequin head carries no face / hair: use a realistic share
    tr = truth_fn(os.path.join(W, path), names, par, wc)
    exp = {k: names[v] for k, v in tr.items() if k not in SKIP}
    return R(names, par, wc, pos), exp


def t_ual(path, names, par, wc):
    return T.truth_baker(path)


def t_names(path, names, par, wc):
    return T.truth(names, par, wc)


def run(label, rig, exp, weights=True, handed='right', verbose=True):
    names, par, wc, pos = rig.build()
    st, notes = T.detect_structural(par, pos, wc if weights else None, handed)
    got = {k: names[v] for k, v in st.items()}
    bad = [k for k in exp if got.get(k) != exp[k]]
    extra = [k for k in got if k not in exp]
    status = 'PASS' if not bad and not extra else 'FAIL'
    print('%-4s %-44s slots expected %2d | wrong/missing %2d | unexpected %d' % (status, label, len(exp), len(bad), len(extra)))
    if verbose and (bad or extra):
        for k in bad[:8]:
            print('       %-22s expected=%-16s got=%s' % (k, exp[k], got.get(k)))
        if len(bad) > 8:
            print('       ... %d more' % (len(bad) - 8))
        for k in extra[:6]:
            print('       unexpected %-14s got=%s' % (k, got[k]))
        for nt in notes[:3]:
            print('       note:', nt)
    return status == 'PASS'


def rotz(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


def lilya_like(r, exp, with_ctrl_legs=True):
    """Center/Groove/Waist chain, LowerBody, WaistCancel with control legs + D legs, skirt under the control knee,
    ShoulderP/ShoulderC, ArmTwist/HandTwist controls (no weights) + weighted twist children"""
    pelvis = r.i('pelvis')
    waist = r.insert_above(pelvis, 'Waist', r.pos[pelvis] + np.array([0, 0.02, 0]))
    r.names[pelvis] = 'LowerBody'
    groove = r.insert_above(waist, 'Groove', r.pos[waist])
    r.insert_above(groove, 'Center', r.pos[waist] * np.array([1, 0.5, 1]))
    s1 = r.i('spine_01')
    r.par[s1] = waist
    wc_ = r.add('WaistCancel', waist, r.pos[waist])
    for side in ('l', 'r'):
        th = r.i('thigh_' + side)
        r.par[th] = wc_
        if with_ctrl_legs:
            prev = wc_
            ctrl = []
            for nm in ('thigh', 'calf', 'foot', 'ball'):
                o = r.i('%s_%s' % (nm, side))
                prev = r.add('Ctrl_' + nm + side, prev, r.pos[o] + np.array([0, 0, 0.001]))
                ctrl.append(prev)
            for k in range(6):                                  # skirt chains under the control knee
                ang = (k - 2.5) * 0.5
                pp = ctrl[1]
                for lvl in range(3):
                    pp = r.add('Skirt%s_%d_%d' % (side, k, lvl), pp, np.array([r.pos[ctrl[1]][0] + 0.1 * math.sin(ang) * (lvl + 1) * 0.5,
                                                                              0.8 - 0.1 * lvl, 0.1 * math.cos(ang)]), 300)
    for side in ('l', 'r'):
        cl = r.i('clavicle_' + side)
        up = r.i('upperarm_' + side)
        lo = r.i('lowerarm_' + side)
        ha = r.i('hand_' + side)
        r.insert_above(cl, 'ShoulderP_' + side, r.pos[cl])
        r.par[up] = r.add('ShoulderC_' + side, cl, r.pos[up])
        r.par[lo] = r.add('ArmTwist_' + side, up, (r.pos[up] + r.pos[lo]) / 2)
        r.par[ha] = r.add('HandTwist_' + side, lo, r.pos[lo] * 0.2 + r.pos[ha] * 0.8)
        for k in range(3):
            r.add('ArmTwist%d_%s' % (k + 1, side), up, r.pos[up] + (r.pos[lo] - r.pos[up]) * (k + 1) / 4, 200)
    exp['Hips'] = 'Waist'
    return r, exp


def case_list():
    cases = []

    def add(label, fn, weights=True, base_kind='ual'):
        cases.append((label, fn, weights, base_kind))

    def m_none(r, e): return r, e
    add('baseline', m_none)

    def m_lilya(r, e): return lilya_like(r, e)
    add('Lilya-like (controls, twists, WaistCancel, skirt)', m_lilya)

    def m_lilya_noctrl(r, e): return lilya_like(r, e, with_ctrl_legs=False)
    add('Lilya-like without control legs', m_lilya_noctrl)

    def m_noclav(r, e):
        for s in 'lr':
            r.remove(r.i('clavicle_' + s)); e.pop('LeftShoulder', None); e.pop('RightShoulder', None)
        return r, e
    add('no clavicle', m_noclav)

    def m_notoes(r, e):
        for s in 'lr':
            r.remove(r.i('ball_' + s))
        e.pop('LeftToes', None); e.pop('RightToes', None)
        return r, e
    add('no toe bones (end site left)', m_notoes)

    def m_spine1(r, e):
        r.remove(r.i('spine_02')); r.remove(r.i('spine_03'))
        for k in ('Chest', 'UpperChest'):
            e.pop(k, None)
        return r, e
    add('one spine bone', m_spine1)

    def m_spine2(r, e):
        r.remove(r.i('spine_03')); e.pop('UpperChest', None); return r, e
    add('two spine bones', m_spine2)

    def m_neck2(r, e):
        h = r.i('Head'); r.insert_above(h, 'neck_02', (r.pos[h] + r.pos[r.i(N['neck'])]) / 2, 400); return r, e
    add('two neck bones', m_neck2)

    def m_nofing(r, e):
        for s in 'lr':
            for nm in ('index', 'middle', 'pinky', 'ring', 'thumb'):
                for k in (4, 3, 2, 1):
                    for cand in ('%s_%02d_%s' % (nm, k, s), '%s_%02d_leaf_%s' % (nm, k, s)):
                        if cand in r.names and r.names.index(cand) not in r.dead:
                            r.remove(r.names.index(cand))
        for k in list(e):
            if any(f in k for f in ('Thumb', 'Index', 'Middle', 'Ring', 'Little')):
                e.pop(k)
        return r, e
    add('hands without fingers', m_nofing)

    def m_down(r, e):
        for s, sgn in (('l', -1), ('r', 1)):
            up = r.i(N['arm'] + N['sfx'][s])
            piv = r.pos[up].copy()
            M = rotz(sgn * math.radians(75))
            for k in r.subtree(up):
                r.pos[k] = piv + M @ (r.pos[k] - piv)
        return r, e
    add('arms hanging down (15 deg from vertical)', m_down)

    def m_rot(r, e):
        for k in range(len(r.pos)):
            r.pos[k] = r.pos[k] * np.array([-1, 1, -1])
        return r, e
    add('model rotated 180 deg (faces -Z)', m_rot)

    def m_scale(r, e):
        for k in range(len(r.pos)):
            r.pos[k] = r.pos[k] * 100 + np.array([300, 0, 50])
        return r, e
    add('scaled x100 and moved off-centre', m_scale)

    def m_skirt(r, e):
        pel = r.i(N['pelvis'])
        for k in range(16):
            ang = k * 2 * math.pi / 16
            pp = pel
            for lvl in range(3):
                pp = r.add('Sk%d_%d' % (k, lvl), pp, np.array([0.22 * math.sin(ang) * (lvl + 1) / 3, 0.85 - 0.28 * lvl, 0.22 * math.cos(ang) * (lvl + 1) / 3]), 2500)
        return r, e
    add('long heavy skirt (16 chains to the knees)', m_skirt)

    def m_tails(r, e):
        h = r.i('Head')
        for sgn in (1, -1):
            pp = h
            for lvl in range(6):
                pp = r.add('Tail%d_%d' % (sgn, lvl), pp, np.array([sgn * 0.17, 1.55 - 0.15 * lvl, 0.0]), 1500)
        return r, e
    add('twin-tail hair (heavy)', m_tails)

    def m_tails_nofing(r, e):
        r, e = m_nofing(r, e)
        return m_tails(r, e)
    add('twin-tail hair + hands without fingers', m_tails_nofing)

    add('baseline, no weights', m_none, weights=False)
    add('Lilya-like, no weights', m_lilya, weights=False)
    add('arms down, no weights', m_down, weights=False)
    return cases


if __name__ == '__main__':
    only = sys.argv[2] if len(sys.argv) > 2 and not sys.argv[2].endswith('.py') else None
    tot = ok = 0
    NAMES = {'UAL1': {'arm': 'upperarm_', 'neck': 'neck_01', 'pelvis': 'pelvis', 'sfx': {'l': 'l', 'r': 'r'}},
             'Carlotta': {'arm': 'Arm_', 'neck': 'Neck', 'pelvis': 'Pelvis', 'sfx': {'l': 'L', 'r': 'R'}}}
    for kind, path, fn in (('UAL1', 'anims/UAL1_Standard.glb', t_ual), ('Carlotta', 'model/Carlotta.glb', t_names)):
        print('=' * 20, kind)
        N.clear(); N.update(NAMES[kind])
        for label, mut, weights, bk in case_list():
            if kind == 'Carlotta' and any(x in label for x in ('Lilya', 'clavicle', 'toe', 'spine', 'fingers')):
                continue
            r, e = base(path, fn)
            r, e = mut(r, e)
            tot += 1
            ok += run('%s: %s' % (kind, label), r, e, weights)
    print('\n%d/%d cases pass' % (ok, tot))
