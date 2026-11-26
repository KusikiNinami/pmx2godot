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
