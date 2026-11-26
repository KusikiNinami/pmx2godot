#!/usr/bin/env python3
"""
pmx2godot - MMD .pmx -> T-pose .glb + Godot BoneMap.  The bone hierarchy is NOT changed.

Mode 1  (PMX -> GLB)      python pmx2godot.py INPUT OUTPUT_FOLDER
          INPUT = .pmx, .zip or a folder of models.  Per model it writes OUTPUT/<name>/:
            <name>_tpose.glb         the model in T-pose, every bone kept (only mmd_tools _dummy_/_shadow_ bones dropped)
            <name>_bonemap.tres      Godot BoneMap (created, or updated when it already exists)
            <name>_tree.txt          bone hierarchy as a tree (humanoid slots, weights, warnings)
            <name>_springbones.txt   Hair_ / 髪_ chains for SpringBoneSimulator3D
            <name>_names.json        PMX bone name -> bone name in the GLB (editable)
            <name>_preview.png       front/side picture to check the T-pose
Mode 2  (update bonemap)  python pmx2godot.py --update-bonemap EDITED.glb [--bonemap OLD.tres]
          after you rebuilt the hierarchy in Blender: keeps entries whose bone still exists,
          re-detects the rest, prints + added / ~ changed / - lost.
GUI:    python pmx2godot.py            (both modes, every option has a description)
Needs: python3, numpy; pillow (preview, tga/bmp textures); tkinter (GUI only)
"""
import argparse
import io
import json
import math
import os
import re
import shutil
import struct
import sys
import tempfile
import unicodedata
import zipfile
from collections import Counter

import numpy as np

try:
    from PIL import Image, ImageDraw
except Exception:  # pillow is optional
    Image = None
    ImageDraw = None

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
VERSION = '2.1'

# ============================================================================
# PMX reading
# ============================================================================
SIGNED = {1: 'b', 2: 'h', 4: 'i'}
UNSIGNED = {1: 'B', 2: 'H', 4: 'i'}
NPU = {1: np.dtype('u1'), 2: np.dtype('<u2'), 4: np.dtype('<i4')}


def _text(d, o, enc):
    n = struct.unpack_from('<i', d, o)[0]
    o += 4
    return d[o:o + n].decode(enc, errors='replace').rstrip('\x00'), o + n


def parse_pmx(path):
    d = open(path, 'rb').read()
    if d[:4] != b'PMX ':
        raise ValueError('%s is not a PMX file (old .pmd is not supported: open it in PMXEditor or '
                         'Blender mmd_tools and save it as .pmx first)' % os.path.basename(path))
    ver = struct.unpack_from('<f', d, 4)[0]
    gn = d[8]
    g = list(d[9:9 + gn])
    o = 9 + gn
    enc = 'utf-16-le' if g[0] == 0 else 'utf-8'
    nuv, vsz, tsz, msz, bsz, osz, rsz = g[1:8]
    m = {'version': ver, 'enc': enc, 'nuv': nuv}
    for k in ('name', 'name_e', 'comment', 'comment_e'):
        m[k], o = _text(d, o, enc)

    # ---- vertices
    nv = struct.unpack_from('<i', d, o)[0]
    o += 4
    bf = SIGNED[bsz]
    head = struct.Struct('<8f')
    auvs = struct.Struct('<%df' % (4 * nuv)) if nuv else None
    s1 = struct.Struct('<' + bf)
    s2 = struct.Struct('<' + bf * 2 + 'f')
    s4 = struct.Struct('<' + bf * 4 + '4f')
    ssd = struct.Struct('<' + bf * 2 + 'f9f')
    H = np.zeros((nv, 8), np.float32)
    AUV = np.zeros((nv, nuv, 4), np.float32) if nuv else None
    bi = np.full((nv, 4), -1, np.int32)
    bw = np.zeros((nv, 4), np.float32)
    wtype = np.zeros(nv, np.uint8)
    edge = np.zeros(nv, np.float32)
    sdef = {}
    for v in range(nv):
        H[v] = head.unpack_from(d, o)
        o += 32
        if nuv:
            AUV[v] = np.array(auvs.unpack_from(d, o), np.float32).reshape(nuv, 4)
            o += auvs.size
        t = d[o]
        o += 1
        wtype[v] = t
        if t == 0:
            bi[v, 0] = s1.unpack_from(d, o)[0]
            bw[v, 0] = 1.0
            o += s1.size
        elif t == 1:
            a, b, w = s2.unpack_from(d, o)
            bi[v, 0], bi[v, 1] = a, b
            bw[v, 0], bw[v, 1] = w, 1.0 - w
            o += s2.size
        elif t in (2, 4):
            x = s4.unpack_from(d, o)
            bi[v] = x[:4]
            bw[v] = x[4:]
            o += s4.size
        elif t == 3:
            x = ssd.unpack_from(d, o)
            bi[v, 0], bi[v, 1] = x[0], x[1]
            bw[v, 0], bw[v, 1] = x[2], 1.0 - x[2]
            sdef[v] = x[3:12]
            o += ssd.size
        else:
            raise ValueError('unknown vertex weight type %d at vertex %d' % (t, v))
        edge[v] = struct.unpack_from('<f', d, o)[0]
        o += 4
    m.update(pos=H[:, 0:3].copy(), nrm=H[:, 3:6].copy(), uv=H[:, 6:8].copy(), auv=AUV,
             bi=bi, bw=bw, wtype=wtype, edge=edge, sdef=sdef)

    # ---- faces
    nf = struct.unpack_from('<i', d, o)[0]
    o += 4
    m['faces'] = np.frombuffer(d, NPU[vsz], nf, o).reshape(-1, 3).astype(np.int64)
    o += nf * vsz

    # ---- textures
    nt = struct.unpack_from('<i', d, o)[0]
    o += 4
    tex = []
    for _ in range(nt):
        s, o = _text(d, o, enc)
        tex.append(s)
    m['textures'] = tex

    # ---- materials
    nm = struct.unpack_from('<i', d, o)[0]
    o += 4
    ts = struct.Struct('<' + SIGNED[tsz])
    mats = []
    for _ in range(nm):
        mt = {}
        mt['name'], o = _text(d, o, enc)
        mt['name_e'], o = _text(d, o, enc)
        x = struct.unpack_from('<11fB5f', d, o)
        o += 65
        mt.update(diffuse=x[0:4], specular=x[4:7], spec_pow=x[7], ambient=x[8:11], flag=x[11],
                  edge_color=x[12:16], edge_size=x[16])
        mt['tex'] = ts.unpack_from(d, o)[0]
        o += ts.size
        mt['sphere'] = ts.unpack_from(d, o)[0]
        o += ts.size
        mt['sphere_mode'] = d[o]
        mt['toon_shared'] = d[o + 1]
        o += 2
        if mt['toon_shared'] == 0:
            mt['toon'] = ts.unpack_from(d, o)[0]
            o += ts.size
        else:
            mt['toon'] = d[o]
            o += 1
        mt['memo'], o = _text(d, o, enc)
        mt['nidx'] = struct.unpack_from('<i', d, o)[0]
        o += 4
        mats.append(mt)
    m['materials'] = mats

    # ---- bones
    nb = struct.unpack_from('<i', d, o)[0]
    o += 4
    bs = struct.Struct('<' + bf)
    bones = []
    for _ in range(nb):
        b = {}
        b['name'], o = _text(d, o, enc)
        b['name_e'], o = _text(d, o, enc)
        b['pos'] = np.array(struct.unpack_from('<3f', d, o), np.float64)
        o += 12
        b['parent'] = bs.unpack_from(d, o)[0]
        o += bs.size
        b['layer'] = struct.unpack_from('<i', d, o)[0]
        o += 4
        fl = struct.unpack_from('<H', d, o)[0]
        o += 2
        b['flags'] = fl
        if fl & 0x0001:
            b['tail_bone'] = bs.unpack_from(d, o)[0]
            o += bs.size
            b['tail'] = None
        else:
            b['tail'] = np.array(struct.unpack_from('<3f', d, o), np.float64)
            o += 12
            b['tail_bone'] = -1
        b['inh'] = None
        if fl & 0x0300:
            ip = bs.unpack_from(d, o)[0]
            o += bs.size
            ratio = struct.unpack_from('<f', d, o)[0]
            o += 4
            b['inh'] = (ip, ratio, bool(fl & 0x0100), bool(fl & 0x0200))
        if fl & 0x0400:
            b['axis'] = struct.unpack_from('<3f', d, o)
            o += 12
        if fl & 0x0800:
            b['lax'] = struct.unpack_from('<6f', d, o)
            o += 24
        if fl & 0x2000:
            o += 4
        b['ik'] = None
        if fl & 0x0020:
            tgt = bs.unpack_from(d, o)[0]
            o += bs.size
            loops, lim, nl = struct.unpack_from('<ifi', d, o)
            o += 12
            links = []
            for _ in range(nl):
                lb = bs.unpack_from(d, o)[0]
                o += bs.size
                hl = d[o]
                o += 1
                if hl:
                    links.append((lb, struct.unpack_from('<6f', d, o)))
                    o += 24
                else:
                    links.append((lb, None))
            b['ik'] = {'target': tgt, 'loops': loops, 'limit': lim, 'links': links}
        bones.append(b)
    m['bones'] = bones

    # ---- morphs
    nmo = struct.unpack_from('<i', d, o)[0]
    o += 4
    vs = struct.Struct('<' + UNSIGNED[vsz])
    ms = struct.Struct('<' + SIGNED[msz])
    mo = struct.Struct('<' + SIGNED[osz])
    rs = struct.Struct('<' + SIGNED[rsz])
    morphs = []
    for _ in range(nmo):
        mp = {}
        mp['name'], o = _text(d, o, enc)
        mp['name_e'], o = _text(d, o, enc)
        mp['panel'] = d[o]
        mp['type'] = d[o + 1]
        o += 2
        cnt = struct.unpack_from('<i', d, o)[0]
        o += 4
        t = mp['type']
        off = []
        for _ in range(cnt):
            if t == 0 or t == 9:
                i = mo.unpack_from(d, o)[0]
                o += mo.size
                r = struct.unpack_from('<f', d, o)[0]
                o += 4
                off.append((i, r))
            elif t == 1:
                i = vs.unpack_from(d, o)[0]
                o += vs.size
                off.append((i,) + struct.unpack_from('<3f', d, o))
                o += 12
            elif t == 2:
                i = bs.unpack_from(d, o)[0]
                o += bs.size
                off.append((i,) + struct.unpack_from('<7f', d, o))
                o += 28
            elif 3 <= t <= 7:
                i = vs.unpack_from(d, o)[0]
                o += vs.size
                off.append((i,) + struct.unpack_from('<4f', d, o))
                o += 16
            elif t == 8:
                i = ms.unpack_from(d, o)[0]
                o += ms.size
                opb = d[o]
                o += 1
                off.append((i, opb) + struct.unpack_from('<28f', d, o))
                o += 112
            elif t == 10:
                i = rs.unpack_from(d, o)[0]
                o += rs.size
                off.append((i, d[o]) + struct.unpack_from('<6f', d, o + 1))
                o += 25
            else:
                raise ValueError('unknown morph type %d' % t)
        mp['off'] = off
        morphs.append(mp)
    m['morphs'] = morphs
    m['sizes'] = dict(vsz=vsz, tsz=tsz, msz=msz, bsz=bsz, osz=osz, rsz=rsz)
    return m
def nname(s):
    return unicodedata.normalize('NFKC', s or '').strip()


def split_side(s):
    n = nname(s)
    if ':' in n:
        n = n.split(':')[-1]
    if n[:1] == '左':
        return 'L', n[1:].lower()
    if n[:1] == '右':
        return 'R', n[1:].lower()
    low = n.lower()
    for pat, side_g, base_g in ((r'^(.+?)[\s_.\-](l|r|left|right)$', 2, 1),
                                (r'^(l|r|left|right)[\s_.\-](.+)$', 1, 2),
                                (r'^(left|right)(.+)$', 1, 2),
                                (r'^(.+?)(left|right)$', 2, 1)):
        mm = re.match(pat, low)
        if mm:
            return mm.group(side_g)[0].upper(), mm.group(base_g)
    return None, low


def squash(s):
    return re.sub(r'[\s_.\-・･]+', '', s)

CENTER = {'センター': 'Center', 'center': 'Center', 'グルーブ': 'Groove', 'groove': 'Groove', '腰': 'Waist',
          'waist': 'Waist', '全ての親': 'Parent', 'root': 'Parent', 'master': 'Parent',
          '下半身': 'LowerBody', 'lowerbody': 'LowerBody', 'hips': 'Hips', 'pelvis': 'Hips',
          '上半身': 'Spine', 'upperbody': 'Spine', 'spine': 'Spine', 'upperbody1': 'Spine', '上半身1': 'Spine',
          '上半身2': 'Chest', 'upperbody2': 'Chest', 'chest': 'Chest',
          '上半身3': 'UpperChest', 'upperbody3': 'UpperChest', 'upperchest': 'UpperChest',
          '首': 'Neck', 'neck': 'Neck', '頭': 'Head', 'head': 'Head'}
SIDED = {'肩': 'Shoulder', 'shoulder': 'Shoulder', 'clavicle': 'Shoulder',
         '腕': 'UpperArm', 'arm': 'UpperArm', 'upperarm': 'UpperArm',
         'ひじ': 'LowerArm', 'elbow': 'LowerArm', 'lowerarm': 'LowerArm', 'forearm': 'LowerArm',
         '手首': 'Hand', 'wrist': 'Hand', 'hand': 'Hand',
         '足': 'UpperLeg', 'leg': 'UpperLeg', 'upperleg': 'UpperLeg', 'thigh': 'UpperLeg',
         'ひざ': 'LowerLeg', 'knee': 'LowerLeg', 'lowerleg': 'LowerLeg', 'shin': 'LowerLeg', 'calf': 'LowerLeg',
         '足首': 'Foot', 'ankle': 'Foot', 'foot': 'Foot',
         '目': 'Eye', 'eye': 'Eye'}
