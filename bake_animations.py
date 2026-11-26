#!/usr/bin/env python3
"""
bake_animations - copy the animations of any .glb onto a humanoid model .glb (made by pmx2godot or any other rig).

  python bake_animations.py MODEL.glb ANIMS... OUT.glb
      MODEL.glb   the character (e.g. Lilya_tpose.glb). Its bone map is read from <name>_bonemap.tres next to it
                  (or --bonemap FILE); without one the bone names are detected.
      ANIMS       .glb files / folders that contain animations, with or without a mesh
                  (Mixamo exported as glb, Quaternius UAL1/UAL2, VRoid, another model that already has animations...)
      OUT.glb     the character with the animations added.  Animations already in MODEL.glb are KEPT (same name -> _2);
                  --replace removes them first.  OUT.glb can be used as MODEL.glb for the next run.
  python bake_animations.py                      small GUI

How it works: every bone of the source is matched to a Godot humanoid slot (a *_bonemap.tres next to the source, else by
name: Mixamo, Unreal/UAL, VRoid/VRM, Godot, MMD-style names).  Each frame the source's world-space rotation change of
each limb bone is applied to the matching bone of the model, corrected for the difference between the two rest poses
(A-pose vs T-pose), and the hip movement is scaled by the leg-length ratio.  Bones that are not humanoid slots (hair,
skirt, cloth...) get no track, so a SpringBoneSimulator3D or physics can move them.
Mixamo .fbx: open in Blender -> File > Export > glTF Binary (.glb) (Animation ticked).
Needs: python3 + numpy (GUI: tkinter)
"""
import argparse
import json
import math
import os
import re
import struct
import sys

import numpy as np

# ============================================================================ GLB io
COMP = {5120: 'i1', 5121: 'u1', 5122: '<i2', 5123: '<u2', 5125: '<u4', 5126: '<f4'}
NCOMP = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT2': 4, 'MAT3': 9, 'MAT4': 16}


def load_glb(path):
    d = open(path, 'rb').read()
    magic, ver, length = struct.unpack('<4sII', d[:12])
    if magic != b'glTF':
        raise ValueError('%s is not a .glb file (export glTF Binary .glb)' % os.path.basename(path))
    o, j, b = 12, None, b''
    while o < len(d):
        n, t = struct.unpack('<II', d[o:o + 8])
        chunk = d[o + 8:o + 8 + n]
        if t == 0x4E4F534A:
            j = json.loads(chunk)
        elif t == 0x004E4942:
            b = chunk
        o += 8 + n
    return j, b


def read_accessor(j, b, idx):
    a = j['accessors'][idx]
    dt = np.dtype(COMP[a['componentType']])
    n = NCOMP[a['type']]
    if 'bufferView' in a:
        bv = j['bufferViews'][a['bufferView']]
        stride = bv.get('byteStride') or dt.itemsize * n
        off = bv.get('byteOffset', 0) + a.get('byteOffset', 0)
        arr = np.ndarray((a['count'], n), dtype=dt, buffer=b, offset=off, strides=(stride, dt.itemsize)).copy()
    else:
        arr = np.zeros((a['count'], n), dt)
    if a.get('normalized'):
        arr = arr.astype(np.float64) / np.iinfo(dt).max
        if dt.kind == 'i':
            arr = np.maximum(arr, -1.0)
    return arr.astype(np.float64)


# ============================================================================ math
def quats_to_mats(q):
    q = np.asarray(q, float)
    q = q / np.linalg.norm(q, axis=-1, keepdims=True)
    x, y, z, w = q[..., 0], q[..., 1], q[..., 2], q[..., 3]
    R = np.empty(q.shape[:-1] + (3, 3))
    R[..., 0, 0] = 1 - 2 * (y * y + z * z); R[..., 0, 1] = 2 * (x * y - z * w); R[..., 0, 2] = 2 * (x * z + y * w)
    R[..., 1, 0] = 2 * (x * y + z * w); R[..., 1, 1] = 1 - 2 * (x * x + z * z); R[..., 1, 2] = 2 * (y * z - x * w)
    R[..., 2, 0] = 2 * (x * z - y * w); R[..., 2, 1] = 2 * (y * z + x * w); R[..., 2, 2] = 1 - 2 * (x * x + y * y)
    return R