TOES = {'足先ex': 0, 'legtipex': 0, 'toes': 1, 'toe': 1, 'つま先': 1}
DBONES = {'足d': 'UpperLeg', 'ひざd': 'LowerLeg', 'ひざｄ': 'LowerLeg', '足首d': 'Foot',
          'legd': 'UpperLeg', 'kneed': 'LowerLeg', 'ankled': 'Foot'}
FINGER = {}
for _jp, _en, _slot, _names in (('親指', 'thumb', 'Thumb', ['Metacarpal', 'Proximal', 'Distal']),
                                ('人指', 'index', 'Index', [None, 'Proximal', 'Intermediate', 'Distal']),
                                ('中指', 'middle', 'Middle', [None, 'Proximal', 'Intermediate', 'Distal']),
                                ('薬指', 'ring', 'Ring', [None, 'Proximal', 'Intermediate', 'Distal']),
                                ('小指', 'little', 'Little', [None, 'Proximal', 'Intermediate', 'Distal'])):
    for _n, _part in enumerate(_names):
        if _part is None:
            continue
        for _k in (_jp, _en, _en + 'finger'):
            FINGER['%s%d' % (_k, _n)] = _slot + _part
SLOT_ORDER = ['Root', 'Hips', 'Spine', 'Chest', 'UpperChest', 'Neck', 'Head', 'LeftEye', 'RightEye', 'Jaw']
for _side in ('Left', 'Right'):
    SLOT_ORDER += [_side + s for s in ('Shoulder', 'UpperArm', 'LowerArm', 'Hand')]
    for _f, _parts in (('Thumb', ['Metacarpal', 'Proximal', 'Distal']), ('Index', ['Proximal', 'Intermediate', 'Distal']),
                       ('Middle', ['Proximal', 'Intermediate', 'Distal']), ('Ring', ['Proximal', 'Intermediate', 'Distal']),
                       ('Little', ['Proximal', 'Intermediate', 'Distal'])):
        SLOT_ORDER += [_side + _f + p for p in _parts]
for _side in ('Left', 'Right'):
    SLOT_ORDER += [_side + s for s in ('UpperLeg', 'LowerLeg', 'Foot', 'Toes')]
assert len(SLOT_ORDER) == 56
def arc(a, b):
    a = np.asarray(a, float)
    b = np.asarray(b, float)
    a = a / np.linalg.norm(a)
    b = b / np.linalg.norm(b)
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


def safe_name(s, used):
    s = re.sub(r'[.:/@"%\\]', '_', s).strip() or 'bone'
    base, n = s, 1
    while s in used:
        n += 1
        s = '%s_%d' % (base, n)
    used.add(s)
    return s
# ============================================================================
# files: textures, zip, paths
# ============================================================================
_dir_cache = {}


_base_index = {}


def _by_basename(base, rel):
    if base not in _base_index:
        idx = {}
        for dp, dn, fn in os.walk(base):
            for f in fn:
                idx.setdefault(nname(f).lower(), os.path.join(dp, f))
        _base_index[base] = idx
    return _base_index[base].get(nname(rel.replace('\\', '/').split('/')[-1]).lower())


def find_file(base, rel):
    hit = _find_exact(base, rel)
    if hit is None and rel:
        hit = _by_basename(base, rel)
    return hit


def _find_exact(base, rel):
    rel = rel.replace('\\', '/')
    cur = base
    for part in [p for p in rel.split('/') if p not in ('', '.')]:
        if part == '..':
            cur = os.path.dirname(cur)
            continue
        cand = os.path.join(cur, part)
        if not os.path.exists(cand):
            if cur not in _dir_cache:
                try:
                    _dir_cache[cur] = os.listdir(cur)
                except OSError:
                    _dir_cache[cur] = []
            want = nname(part).lower()
            hit = next((x for x in _dir_cache[cur] if nname(x).lower() == want), None)
            if hit is None:
                return None
            cand = os.path.join(cur, hit)
        cur = cand
    return cur if os.path.isfile(cur) else None


def load_texture(path):
    """-> (bytes, mime, alpha_kind) alpha_kind in none/mask/blend; None when unreadable"""
    raw = open(path, 'rb').read()
    if Image is None:
        ext = os.path.splitext(path)[1].lower()
        if ext == '.png':
            return raw, 'image/png', 'none'
        if ext in ('.jpg', '.jpeg'):
            return raw, 'image/jpeg', 'none'
        return None
    try:
        im = Image.open(io.BytesIO(raw))
        fmt = im.format
        im.load()
    except Exception:
        return None
    kind = 'none'
    if im.mode in ('RGBA', 'LA', 'PA') or (im.mode == 'P' and 'transparency' in im.info):
        a = np.asarray(im.convert('RGBA').resize((min(im.width, 256), min(im.height, 256))))[..., 3]
        hard = float((a < 128).mean())
        soft = float(((a >= 128) & (a < 250)).mean())
        if hard > 0.002 or soft > 0.05:
            kind = 'mask' if soft < 0.25 else 'blend'
    if fmt == 'PNG':
        return raw, 'image/png', kind
    if fmt == 'JPEG':
        return raw, 'image/jpeg', 'none'
    out = io.BytesIO()
    (im.convert('RGBA') if kind != 'none' else im.convert('RGB')).save(out, 'PNG')
    return out.getvalue(), 'image/png', kind


def extract_zip(zp, dest):
    with zipfile.ZipFile(zp) as z:
        for zi in z.infolist():
            name = zi.filename
            if not (zi.flag_bits & 0x800) and not name.isascii():
                raw = name.encode('cp437', errors='replace')       # python decoded the raw bytes as cp437
                for enc in ('utf-8', 'cp932'):                       # linux zip = utf-8, windows zip = cp932
                    try:
                        name = raw.decode(enc)
                        break
                    except Exception:
                        pass
            name = name.replace('\\', '/')
            target = os.path.normpath(os.path.join(dest, name))
            if not target.startswith(os.path.normpath(dest) + os.sep):
                continue
            if name.endswith('/'):
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(zi) as src, open(target, 'wb') as dst:
                shutil.copyfileobj(src, dst)
# ============================================================================
# GLB writer
# ============================================================================
class Glb:
    def __init__(self):
        self.bin = bytearray()
        self.views = []
        self.accs = []

    def view(self, data, target=None):
        while len(self.bin) % 4:
            self.bin.append(0)
        v = {'buffer': 0, 'byteOffset': len(self.bin), 'byteLength': len(data)}
        if target:
            v['target'] = target
        self.bin += data
        self.views.append(v)
        return len(self.views) - 1

    def acc(self, arr, ctype, atype, target=None, minmax=False):
        a = {'bufferView': self.view(arr.tobytes(), target), 'componentType': ctype, 'count': int(len(arr)), 'type': atype}
        if minmax:
            a['min'] = [float(x) for x in arr.min(0)]
            a['max'] = [float(x) for x in arr.max(0)]
        self.accs.append(a)
        return len(self.accs) - 1


def flatten_vertex_morphs(m):
    """-> {morph index: (vertex idx array, delta (n,3))} vertex + group morphs flattened"""
    morphs = m['morphs']
    memo = {}

    def get(i, depth=0):
        if i in memo:
            return memo[i]
        mp = morphs[i]
        acc = {}
        if mp['type'] == 1:
            for v, x, y, z in mp['off']:
                acc[v] = acc.get(v, 0) + np.array([x, y, z])
        elif mp['type'] == 0 and depth < 4:
            for c, r in mp['off']:
                if 0 <= c < len(morphs) and c != i:
                    for v, dl in get(c, depth + 1).items():
                        acc[v] = acc.get(v, 0) + dl * r
        memo[i] = acc
        return acc

    out = {}
    for i, mp in enumerate(morphs):
        if mp['type'] in (0, 1):
            a = get(i)
            if a:
                vs = np.array(sorted(a), np.int64)
                out[i] = (vs, np.array([a[v] for v in vs]))
    return out


# ============================================================================
# humanoid slot detection (no merging: this only decides which bone is which slot)
# ============================================================================
HELPER_RE = re.compile(r'^_(dummy|shadow)_', re.I)
HIPS_NAMES = {'hips', 'pelvis', '腰', 'waist', '下半身', 'lowerbody', 'センター', 'center'}
REQUIRED_SLOTS = ['Hips', 'Spine', 'Head', 'LeftUpperArm', 'LeftLowerArm', 'LeftHand', 'RightUpperArm', 'RightLowerArm',
                  'RightHand', 'LeftUpperLeg', 'LeftLowerLeg', 'LeftFoot', 'RightUpperLeg', 'RightLowerLeg', 'RightFoot']


def detect_slots(bones, wcount, overrides=None):
    """bones: [{'name','name_e','parent'}], wcount: vertices per bone.
    -> slot_bone {slot: bone idx}, dslots {slots whose bone is a D bone}"""
    cand = {}
    for i, b in enumerate(bones):
        for nm in (b.get('name'), b.get('name_e')):
            if not nm:
                continue
            side, base = split_side(nm)
            key = squash(base)
            w = -int(wcount[i])
            if side is None:
                if key in CENTER:
                    c = CENTER[key]
                    if c in ('Spine', 'Chest', 'UpperChest', 'Neck', 'Head'):
                        cand.setdefault(c, []).append((0, w, 0, i))
                    break
                continue
            s = 'Left' if side == 'L' else 'Right'
            if key in SIDED:
                cand.setdefault(s + SIDED[key], []).append((0, w, 0, i))
                break
            if key in FINGER:
                cand.setdefault(s + FINGER[key], []).append((0, w, 0, i))
                break
            if key in TOES:
                cand.setdefault(s + 'Toes', []).append((TOES[key], w, 0, i))
                break
            if key in DBONES:        # D bone: wins over the control bone only when it carries more weight
                cand.setdefault(s + DBONES[key], []).append((0, w, 1, i))
                break
    slot_bone, dslots = {}, set()
    for slot, lst in cand.items():
        best = min(lst)
        slot_bone[slot] = best[3]
        if best[2]:
            dslots.add(slot)
    if overrides:
        by_name = {}
        for i, b in enumerate(bones):
            by_name.setdefault(b.get('name'), i)
            by_name.setdefault(b.get('name_e'), i)
        for slot, nm in overrides.items():
            if slot not in SLOT_ORDER:
                raise ValueError('map file: "%s" is not a Godot humanoid slot' % slot)
            dslots.discard(slot)
            if not nm:
                slot_bone.pop(slot, None)
            elif nm in by_name:
                slot_bone[slot] = by_name[nm]
            else:
                raise ValueError('map file: bone "%s" not found' % nm)
    return slot_bone, dslots


def ancestors(par, i):
    out, g = [], 0
    while i >= 0 and g <= len(par):
        out.append(i)
        i = par[i]
        g += 1
    return out


def lca(par, idxs):
    chains = [ancestors(par, i) for i in idxs]
    common = set(chains[0]).intersection(*[set(c) for c in chains[1:]])
    for x in chains[0]:
        if x in common:
            return x
    return None


def find_hips_root(bones, slot_bone):
    """Hips = the bone that is the common parent of Spine and both upper legs (Pelvis); Root = top of that chain."""
    par = [b['parent'] for b in bones]
    legs = [slot_bone[s] for s in ('LeftUpperLeg', 'RightUpperLeg') if s in slot_bone]
    sp = slot_bone.get('Spine')
    ids = legs + ([sp] if sp is not None else [])
    hips = None
    if len(ids) >= 2:
        c = lca(par, ids)
        if c is not None and c not in ids:
            if par[c] >= 0:
                hips = c
            elif sp is not None:             # the common parent is the top bone: use its child towards the spine
                ch = ancestors(par, sp)
                k = ch.index(c)
                if k >= 1:
                    hips = ch[k - 1]
    if hips is None:
        for i, b in enumerate(bones):
            for nm in (b.get('name'), b.get('name_e')):
                if nm:
                    sd, base = split_side(nm)
                    if sd is None and squash(base) in HIPS_NAMES:
                        hips = i
                        break
            if hips is not None:
                break
    root = None
    if hips is not None:
        ch = ancestors(par, hips)
        if len(ch) > 1:
            root = ch[-1]
    return hips, root


def refine_spine(bones, slot_bone, hips, wcount):
    """Spine / Chest / UpperChest = the spine-like bones on the path Hips -> Neck, in order
    (so a model with 上半身, 上半身1, 上半身2 uses all three and no weighted bone is left between the slots)."""
    if hips is None or 'Neck' not in slot_bone:
        return
    par = [b['parent'] for b in bones]
    path = ancestors(par, slot_bone['Neck'])[1:]
    if hips not in path:
        return
    chain = list(reversed(path[:path.index(hips)]))

    def spine_like(b):
        for nm in (b.get('name'), b.get('name_e')):
            if nm:
                sd, base = split_side(nm)
                if sd is None and CENTER.get(squash(base)) in ('Spine', 'Chest', 'UpperChest'):
                    return True
        return False

    sp = [i for i in chain if spine_like(bones[i])]
    if not sp:
        return
    if len(sp) <= 3:
        pick = dict(zip(('Spine', 'Chest', 'UpperChest'), sp))
    else:
        mid = max(sp[1:-1], key=lambda i: wcount[i])
        pick = {'Spine': sp[0], 'Chest': mid, 'UpperChest': sp[-1]}
    for k in ('Spine', 'Chest', 'UpperChest'):
        slot_bone.pop(k, None)
    slot_bone.update(pick)


# ============================================================================
# detection from the hierarchy (bone NAMES are not used here)
# ============================================================================
def _is_desc(par, i, anc):
    """True when bone i is a strict descendant of bone anc"""
    p, g = par[i], 0
    while p >= 0 and g <= len(par):
        if p == anc:
            return True
        p = par[p]
        g += 1
    return False


def _chain_ok(par, idxs):
    """idxs in slot order (None = missing): every bone must be a strict descendant of the previous one (so no bone twice)"""
    prev = None
    for i in idxs:
        if i is None:
            continue
        if prev is not None and not _is_desc(par, i, prev):
            return False
        prev = i
    return True


def detect_structural(par, pos, wcount=None, handed='right'):
    """Humanoid slots from the bone hierarchy + rest positions + vertex weights; the names are not used.
    par: parent index per bone (-1 = none); pos: (N,3) rest positions, Y up; wcount: vertices per bone (None = no mesh);
    handed: 'right' = glTF (faces +Z) or 'left' = PMX (faces -Z); in both the character's left side is +X.
    -> {slot: bone index}, notes"""
    n = len(par)
    pos = np.asarray(pos, np.float64).reshape(n, 3)
    notes = []
    kids = [[] for _ in range(n)]
    roots = []
    for i, p in enumerate(par):
        (kids[p] if 0 <= p < n and p != i else roots).append(i)
    order, seen, stack = [], np.zeros(n, bool), list(reversed(roots))
    while stack:
        k = stack.pop()
        if seen[k]:
            continue
        seen[k] = True
        order.append(k)
        stack.extend(reversed(kids[k]))
    kids = [[c for c in ks if seen[c]] for ks in kids]
    wc = np.zeros(n) if wcount is None else np.asarray(wcount, np.float64)
    has_w = bool(wc.sum() > 0)
    own = wc.copy() if has_w else np.ones(n)
    S = own.copy()                                   # weight of the whole subtree
    for k in reversed(order):
        for c in kids[k]:
            S[k] += S[c]
    sig = (S > 0) & seen                             # bones that matter (weighted, or carrying weighted bones)
    body = sig & (own > 0)
    if body.sum() < 10:
        return {}, ['too few bones to detect a humanoid']
    ys = pos[body, 1]
    floor, H = float(ys.min()), float(ys.max() - ys.min())
    if H < 1e-9:
        return {}, ['the bones have no height']
    xc = float(np.median(pos[body, 0]))
    BIG = 1e18
    ymin = np.where(sig, pos[:, 1], BIG)
    ymax = np.where(sig, pos[:, 1], -BIG)
    farabs = np.where(sig, np.abs(pos[:, 0] - xc), 0.0)    # how far a subtree reaches sideways, and to which side
    xfar = np.where(sig, pos[:, 0], xc)
    for k in reversed(order):
        for c in kids[k]:
            if not sig[c]:
                continue
            ymin[k] = min(ymin[k], ymin[c])
            ymax[k] = max(ymax[k], ymax[c])
            if farabs[c] > farabs[k]:
                farabs[k], xfar[k] = farabs[c], xfar[c]

    hasfan = np.zeros(n, bool)                       # a hand-like node (3+ branches that are chains) somewhere in the subtree
    for k in reversed(order):
        nf = sum(1 for c in kids[k] if sig[c] and any(sig[x] for x in kids[c]))
        hasfan[k] = nf >= 3 or any(hasfan[c] for c in kids[k] if sig[c])

    def dist(a, b):
        return float(np.linalg.norm(pos[a] - pos[b]))

    def pen_w(b):
        return 0.5 if (has_w and own[b] <= 0) else 0.0

    def climb(t):
        """next bone up the trunk: the child whose subtree reaches highest (ties: the heavier one)"""
        cs = [c for c in kids[t] if sig[c]]
        if not cs:
            return None
        top = max(ymax[c] for c in cs)
        return max((c for c in cs if ymax[c] >= top - 0.03 * H), key=lambda c: S[c])

    def heavy_path(start, key):
        p = [start]
        while len(p) <= n:
            cs = [c for c in kids[p[-1]] if sig[c]]
            if not cs:
                break
            p.append(max(cs, key=key))
        return p

    # ---------------------------------------------------------------- legs: two mirrored branches that reach the floor
    def leg_root_ok(c):
        return (sig[c] and floor + 0.22 * H <= pos[c, 1] <= floor + 0.78 * H and ymin[c] <= floor + 0.16 * H
                and abs(pos[c, 0] - xc) > 0.008 * H)
    fork = None
    for m in order:
        cand = [c for c in kids[m] if leg_root_ok(c)]
        pl = [c for c in cand if pos[c, 0] > xc]
        mi = [c for c in cand if pos[c, 0] < xc]
        if pl and mi:
            a, b = max(pl, key=lambda c: S[c]), max(mi, key=lambda c: S[c])
            sc = min(S[a], S[b])
            if fork is None or sc > fork[0]:
                fork = (sc, m, a, b)
    if fork is None:
        return {}, ['no pair of mirrored legs found']
    _, mfork, legp, legm = fork

    # ---------------------------------------------------------------- hips = where the legs and the trunk meet
    def reaches_high(c):
        return sig[c] and ymax[c] >= floor + 0.72 * H
    hips, prev, ups = mfork, None, []
    h = mfork
    while h is not None and h >= 0:
        ups = [c for c in kids[h] if c != prev and c not in (legp, legm) and reaches_high(c)]
        if ups:
            hips = h
            break
        prev, h = h, (par[h] if par[h] >= 0 else None)
    if not ups:
        return {}, ['no trunk found above the legs']
    s0 = max(ups, key=lambda c: S[c])
    root = hips
    while par[root] >= 0:
        root = par[root]
    out = {'Hips': hips}
    if root != hips:
        out['Root'] = root

    # ---------------------------------------------------------------- trunk: spine up to the shoulder fork, then neck and head
    path = [s0]
    while len(path) <= n:
        nx = climb(path[-1])
        if nx is None:
            break
        path.append(nx)
    onpath = set(path)

    def arm_root_ok(c):
        return (c not in onpath and sig[c] and floor + 0.5 * H <= pos[c, 1] <= floor + 0.97 * H
                and farabs[c] >= (0.04 if hasfan[c] else 0.12) * H)
    best = None
    for ti, t in enumerate(path):
        if pos[t, 1] > floor + 0.96 * H:             # up in the head: hair, not shoulders
            break
        cand = [c for c in kids[t] if arm_root_ok(c)]
        pl = [c for c in cand if xfar[c] > xc]
        mi = [c for c in cand if xfar[c] < xc]
        if pl and mi:
            a = max(pl, key=lambda c: (hasfan[c], S[c]))
            b = max(mi, key=lambda c: (hasfan[c], S[c]))
            sc = (hasfan[a] and hasfan[b], min(S[a], S[b]))
            if best is None or sc > best[0]:
                best = (sc, ti, a, b)
    if best is None:
        notes.append('no pair of mirrored arms found: spine, neck and head are left out')
        return out, notes
    _, ti, armp, armm = best
    chain = path[:ti + 1]
    cs = [b for b in chain if own[b] > 0] if has_w else list(chain)
    cs = cs or list(chain)
    if len(cs) <= 3:
        for sl, b in zip(('Spine', 'Chest', 'UpperChest'), cs):
            out[sl] = b
    else:
        mid = max(cs[1:-1], key=lambda b: own[b])
        out.update({'Spine': cs[0], 'Chest': mid, 'UpperChest': cs[-1]})
    npath = path[ti + 1:ti + 5]
    if npath:
        cut = next((q for q, b in enumerate(npath) if len([c for c in kids[b] if sig[c]]) >= 2), len(npath) - 1)
        cand_h = npath[:min(cut + 1, 3)]                 # the neck chain ends where hair / eyes / jaw branch off
        if has_w:
            head = max(cand_h, key=lambda b: (own[b], cand_h.index(b)))
        else:
            head = cand_h[-1]
        out['Head'] = head
        if head != npath[0]:
            out['Neck'] = npath[0]

    # ---------------------------------------------------------------- arms
    def trim_tail(ch):
        ch = list(ch)
        while has_w and len(ch) > 1 and own[ch[-1]] <= 0:
            ch.pop()
        return ch

    def deeper_idx(lst):
        k = len(lst) - 1
        return k

    def arm(a0):
        p = heavy_path(a0, lambda c: S[c])
        hand = None
        for q in p:
            if dist(q, a0) < 0.12 * H and q != p[-1]:
                continue
            if len([c for c in kids[q] if sig[c] and any(sig[x] for x in kids[c])]) >= 3:
                hand = q
                break
        if hand is None:
            hand = trim_tail(p)[-1]
            notes.append('arm: no finger fan found, "%d" taken as the hand' % hand)
        ih = p.index(hand)
        cl = p[:ih]
        best_ = None
        for i in range(len(cl)):
            for j in range(i + 1, len(cl)):
                L1, L2 = dist(cl[i], cl[j]), dist(cl[j], hand)
                if L1 < 0.06 * H or L2 < 0.06 * H:
                    continue
                sc = abs(math.log(L1 / L2)) + pen_w(cl[i]) + pen_w(cl[j]) - 0.15 * (L1 + L2) / (0.45 * H)
                if best_ is None or sc < best_[0]:
                    best_ = (sc, i, j)
        if best_ is None:
            return None
        _, i, j = best_
        eps = 1e-3 * H

        def deeper(k):                                  # same place as the next bones of the chain: take the last one
            while k + 1 < len(cl) and dist(cl[k], cl[k + 1]) < eps and not (has_w and own[cl[k + 1]] <= 0 < own[cl[k]]):
                k += 1
            return k
        i, j = deeper(i), deeper(j)
        res = {'UpperArm': cl[i], 'LowerArm': cl[j], 'Hand': hand}
        pre = [b for b in cl[:i] if dist(b, cl[i]) >= eps]
        if pre:
            w_ = [b for b in pre if own[b] > 0] if has_w else []
            res['Shoulder'] = max(w_, key=lambda b: own[b]) if w_ else pre[deeper_idx(pre)]
        return res

    def fingers(hand):
        r = [c for c in kids[hand] if sig[c]]
        deep = [c for c in r if any(sig[x] for x in kids[c])]
        r = deep if len(deep) >= 3 else r
        if len(r) < 2:
            return {}
        thumb = min(r, key=lambda c: dist(c, hand))
        rest = sorted([c for c in r if c != thumb], key=lambda c: dist(c, thumb))

        def fchain(c):
            ch = trim_tail(heavy_path(c, lambda x: S[x]))
            k = len(ch)
            if k >= 4:
                if has_w:
                    ch = ch[-3:]
                else:
                    seg = [dist(ch[a], ch[a + 1]) for a in range(k - 1)]
                    ch = ch[-3:] if seg[0] > 2.0 * np.mean(seg[1:]) else ch[:3]
            return ch[:3]
        res = {}
        tc = fchain(thumb)
        for nm, b in zip(['Metacarpal', 'Proximal', 'Distal'] if len(tc) == 3 else ['Proximal', 'Distal'], tc):
            res['Thumb' + nm] = b
        for fname, c in zip(('Index', 'Middle', 'Ring', 'Little'), rest):
            fc = fchain(c)
            for nm, b in zip(['Proximal', 'Intermediate', 'Distal'], fc):
                res[fname + nm] = b
        if len(r) != 5:
            notes.append('hand %d has %d finger branches (not 5): the order thumb, index, middle, ring, little is a guess' % (hand, len(r)))
        return res

    arms = {}
    for tag, a0 in (('+', armp), ('-', armm)):
        d = arm(a0)
        if d is None:
            notes.append('arm on the %sX side: no usable chain' % tag)
            continue
        d.update(fingers(d['Hand']))
        arms[tag] = d

    # ---------------------------------------------------------------- legs
    def leg(l0):
        p = [l0]
        while len(p) <= n:
            cs_ = [c for c in kids[p[-1]] if sig[c]]
            if not cs_:
                break
            low = [c for c in cs_ if ymin[c] <= ymin[p[-1]] + 0.02 * H] or cs_
            p.append(max(low, key=lambda c: S[c]))
        p = trim_tail(p)
        if not has_w and len(p) >= 5 and dist(p[-1], p[-2]) < 0.5 * dist(p[-2], p[-3]):
            p = p[:-1]                                   # no weights: a short last bone after the toes is an end site
        m_ = len(p) - 1
        best_ = None
        for u in range(0, min(3, len(p))):
            for k in range(u + 1, len(p)):
                for a in range(k + 1, len(p)):
                    if not (pos[p[u], 1] > pos[p[k], 1] > pos[p[a], 1]):
                        continue
                    L1, L2 = dist(p[u], p[k]), dist(p[k], p[a])
                    if L1 < 0.1 * H or L2 < 0.1 * H:
                        continue
                    r = m_ - a
                    sc = (abs(math.log(L1 / L2)) + pen_w(p[u]) + pen_w(p[k]) + pen_w(p[a])
                          + (0.3 if r == 0 else 0.0 if r == 1 else 0.35 + 0.3 * (r - 2) if r >= 2 else 0))
                    if pos[p[a], 1] - floor > 0.22 * H:
                        sc += 1.0
                    if best_ is None or sc < best_[0]:
                        best_ = (sc, u, k, a)
        if best_ is None:
            return None
        _, u, k, a = best_
        res = {'UpperLeg': p[u], 'LowerLeg': p[k], 'Foot': p[a]}
        if a + 1 < len(p):
            res['Toes'] = p[a + 1]
        return res
    legs = {}
    for tag, l0 in (('+', legp), ('-', legm)):
        d = leg(l0)
        if d is None:
            notes.append('leg on the %sX side: no usable chain' % tag)
            continue
        legs[tag] = d

    # ---------------------------------------------------------------- which side is left (from where the toes point)
    fz = 0.0
    for d in legs.values():
        if 'Toes' in d:
            v = pos[d['Toes']] - pos[d['Foot']]
            if np.hypot(v[0], v[2]) > 0.02 * H:
                fz += v[2]
    if abs(fz) > 1e-9:
        left_plus = (fz > 0) if handed == 'right' else (fz < 0)
    else:
        left_plus = True
        notes.append('facing direction unknown (no toe bones): the +X side is taken as the left')
    side = {'+': 'Left' if left_plus else 'Right', '-': 'Right' if left_plus else 'Left'}
    for tag in ('+', '-'):
        for src in (arms, legs):
            for k, b in src.get(tag, {}).items():
                out[side[tag] + k] = b
    return out, notes

# ============================================================================
# choosing between the name-based and the hierarchy-based result
# ============================================================================
_FINGERS = (('Thumb', ('Metacarpal', 'Proximal', 'Distal')), ('Index', ('Proximal', 'Intermediate', 'Distal')),
            ('Middle', ('Proximal', 'Intermediate', 'Distal')), ('Ring', ('Proximal', 'Intermediate', 'Distal')),
            ('Little', ('Proximal', 'Intermediate', 'Distal')))