def mats_to_quats(R):
    R = np.asarray(R, float)
    sh = R.shape[:-2]
    R = R.reshape(-1, 3, 3)
    q = np.zeros((len(R), 4))
    t = R[:, 0, 0] + R[:, 1, 1] + R[:, 2, 2]
    c0 = t > 0
    c1 = ~c0 & (R[:, 0, 0] >= R[:, 1, 1]) & (R[:, 0, 0] >= R[:, 2, 2])
    c2 = ~c0 & ~c1 & (R[:, 1, 1] >= R[:, 2, 2])
    c3 = ~(c0 | c1 | c2)
    if c0.any():
        r = R[c0]; s = np.sqrt(t[c0] + 1) * 2
        q[c0] = np.stack([(r[:, 2, 1] - r[:, 1, 2]) / s, (r[:, 0, 2] - r[:, 2, 0]) / s, (r[:, 1, 0] - r[:, 0, 1]) / s, 0.25 * s], 1)
    if c1.any():
        r = R[c1]; s = np.sqrt(np.maximum(1 + r[:, 0, 0] - r[:, 1, 1] - r[:, 2, 2], 1e-12)) * 2
        q[c1] = np.stack([0.25 * s, (r[:, 0, 1] + r[:, 1, 0]) / s, (r[:, 0, 2] + r[:, 2, 0]) / s, (r[:, 2, 1] - r[:, 1, 2]) / s], 1)
    if c2.any():
        r = R[c2]; s = np.sqrt(np.maximum(1 + r[:, 1, 1] - r[:, 0, 0] - r[:, 2, 2], 1e-12)) * 2
        q[c2] = np.stack([(r[:, 0, 1] + r[:, 1, 0]) / s, 0.25 * s, (r[:, 1, 2] + r[:, 2, 1]) / s, (r[:, 0, 2] - r[:, 2, 0]) / s], 1)
    if c3.any():
        r = R[c3]; s = np.sqrt(np.maximum(1 + r[:, 2, 2] - r[:, 0, 0] - r[:, 1, 1], 1e-12)) * 2
        q[c3] = np.stack([(r[:, 0, 2] + r[:, 2, 0]) / s, (r[:, 1, 2] + r[:, 2, 1]) / s, 0.25 * s, (r[:, 1, 0] - r[:, 0, 1]) / s], 1)
    q /= np.linalg.norm(q, axis=1, keepdims=True)
    return q.reshape(sh + (4,))


def arc(a, b):
    a = np.asarray(a, float); b = np.asarray(b, float)
    a = a / np.linalg.norm(a); b = b / np.linalg.norm(b)
    c = float(a @ b)
    if c < -0.999999:
        ax = np.cross(a, [1, 0, 0])
        if np.linalg.norm(ax) < 1e-6:
            ax = np.cross(a, [0, 1, 0])
        ax /= np.linalg.norm(ax)
        return 2 * np.outer(ax, ax) - np.eye(3)
    v = np.cross(a, b)
    vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + vx + vx @ vx / (1 + c)


def orthonormal(M):
    """rotation part of a 3x3 that may carry (uniform) scale"""
    n = np.linalg.norm(M, axis=-2, keepdims=True)
    return M / np.maximum(n, 1e-12)


def slerp_track(t_in, q_in, T):
    q_in = q_in.copy()
    for k in range(1, len(q_in)):
        if q_in[k] @ q_in[k - 1] < 0:
            q_in[k] = -q_in[k]
    m = len(t_in)
    if m == 1:
        return np.tile(q_in[0], (len(T), 1))
    i = np.clip(np.searchsorted(t_in, T, side='right') - 1, 0, m - 2)
    t0, t1 = t_in[i], t_in[i + 1]
    a = np.clip((T - t0) / np.maximum(t1 - t0, 1e-12), 0, 1)[:, None]
    q0, q1 = q_in[i], q_in[i + 1]
    dot = np.clip((q0 * q1).sum(1, keepdims=True), -1, 1)
    th = np.arccos(dot)
    sn = np.sin(th)
    near = sn < 1e-4
    w0 = np.where(near, 1 - a, np.sin((1 - a) * th) / np.where(near, 1, sn))
    w1 = np.where(near, a, np.sin(a * th) / np.where(near, 1, sn))
    q = w0 * q0 + w1 * q1
    return q / np.linalg.norm(q, axis=1, keepdims=True)


def lerp_track(t_in, v_in, T, step=False):
    m = len(t_in)
    if m == 1:
        return np.tile(v_in[0], (len(T), 1))
    i = np.clip(np.searchsorted(t_in, T, side='right') - 1, 0, m - 2)
    if step:
        return v_in[i]
    t0, t1 = t_in[i], t_in[i + 1]
    a = np.clip((T - t0) / np.maximum(t1 - t0, 1e-12), 0, 1)[:, None]
    return v_in[i] * (1 - a) + v_in[i + 1] * a