_CHAINS = [('Root', 'Hips', 'Spine', 'Chest', 'UpperChest', 'Neck', 'Head')]      # each bone must be below the previous one
_ANCHOR = {'Root': 'Hips', 'Head': 'Hips', 'LeftEye': 'Head', 'RightEye': 'Head', 'Jaw': 'Head'}    # slot -> slot that must agree
for _k in ('Spine', 'Chest', 'UpperChest', 'Neck'):
    _ANCHOR[_k] = 'Head'
for _s in ('Left', 'Right'):
    _CHAINS += [(_s + 'Shoulder', _s + 'UpperArm', _s + 'LowerArm', _s + 'Hand'),
                (_s + 'UpperLeg', _s + 'LowerLeg', _s + 'Foot', _s + 'Toes'), ('Hips', _s + 'UpperLeg')]
    _ANCHOR.update({_s + 'Shoulder': _s + 'UpperArm', _s + 'LowerArm': _s + 'UpperArm', _s + 'Hand': _s + 'LowerArm',
                    _s + 'LowerLeg': _s + 'UpperLeg', _s + 'Foot': _s + 'LowerLeg', _s + 'Toes': _s + 'Foot'})
    for _f, _parts in _FINGERS:
        _CHAINS.append((_s + 'Hand',) + tuple(_s + _f + p for p in _parts))
        for _p in _parts:
            _ANCHOR[_s + _f + _p] = _s + 'Hand'


def map_problems(sb, par, pos=None):
    """what is wrong with a {slot: bone} map. -> [(set of slots involved, text)]; empty = a usable humanoid"""
    out = []
    seen = {}
    for s in SLOT_ORDER:
        b = sb.get(s)
        if b is None:
            continue
        if b in seen:
            out.append(({s, seen[b]}, '%s and %s are the same bone' % (seen[b], s)))
        else:
            seen[b] = s
    for ch in _CHAINS:
        prev = None
        for s in ch:
            b = sb.get(s)
            if b is None:
                continue
            if prev is not None and b != prev[1] and not _is_desc(par, b, prev[1]):
                out.append(({s, prev[0]}, '%s is not below %s in the hierarchy' % (s, prev[0])))
            prev = (s, b)
    for a, b in (('LeftUpperLeg', 'RightUpperLeg'), ('LeftUpperArm', 'RightUpperArm')):
        if a in sb and b in sb and sb[a] != sb[b] and (_is_desc(par, sb[a], sb[b]) or _is_desc(par, sb[b], sb[a])):
            out.append(({a, b}, '%s and %s are on top of each other (they must be two separate branches)' % (a, b)))
    if pos is not None:
        def xy(s):
            return pos[sb[s]] if s in sb else None
        if 'Hips' in sb and 'Head' in sb and not xy('Head')[1] > xy('Hips')[1]:
            out.append(({'Hips', 'Head'}, 'Head is not above Hips'))
        for s in ('LeftFoot', 'RightFoot'):
            if 'Hips' in sb and s in sb and not xy(s)[1] < xy('Hips')[1]:
                out.append(({'Hips', s}, '%s is not below Hips' % s))
        legs = [xy(s) for s in ('LeftUpperLeg', 'RightUpperLeg') if s in sb]
        if len(legs) == 2:
            xm = (legs[0][0] + legs[1][0]) / 2
            side = {}
            for part in ('UpperLeg', 'UpperArm', 'Foot', 'Hand'):
                for lr in ('Left', 'Right'):
                    p = xy(lr + part)
                    if p is not None and abs(p[0] - xm) > 1e-6:
                        side[lr + part] = p[0] > xm
            for part in ('UpperArm', 'Foot', 'Hand'):
                if side.get('Left' + part) is not None and side.get('LeftUpperLeg') is not None \
                        and side['Left' + part] != side['LeftUpperLeg']:
                    out.append(({'Left' + part, 'LeftUpperLeg'}, 'Left%s is on the other side of the body than LeftUpperLeg' % part))
                if side.get('Right' + part) is not None and side.get('RightUpperLeg') is not None \
                        and side['Right' + part] != side['RightUpperLeg']:
                    out.append(({'Right' + part, 'RightUpperLeg'}, 'Right%s is on the other side of the body than RightUpperLeg' % part))
            if side.get('LeftUpperLeg') is not None and side.get('LeftUpperLeg') == side.get('RightUpperLeg'):
                out.append(({'LeftUpperLeg', 'RightUpperLeg'}, 'both upper legs are on the same side of the body'))
    return out


def merge_detection(nm, st, par, pos, bnames, mode='auto', locked=()):
    """nm = result from the bone names, st = result from the hierarchy (both {slot: bone index}).
    mode: 'names' / 'structure' / 'auto'. auto: the names win when they give a complete and consistent humanoid (so nothing changes
    for a model that already worked), otherwise the hierarchy wins; whatever the winner lacks (fingers, toes, ...) is filled in
    from the other one when it fits. locked = slots set by hand (--map-file), never changed.
    -> final map, source ('names' / 'structure'), report lines"""
    locked = set(locked)
    rep = []

    def problems(m):
        pr = [t for sl, t in map_problems(m, par, pos) if not (sl & locked)]
        return pr + ['required slot missing: ' + s for s in REQUIRED_SLOTS if s not in m and s not in locked]

    pn, ps = problems(nm), problems(st)
    if mode == 'names':
        base, src = dict(nm), 'names'
    elif mode == 'structure':
        base, src = dict(st), 'structure'
    elif not pn:
        base, src = dict(nm), 'names'
    elif not ps:
        base, src = dict(st), 'structure'
    else:
        base, src = (dict(nm), 'names') if len(pn) <= len(ps) else (dict(st), 'structure')
    if mode == 'auto':
        if src == 'names' and not pn:
            rep.append('names: complete and consistent humanoid')
        elif src == 'structure':
            rep.append('names are not usable (%s%s): the bone hierarchy decides' % ('; '.join(pn[:3]), ' ...' if len(pn) > 3 else ''))
        else:
            rep.append('warning: neither the names nor the hierarchy give a clean humanoid (names: %s | hierarchy: %s)' % (
                '; '.join(pn[:2]) or 'ok', '; '.join(ps[:2]) or 'ok'))
    for s in locked:
        if s in nm:
            base[s] = nm[s]
        else:
            base.pop(s, None)
    held = {base[s] for s in locked if s in base}
    for s in [s for s, b in base.items() if s not in locked and b in held]:
        del base[s]
    if mode == 'auto':
        other = st if src == 'names' else nm
        used = set(base.values())
        before = {t for _, t in map_problems(base, par, pos)}
        filled = []
        for s in SLOT_ORDER:
            if s in base or s in locked or s not in other or other[s] in used:
                continue
            a = _ANCHOR.get(s)
            if a is not None and (a not in base or a not in other or base[a] != other[a]):
                continue
            base[s] = other[s]
            if {t for _, t in map_problems(base, par, pos)} - before:
                del base[s]
                continue
            used.add(other[s])
            filled.append(s)
        if filled:
            fing = [s for s in filled if any(f in s for f, _ in _FINGERS)]
            rest = [s for s in filled if s not in fing]
            rep.append('also taken from the %s: %s' % ('hierarchy' if src == 'names' else 'names',
                                                         ', '.join(rest + (['%d finger slots' % len(fing)] if fing else []))))
        if src == 'names' and not ps:
            diff = [s for s in SLOT_ORDER if s in nm and s in st and nm[s] != st[s] and s not in locked]
            if diff:
                rep.append('note: the hierarchy would pick other bones for %d slots (names kept): %s' % (
                    len(diff), ', '.join('%s %s/%s' % (s, bnames[nm[s]], bnames[st[s]]) for s in diff[:4]) + (' ...' if len(diff) > 4 else '')))
    return base, src, rep


def detect_by_names(bones, wcount, ov=None):
    """the name-based pipeline: slot names, Hips/Root from the legs, spine chain. -> {slot: bone}, dslots"""
    ov = ov or {}
    slot_bone, dslots = detect_slots(bones, wcount, ov)
    hips, root = find_hips_root(bones, slot_bone)
    if hips is not None and 'Hips' not in ov:
        slot_bone['Hips'] = hips
    if root is not None and 'Root' not in ov:
        slot_bone['Root'] = root
    if not ({'Spine', 'Chest', 'UpperChest'} & set(ov)):
        refine_spine(bones, slot_bone, hips, wcount)
    return slot_bone, dslots


def detect_all(bones, wcount, pos, handed, mode='auto', ov=None):
    """names + hierarchy. bones: [{'name','name_e','parent'}]; pos: (N,3) rest positions or None. -> {slot: bone}, dslots, source, report"""
    ov = ov or {}
    if mode not in ('auto', 'names', 'structure'):
        raise ValueError('detect must be auto, names or structure')
    nm, dslots = detect_by_names(bones, wcount, ov)
    if mode == 'names':
        return nm, dslots, 'names', ['detection from bone names only']
    par = [b['parent'] for b in bones]
    rep, st = [], {}
    if pos is None:
        rep.append('no bone positions: the hierarchy cannot be used')
    else:
        try:
            st, notes = detect_structural(par, pos, wcount, handed)
            rep += ['hierarchy: ' + x for x in notes]
        except Exception as e:                       # never let the optional detector stop a conversion
            st = {}
            rep.append('hierarchy detection failed (%s)' % e)
    bn = [(b.get('name') or b.get('name_e') or 'bone%d' % i) for i, b in enumerate(bones)]
    sb, src, r2 = merge_detection(nm, st, par, pos, bn, mode, ov)
    dslots = {s for s in dslots if s in sb and sb[s] == nm.get(s)}      # a D bone stays a D bone only where the names' pick was kept
    return sb, dslots, src, r2 + rep


def topo_order(par):
    n = len(par)
    kids = [[] for _ in range(n)]
    roots = []
    for i, p in enumerate(par):
        (kids[p] if p >= 0 else roots).append(i)
    order, stack = [], list(reversed(roots))
    while stack:
        k = stack.pop()
        order.append(k)
        stack.extend(reversed(kids[k]))
    if len(order) != n:
        raise ValueError('the bone hierarchy has a loop')
    return order, kids


# ============================================================================
# names
# ============================================================================
def load_profile(path=None):
    path = path or os.path.join(SCRIPT_DIR, 'names_profile.json')
    try:
        return json.load(open(path, encoding='utf-8'))
    except Exception:
        return {'humanoid': {}, 'd_bones': {}, 'toe_ex': {}}


def profile_name(prof, slot, is_d=False, is_ex=False):
    if is_d and slot in prof.get('d_bones', {}):
        return prof['d_bones'][slot]
    if is_ex and slot in prof.get('toe_ex', {}):
        return prof['toe_ex'][slot]
    return prof.get('humanoid', {}).get(slot)


def profile_all_names(prof, slot):
    out = []
    for k in ('humanoid', 'd_bones', 'toe_ex'):
        v = prof.get(k, {}).get(slot)
        if v:
            out.append(v)
    return out


def is_ex_bone(b):
    for nm in (b.get('name'), b.get('name_e')):
        if nm and squash(split_side(nm)[1]) in ('足先ex', 'legtipex'):
            return True
    return False


def sanitize(s):
    s = re.sub(r'[.:/@"%\\]', '_', s or '').strip()
    return s or 'bone'


def assign_names(bones, K, slot_bone, dslots, prof, names_in):
    """-> final names (aligned with K), keys for the names file, how each name was chosen"""
    base = [(b['name'] or b['name_e'] or 'bone%d' % i) for i, b in enumerate(bones)]
    cnt = Counter(base)
    key_of = {o: (base[o] if cnt[base[o]] == 1 else '%s#%d' % (base[o], o)) for o in K}
    inv = {i: s for s, i in slot_bone.items()}
    cands, how = {}, {}
    for o in K:
        k = key_of[o]
        if names_in.get(k):
            cands[o], how[o] = [names_in[k]], 0
        elif o in inv:
            s = inv[o]
            cands[o] = [profile_name(prof, s, s in dslots, is_ex_bone(bones[o])) or s]
            how[o] = 1
        else:
            e = (bones[o]['name_e'] or '').strip()
            c = []
            if e and not re.match(r'^VERTEX_\d+$', e):
                c.append(e)
            c += [base[o], '%s_%d' % (base[o], o)]
            cands[o], how[o] = c, 2
    used, out = set(), {}
    for grp in (0, 1, 2):
        for o in K:
            if how[o] != grp:
                continue
            pick = None
            for c in cands[o]:
                s = sanitize(c)
                if s not in used:
                    pick = s
                    break
            if pick is None:
                pick = safe_name(cands[o][0], used)
            used.add(pick)
            out[o] = pick
    return [out[o] for o in K], [key_of[o] for o in K], [how[o] for o in K]