# ============================================================================ rig
class Rig:
    def __init__(self, j, b):
        self.j, self.b = j, b
        nodes = j['nodes']
        self.n = len(nodes)
        self.name = [nd.get('name', 'node%d' % i) for i, nd in enumerate(nodes)]
        self.parent = [-1] * self.n
        for i, nd in enumerate(nodes):
            for c in nd.get('children', []):
                self.parent[c] = i
        self.t = np.zeros((self.n, 3)); self.q = np.zeros((self.n, 4)); self.s = np.ones((self.n, 3))
        for i, nd in enumerate(nodes):
            if 'matrix' in nd:
                m = np.array(nd['matrix'], float).reshape(4, 4).T
                self.t[i] = m[:3, 3]
                sc = np.linalg.norm(m[:3, :3], axis=0)
                self.s[i] = sc
                self.q[i] = mats_to_quats(m[:3, :3] / np.maximum(sc, 1e-12))
            else:
                self.t[i] = nd.get('translation', [0, 0, 0])
                self.q[i] = nd.get('rotation', [0, 0, 0, 1])
                self.s[i] = nd.get('scale', [1, 1, 1])
        order, seen = [], set()
        for i0 in range(self.n):
            chain, i = [], i0
            while i >= 0 and i not in seen:
                chain.append(i); seen.add(i); i = self.parent[i]
            order.extend(reversed(chain))
        self.order = order
        self.joint_set = set()
        for sk in j.get('skins', []):
            self.joint_set.update(sk['joints'])
        self.W0 = self.world(self.t[None], self.q[None], self.s[None])[0]
        self.R0 = orthonormal(self.W0[:, :3, :3])
        self.P0 = self.W0[:, :3, 3]

    def local(self, t, q, s):
        F = t.shape[0]
        L = np.zeros((F, self.n, 4, 4))
        L[..., 3, 3] = 1
        L[..., :3, :3] = quats_to_mats(q) * s[..., None, :]
        L[..., :3, 3] = t
        return L

    def world(self, t, q, s):
        L = self.local(t, q, s)
        W = np.zeros_like(L)
        for i in self.order:
            p = self.parent[i]
            W[:, i] = L[:, i] if p < 0 else W[:, p] @ L[:, i]
        return W

    def animations(self):
        """-> list of (name, {node: {'translation'|'rotation'|'scale': (times, values, interp)}})"""
        out = []
        for a in self.j.get('animations', []):
            d = {}
            for ch in a['channels']:
                path = ch['target']['path']
                node = ch['target'].get('node')
                if node is None or path not in ('translation', 'rotation', 'scale'):
                    continue
                smp = a['samplers'][ch['sampler']]
                tm = read_accessor(self.j, self.b, smp['input'])[:, 0]
                v = read_accessor(self.j, self.b, smp['output'])
                interp = smp.get('interpolation', 'LINEAR')
                if interp == 'CUBICSPLINE':
                    v = v[1::3]
                    interp = 'LINEAR'
                d.setdefault(node, {})[path] = (tm, v, interp)
            out.append((a.get('name', 'anim'), d))
        return out

    def sample(self, anim, fps=30.0):
        """-> times T, world matrices (F,n,4,4) of every node over the animation"""
        tms = [tv[0] for d in anim.values() for tv in d.values()]
        if not tms:
            return np.array([0.0]), self.W0[None]
        T = tms[0]
        if not all(len(x) == len(T) and np.allclose(x, T, atol=1e-6) for x in tms):
            dur = max(x[-1] for x in tms)
            T = np.arange(0, dur + 1e-9, 1.0 / fps)
            if len(T) == 0 or T[-1] < dur - 1e-6:
                T = np.append(T, dur)
        same = lambda x: len(x) == len(T) and np.allclose(x, T, atol=1e-6)
        F = len(T)
        t = np.tile(self.t, (F, 1, 1)); q = np.tile(self.q, (F, 1, 1)); s = np.tile(self.s, (F, 1, 1))
        for node, d in anim.items():
            if 'translation' in d:
                tm, v, ip = d['translation']
                t[:, node] = v if same(tm) else lerp_track(tm, v, T, ip == 'STEP')
            if 'rotation' in d:
                tm, v, ip = d['rotation']
                if same(tm):
                    q[:, node] = v / np.linalg.norm(v, axis=1, keepdims=True)
                else:
                    q[:, node] = slerp_track(tm, v, T)
            if 'scale' in d:
                tm, v, ip = d['scale']
                s[:, node] = v if same(tm) else lerp_track(tm, v, T, ip == 'STEP')
        return T, self.world(t, q, s)

# ============================================================================ bone name -> Godot humanoid slot
FINGERS = {'thumb': 'Thumb', 'index': 'Index', 'middle': 'Middle', 'ring': 'Ring', 'pinky': 'Little', 'little': 'Little'}
PART_BY_NUM = {'Thumb': {1: 'Metacarpal', 2: 'Proximal', 3: 'Distal'},
               'other': {1: 'Proximal', 2: 'Intermediate', 3: 'Distal'}}
LIMB = {'shoulder': 'Shoulder', 'clavicle': 'Shoulder', 'collar': 'Shoulder',
        'upperarm': 'UpperArm', 'uparm': 'UpperArm', 'arm': 'UpperArm', 'lowerarm': 'LowerArm', 'forearm': 'LowerArm',
        'hand': 'Hand', 'wrist': 'Hand', 'upperleg': 'UpperLeg', 'upleg': 'UpperLeg', 'thigh': 'UpperLeg',
        'lowerleg': 'LowerLeg', 'calf': 'LowerLeg', 'shin': 'LowerLeg', 'foot': 'Foot', 'ankle': 'Foot',
        'toebase': 'Toes', 'toes': 'Toes', 'toe': 'Toes', 'ball': 'Toes', 'eye': 'Eye',
        'elbow': 'LowerArm', 'knee': 'LowerLeg', 'legd': 'UpperLeg', 'kneed': 'LowerLeg', 'ankled': 'Foot',
        'legtipex': 'Toes'}
TRUNK = {'hips': 'Hips', 'hip': 'Hips', 'pelvis': 'Hips', 'chest': 'Chest', 'upperchest': 'UpperChest', 'neck': 'Neck',
         'head': 'Head', 'root': 'Root', 'jaw': 'Jaw'}