# ============================================================================
# the conversion: leg pivots, T-pose, weights (no bone is merged or moved in the hierarchy)
# ============================================================================
def estimate_leg_pivots(V0, ni, w, P0, sl, scale, opt, log):
    """knee / ankle collapsed onto the hip (mmd_tools export): put them back from the weight zones. -> list of notes"""
    notes = []
    floor = float(V0[:, 1].min())

    def vw(b):
        return (w * (ni == b)).sum(1)

    for side in ('Left', 'Right'):
        ks = [side + x for x in ('UpperLeg', 'LowerLeg', 'Foot')]
        if not all(k in sl for k in ks):
            continue
        iu, ik, ia = (sl[k] for k in ks)
        it = sl.get(side + 'Toes')
        hip, kn, an = P0[iu].copy(), P0[ik].copy(), P0[ia].copy()
        H = hip[1] - floor
        if H <= 1e-6:
            continue
        collapsed = (hip[1] - kn[1] < 0.15 * H) or (kn[1] - an[1] < 0.10 * H)
        mh, ah = opt.get('knee_h'), opt.get('ankle_h')
        if not collapsed and mh is None and ah is None:
            continue
        sgn = 1.0 if hip[0] >= 0 else -1.0
        sel = V0[:, 0] * sgn > 0
        wU, wK, wA = vw(iu), vw(ik), vw(ia)
        if it is not None:
            wA = wA + vw(it)

        def boundary(wa, wb):
            for th in (0.25, 0.05):             # vertices that are really shared between the two bones
                t = np.where(sel, np.minimum(wa, wb), 0.0)
                t = np.where(t > th, t, 0.0)
                if (t > 0).sum() >= 10:
                    return float(np.average(V0[:, 1], weights=t))
            ya, yb = V0[sel & (wa > 0.5), 1], V0[sel & (wb > 0.5), 1]
            if len(ya) < 10 or len(yb) < 10:
                return None
            return float((np.percentile(ya, 2) + np.percentile(yb, 98)) / 2)

        yk = floor + mh / scale if mh is not None else boundary(wU, wK)
        ya = floor + ah / scale if ah is not None else boundary(wK, wA)
        if yk is None or ya is None or not (hip[1] > yk > ya > floor):
            notes.append('%s leg: could not estimate knee/ankle from the weights (knee %s, ankle %s) - set the heights by hand'
                         % (side, yk, ya))
            continue

        def centre(y0):
            s = sel & ((wU + wK + wA) > 0.5) & (np.abs(V0[:, 1] - y0) < 0.06 * H)
            if s.sum() < 8:
                return hip[0], hip[2]
            return float(V0[s, 0].mean()), float(V0[s, 2].mean())

        kx, kz = centre(yk)
        ax, az = centre(ya)
        P0[ik] = (kx, yk, kz)
        P0[ia] = (ax, ya, az)
        notes.append('%s leg pivots %s: knee y %.2f -> %.2f (%.3f m), ankle y %.2f -> %.2f (%.3f m)' % (
            side, 'fixed' if collapsed else 'set', kn[1], yk, (yk - floor) * scale, an[1], ya, (ya - floor) * scale))
    return notes


def convert(m, opt, log, names_in, prof):
    bones = m['bones']
    nb = len(bones)
    bi = m['bi'].astype(np.int64)
    bw = m['bw'].astype(np.float64)
    ok = (bi >= 0) & (bi < nb) & (bw > 0)
    wcount = np.bincount(bi[ok], minlength=nb)
    ov = opt.get('map') or {}
    warns, info = [], []
    pos_all = np.array([b['pos'] for b in bones], np.float64).reshape(nb, 3)
    slot_bone, dslots, det_src, det_rep = detect_all(bones, wcount, pos_all, 'left', opt.get('detect', 'auto'), ov)
    info.append('slot detection: %s' % det_src)
    info += ['  ' + x for x in det_rep]

    # ---- mmd_tools helper bones
    protected = set(slot_bone.values())
    rem = set()
    if opt.get('drop_helpers', True):
        for i, b in enumerate(bones):
            if HELPER_RE.match(b['name'] or '') or HELPER_RE.match(b['name_e'] or ''):
                if wcount[i] == 0 and i not in protected:
                    rem.add(i)
                else:
                    warns.append('helper bone "%s" has weights / is a humanoid slot: kept' % b['name'])
    K = [i for i in range(nb) if i not in rem]
    newidx = {o: n for n, o in enumerate(K)}
    par = []
    for o in K:
        p, g = bones[o]['parent'], 0
        while p >= 0 and p in rem and g < nb:
            p = bones[p]['parent']
            g += 1
        par.append(newidx.get(p, -1) if p >= 0 else -1)
    nB = len(K)
    order, kids = topo_order(par)
    P0 = np.array([bones[o]['pos'] for o in K], np.float64)
    sl = {s: newidx[i] for s, i in slot_bone.items() if i in newidx}

    # ---- weights, old indices -> new indices (nothing is merged)
    to_new = np.full(nb, -1, np.int64)
    for o, n in newidx.items():
        to_new[o] = n
    ni = np.where(ok, to_new[np.clip(bi, 0, nb - 1)], -1)
    w = np.where(ok & (ni >= 0), bw, 0.0)
    ni = np.where(w > 0, ni, 0)
    srt = np.argsort(ni, axis=1, kind='stable')
    ni = np.take_along_axis(ni, srt, 1)
    w = np.take_along_axis(w, srt, 1)
    for k in range(1, 4):                       # the same bone twice in one vertex -> add up
        same = (ni[:, k] == ni[:, k - 1]) & (w[:, k] > 0) & (w[:, k - 1] > 0)
        w[:, k] = np.where(same, w[:, k] + w[:, k - 1], w[:, k])
        w[:, k - 1] = np.where(same, 0.0, w[:, k - 1])
    tot = w.sum(1)
    orphans = int((tot <= 1e-9).sum())
    if orphans:
        warns.append('%d vertices had no valid bone weight: attached to Hips' % orphans)
        w[tot <= 1e-9, 0] = 1.0
        ni[tot <= 1e-9, 0] = sl.get('Hips', 0)
        tot = w.sum(1)
    w = w / tot[:, None]
    srt = np.argsort(-w, axis=1, kind='stable')
    ni = np.take_along_axis(ni, srt, 1)
    w = np.take_along_axis(w, srt, 1)
    ni = np.where(w > 0, ni, 0)

    V0 = m['pos'].astype(np.float64)
    N0 = m['nrm'].astype(np.float64)
    if opt.get('height'):
        scale = opt['height'] / float(V0[:, 1].max() - V0[:, 1].min())
    else:
        scale = float(opt.get('scale', 0.08))

    # ---- knee / ankle pivots
    pivot_notes = []
    if opt.get('fix_pivots', True):
        pivot_notes = estimate_leg_pivots(V0, ni, w, P0, sl, scale, opt, log)
        info += pivot_notes

    # ---- T-pose (world rotation of a few bones; the rest of the subtree follows)
    D = np.tile(np.eye(3), (nB, 1, 1))
    spec = {}

    def seg(a, b_):
        v = P0[sl[b_]] - P0[sl[a]]
        n = np.linalg.norm(v)
        return v / n if n > 1e-9 else None

    legs_done = False
    if opt.get('tpose', True):
        ang = math.radians(float(opt.get('arm_angle', 0.0)))
        for side in ('Left', 'Right'):
            ua, la, ha = side + 'UpperArm', side + 'LowerArm', side + 'Hand'
            if not all(k in sl for k in (ua, la, ha)):
                continue
            sgn = 1.0 if P0[sl[ha]][0] >= P0[sl[ua]][0] else -1.0
            tgt = np.array([sgn * math.cos(ang), -math.sin(ang), 0.0])
            d1, d2 = seg(ua, la), seg(la, ha)
            if d1 is None or d2 is None:
                warns.append('%s arm: zero-length segment, arm not rotated' % side)
                continue
            before = math.degrees(math.asin(max(-1, min(1, -d1[1]))))
            spec[sl[ua]] = arc(d1, tgt)
            spec[sl[la]] = arc(d2, tgt)
            fingers = [sl[k] for k in (side + 'IndexProximal', side + 'MiddleProximal', side + 'RingProximal',
                                       side + 'LittleProximal') if k in sl]
            hv = (np.mean([P0[f] for f in fingers], 0) - P0[sl[ha]]) if fingers else d2
            if np.linalg.norm(hv) < 1e-9:
                hv = d2
            spec[sl[ha]] = arc(hv, tgt)
            info.append('%s arm: %.1f deg below horizontal -> %.1f deg' % (side, before, math.degrees(ang)))
    if opt.get('legs', False):
        for side in ('Left', 'Right'):
            ul, ll, ft = side + 'UpperLeg', side + 'LowerLeg', side + 'Foot'
            if not all(k in sl for k in (ul, ll, ft)):
                continue
            down = np.array([0, -1.0, 0])
            d1, d2 = seg(ul, ll), seg(ll, ft)
            if d1 is None or d2 is None:
                warns.append('%s leg: knee/ankle sit on the hip (zero-length segment): enable "fix leg pivots" first' % side)
                continue
            dev = max(math.degrees(math.acos(max(-1, min(1, d1 @ down)))), math.degrees(math.acos(max(-1, min(1, d2 @ down)))))
            spec[sl[ul]] = arc(d1, down)
            spec[sl[ll]] = arc(d2, down)
            spec[sl[ft]] = np.eye(3)
            legs_done = True
            info.append('%s leg straightened (was %.1f deg off vertical)' % (side, dev))
    P1 = P0.copy()
    for k in order:
        p = par[k]
        if p < 0:
            D[k] = spec.get(k, np.eye(3))
        else:
            P1[k] = P1[p] + D[p] @ (P0[k] - P0[p])
            D[k] = spec.get(k, D[p])

    # ---- re-skin (linear blend skinning), only the bones that moved change anything
    t = P1 - np.einsum('kij,kj->ki', D, P0)
    V = np.zeros_like(V0)
    N = np.zeros_like(N0)
    for c in range(4):
        Dk = D[ni[:, c]]
        V += w[:, c:c + 1] * (np.einsum('nij,nj->ni', Dk, V0) + t[ni[:, c]])
        N += w[:, c:c + 1] * np.einsum('nij,nj->ni', Dk, N0)
    ln = np.linalg.norm(N, axis=1, keepdims=True)
    N = np.where(ln > 1e-9, N / np.maximum(ln, 1e-9), N0)
    bad = np.linalg.norm(N, axis=1) < 0.5            # zero-length normals in the pmx: rebuild them from the faces
    if bad.any():
        f = m['faces']
        fn = np.cross(V[f[:, 1]] - V[f[:, 0]], V[f[:, 2]] - V[f[:, 0]])
        acc = np.zeros_like(V)
        for k in range(3):
            np.add.at(acc, f[:, k], fn)
        al = np.linalg.norm(acc, axis=1, keepdims=True)
        acc = acc / np.maximum(al, 1e-12)
        good = ~bad & (al[:, 0] > 1e-12)
        sgn = 1.0 if float((acc[good] * N[good]).sum()) >= 0 else -1.0
        fix = bad & (al[:, 0] > 1e-12)
        N[fix] = sgn * acc[fix]
        N[bad & ~fix] = (0.0, 1.0, 0.0)
        warns.append('%d vertices had a zero-length normal in the pmx: rebuilt from the faces' % int(bad.sum()))
    if legs_done:
        feet = [sl[k] for k in ('LeftFoot', 'RightFoot') if k in sl]
        dy = float(np.mean(P0[feet, 1]) - np.mean(P1[feet, 1]))
        if abs(dy) > 1e-6:
            P1[:, 1] += dy
            V[:, 1] += dy
            info.append('model moved %.3f MMD units vertically to keep the feet on the ground' % dy)

    names, keys, how = assign_names(bones, K, slot_bone, dslots, prof, names_in)
    vcount = np.bincount(ni[w > 1e-7], minlength=nB)
    return dict(K=K, par=np.array(par), kids=kids, order=order, P0=P0, P1=P1, V=V, N=N, ni=ni, nw=w, sl=sl,
                dslots=dslots, removed=[bones[i]['name'] for i in sorted(rem)], info=info, warns=warns,
                names=names, keys=keys, how=how, pmx_names=[bones[o]['name'] for o in K], vcount=vcount,
                scale=scale, pivot_notes=pivot_notes, orig_index=K)