def slot_of(name, has_upleg):
    n = name.strip()
    low = n.lower()
    side = None
    m = re.match(r'^j_bip_([clr])_(.+)$', low)
    if m:
        side = {'l': 'Left', 'r': 'Right', 'c': None}[m.group(1)]
        low = m.group(2)
    low = re.sub(r'^(mixamorig\d*[:_]|bip0?01[ _]|armature[|:])', '', low)
    low = low.split('|')[-1].split(':')[-1]
    if side is None:
        for pat, sg, bg in ((r'^(.+?)[\s_.\-](l|r|left|right)$', 2, 1), (r'^(l|r|left|right)[\s_.\-](.+)$', 1, 2),
                            (r'^(left|right)(.+)$', 1, 2), (r'^(.+?)(left|right)$', 2, 1)):
            mm = re.match(pat, low)
            if mm:
                side = 'Left' if mm.group(sg)[0] == 'l' else 'Right'
                low = mm.group(bg)
                break
    # spine: mixamo Spine/Spine1/Spine2, ue spine_01..03
    mm = re.match(r'^spine[\s_.\-]?(\d*)$', low)
    if mm and side is None:
        d = mm.group(1)
        idx = 1 if d == '' else int(d) if len(d) >= 2 else int(d) + 1
        return {1: 'Spine', 2: 'Chest', 3: 'UpperChest'}.get(idx)
    mm = re.match(r'^neck[\s_.\-]?(\d*)$', low)
    if mm and side is None:
        d = mm.group(1)
        return 'Neck' if d in ('', '0', '1', '01') else None
    key = re.sub(r'[\s_.\-]+', '', low)
    if side is None:
        return TRUNK.get(key)
    # fingers: hand + finger + number | godot names
    mm = re.match(r'^(?:hand)?(thumb|index|middle|ring|pinky|little)(?:finger)?(metacarpal|proximal|intermediate|distal|\d+)$', key)
    if mm:
        f = FINGERS[mm.group(1)]
        part = mm.group(2)
        if part.isdigit():
            num = int(part)
            part = PART_BY_NUM['Thumb' if f == 'Thumb' else 'other'].get(num)
            if part is None:
                return None
        else:
            part = part.capitalize()
        return side + f + part
    if key == 'leg':
        return side + ('LowerLeg' if has_upleg else 'UpperLeg')
    if key in LIMB:
        return side + LIMB[key]
    if key in ('shoulder', 'clavicle'):
        return side + 'Shoulder'
    return None


# ============================================================================ bone map (.tres) and slot mapping
def read_bonemap(path):
    out = {}
    for line in open(path, encoding='utf-8'):
        mm = re.match(r'^bone_map/(\w+)\s*=\s*&"(.*)"\s*$', line.strip())
        if mm:
            out[mm.group(1)] = mm.group(2)
    return out


def find_bonemap(glb, allow_single=True):
    d = os.path.dirname(os.path.abspath(glb))
    stem = os.path.splitext(os.path.basename(glb))[0]
    for s in (stem, re.sub(r'_(tpose|anim)$', '', stem)):
        p = os.path.join(d, s + '_bonemap.tres')
        if os.path.isfile(p):
            return p
    if allow_single:
        c = [f for f in os.listdir(d) if f.endswith('_bonemap.tres')]
        if len(c) == 1:
            return os.path.join(d, c[0])
    return None


def map_skeleton(rig, only_joints=True, bonemap=None, log=None):
    """-> {slot: node index}.  A bonemap (slot -> bone name) wins; slots it does not mention are detected by name."""
    cand = [i for i in range(rig.n) if (not only_joints or not rig.joint_set or i in rig.joint_set)]
    m = {}
    if bonemap:
        by_name = {}
        for i in cand:
            by_name.setdefault(rig.name[i], i)
        for slot, nm in bonemap.items():
            if nm:
                if nm in by_name:
                    m[slot] = by_name[nm]
                elif log:
                    log('  bonemap: bone "%s" (%s) not found in the file' % (nm, slot))
    names = [(i, rig.name[i]) for i in cand]
    has_upleg = any(re.search(r'upleg', nm.lower()) for _, nm in names)
    for i, nm in names:
        s = slot_of(nm, has_upleg)
        if s and s not in m and not (bonemap and s in bonemap):
            m[s] = i
    return m


def facing_fix(tgt, tmap, src, smap):
    """rotation about Y that turns the source world frame so both characters face the same way -> (3x3, degrees)"""
    def side_vec(rig, m_):
        for a, b_ in (('LeftUpperLeg', 'RightUpperLeg'), ('LeftUpperArm', 'RightUpperArm'), ('LeftShoulder', 'RightShoulder')):
            if a in m_ and b_ in m_:
                v = rig.P0[m_[a]] - rig.P0[m_[b_]]
                v[1] = 0
                n = np.linalg.norm(v)
                if n > 1e-9:
                    return v / n
        return None
    vt, vs = side_vec(tgt, tmap), side_vec(src, smap)
    if vt is None or vs is None:
        return np.eye(3), 0.0
    a = math.atan2(vs[2], vs[0]) - math.atan2(vt[2], vt[0])
    a = (a + math.pi) % (2 * math.pi) - math.pi
    if abs(math.degrees(a)) < 2.0:
        return np.eye(3), 0.0
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]]), math.degrees(a)