def write_glb(path, m, res, opt, log, srcdir):
    s = res['scale']
    log('  scale: %.5f (1 MMD unit = %.1f cm)' % (s, s * 100))
    conv = np.array([s, s, -s])

    def cvt(a):
        return (np.asarray(a, np.float64) * conv).astype(np.float32)

    V = res['V']
    Vg = cvt(V)
    Ng = (res['N'] * np.array([1, 1, -1])).astype(np.float32)
    uv = m['uv'].astype(np.float32)
    names = res['names']
    Pg = cvt(res['P1'])
    par = res['par']
    nB = len(names)
    faces = m['faces']
    n_s = min(len(faces), 30000)
    f = faces[:n_s]
    pa, pb, pc = (m['pos'][f[:, k]].astype(np.float64) * conv for k in range(3))
    fn = np.cross(pb - pa, pc - pa)
    vn = (m['nrm'][f[:, 0]] + m['nrm'][f[:, 1]] + m['nrm'][f[:, 2]]).astype(np.float64) * np.array([1, 1, -1])
    flip = float((np.einsum('ij,ij->i', fn, vn) < 0).mean()) > 0.5
    log('  triangle winding: %s' % ('flipped' if flip else 'kept'))
    if flip:
        faces = faces[:, [0, 2, 1]]

    g = Glb()
    images, textures, tex_of, tex_alpha = [], [], {}, {}
    missing = 0
    for ti, tp in enumerate(m['textures']):
        fp = find_file(srcdir, tp)
        if fp is None:
            missing += 1
            continue
        r = load_texture(fp)
        if r is None:
            log('  warning: cannot read texture %s' % tp)
            continue
        data, mime, kind = r
        images.append({'bufferView': g.view(data), 'mimeType': mime,
                       'name': os.path.splitext(os.path.basename(tp.replace('\\', '/')))[0]})
        textures.append({'source': len(images) - 1, 'sampler': 0})
        tex_of[ti] = len(textures) - 1
        tex_alpha[ti] = kind
    if missing:
        log('  note: %d of %d texture files were not found next to the pmx (materials get plain colour)' % (missing, len(m['textures'])))
    gm = []
    for mt in m['materials']:
        dif = list(mt['diffuse'])
        mat = {'name': mt['name'] or mt['name_e'] or 'material',
               'pbrMetallicRoughness': {'baseColorFactor': [max(0, min(1, float(x))) for x in dif],
                                        'metallicFactor': 0.0, 'roughnessFactor': 1.0},
               'doubleSided': bool(int(mt['flag']) & 1)}
        ti = mt['tex']
        if ti in tex_of:
            mat['pbrMetallicRoughness']['baseColorTexture'] = {'index': tex_of[ti]}
        if dif[3] < 0.99:
            mat['alphaMode'] = 'BLEND'
        elif ti in tex_alpha and tex_alpha[ti] != 'none':
            if tex_alpha[ti] == 'blend' or opt.get('blend_alpha'):
                mat['alphaMode'] = 'BLEND'
            else:
                mat['alphaMode'] = 'MASK'
                mat['alphaCutoff'] = 0.5
        gm.append(mat)
    fm = flatten_vertex_morphs(m) if opt.get('morphs', True) else {}
    mnames, used = [], set()
    morph_ids = sorted(fm)
    for i in morph_ids:
        mnames.append(safe_name(m['morphs'][i]['name'] or m['morphs'][i]['name_e'] or 'morph%d' % i, used))
    sp_idx, sp_val, sp_accs = bytearray(), bytearray(), []

    prims = []
    start = 0
    nv = len(Vg)
    ni, nw = res['ni'], res['nw']
    for mi, mt in enumerate(m['materials']):
        cnt = mt['nidx'] // 3
        tri = faces[start:start + cnt]
        start += cnt
        if cnt == 0:
            continue
        uniq = np.unique(tri)
        lut = np.full(nv, -1, np.int64)
        lut[uniq] = np.arange(len(uniq))
        ltri = lut[tri]
        at = {}
        at['POSITION'] = g.acc(Vg[uniq], 5126, 'VEC3', 34962, True)
        at['NORMAL'] = g.acc(Ng[uniq], 5126, 'VEC3', 34962)
        at['TEXCOORD_0'] = g.acc(uv[uniq], 5126, 'VEC2', 34962)
        at['JOINTS_0'] = g.acc(ni[uniq].astype(np.uint16), 5123, 'VEC4', 34962)
        at['WEIGHTS_0'] = g.acc(nw[uniq].astype(np.float32), 5126, 'VEC4', 34962)
        if len(uniq) < 65535:
            ia = g.acc(ltri.astype(np.uint16).reshape(-1), 5123, 'SCALAR', 34963)
        else:
            ia = g.acc(ltri.astype(np.uint32).reshape(-1), 5125, 'SCALAR', 34963)
        prim = {'attributes': at, 'indices': ia, 'material': mi, 'mode': 4}
        if morph_ids:
            targets = []
            for i in morph_ids:
                vs, dl = fm[i]
                loc = lut[vs]
                sel = loc >= 0
                li, dd = loc[sel], dl[sel]
                if len(li) == 0:
                    li, dd = np.array([0]), np.zeros((1, 3))
                o = np.argsort(li)
                li, dd = li[o], cvt(dd[o])
                d32 = dd.astype(np.float32)
                full = len(li) >= len(uniq)          # every element overridden -> the zero base values do not count
                mn = d32.min(axis=0).astype(np.float64)
                mx = d32.max(axis=0).astype(np.float64)
                if not full:
                    mn, mx = np.minimum(mn, 0.0), np.maximum(mx, 0.0)
                a = {'componentType': 5126, 'count': int(len(uniq)), 'type': 'VEC3',
                     'min': [float(x) for x in mn], 'max': [float(x) for x in mx],
                     'sparse': {'count': int(len(li)),
                                'indices': {'byteOffset': len(sp_idx), 'componentType': 5125},
                                'values': {'byteOffset': len(sp_val)}}}
                sp_idx += li.astype(np.uint32).tobytes()
                sp_val += dd.astype(np.float32).tobytes()
                g.accs.append(a)
                sp_accs.append(a)
                targets.append({'POSITION': len(g.accs) - 1})
            prim['targets'] = targets
        prims.append(prim)
    if sp_accs:
        iv, vv = g.view(bytes(sp_idx)), g.view(bytes(sp_val))
        for a in sp_accs:
            a['sparse']['indices']['bufferView'] = iv
            a['sparse']['values']['bufferView'] = vv
    # ---- skeleton: every bone, identity rotation, translation relative to its parent
    ibm = np.zeros((nB, 4, 4), np.float32)
    ibm[:] = np.eye(4, dtype=np.float32)
    ibm[:, :3, 3] = -Pg
    ibma = g.acc(np.ascontiguousarray(ibm.transpose(0, 2, 1)).reshape(nB, 16), 5126, 'MAT4')
    roots = [k + 1 for k in range(nB) if par[k] < 0]
    nodes = [{'name': 'Armature', 'children': roots}]
    kids = {k: [] for k in range(nB)}
    for k in range(nB):
        if par[k] >= 0:
            kids[int(par[k])].append(k + 1)
    for k in range(nB):
        t = Pg[k] - (Pg[par[k]] if par[k] >= 0 else 0)
        nd = {'name': names[k], 'translation': [float(x) for x in t]}
        if kids[k]:
            nd['children'] = kids[k]
        nodes.append(nd)
    mesh_name = safe_name(m['name'] or m['name_e'] or 'Body', set(names))
    nodes.append({'name': mesh_name, 'mesh': 0, 'skin': 0})
    mesh = {'name': mesh_name, 'primitives': prims}
    if morph_ids:
        mesh['extras'] = {'targetNames': mnames}
        mesh['weights'] = [0.0] * len(mnames)
    j = {'asset': {'version': '2.0', 'generator': 'pmx2godot %s' % VERSION},
         'scene': 0, 'scenes': [{'nodes': [0, nB + 1]}],
         'nodes': nodes, 'meshes': [mesh],
         'skins': [{'name': 'Armature', 'inverseBindMatrices': ibma, 'joints': list(range(1, nB + 1)),
                    'skeleton': roots[0] if len(roots) == 1 else 0}],
         'materials': gm, 'accessors': g.accs, 'bufferViews': g.views, 'buffers': [{'byteLength': 0}]}
    if images:
        j['images'] = images
        j['textures'] = textures
        j['samplers'] = [{'magFilter': 9729, 'minFilter': 9987, 'wrapS': 10497, 'wrapT': 10497}]
    while len(g.bin) % 4:
        g.bin.append(0)
    j['buffers'][0]['byteLength'] = len(g.bin)
    js = json.dumps(j, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    js += b' ' * ((4 - len(js) % 4) % 4)
    total = 12 + 8 + len(js) + 8 + len(g.bin)
    with open(path, 'wb') as f:
        f.write(struct.pack('<4sII', b'glTF', 2, total))
        f.write(struct.pack('<II', len(js), 0x4E4F534A) + js)
        f.write(struct.pack('<II', len(g.bin), 0x004E4942) + bytes(g.bin))
    log('  wrote %s (%.1f MB, %d bones, %d morph targets, %d materials)' % (os.path.basename(path), total / 1e6, nB,
                                                                          len(mnames), len(gm)))


# ============================================================================
# bonemap (.tres): write, read, update
# ============================================================================
def write_bonemap(path, slot_names):
    lines = ['[gd_resource type="BoneMap" load_steps=2 format=3]', '',
             '[sub_resource type="SkeletonProfileHumanoid" id="SkeletonProfileHumanoid_pmx2godot"]', '',
             '[resource]', 'profile = SubResource("SkeletonProfileHumanoid_pmx2godot")']
    for slot in SLOT_ORDER:
        lines.append('bone_map/%s = &"%s"' % (slot, slot_names.get(slot, '')))
    open(path, 'w', encoding='utf-8').write('\n'.join(lines) + '\n')


def read_bonemap(path):
    out = {}
    for line in open(path, encoding='utf-8'):
        mm = re.match(r'^bone_map/(\w+)\s*=\s*&"(.*)"\s*$', line.strip())
        if mm:
            out[mm.group(1)] = mm.group(2)
    return out


def update_bonemap(old, bone_names, detected, prof, prefer_detected=False):
    """keep entries whose bone still exists (also manual edits); re-detect the others.
    prefer_detected: the detected bone wins over a bone that merely carries the profile name (used when the names were not reliable).
    -> new map, report lines (+ added, ~ changed, - lost)"""
    names = set(bone_names)
    new, rep = {}, []
    for slot in SLOT_ORDER:
        o = old.get(slot, '')
        if o and o in names:
            new[slot] = o
            continue
        if prefer_detected:
            c = detected.get(slot, '') or next((n for n in profile_all_names(prof, slot) if n in names), None) or ''
        else:
            c = next((n for n in profile_all_names(prof, slot) if n in names), None) or detected.get(slot, '')
        new[slot] = c
        if c and not o:
            rep.append('+ %s: %s' % (slot, c))
        elif c and o:
            rep.append('~ %s: %s -> %s' % (slot, o, c))
        elif o and not c:
            rep.append('- %s: %s (bone no longer exists, slot left empty)' % (slot, o))
    used = {}                     # one bone must not sit in two slots: if a profile name clashes, trust the detected structure
    for s2 in SLOT_ORDER:
        if new.get(s2):
            used.setdefault(new[s2], []).append(s2)
    for b, ss in used.items():
        if len(ss) > 1:
            for s2 in ss:
                d = detected.get(s2, '')
                if d and d != b and old.get(s2) != b:
                    new[s2] = d
                    rep.append('~ %s: %s -> %s (%s was also used by another slot)' % (s2, b, d, b))
    return new, rep


# ============================================================================
# spring chains, tree, preview
# ============================================================================
def spring_chains(res, prefixes, pmx_names):
    """chains of bones whose PMX name or GLB name starts with a prefix -> list of dict(root, end, bones, branched)"""
    names, par, kids = res['names'], res['par'], res['kids']
    pref = [p.lower() for p in prefixes if p]

    def match(k):
        return any(pmx_names[k].lower().startswith(p) or names[k].lower().startswith(p) for p in pref)

    chains = []
    for k in res['order']:
        if not match(k) or (par[k] >= 0 and match(par[k])):
            continue
        # k is the root of a group: split into straight chains
        stack = [(k, [k])]
        group = []
        while stack:
            b, path = stack.pop()
            ch = [c for c in kids[b] if match(c)]
            if not ch:
                group.append(path)
            elif len(ch) == 1:
                stack.append((ch[0], path + [ch[0]]))
            else:
                group.append(path)           # the trunk ends where it branches
                for c in ch:
                    stack.append((c, [c]))
        branched = len(group) > 1
        for p in group:
            chains.append(dict(root=p[0], end=p[-1], bones=p, branched=branched))
    return chains


def spring_text(res, chains, stem):
    names = res['names']
    L = ['SpringBoneSimulator3D chains for %s' % stem, '(Godot: add a SpringBoneSimulator3D under the Skeleton3D, one setting per line,',
         ' root bone + end bone; one-bone chains need "Extend End Bone")', '']
    if not chains:
        L.append('no chain starts with the given prefixes (Hair_, 髪_ ...).')
    for n, c in enumerate(chains, 1):
        tag = 'OK' if len(c['bones']) > 1 and not c['branched'] else \
              ('1 bone: use Extend End Bone' if len(c['bones']) == 1 and not c['branched'] else 'branched: split into chains')
        L.append('[%d] %-16s root=%-16s end=%-16s %2d bone  %s' % (n, names[c['root']], names[c['root']], names[c['end']],
                                                                    len(c['bones']), tag))
    sl = res['sl']
    sug = [names[sl[s]] for s in ('Hips', 'Spine', 'Chest', 'UpperChest', 'Neck', 'Head', 'LeftShoulder', 'RightShoulder') if s in sl]
    L += ['', 'Collider suggestion (capsules on the body): ' + ', '.join(sug)]
    L += ['SpringBoneSimulator3D only supports straight chains from root to end (no branches).']
    return '\n'.join(L) + '\n'


def tree_text(res, stem, opt, chains, pmx_names):
    names, par, kids, sl, vc = res['names'], res['par'], res['kids'], res['sl'], res['vcount']
    inv = {i: s for s, i in sl.items()}
    chain_of = {}
    for n, c in enumerate(chains, 1):
        chain_of[c['root']] = n
    nB = len(names)
    # subtree sizes
    size = [1] * nB
    for k in reversed(res['order']):
        if par[k] >= 0:
            size[par[k]] += size[k]
    missing_req = [s for s in REQUIRED_SLOTS if s not in sl]
    optional = [s for s in SLOT_ORDER if s not in sl and s not in missing_req]
    warn = list(res['warns'])
    if missing_req:
        warn.append('REQUIRED humanoid slots not found: %s (fill them in the .tres or use --map-file)' % ', '.join(missing_req))
    for k in range(nB):
        if k in inv or par[k] < 0 or par[k] not in inv or size[k] <= 50:
            continue
        sub, st = [], list(kids[k])
        while st:
            j = st.pop()
            sub.append(j)
            st.extend(kids[j])
        if any(j in inv for j in sub):
            continue
        vs = [vc[j] for j in sub if vc[j] > 0]
        warn.append('"%s" carries %d bones below it (cloth/skirt; %d have weights, %s vertices per bone): branched / long, '
                    'not a good SpringBone candidate; clean it up in Blender if you want physics' % (
                        names[k], size[k] - 1, len(vs), ('%d-%d' % (min(vs), max(vs))) if vs else '0'))
    for c in chains:
        if c['branched']:
            warn.append('spring group at "%s" branches: split into %d straight chains' % (names[c['root']], 1))
    L = ['%s - bone tree' % stem, '=' * 60,
         'bones: %d (dropped: %s)' % (nB, ', '.join(res['removed']) or 'none'),
         'humanoid slots found: %d / 56' % len(sl),
         'legend: * humanoid slot | o extra bone (no weight) | + extra bone with weight | ~N spring chain N | [N v] vertices', '']
    if res['info']:
        L += ['what was changed:'] + ['  ' + x for x in res['info']] + ['']
    if warn:
        L += ['warnings:'] + ['  ! ' + x for x in warn] + ['']
    if optional:
        L += ['optional slots not present: ' + ', '.join(optional), '']
    L.append('tree:')
    stack = [(k, '', True, True) for k in reversed([k for k in range(nB) if par[k] < 0])]
    while stack:
        k, pre, last, is_root = stack.pop()
        mark = ('* ' + inv[k]) if k in inv else ('+' if vc[k] > 0 else 'o')
        extra = ''
        if k in chain_of:
            extra += '  ~%d' % chain_of[k]
        if vc[k] > 0:
            extra += '  [%d v]' % vc[k]
        label = names[k] + ('' if pmx_names[k] == names[k] else '  (%s)' % pmx_names[k])
        L.append(('%s%s%s  %s%s' % (pre, '' if is_root else ('└─ ' if last else '├─ '), label, mark, extra)).rstrip())
        npre = pre + ('' if is_root else ('   ' if last else '│  '))
        ch = kids[k]
        for n, c in reversed(list(enumerate(ch))):
            stack.append((c, npre, n == len(ch) - 1, False))
    return '\n'.join(L) + '\n'


def write_preview(path, res, spring_set):
    if Image is None:
        return False
    V, N, P, par = res['V'], res['N'], res['P1'], res['par']
    sl = res['sl']
    slot_idx = set(sl.values())
    H = 900
    lo, hi = V[:, 1].min(), V[:, 1].max()
    sc = (H - 60) / (hi - lo)
    views = []
    for vi, (ax, sgn, L) in enumerate(((0, 1.0, np.array([-0.3, 0.5, -0.8])), (2, -1.0, np.array([0.9, 0.4, -0.2])))):
        L = L / np.linalg.norm(L)
        xs = V[:, ax] * sgn
        cx = (xs.min() + xs.max()) / 2
        W = int((xs.max() - xs.min()) * sc + 80)
        W = max(W, 300)
        img = np.full((H, W, 3), 245, np.uint8)
        sh = np.clip(0.45 + 0.55 * (N @ L), 0.1, 1.0)
        depth = V[:, 2] if ax == 0 else -V[:, 0]
        o = np.argsort(-depth)
        px = ((xs - cx) * sc + W / 2).astype(int)
        py = (H - 30 - (V[:, 1] - lo) * sc).astype(int)
        col = (np.array([200, 205, 215]) * sh[:, None]).astype(np.uint8)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                xx = np.clip(px[o] + dx, 0, W - 1)
                yy = np.clip(py[o] + dy, 0, H - 1)
                img[yy, xx] = col[o]
        im = Image.fromarray(img)
        dr = ImageDraw.Draw(im)
        for k in range(len(par)):
            if par[k] < 0:
                continue
            a, b = P[par[k]], P[k]
            pa = (((a[ax] * sgn) - cx) * sc + W / 2, H - 30 - (a[1] - lo) * sc)
            pb = (((b[ax] * sgn) - cx) * sc + W / 2, H - 30 - (b[1] - lo) * sc)
            if k in slot_idx and par[k] in slot_idx:
                dr.line([pa, pb], fill=(220, 30, 30), width=2)
            elif k in spring_set:
                dr.line([pa, pb], fill=(240, 150, 20), width=1)
        for s, k in sl.items():
            x = ((P[k][ax] * sgn) - cx) * sc + W / 2
            y = H - 30 - (P[k][1] - lo) * sc
            dr.ellipse([x - 3, y - 3, x + 3, y + 3], outline=(180, 0, 0))
        dr.text((6, 6), 'front' if ax == 0 else 'side', fill=(0, 0, 0))
        views.append(im)
    out = Image.new('RGB', (sum(v.width for v in views), H), (245, 245, 245))
    x = 0
    for v in views:
        out.paste(v, (x, 0))
        x += v.width
    out.save(path)
    return True


# ============================================================================
# reading bone names from a .glb (mode 2)
# ============================================================================
_COMP = {5120: 'i1', 5121: 'u1', 5122: '<i2', 5123: '<u2', 5125: '<u4', 5126: '<f4'}
_NCOMP = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4}