# ============================================================================ retarget
def retarget(tgt, src, tmap, smap, anim, in_place, log=print):
    """-> times, {target node: {'rotation': (F,4), 'translation': (F,3)}}, hip scale"""
    T, W = src.sample(anim)
    F = len(T)
    slots = [s for s in tmap if s in smap]
    inv = {tmap[s]: s for s in slots}
    Y, yaw = facing_fix(tgt, tmap, src, smap)
    if yaw:
        log('  source faces another way: turned %.0f deg about Y' % yaw)
    Rs0 = Y @ src.R0                                            # (n,3,3)
    Rs = Y @ orthonormal(W[:, :, :3, :3])                       # (F,n,3,3)
    Ps = np.einsum('ij,fnj->fni', Y, W[:, :, :3, 3])            # (F,n,3)
    P0s = src.P0 @ Y.T

    def segdir(P0, m_, a, b_):
        v = P0[m_[b_]] - P0[m_[a]]
        n = np.linalg.norm(v)
        return v / n if n > 1e-9 else None

    Q = {}
    for side in ('Left', 'Right'):
        for a, b_ in (('UpperArm', 'LowerArm'), ('LowerArm', 'Hand'), ('UpperLeg', 'LowerLeg'), ('LowerLeg', 'Foot')):
            sa, sb = side + a, side + b_
            if all(x in tmap and x in smap for x in (sa, sb)):
                dt = segdir(tgt.P0, tmap, sa, sb)
                ds = segdir(P0s, smap, sa, sb)
                if dt is None:
                    raise ValueError('the model has zero length between "%s" and "%s" (%s -> %s): the knee/ankle pivots are probably '
                                     'collapsed onto the hip. Run pmx2godot with "fix leg pivots" first.' % (
                                         tgt.name[tmap[sa]], tgt.name[tmap[sb]], sa, sb))
                if ds is None:
                    log('  warning: source has zero length between %s and %s: no rest-pose correction there' % (sa, sb))
                    continue
                Q[sa] = arc(dt, ds)
        if side + 'LowerArm' in Q:
            Q[side + 'Hand'] = Q[side + 'LowerArm']
        for s in slots:
            if s.startswith(side) and any(f in s for f in ('Thumb', 'Index', 'Middle', 'Ring', 'Little')) and side + 'LowerArm' in Q:
                Q[s] = Q[side + 'LowerArm']
        for k in ('Foot', 'Toes'):
            if side + 'LowerLeg' in Q:
                Q[side + k] = Q[side + 'LowerLeg']
    Rw = {}
    I3 = np.eye(3)
    q_out = {}
    for i in tgt.order:
        p = tgt.parent[i]
        Rp = Rw[p] if p >= 0 else None
        rest_local = orthonormal(quats_to_mats(tgt.q[i]))
        if i in inv:
            s = inv[i]
            si = smap[s]
            D = Rs[:, si] @ Rs0[si].T                            # world delta of the source bone
            Rw[i] = D @ (Q.get(s, I3) @ tgt.R0[i])
            loc = (np.transpose(Rp, (0, 2, 1)) @ Rw[i]) if Rp is not None else Rw[i]
            q = mats_to_quats(loc)
            for k in range(1, F):
                if q[k] @ q[k - 1] < 0:
                    q[k] = -q[k]
            q_out[i] = q
        else:
            Rw[i] = (Rp @ rest_local) if Rp is not None else np.tile(rest_local, (F, 1, 1))
    out = {i: {'rotation': q} for i, q in q_out.items()}

    def leglen(rig, m_):
        tot = 0.0
        for side in ('Left', 'Right'):
            ks = [side + 'UpperLeg', side + 'LowerLeg', side + 'Foot']
            if all(k in m_ for k in ks):
                tot += sum(np.linalg.norm(rig.P0[m_[ks[a]]] - rig.P0[m_[ks[a + 1]]]) for a in range(2))
        return tot
    lt, ls = leglen(tgt, tmap), leglen(src, smap)
    if lt > 1e-9 and ls > 1e-9:
        scale = lt / ls
    else:
        scale = 1.0
        log('  warning: leg length is zero in the %s: hip travel is not scaled' % ('model' if lt <= 1e-9 else 'source'))
    if 'Hips' in tmap and 'Hips' in smap:
        th, sh = tmap['Hips'], smap['Hips']
        split = 'Root' in tmap and 'Root' in smap
        parent_h = tgt.parent[th]

        def parent_rot(pidx):
            if pidx >= 0 and pidx in Rw:
                return Rw[pidx]
            return np.eye(3)[None]
        if split:
            tr, sr = tmap['Root'], smap['Root']
            disp_r = scale * (Ps[:, sr] - P0s[sr])
            disp_h = scale * ((Ps[:, sh] - Ps[:, sr]) - (P0s[sh] - P0s[sr]))
            if in_place:
                disp_r[:, [0, 2]] = 0
            Rpr = parent_rot(tgt.parent[tr])
            out[tr]['translation'] = tgt.t[tr] + np.einsum('fji,fj->fi', np.broadcast_to(Rpr, (F, 3, 3)), disp_r)
            out[th]['translation'] = tgt.t[th] + np.einsum('fji,fj->fi', Rw[tr], disp_h)
        else:
            disp = scale * (Ps[:, sh] - P0s[sh])
            if in_place:
                disp[:, [0, 2]] = 0
            Rph = parent_rot(parent_h)
            out[th]['translation'] = tgt.t[th] + np.einsum('fji,fj->fi', np.broadcast_to(Rph, (F, 3, 3)), disp)
    return T, out, scale


def tree_lines(tgt, tmap, src, smap):
    inv = {i: s for s, i in tmap.items()}
    lines = []
    for i in tgt.order:
        if i not in inv:
            continue
        d, p = 0, tgt.parent[i]
        while p >= 0:
            d += p in inv
            p = tgt.parent[p]
        s = inv[i]
        lines.append('    %s%s [%s] <- %s' % ('  ' * d, tgt.name[i], s, src.name[smap[s]] if s in smap else '(not in the source)'))
    return lines
# ============================================================================ output
class Writer:
    def __init__(self, j, b):
        self.j, self.buf = j, bytearray(b)
        j.setdefault('bufferViews', [])
        j.setdefault('accessors', [])

    def acc(self, arr, typ, minmax=False):
        arr = np.ascontiguousarray(arr, dtype='<f4')
        while len(self.buf) % 4:
            self.buf.append(0)
        self.j['bufferViews'].append({'buffer': 0, 'byteOffset': len(self.buf), 'byteLength': arr.nbytes})
        self.buf.extend(arr.tobytes())
        a = {'bufferView': len(self.j['bufferViews']) - 1, 'componentType': 5126, 'count': int(arr.shape[0]), 'type': typ}
        if minmax:
            a['min'] = [float(arr.min())]
            a['max'] = [float(arr.max())]
        self.j['accessors'].append(a)
        return len(self.j['accessors']) - 1

    def save(self, path):
        j = self.j
        while len(self.buf) % 4:
            self.buf.append(0)
        j['buffers'][0]['byteLength'] = len(self.buf)
        js = json.dumps(j, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
        js += b' ' * ((4 - len(js) % 4) % 4)
        total = 12 + 8 + len(js) + 8 + len(self.buf)
        with open(path, 'wb') as f:
            f.write(struct.pack('<4sII', b'glTF', 2, total))
            f.write(struct.pack('<II', len(js), 0x4E4F534A) + js)
            f.write(struct.pack('<II', len(self.buf), 0x004E4942) + bytes(self.buf))
        return total


def collect_files(paths):
    files = []
    for p in paths:
        if os.path.isdir(p):
            for dp, dn, fn in os.walk(p):
                files += [os.path.join(dp, f) for f in sorted(fn) if f.lower().endswith(('.glb',))]
        elif p.lower().endswith('.glb'):
            files.append(p)
        elif p.lower().endswith(('.fbx', '.gltf')):
            raise ValueError('%s: only .glb is supported here (Mixamo .fbx: Blender > Export > glTF Binary)' % os.path.basename(p))
    return files


# ============================================================================ clean up the binary chunk (--replace)
def compact(j, buf):
    """drop accessors / bufferViews nothing refers to any more and repack the binary chunk -> new bytes"""
    import copy
    if set(j.get('extensionsUsed', [])) & {'KHR_draco_mesh_compression', 'EXT_meshopt_compression'} or \
            any('extensions' in v for v in j.get('bufferViews', [])):
        return bytes(buf)
    used = set()

    def add(x):
        if x is not None:
            used.add(x)
    for me in j.get('meshes', []):
        for pr in me['primitives']:
            for v in pr.get('attributes', {}).values():
                add(v)
            add(pr.get('indices'))
            for t in pr.get('targets', []):
                for v in t.values():
                    add(v)
    for sk in j.get('skins', []):
        add(sk.get('inverseBindMatrices'))
    for an in j.get('animations', []):
        for sm in an['samplers']:
            add(sm['input'])
            add(sm['output'])
    order = sorted(used)
    amap = {o: n for n, o in enumerate(order)}
    bvs = set()
    for o in order:
        a = j['accessors'][o]
        if 'bufferView' in a:
            bvs.add(a['bufferView'])
        sp = a.get('sparse')
        if sp:
            bvs.add(sp['indices']['bufferView'])
            bvs.add(sp['values']['bufferView'])
    for im in j.get('images', []):
        if 'bufferView' in im:
            bvs.add(im['bufferView'])
    bvorder = sorted(bvs)
    bmap = {o: n for n, o in enumerate(bvorder)}
    nb, new_bv = bytearray(), []
    for o in bvorder:
        v = dict(j['bufferViews'][o])
        while len(nb) % 4:
            nb.append(0)
        off, ln = v.get('byteOffset', 0), v['byteLength']
        v['byteOffset'] = len(nb)
        nb += buf[off:off + ln]
        new_bv.append(v)
    new_acc = []
    for o in order:
        a = copy.deepcopy(j['accessors'][o])
        if 'bufferView' in a:
            a['bufferView'] = bmap[a['bufferView']]
        if 'sparse' in a:
            a['sparse']['indices']['bufferView'] = bmap[a['sparse']['indices']['bufferView']]
            a['sparse']['values']['bufferView'] = bmap[a['sparse']['values']['bufferView']]
        new_acc.append(a)
    for me in j.get('meshes', []):
        for pr in me['primitives']:
            pr['attributes'] = {k: amap[v] for k, v in pr.get('attributes', {}).items()}
            if 'indices' in pr:
                pr['indices'] = amap[pr['indices']]
            if 'targets' in pr:
                pr['targets'] = [{k: amap[v] for k, v in t.items()} for t in pr['targets']]
    for sk in j.get('skins', []):
        if 'inverseBindMatrices' in sk:
            sk['inverseBindMatrices'] = amap[sk['inverseBindMatrices']]
    for an in j.get('animations', []):
        for sm in an['samplers']:
            sm['input'] = amap[sm['input']]
            sm['output'] = amap[sm['output']]
    for im in j.get('images', []):
        if 'bufferView' in im:
            im['bufferView'] = bmap[im['bufferView']]
    j['accessors'], j['bufferViews'] = new_acc, new_bv
    return bytes(nb)


# ============================================================================ bake
def bake(model, sources, out, in_place=False, replace=False, bonemap=None, log=print):
    jt, bt = load_glb(model)
    tgt = Rig(jt, bt)
    bm_path = bonemap or find_bonemap(model)
    bm = read_bonemap(bm_path) if bm_path and os.path.isfile(bm_path) else None
    log('model %s: bone map %s' % (os.path.basename(model), ('from ' + bm_path) if bm else 'not found, bone names are detected'))
    tmap = map_skeleton(tgt, bonemap=bm, log=log)
    log('model: %d humanoid bones mapped' % len(tmap))
    if 'Hips' not in tmap:
        raise ValueError('the model has no Hips bone in its bone map / names - run it through pmx2godot first, or give --bonemap')
    w = Writer(jt, bt)
    if replace:
        jt['animations'] = []
    jt.setdefault('animations', [])
    kept = len(jt['animations'])
    if kept:
        log('keeping %d animation(s) already in the model (use --replace to remove them)' % kept)
    used = {a.get('name') for a in jt['animations']}
    total, last_sig = 0, None
    for f in collect_files(sources):
        if os.path.abspath(f) == os.path.abspath(model):
            log('skip %s (it is the model itself)' % os.path.basename(f))
            continue
        js, bs = load_glb(f)
        if not js.get('animations'):
            log('skip %s (no animations)' % os.path.basename(f))
            continue
        src = Rig(js, bs)
        sbm_path = find_bonemap(f, allow_single=False)
        smap = map_skeleton(src, bonemap=read_bonemap(sbm_path) if sbm_path else None)
        common = [s for s in tmap if s in smap]
        miss = [s for s in smap if s not in tmap]
        log('%s: %d animation(s), %d bones mapped%s' % (os.path.basename(f), len(js['animations']), len(common),
                                                       (', not on the model: ' + ', '.join(miss[:6])) if miss else ''))
        if 'Hips' not in smap:
            log('  skipped: no Hips/pelvis bone recognised in this file (bones: %s ...)' % ', '.join(src.name[i] for i in list(src.joint_set)[:8]))
            continue
        sig = tuple(sorted((s, src.name[smap[s]]) for s in common))
        if sig == last_sig:
            log('  bone mapping: same as the previous file')
        else:
            log('  bone mapping (model bone [slot] <- source bone):')
            for ln in tree_lines(tgt, tmap, src, smap):
                log(ln)
            last_sig = sig
        anims = src.animations()
        stem = os.path.splitext(os.path.basename(f))[0]
        for an, d in anims:
            T, tracks, scale = retarget(tgt, src, tmap, smap, d, in_place, log)
            nm = an.split('|')[-1]
            if len(anims) == 1 or nm.lower() in ('mixamo.com', 'take 001', 'anim', 'animation', 'default'):
                nm = stem if len(anims) == 1 else '%s_%s' % (stem, nm)
            base, k = nm, 1
            while nm in used:
                k += 1
                nm = '%s_%d' % (base, k)
            used.add(nm)
            tin = w.acc(T.reshape(-1, 1), 'SCALAR', True)
            samplers, channels = [], []
            for node, tr in tracks.items():
                for path, typ in (('rotation', 'VEC4'), ('translation', 'VEC3')):
                    if path in tr:
                        samplers.append({'input': tin, 'output': w.acc(tr[path], typ), 'interpolation': 'LINEAR'})
                        channels.append({'sampler': len(samplers) - 1, 'target': {'node': node, 'path': path}})
            jt['animations'].append({'name': nm, 'samplers': samplers, 'channels': channels})
            total += 1
        log('  hip travel scale (leg length model/source): %.3f' % scale)
    if replace:
        w.buf = bytearray(compact(jt, w.buf))
    size = w.save(out)
    log('wrote %s: %d new + %d kept animations (%.1f MB)' % (out, total, kept, size / 1e6))
    return total


def gui():
    import threading
    import tkinter as tk
    from tkinter import filedialog, scrolledtext
    root = tk.Tk()
    root.title('bake_animations')
    v_m, v_o, v_b = tk.StringVar(), tk.StringVar(), tk.StringVar()
    srcs = []
    v_ip, v_rp = tk.BooleanVar(value=False), tk.BooleanVar(value=False)
    lb = tk.Listbox(root, width=90, height=6)

    def pick_m():
        p = filedialog.askopenfilename(title='Model .glb (from pmx2godot)', filetypes=[('glb', '*.glb')])
        if p:
            v_m.set(p)
            if not v_o.get():
                v_o.set(p[:-4] + '_anim.glb')

    def pick_b():
        p = filedialog.askopenfilename(title='BoneMap .tres', filetypes=[('tres', '*.tres')])
        if p:
            v_b.set(p)

    def add_files():
        for p in filedialog.askopenfilenames(title='Animation .glb files', filetypes=[('glb', '*.glb')]):
            srcs.append(p)
            lb.insert('end', p)

    def add_dir():
        p = filedialog.askdirectory(title='Folder with animation .glb files')
        if p:
            srcs.append(p)
            lb.insert('end', p)

    def pick_o():
        p = filedialog.asksaveasfilename(defaultextension='.glb', filetypes=[('glb', '*.glb')])
        if p:
            v_o.set(p)
    tk.Label(root, text='Model (.glb)').grid(row=0, column=0, sticky='w', padx=6)
    tk.Entry(root, textvariable=v_m, width=70).grid(row=0, column=1)
    tk.Button(root, text='Browse', command=pick_m).grid(row=0, column=2, padx=6)
    tk.Label(root, text='BoneMap (optional)').grid(row=1, column=0, sticky='w', padx=6)
    tk.Entry(root, textvariable=v_b, width=70).grid(row=1, column=1)
    tk.Button(root, text='Browse', command=pick_b).grid(row=1, column=2, padx=6)
    tk.Label(root, text='empty = <name>_bonemap.tres next to the model', fg='#666').grid(row=2, column=1, sticky='w')
    tk.Label(root, text='Animations').grid(row=3, column=0, sticky='nw', padx=6)
    lb.grid(row=3, column=1)
    fr = tk.Frame(root)
    fr.grid(row=3, column=2, sticky='n')
    tk.Button(fr, text='Add files', command=add_files).pack(fill='x')
    tk.Button(fr, text='Add folder', command=add_dir).pack(fill='x')
    tk.Button(fr, text='Clear', command=lambda: (srcs.clear(), lb.delete(0, 'end'))).pack(fill='x')
    tk.Label(root, text='Output (.glb)').grid(row=4, column=0, sticky='w', padx=6)
    tk.Entry(root, textvariable=v_o, width=70).grid(row=4, column=1)
    tk.Button(root, text='Browse', command=pick_o).grid(row=4, column=2, padx=6)
    tk.Checkbutton(root, text='in place (remove horizontal root travel)', variable=v_ip).grid(row=5, column=1, sticky='w')
    tk.Checkbutton(root, text='replace: remove the animations already in the model first (default: keep them)', variable=v_rp).grid(
        row=6, column=1, sticky='w')
    box = scrolledtext.ScrolledText(root, width=100, height=16)
    box.grid(row=8, column=0, columnspan=3, padx=6, pady=6)

    def log(s):
        root.after(0, lambda: (box.insert('end', s + '\n'), box.see('end')))

    def go():
        if not (v_m.get() and srcs and v_o.get()):
            log('choose a model, at least one animation file/folder and an output file')
            return
        btn.config(state='disabled')

        def work():
            try:
                bake(v_m.get(), list(srcs), v_o.get(), v_ip.get(), v_rp.get(), v_b.get().strip() or None, log)
            except Exception as e:
                log('ERROR: %s' % e)
            root.after(0, lambda: btn.config(state='normal'))
        threading.Thread(target=work, daemon=True).start()
    btn = tk.Button(root, text='Bake animations', width=24, command=go)
    btn.grid(row=7, column=0, columnspan=3, pady=6)
    root.mainloop()


def main(argv=None):
    ap = argparse.ArgumentParser(description='Copy the animations of any humanoid .glb onto a model .glb.')
    ap.add_argument('paths', nargs='*', help='MODEL.glb ANIM.glb|folder ... OUT.glb')
    ap.add_argument('--in-place', action='store_true', help="remove the Root bone's horizontal travel (the Hips' when the source has no root bone)")
    ap.add_argument('--replace', action='store_true', help='remove the animations already in the model first (default: keep them)')
    ap.add_argument('--keep-existing', action='store_true', help='(old option, now the default)')
    ap.add_argument('--bonemap', help='BoneMap .tres of the model (default: <model name>_bonemap.tres next to it)')
    a = ap.parse_args(argv)
    if len(a.paths) < 3:
        if not a.paths:
            try:
                gui()
                return 0
            except ImportError:
                print('tkinter is not installed (fish: sudo pacman -S tk). Command line use:\n')
        ap.print_help()
        return 1
    model, out, srcs = a.paths[0], a.paths[-1], a.paths[1:-1]
    try:
        n = bake(model, srcs, out, a.in_place, a.replace, a.bonemap)
    except ValueError as e:
        print('ERROR: %s' % e)
        return 2
    return 0 if n else 2


if __name__ == '__main__':
    sys.exit(main())