def load_glb_json(path):
    d = open(path, 'rb').read()
    if d[:4] != b'glTF':
        raise ValueError('%s is not a .glb file (Blender: File > Export > glTF Binary)' % os.path.basename(path))
    o, j, b = 12, None, b''
    while o < len(d):
        n, t = struct.unpack('<II', d[o:o + 8])
        if t == 0x4E4F534A:
            j = json.loads(d[o + 8:o + 8 + n])
        elif t == 0x004E4942:
            b = d[o + 8:o + 8 + n]
        o += 8 + n
    return j, b


def _acc(j, b, idx):
    a = j['accessors'][idx]
    dt = np.dtype(_COMP[a['componentType']])
    n = _NCOMP[a['type']]
    bv = j['bufferViews'][a['bufferView']]
    stride = bv.get('byteStride') or dt.itemsize * n
    off = bv.get('byteOffset', 0) + a.get('byteOffset', 0)
    arr = np.ndarray((a['count'], n), dtype=dt, buffer=b, offset=off, strides=(stride, dt.itemsize)).astype(np.float64)
    if a.get('normalized'):
        arr /= np.iinfo(dt).max
    return arr


def _node_matrix(nd):
    if 'matrix' in nd:
        return np.array(nd['matrix'], np.float64).reshape(4, 4).T
    x, y, z, w = nd.get('rotation', [0, 0, 0, 1])
    n = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
    x, y, z, w = x / n, y / n, z / n, w / n
    R = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                  [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                  [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    M = np.eye(4)
    M[:3, :3] = R * np.array(nd.get('scale', [1, 1, 1]), np.float64)[None, :]
    M[:3, 3] = nd.get('translation', [0, 0, 0])
    return M


def read_glb_bones(path, positions=False):
    """-> names, parent idx (within the joint list), vertices per joint  (+ world rest positions (N,3) when positions=True)"""
    j, b = load_glb_json(path)
    nodes = j['nodes']
    parent = {}
    for i, nd in enumerate(nodes):
        for c in nd.get('children', []):
            parent[c] = i
    sk = (j.get('skins') or [None])[0]
    joints = list(sk['joints']) if sk else list(range(len(nodes)))
    pos = {n: k for k, n in enumerate(joints)}
    names, par = [], []
    for n in joints:
        names.append(nodes[n].get('name', 'node%d' % n))
        p = parent.get(n)
        while p is not None and p not in pos:
            p = parent.get(p)
        par.append(pos[p] if p is not None else -1)
    wc = np.zeros(len(joints), np.int64)
    for me in j.get('meshes', []):
        for pr in me['primitives']:
            at = pr['attributes']
            if 'JOINTS_0' in at and 'WEIGHTS_0' in at:
                jj = _acc(j, b, at['JOINTS_0']).astype(np.int64)
                ww = _acc(j, b, at['WEIGHTS_0'])
                ok = ww > 0
                wc += np.bincount(jj[ok], minlength=len(joints))[:len(joints)]
    if not positions:
        return names, par, wc
    world = {}

    def wm(i):
        stack = []
        while i is not None and i not in world:
            stack.append(i)
            i = parent.get(i)
        cur = world[i] if i is not None else np.eye(4)
        for k in reversed(stack):
            cur = cur @ _node_matrix(nodes[k])
            world[k] = cur
        return cur
    P = np.array([wm(n)[:3, 3] for n in joints], np.float64).reshape(len(joints), 3)
    return names, par, wc, P


def find_bonemap_for(glb):
    d = os.path.dirname(os.path.abspath(glb))
    stem = os.path.splitext(os.path.basename(glb))[0]
    for s in (stem, re.sub(r'_(tpose|anim)$', '', stem)):
        p = os.path.join(d, s + '_bonemap.tres')
        if os.path.isfile(p):
            return p
    cands = [f for f in os.listdir(d) if f.endswith('_bonemap.tres')]
    return os.path.join(d, cands[0]) if len(cands) == 1 else None


def update_bonemap_from_glb(glb, tres=None, prof=None, log=print, detect='auto', fresh=False):
    prof = prof or load_profile()
    names, par, wc, pos = read_glb_bones(glb, positions=True)
    bones = [{'name': n, 'name_e': '', 'parent': p} for n, p in zip(names, par)]
    slot_bone, dslots, src, drep = detect_all(bones, wc, pos, 'right', detect)
    detected = {s: names[i] for s, i in slot_bone.items()}
    tres = tres or find_bonemap_for(glb) or os.path.join(os.path.dirname(os.path.abspath(glb)),
                                                         os.path.splitext(os.path.basename(glb))[0] + '_bonemap.tres')
    old = read_bonemap(tres) if (os.path.isfile(tres) and not fresh) else {}
    new, rep = update_bonemap(old, names, detected, prof, prefer_detected=(src == 'structure'))
    write_bonemap(tres, new)
    log('%s: %d bones in the glb, %d humanoid slots mapped' % (os.path.basename(glb), len(names), sum(1 for v in new.values() if v)))
    log('detection: %s' % src)
    for r in drep:
        log('  ' + r)
    log('bonemap %s %s' % ('updated' if old else 'created', tres))
    for r in rep:
        log('  ' + r)
    if not rep:
        log('  no changes')
    miss = [s for s in REQUIRED_SLOTS if not new.get(s)]
    if miss:
        log('  warning: required slots empty: ' + ', '.join(miss))
    first = {}
    for i, n in enumerate(names):
        first.setdefault(n, i)
    final = {s: first[n] for s, n in new.items() if n in first}
    for _, t in map_problems(final, par, pos):
        log('  warning: %s (fix the .tres by hand, or run again with --fresh-bonemap)' % t)
    return tres


# ============================================================================
# driver (mode 1)
# ============================================================================
def find_pmx_files(inp, tmpdirs):
    inp = os.path.abspath(inp)
    if os.path.isdir(inp):
        roots = [inp]
    elif inp.lower().endswith('.zip'):
        t = tempfile.mkdtemp(prefix='pmx2godot_')
        tmpdirs.append(t)
        extract_zip(inp, t)
        roots = [t]
    elif inp.lower().endswith('.pmx'):
        return [inp]
    else:
        raise ValueError('input must be a .pmx, a .zip or a folder')
    found = []
    for r in roots:
        for dp, dn, fn in os.walk(r):
            found += [os.path.join(dp, f) for f in sorted(fn) if f.lower().endswith('.pmx')]
    return found


def read_names_file(path):
    d = json.load(open(path, encoding='utf-8'))
    return d.get('bones', d) if isinstance(d, dict) else {}


def process(pmx_path, out_root, opt, log):
    stem0 = os.path.splitext(os.path.basename(pmx_path))[0]
    stem = opt.get('name') or stem0
    log('== %s' % pmx_path)
    m = parse_pmx(pmx_path)
    log('  PMX %.1f: %d vertices, %d faces, %d bones, %d materials, %d morphs' % (
        m['version'], len(m['pos']), len(m['faces']), len(m['bones']), len(m['materials']), len(m['morphs'])))
    out = os.path.join(out_root, re.sub(r'[\\/:*?"<>|]+', '_', stem))
    os.makedirs(out, exist_ok=True)
    # names: earlier _names.json in the output folder (your edits) < the file given with --names
    names_in = {}
    per_model = os.path.join(out, stem + '_names.json')
    for p in (per_model, opt.get('names_file')):
        if p and os.path.isfile(p):
            names_in.update({k: v for k, v in read_names_file(p).items() if isinstance(v, str)})
            log('  names from %s' % p)
    prof = load_profile(opt.get('profile'))
    if not prof.get('humanoid'):
        log('  note: names_profile.json not found next to the script: humanoid bones keep their Godot names')
    res = convert(m, opt, log, names_in, prof)
    sl = res['sl']
    log('  humanoid slots found: %d / 56' % len(sl))
    for s in res['info'] + res['warns']:
        log('  ' + s)
    if res['removed']:
        log('  dropped helper bones: %s' % ', '.join(res['removed']))
    srcdir = os.path.dirname(os.path.abspath(pmx_path))
    glb_path = os.path.join(out, stem + '_tpose.glb')
    if opt.get('glb', True):
        write_glb(glb_path, m, res, opt, log, srcdir)
    # names.json
    json.dump({'model': stem, 'note': 'PMX bone name (left) -> bone name in the GLB (right). Edit the right side and run again; '
                                      'a "name#index" key is used when two bones share a PMX name.',
               'bones': dict(zip(res['keys'], res['names']))},
              open(per_model, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    # bonemap
    names = res['names']
    slot_names = {s: names[i] for s, i in sl.items()}
    tres = os.path.join(out, stem + '_bonemap.tres')
    if os.path.isfile(tres) and not opt.get('fresh_bonemap'):
        new, rep = update_bonemap(read_bonemap(tres), names, slot_names, prof)
        write_bonemap(tres, new)
        log('  bonemap updated (%d changes)%s' % (len(rep), ''.join('\n    ' + r for r in rep)))
    else:
        write_bonemap(tres, slot_names)
        log('  bonemap written (%d slots)' % len(slot_names))
    # springs, tree, preview
    chains = spring_chains(res, opt.get('spring_prefixes', ['Hair_', '髪_']), res['pmx_names'])
    open(os.path.join(out, stem + '_springbones.txt'), 'w', encoding='utf-8').write(spring_text(res, chains, stem))
    open(os.path.join(out, stem + '_tree.txt'), 'w', encoding='utf-8').write(tree_text(res, stem, opt, chains, res['pmx_names']))
    log('  spring chains: %d (%d bones)' % (len(chains), sum(len(c['bones']) for c in chains)))
    if opt.get('preview', True):
        spring_set = {b for c in chains for b in c['bones']}
        if write_preview(os.path.join(out, stem + '_preview.png'), res, spring_set):
            log('  preview written')
        else:
            log('  (no preview: pillow is not installed)')
    return out


def run(inp, outdir, opt, log=print):
    tmp = []
    done, failed = [], []
    try:
        files = find_pmx_files(inp, tmp)
        if not files:
            log('no .pmx files found in %s' % inp)
            return done, failed
        os.makedirs(outdir, exist_ok=True)
        for f in files:
            try:
                done.append(process(f, outdir, opt, log))
            except Exception as e:  # keep going with the other models
                failed.append((f, str(e)))
                log('  FAILED: %s' % e)
    finally:
        for t in tmp:
            shutil.rmtree(t, ignore_errors=True)
    log('\ndone: %d ok, %d failed. Output: %s' % (len(done), len(failed), outdir))
    return done, failed


# ============================================================================
# GUI
# ============================================================================
def gui():
    import threading
    import tkinter as tk
    from tkinter import filedialog, scrolledtext, ttk
    root = tk.Tk()
    root.title('pmx2godot')
    nb = ttk.Notebook(root)
    nb.grid(row=0, column=0, sticky='nsew', padx=6, pady=6)
    t1, t2 = ttk.Frame(nb), ttk.Frame(nb)
    nb.add(t1, text='1. PMX ke GLB T-pose')
    nb.add(t2, text='2. Perbarui bonemap dari GLB')
    S = lambda v='': tk.StringVar(value=v)
    B = lambda v: tk.BooleanVar(value=v)
    v_in, v_out, v_name, v_names = S(), S(), S(), S()
    v_tpose, v_angle, v_legs, v_piv = B(True), S('0'), B(False), B(True)
    v_knee, v_ankle, v_help, v_spring = S(), S(), B(True), S('Hair_, 髪_')
    v_fresh, v_scale, v_morph, v_prev = B(False), S('0.08'), B(True), B(True)
    v_glb, v_tres = S(), S()
    v_detect, v_fresh2 = S('auto'), B(False)
    row = [0]

    def desc(parent, text):
        tk.Label(parent, text=text, fg='#666', wraplength=640, justify='left', anchor='w').grid(
            row=row[0], column=1, columnspan=2, sticky='w', padx=4)
        row[0] += 1

    def entry_row(parent, label, var, cmd=None, text=None, width=62):
        tk.Label(parent, text=label).grid(row=row[0], column=0, sticky='w', padx=6, pady=(6, 0))
        tk.Entry(parent, textvariable=var, width=width).grid(row=row[0], column=1, padx=4, pady=(6, 0), sticky='w')
        if cmd:
            tk.Button(parent, text='Browse', command=cmd).grid(row=row[0], column=2, padx=6, pady=(6, 0))
        row[0] += 1
        if text:
            desc(parent, text)

    DETECT_TXT = ('auto = nama bone kalau hasilnya humanoid lengkap, kalau tidak pakai hirarki bone (induk, posisi, weight); yang kurang '
                  'dilengkapi dari yang lain. names = hanya nama (cara lama). structure = hanya hirarki, nama diabaikan.')

    def detect_row(parent):
        tk.Label(parent, text='Deteksi bone humanoid').grid(row=row[0], column=0, sticky='w', padx=6, pady=(6, 0))
        ttk.Combobox(parent, textvariable=v_detect, values=('auto', 'names', 'structure'), state='readonly', width=12).grid(
            row=row[0], column=1, padx=4, pady=(6, 0), sticky='w')
        row[0] += 1
        desc(parent, DETECT_TXT)

    def check_row(parent, label, var, text):
        tk.Checkbutton(parent, text=label, variable=var).grid(row=row[0], column=0, columnspan=3, sticky='w', padx=6, pady=(6, 0))
        row[0] += 1
        desc(parent, text)

    def pick_in():
        p = filedialog.askopenfilename(title='PMX atau ZIP', filetypes=[('PMX / ZIP', '*.pmx *.zip'), ('all', '*')]) or \
            filedialog.askdirectory(title='Folder berisi model PMX')
        if p:
            v_in.set(p)

    def pick_dir(var, title):
        def f():
            p = filedialog.askdirectory(title=title)
            if p:
                var.set(p)
        return f

    def pick_file(var, title, types):
        def f():
            p = filedialog.askopenfilename(title=title, filetypes=types)
            if p:
                var.set(p)
        return f

    entry_row(t1, 'Input (.pmx / .zip / folder)', v_in, pick_in)
    entry_row(t1, 'Folder output', v_out, pick_dir(v_out, 'Folder output'))
    entry_row(t1, 'Nama output (opsional)', v_name, None, 'Kosong = nama file PMX. Dipakai untuk nama file hasil (<nama>_tpose.glb, ...).')
    entry_row(t1, 'File nama bone (opsional)', v_names, pick_file(v_names, 'File *_names.json', [('json', '*.json'), ('all', '*')]),
              'Nama PMX -> nama di GLB (misalnya Lilya_names.json). Cukup dipilih sekali: hasilnya disimpan di folder output dan dipakai '
              'lagi otomatis. Kosong = nama slot humanoid dari names_profile.json, bone lain pakai name_e lalu nama PMX.')
    detect_row(t1)
    check_row(t1, 'T-pose lengan', v_tpose, 'Memutar lengan, siku, tangan, dan jari sampai horizontal. Mesh ikut. Bahu tidak diputar.')
    entry_row(t1, 'Sudut lengan (derajat)', v_angle, None, 'Derajat di bawah horizontal. 0 = T-pose lurus. Ubah kalau lengan terlihat terlalu kaku.', 8)
    check_row(t1, 'Luruskan kaki', v_legs, 'Memutar kaki sampai vertikal. Hanya perlu kalau kaki miring jauh (lebih dari beberapa derajat). Default mati.')
    check_row(t1, 'Perbaiki pivot kaki', v_piv, 'Kalau lutut atau pergelangan menumpuk di pinggul (akibat export PMX), keduanya dipindah ke sendi asli, '
                                                'dihitung dari zona weight. Mesh tidak berubah. Kalau tidak terdeteksi, tidak ada yang diubah.')
    entry_row(t1, 'Tinggi lutut (m)', v_knee, None, 'Kosong = otomatis. Isi (mis. 0.54) kalau hasil otomatis kurang pas. Diukur dari titik terendah model.', 8)
    entry_row(t1, 'Tinggi pergelangan (m)', v_ankle, None, 'Kosong = otomatis. Isi (mis. 0.11) kalau hasil otomatis kurang pas.', 8)
    check_row(t1, 'Buang bone helper mmd_tools', v_help, 'Menghapus _dummy_* dan _shadow_* (tanpa weight). Bone lain tidak dihapus.')
    entry_row(t1, 'Prefix rantai spring', v_spring, None, 'Rantai berawalan ini dicatat di _springbones.txt untuk SpringBoneSimulator3D. Pisahkan dengan koma.', 24)
    check_row(t1, 'Buat ulang bonemap dari nol', v_fresh, 'Mati: kalau <nama>_bonemap.tres sudah ada di folder output, entrinya diperbarui (entri yang '
                                                          'masih valid, termasuk hasil edit manual, dibiarkan).')
    entry_row(t1, 'Skala (meter per unit PMX)', v_scale, None, '0.08 = 1 unit MMD = 8 cm (sama dengan mmd_tools).', 8)
    check_row(t1, 'Morph wajah di GLB', v_morph, 'Morph vertex dan group ikut sebagai blend shape.')
    check_row(t1, 'Tulis preview PNG', v_prev, 'Gambar depan dan samping T-pose untuk pengecekan (butuh pillow).')
    logbox = scrolledtext.ScrolledText(root, width=110, height=16)
    logbox.grid(row=2, column=0, padx=6, pady=6)

    def log(s):
        root.after(0, lambda: (logbox.insert('end', s + '\n'), logbox.see('end')))

    def num(v, name, default=None):
        v = v.strip().replace(',', '.')
        if not v:
            return default
        try:
            return float(v)
        except ValueError:
            raise ValueError('%s harus angka' % name)

    def go1():
        if not v_in.get() or not v_out.get():
            log('pilih input dan folder output dulu')
            return
        try:
            opt = dict(tpose=v_tpose.get(), arm_angle=num(v_angle.get(), 'sudut lengan', 0.0), legs=v_legs.get(),
                       fix_pivots=v_piv.get(), knee_h=num(v_knee.get(), 'tinggi lutut'), ankle_h=num(v_ankle.get(), 'tinggi pergelangan'),
                       drop_helpers=v_help.get(), spring_prefixes=[p.strip() for p in v_spring.get().split(',') if p.strip()],
                       fresh_bonemap=v_fresh.get(), scale=num(v_scale.get(), 'skala', 0.08), morphs=v_morph.get(),
                       preview=v_prev.get(), name=v_name.get().strip() or None, names_file=v_names.get().strip() or None,
                       detect=v_detect.get())
        except ValueError as e:
            log('ERROR: %s' % e)
            return
        b1.config(state='disabled')

        def work():
            try:
                run(v_in.get(), v_out.get(), opt, log)
            except Exception as e:
                log('ERROR: %s' % e)
            root.after(0, lambda: b1.config(state='normal'))
        threading.Thread(target=work, daemon=True).start()
    row[0] += 1
    b1 = tk.Button(t1, text='Konversi', width=24, command=go1)
    b1.grid(row=row[0], column=0, columnspan=3, pady=8)

    row[0] = 0
    desc(t2, 'Dipakai setelah Anda menyusun ulang hirarki bone di Blender dan mengekspor GLB baru. Entri bonemap yang bone-nya masih ada '
             'dibiarkan (termasuk edit manual); yang hilang atau berganti nama dideteksi ulang (nama, names_profile.json, lalu hirarki bone). '
             'Laporan: + ditambah, ~ diubah, - hilang.')
    entry_row(t2, 'GLB hasil edit', v_glb, pick_file(v_glb, 'GLB', [('glb', '*.glb')]))
    entry_row(t2, 'BoneMap lama (opsional)', v_tres, pick_file(v_tres, 'BoneMap', [('tres', '*.tres')]),
              'Kosong = dicari di folder GLB (<nama>_bonemap.tres); kalau tidak ada, dibuat baru. Hasil ditulis ke file yang sama.')

    detect_row(t2)
    check_row(t2, 'Abaikan bonemap lama', v_fresh2, 'Buat bonemap baru dari nol, entri lama (termasuk edit manual) tidak dipakai.')

    def go2():
        if not v_glb.get():
            log('pilih GLB dulu')
            return

        def work():
            try:
                update_bonemap_from_glb(v_glb.get(), v_tres.get().strip() or None, None, log, v_detect.get(), v_fresh2.get())
            except Exception as e:
                log('ERROR: %s' % e)
        threading.Thread(target=work, daemon=True).start()
    tk.Button(t2, text='Perbarui bonemap', width=24, command=go2).grid(row=row[0], column=0, columnspan=3, pady=8)
    root.mainloop()


def main(argv=None):
    ap = argparse.ArgumentParser(description='MMD .pmx -> T-pose .glb + Godot BoneMap (hierarchy unchanged).')
    ap.add_argument('input', nargs='?', help='.pmx, .zip or folder with models')
    ap.add_argument('output', nargs='?', help='output folder')
    ap.add_argument('--name', help='output name (default: the .pmx file name)')
    ap.add_argument('--names', help='names json (PMX bone name -> GLB bone name), e.g. Lilya_names.json')
    ap.add_argument('--profile', help='names_profile.json (default: next to this script)')
    ap.add_argument('--scale', type=float, default=0.08, help='metres per MMD unit (default 0.08)')
    ap.add_argument('--height', type=float, help='scale the model to this height in metres instead of --scale')
    ap.add_argument('--no-tpose', action='store_true', help='keep the original arm pose')
    ap.add_argument('--arm-angle', type=float, default=0.0, help='degrees below horizontal for the arms (default 0 = T-pose)')
    ap.add_argument('--straighten-legs', action='store_true', help='rotate the legs to vertical (default off)')
    ap.add_argument('--no-fix-pivots', action='store_true', help='do not repair knee/ankle pivots that collapsed onto the hip')
    ap.add_argument('--knee-height', type=float, help='knee height in metres above the lowest vertex (default: automatic)')
    ap.add_argument('--ankle-height', type=float, help='ankle height in metres (default: automatic)')
    ap.add_argument('--keep-helpers', action='store_true', help='keep mmd_tools _dummy_/_shadow_ bones')
    ap.add_argument('--spring-prefix', default='Hair_,髪_', help='comma separated chain prefixes for _springbones.txt')
    ap.add_argument('--fresh-bonemap', action='store_true', help='write a new bonemap instead of updating an existing one (also with --update-bonemap)')
    ap.add_argument('--no-morphs', action='store_true', help='skip facial morphs in the glb')
    ap.add_argument('--blend-alpha', action='store_true', help='alpha blending instead of cut-out for textures with alpha')
    ap.add_argument('--no-glb', action='store_true')
    ap.add_argument('--no-preview', action='store_true')
    ap.add_argument('--map-file', help='json {"LeftUpperArm": "bone name", ...} to override detection')
    ap.add_argument('--detect', choices=('auto', 'names', 'structure'), default='auto',
                    help='how humanoid bones are found. auto (default): bone names when they give a complete humanoid, otherwise the bone '
                         'hierarchy (parents, positions, weights), and what one lacks is filled from the other; names: names only '
                         '(old behaviour); structure: hierarchy only, names are ignored')
    ap.add_argument('--update-bonemap', metavar='GLB', help='mode 2: update the bonemap from a glb you edited in Blender')
    ap.add_argument('--bonemap', help='with --update-bonemap: the existing .tres (also where the result is written)')
    ap.add_argument('--gui', action='store_true')
    a = ap.parse_args(argv)
    if a.update_bonemap:
        update_bonemap_from_glb(a.update_bonemap, a.bonemap, load_profile(a.profile), print, a.detect, a.fresh_bonemap)
        return 0
    if a.gui or not a.input:
        if not a.input and not a.gui and len(sys.argv) > 1:
            ap.print_help()
            return 1
        try:
            gui()
        except ImportError:
            print('tkinter is not installed (fish: sudo pacman -S tk). Use the command line instead:')
            ap.print_help()
            return 1
        return 0
    if not a.output:
        ap.error('give an output folder')
    opt = dict(scale=a.scale, height=a.height, tpose=not a.no_tpose, arm_angle=a.arm_angle, legs=a.straighten_legs,
               fix_pivots=not a.no_fix_pivots, knee_h=a.knee_height, ankle_h=a.ankle_height, drop_helpers=not a.keep_helpers,
               spring_prefixes=[p.strip() for p in a.spring_prefix.split(',') if p.strip()], fresh_bonemap=a.fresh_bonemap,
               morphs=not a.no_morphs, blend_alpha=a.blend_alpha, glb=not a.no_glb, preview=not a.no_preview,
               name=a.name, names_file=a.names, profile=a.profile, detect=a.detect)
    if a.map_file:
        opt['map'] = json.load(open(a.map_file, encoding='utf-8'))
    done, failed = run(a.input, a.output, opt)
    return 0 if done and not failed else 2


if __name__ == '__main__':
    sys.exit(main())
