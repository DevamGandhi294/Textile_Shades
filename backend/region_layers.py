"""Photo -> one closed-outline layer per colour, from the photo itself (no AI drawing, so nothing can drift).

Shapes are found first, colours second:
1. Pieces: the photo is cut into thousands of tiny pieces along its edges (watershed).
2. Shapes: neighbouring pieces are joined while there is no visible STEP between them. Only the colours right at
   their common edge are compared, so a gradient stays one shape and a big area cannot swallow a small one.
3. Clean up: specks and the thin mixed-colour rim of a blurred edge go to the shape they belong to.
   Every pixel now has exactly one owner: no gaps, no overlaps.
4. Colours: each shape has its own colour; shapes of the same colour family make one layer. When there are too many
   layers the two CLOSEST colours are joined, never the smallest one.
5. Outlines: each shape's border is drawn just inside its own edge, in its own layer. A shape never draws around
   the shapes that lie inside it: that line belongs to the inner shape. A thin line of the design stays one line.
6. Check: how many of the edges one can see in the photo have an edge of a shape on them (edges_found).
"""
import heapq
import os

import cv2
import numpy as np
from scipy.cluster.hierarchy import fcluster, linkage
from skimage.segmentation import watershed

PIECE = 14             # px: largest size of a piece (small enough that a gradient hardly changes inside it)
STEP = 7.0             # Lab distance: a step bigger than this between two pieces is a visible edge (grainy photo)
STEP_CLEAN = 4.5       # the same where the photo is clean: white on cream is an edge too
RAMP = 0.35            # Lab units per px: a colour change faster than this is an edge, not a gradient
MIN_SHAPE = 40         # px (at a 2400 px long side): smaller shapes are specks
SAME_LAYER = 13.0      # Lab distance: shapes closer than this share a layer
MAX_LAYERS = int(os.environ.get("AI_LAYERS_MAX_COLOURS", "30"))   # most colour layers
LINE = 3               # px: width of the outlines
BG_NEAR = 20.0         # Lab distance: how far the named background colour may be from the photo's real one
BG_SAME = 3.0          # Lab distance: a shape this close to the background colour is background seen through a hole
ROUND = 2.0            # px: shape edges are evened out this much, so grain and blur do not make them ragged
THIN = 5.0             # px (at 2400): a long shape with less than this half width is a drawn line
LIGHT = 0.6            # lightness counts less than hue: shading is not a new colour
LIGHT_DARK = 1.4       # but in dark colours it counts more: black-green on dark green differs in little else
DARK = (35.0, 55.0)    # Lab lightness: LIGHT_DARK counts below the first, LIGHT above the second, in between a mix
_L = np.linspace(0, 100, 401)
_L_SCALED = np.r_[0, np.cumsum(np.interp((_L[1:] + _L[:-1]) / 2, DARK, (LIGHT_DARK, LIGHT)) * np.diff(_L))]


def lab_of(rgb):
    return cv2.cvtColor(rgb.astype(np.float32) / 255, cv2.COLOR_RGB2LAB)


def _noise(lab):
    """Grain of every part of the photo (weave, JPEG, camera noise) in Lab units, as a smooth map. The median of
    the finest detail around a pixel is used, so a few real lines in a clean area do not count as grain."""
    fine = np.abs(lab[..., 0] - cv2.GaussianBlur(lab[..., 0], (0, 0), 2.0))
    med = cv2.medianBlur(np.clip(fine * 8, 0, 255).astype(np.uint8), 31).astype(np.float32) / 8
    return cv2.GaussianBlur(med, (0, 0), 12) / 0.67


def _smooth(lab):
    """Take the grain out, keep the edges. Only grainy parts are smoothed, so fine lines stay sharp elsewhere."""
    grain = _noise(lab)
    out = cv2.bilateralFilter(lab, 5, 4.0, 2.0)
    if grain.max() > 1.0:
        strong = cv2.GaussianBlur(lab, (0, 0), 1.6)
        for _ in range(2):
            strong = cv2.bilateralFilter(strong, 11, 10.0, 4.0)
        w = np.clip((grain - 1.0) / 1.5, 0, 1)[..., None]
        out = out * (1 - w) + strong * w
    return out


def _gradient(lab):
    """Strength of the colour change at every pixel (Lab units per px), over all three channels."""
    g = np.zeros(lab.shape[:2], np.float32)
    for c in range(3):
        a = cv2.GaussianBlur(lab[..., c], (0, 0), 0.8)
        g += cv2.Scharr(a, cv2.CV_32F, 1, 0, scale=1 / 32) ** 2 + cv2.Scharr(a, cv2.CV_32F, 0, 1, scale=1 / 32) ** 2
    return np.sqrt(g)


def _pieces(grad):
    """Cut along the edges. Seeds: the flattest pixel of every small tile and every local flat spot."""
    h, w = grad.shape
    low = cv2.erode(grad, np.ones((5, 5), np.uint8))
    seeds = (grad <= low) & (cv2.dilate(grad, np.ones((5, 5), np.uint8)) > low + 0.15)
    th, tw = -(-h // PIECE), -(-w // PIECE)
    pad = np.full((th * PIECE, tw * PIECE), np.inf, np.float32)
    pad[:h, :w] = grad
    tiles = pad.reshape(th, PIECE, tw, PIECE).transpose(0, 2, 1, 3).reshape(th * tw, -1)
    best = tiles.argmin(1)
    ty, tx = np.divmod(np.arange(th * tw), tw)
    seeds[ty * PIECE + best // PIECE, tx * PIECE + best % PIECE] = True
    _, marks = cv2.connectedComponents(seeds.astype(np.uint8), connectivity=8)
    return watershed(grad, marks, connectivity=1) - 1


def _pairs(label):
    """All neighbouring pixel pairs of different labels: (first pixel, second pixel) as flat indices."""
    n = np.arange(label.size).reshape(label.shape)
    a = np.r_[n[:, :-1].ravel(), n[:-1].ravel()]
    b = np.r_[n[:, 1:].ravel(), n[1:].ravel()]
    f = label.ravel()
    d = f[a] != f[b]
    return a[d], b[d]


def _edges(label, count):
    """Neighbouring labels and the length of their common edge: (i, j, length), i < j."""
    a, b = _pairs(label)
    f = label.ravel().astype(np.int64)
    i, j = np.minimum(f[a], f[b]), np.maximum(f[a], f[b])
    key, length = np.unique(i * count + j, return_counts=True)
    return key // count, key % count, length.astype(np.float64)


def _mean(label, values, weight, count):
    f = label.ravel()
    total = np.maximum(np.bincount(f, weight.ravel(), count), 1e-9)
    return np.stack([np.bincount(f, (values[..., c] * weight).ravel(), count) / total
                     for c in range(values.shape[2])], 1)


def _scaled(lab):
    """Lab colours with the lightness stretched by how much it counts, so plain distances can be used."""
    lab = np.array(lab, np.float64)
    lab[..., 0] = np.interp(lab[..., 0], _L, _L_SCALED)
    return lab


def _dist(a, b):
    return np.sqrt(((_scaled(a) - _scaled(b)) ** 2).sum(-1))


def _dist_shade(a, b):
    """The same without the extra weight for dark colours: is it only a shade of the background?"""
    return np.sqrt((((a - b) * np.array([LIGHT, 1.0, 1.0])) ** 2).sum(-1))


def _join(count, size, i, j, length, step, limit):
    """Join neighbours, the smallest step first, while the step is under `limit`. A joined edge has the average step
    along its length. Returns the shape number of every piece."""
    parent = np.arange(count)

    def root(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    near = [dict() for _ in range(count)]                     # neighbour -> [length, length * step]
    for a, b, n, s in zip(i.tolist(), j.tolist(), length.tolist(), step.tolist()):
        near[a][b] = near[b][a] = (n, n * s)
    heap = [(s, a, b) for a, b, s in zip(i.tolist(), j.tolist(), step.tolist()) if s < limit]
    heapq.heapify(heap)
    while heap:
        s, a, b = heapq.heappop(heap)
        if parent[a] != a or parent[b] != b:
            continue
        n, t = near[a].get(b, (0, 0))
        if n == 0 or abs(t / n - s) > 1e-9:                   # this edge has changed since
            continue
        if len(near[a]) < len(near[b]):
            a, b = b, a
        parent[b] = a
        size[a] += size[b]
        del near[a][b], near[b][a]
        for c, (n, t) in near[b].items():
            n0, t0 = near[a].get(c, (0, 0))
            new = (n + n0, t + t0)
            near[a][c] = near[c][a] = new
            del near[c][b]
            if new[1] / new[0] < limit:
                heapq.heappush(heap, (new[1] / new[0], a, c))
        near[b] = {}
    return np.array([root(x) for x in range(count)])


def _compact(label):
    _, out = np.unique(label, return_inverse=True)
    return out.reshape(label.shape).astype(np.int32)


def _give_away(label, gone, lab, colours):
    """Pixels of the shapes marked `gone` go to a neighbouring shape: the nearest kept ones, the best colour first."""
    out = np.where(gone[label], -1, label).astype(np.int32)
    k = np.ones((3, 3), np.uint8)
    for _ in range(60):
        ys, xs = np.nonzero((out < 0) & (cv2.dilate((out >= 0).astype(np.uint8), k) > 0))
        if not len(ys):
            break
        best, owner = np.full(len(ys), np.inf), np.full(len(ys), -1)
        for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1)):
            o = out[np.clip(ys + dy, 0, out.shape[0] - 1), np.clip(xs + dx, 0, out.shape[1] - 1)]
            d = np.where(o >= 0, _dist(lab[ys, xs], colours[o]), np.inf)
            better = d < best
            best[better], owner[better] = d[better], o[better]
        out[ys, xs] = owner
    return out


def _is_mix(c, around):
    """True if colour c lies between two of the neighbouring colours: the rim of a blurred edge, not a shape."""
    w = np.array([LIGHT, 1.0, 1.0])
    c, p = c * w, around * w
    for x in range(len(p)):
        for y in range(x + 1, len(p)):
            d = p[y] - p[x]
            n = float(d @ d)
            if n < 100:
                continue
            t = float((c - p[x]) @ d) / n
            if 0.04 < t < 0.96 and np.linalg.norm(p[x] + t * d - c) < 0.12 * np.sqrt(n) + 2:
                return True
    return False


def _thickness(label, count):
    """Half the width of every shape (px), and the distance of every pixel to the edge of its shape."""
    edge = np.zeros(label.size, bool)
    a, b = _pairs(label)
    edge[a] = edge[b] = True
    dist = cv2.distanceTransform((~edge.reshape(label.shape)).astype(np.uint8), cv2.DIST_L2, 5) + 0.5
    thick = np.zeros(count, np.float32)
    np.maximum.at(thick, label.ravel(), dist.ravel())
    return thick, dist


def _form(label, count):
    """Per shape: area (px), average half width (px), and how stretched it is (1 = a disc, more = longer)."""
    a, b = _pairs(label)
    f = label.ravel()
    around = np.bincount(f[a], minlength=count) + np.bincount(f[b], minlength=count)
    around = np.maximum(around * 0.79, 1)                     # steps along a pixel edge -> real length
    areas = np.bincount(f, minlength=count)
    return areas, areas / around, around ** 2 / (4 * np.pi * np.maximum(areas, 1))


def _even_out(label, lab, flat, grain):
    """First every pixel close to an edge goes to the side whose colour it has (a blurred edge is cut in its middle).
    Then smooth the edges of all shapes together, so they keep fitting each other: every pixel goes to the shape with
    the most weight around it, over a wider area where the photo is grainy. Thin and tiny shapes are left as they are."""
    count = int(label.max()) + 1
    _, half, _ = _form(label, count)
    scale = max(label.shape) / 2400
    fixed = half < THIN * scale * 1.4
    near = [set() for _ in range(count)]
    for a, b, _ in zip(*_edges(label, count)):
        near[a].add(b)
        near[b].add(a)
    paint = np.full(count, -1)                                # neighbours get different numbers: a few maps are enough
    for s in sorted(range(count), key=lambda s: -len(near[s])):
        used = {paint[n] for n in near[s]}
        paint[s] = next(k for k in range(count) if k not in used)
    maps = paint[label]                                       # (two shapes with one number are never neighbours)
    rough = np.clip(grain - 0.8, 0, 1) if grain.max() > 0.8 else None
    reach, weigh = 6 * scale, np.array([LIGHT, 1, 1], np.float32)
    best, out = np.full(label.shape, np.inf, np.float32), label.copy()
    for k in range(paint.max() + 1):
        mine = maps == k
        dist, idx = cv2.distanceTransformWithLabels((~mine).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
        owner = np.zeros(idx.max() + 1, np.int32)
        owner[idx[mine]] = label[mine]
        w = np.where(mine, flat, 0).astype(np.float32)          # the colour the shape has around here
        total = cv2.GaussianBlur(w, (0, 0), 8 * scale)
        here = cv2.GaussianBlur(lab * w[..., None], (0, 0), 8 * scale) / np.maximum(total, 1e-12)[..., None]
        d = np.sqrt((((lab - here) * weigh) ** 2).sum(-1)) + np.where(mine, 0, 2)      # it must be clearly closer
        win = (dist <= reach) & (total > 1e-9) & (d < best)
        best[win], out[win] = d[win], owner[idx][win]
    label = np.where(fixed[label] | fixed[out], label, out).astype(np.int32)
    maps = paint[label]
    best, out = np.full(label.shape, -1, np.float32), label.copy()
    for k in range(paint.max() + 1):
        mine = maps == k
        if not mine.any():
            continue
        mine32 = mine.astype(np.float32)
        weight = cv2.GaussianBlur(mine32, (0, 0), ROUND * scale)
        if rough is not None:
            weight += (cv2.GaussianBlur(mine32, (0, 0), 3 * ROUND * scale) - weight) * rough
        _, idx = cv2.distanceTransformWithLabels((~mine).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
        owner = np.zeros(idx.max() + 1, np.int32)
        owner[idx[mine]] = label[mine]
        win = weight > best
        best[win], out[win] = weight[win], owner[idx][win]
    keep = fixed[label] | fixed[out]
    return np.where(keep, label, out).astype(np.int32)


def _drop_crumbs(label, lab, least):
    """Evening out can cut a few pixels off a shape: such crumbs join the shape around them."""
    label = _split(label)
    count = int(label.max()) + 1
    colours = _mean(label, lab, np.ones(label.shape, np.float32), count)
    gone = np.bincount(label.ravel(), minlength=count) < least
    return _compact(_give_away(label, gone, lab, colours)) if gone.any() and not gone.all() else label


def find_shapes(rgb):
    """rgb: uint8 photo. Returns (label, colours, areas, is_line): the shape number of every pixel and, per shape,
    its Lab colour, its area (px) and whether it is a thin drawn line."""
    raw = lab_of(rgb)
    lab = _smooth(raw)
    grad = _gradient(lab)
    label = _pieces(grad)
    count = int(label.max()) + 1
    flat = 1 / (0.3 + grad) ** 2                              # the flat middle of a piece has its true colour
    colour = _mean(label, lab, flat, count)
    size = np.bincount(label.ravel(), minlength=count).astype(np.float64)
    h, w = label.shape
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    middle = _mean(label, np.dstack([yy, xx]), flat, count)
    slope = _mean(label, grad[..., None], flat, count)[:, 0]  # how fast the colour changes INSIDE the piece
    i, j, length = _edges(label, count)
    # the step between two pieces, less the change a smooth gradient makes over the way from middle to middle
    ramp = np.minimum(np.minimum(slope[i], slope[j]), RAMP) * np.linalg.norm(middle[i] - middle[j], axis=1)
    step = np.maximum(_dist(colour[i], colour[j]) - ramp, 0)
    # where there is no grain a smaller step is a real edge: there the steps are scaled up to the common limit
    grain = _mean(label, _noise(raw)[..., None], np.ones(label.shape, np.float32), count)[:, 0]
    t = np.clip(np.maximum(grain[i], grain[j]) - 0.5, 0, 1)
    step = step * STEP / (STEP_CLEAN + (STEP - STEP_CLEAN) * t)
    label = _compact(_join(count, size, i, j, length, step, STEP)[label])

    least = MIN_SHAPE * (max(h, w) / 2400) ** 2
    for _ in range(3):                                        # specks and blurred rims, until none is left
        count = int(label.max()) + 1
        areas = np.bincount(label.ravel(), minlength=count)
        thick, dist = _thickness(label, count)
        colours = _mean(label, lab, flat * np.minimum(dist, 4) ** 2, count)
        near = [[] for _ in range(count)]
        for a, b, n in zip(*_edges(label, count)):
            near[a].append((n, b))
            near[b].append((n, a))
        gone = areas < least
        rim = max(h, w) / 2400 * 5
        for s in np.flatnonzero(~gone & (thick < rim)):
            around = [b for n, b in sorted(near[s], reverse=True)[:5] if thick[b] > thick[s] * 1.5]
            gone[s] = _is_mix(colours[s], colours[around]) if len(around) > 1 else False
        if not gone.any() or gone.all():
            break
        label = _split(_give_away(label, gone, lab, colours))
    label = _drop_crumbs(_even_out(label, lab, flat, _noise(raw)), lab, least)
    count = int(label.max()) + 1
    areas, half, stretched = _form(label, count)
    _, dist = _thickness(label, count)
    colours = _mean(label, raw, flat * np.minimum(dist, 4) ** 2, count)
    return label, colours, areas, (half < THIN * max(h, w) / 2400) & (stretched > 4)


def _split(label):
    """Shapes that were cut in two become two shapes."""
    from skimage.measure import label as components
    return _compact(components(label, connectivity=1, background=-2))


def background_of(label, colours, areas, named=None):
    """Which shapes are background. named: the Lab colour the analysis gave, or None. The real colour is taken from
    the photo: the biggest shape near the named colour, else the shape along most of the picture's edge."""
    rim = np.r_[label[0], label[-1], label[:, 0], label[:, -1]]
    on_rim = np.bincount(rim, minlength=len(areas))
    out = np.zeros(len(areas), bool)
    main = None
    if named is not None:
        close = np.flatnonzero(_dist_shade(colours, named) < BG_NEAR)
        close = close[(on_rim[close] > 0) | (areas[close] > 0.05 * label.size)]
        if len(close):
            main = close[np.argmax(areas[close])]
    if main is None and on_rim.max() > 0.4 * len(rim):
        main = int(on_rim.argmax())
    if main is not None:
        out = _dist_shade(colours, colours[main]) < BG_SAME
    return out, None if main is None else colours[main]


def inside_of(label, areas, is_bg):
    """Background-coloured shapes the open background does not reach: white dots on a black shape, or a gap between
    leaves. Colour alone cannot tell those two apart, so they are kept (as a layer of their own), never thrown away.
    Open background: what touches the picture's edge, and the biggest background shape (a design with a frame)."""
    if not is_bg.any():
        return is_bg.copy()
    open_bg = np.zeros(len(areas), bool)
    open_bg[np.unique(np.r_[label[0], label[-1], label[:, 0], label[:, -1]])] = True
    open_bg[np.argmax(np.where(is_bg, areas, 0))] = True
    return is_bg & ~open_bg


def group_colours(colours, areas, use, most=MAX_LAYERS):
    """Shapes -> layers by colour family. Returns (layer of every shape or -1, layer colours), big layers first."""
    idx = np.flatnonzero(use)
    layer = np.full(len(colours), -1)
    if not len(idx):
        return layer, np.zeros((0, 3))
    group = np.ones(len(idx), int)
    if len(idx) > 1:
        tree = linkage(_scaled(colours[idx]), "average")
        group = fcluster(tree, SAME_LAYER, "distance")
        if group.max() > most:
            group = fcluster(tree, most, "maxclust")          # joins the closest colours, whatever their size
    names = sorted(np.unique(group), key=lambda g: -areas[idx[group == g]].sum())
    centres = []
    for n, g in enumerate(names):
        mine = idx[group == g]
        layer[mine] = n
        centres.append(np.average(colours[mine], axis=0, weights=areas[mine]))
    return layer, np.array(centres)


def _inside(label, count):
    """Which shapes lie inside which: the pairs (outer, inner) as one sorted array outer * count + inner."""
    from scipy.ndimage import binary_fill_holes, find_objects
    keys = []
    for s, box in enumerate(find_objects(label + 1)):
        mine = label[box] == s
        if mine.all():
            continue
        holes = binary_fill_holes(mine) & ~mine
        if holes.any():
            keys.append(s * count + np.unique(label[box][holes]).astype(np.int64))
    return np.sort(np.concatenate(keys)) if keys else np.zeros(0, np.int64)


def outlines(label, layer, is_line, line=LINE):
    """The outline pixels of every shape, inside its own edge. No outline: the background, the picture's own edge, and
    the edge of a shape around another shape inside it (the inner one draws it). Between two shapes of the same layer
    each draws half, so their common line is not twice as wide. A thin drawn line is kept whole."""
    a, b = _pairs(label)
    a, b = np.r_[a, b], np.r_[b, a]                           # a draws its side of the edge to b
    f = label.ravel()
    g = layer[f]
    draws = (g[a] >= 0) & ~is_line[f[a]]
    # around a shape inside a: not drawn, unless that is the background seen through a hole. Touching shapes of one
    # layer count as one here: five petals around a flower's centre do not draw around the centre
    group = _split(layer[label])
    n = int(group.max()) + 1
    q = group.ravel().astype(np.int64)
    draws &= ~(np.isin(q[a] * n + q[b], _inside(group, n)) & (g[b] >= 0))
    same = g[a] == g[b]
    on = (is_line & (layer >= 0))[label]
    for pick, width in ((draws & ~same, line), (draws & same, line / 2)):
        edge = np.zeros(label.size, np.uint8)
        edge[a[pick]] = 1
        edge = edge.reshape(label.shape)
        if edge.any():
            dist, idx = cv2.distanceTransformWithLabels(1 - edge, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
            owner = np.zeros(idx.max() + 1, np.int32)
            owner[idx[edge > 0]] = label[edge > 0]
            on |= (dist < width - 0.5) & (owner[idx] == label)    # it never runs over into another shape
    return on


def edges_found(rgb, label):
    """% of the clearly visible edges of the photo that lie on the edge of a shape. Low: lines or shapes were missed."""
    scale = max(label.shape) / 2400
    edge = _gradient(_smooth(lab_of(rgb))) > 3.0
    if edge.sum() < 50:
        return 100.0
    a, b = _pairs(label)
    cut = np.ones(label.size, np.uint8)
    cut[a] = cut[b] = 0
    near = cv2.distanceTransform(cut.reshape(label.shape), cv2.DIST_L2, 5) <= 6 * scale
    return round(100 * float(near[edge].mean()), 1)


def hex_of(lab, deeper=True):
    lab = np.array(lab, np.float32)
    if deeper:                                                # an outline a bit darker than its fill shows on white
        lab[0] -= 25 if lab[0] > 80 else 15 if lab[0] > 55 else 5
    rgb = cv2.cvtColor(np.float32([[lab]]), cv2.COLOR_LAB2RGB)[0, 0]
    return "#%02x%02x%02x" % tuple(int(round(float(v))) for v in np.clip(rgb, 0, 1) * 255)


def colour_layers(photo, background=None):
    """photo: uint8 RGB. background: the background colour as Lab, or None.
    Returns (layers, info). layers: [(hex, lab, shape area px, rgba)], big areas first. info: {"shapes": how many,
    "found": % of the photo's visible edges that were found, "label", "layer",
    "background": the background colour found in the photo (Lab) or None,
    "inside": alpha (uint8) of the background-coloured areas inside the design, or None}."""
    label, colours, areas, is_line = find_shapes(photo)
    is_bg, bg = background_of(label, colours, areas, background)
    layer, centres = group_colours(colours, areas, ~is_bg)
    on = outlines(label, layer, is_line)
    owner = np.where(on, layer[label], -1)
    out = []
    for n, lab in enumerate(centres):
        mine = owner == n
        shapes = np.flatnonzero(layer == n)
        # a layer of thin lines is the line itself: it keeps its exact colour
        thin = areas[shapes][is_line[shapes]].sum() > 0.5 * areas[shapes].sum()
        colour = hex_of(lab, deeper=not thin)
        alpha = cv2.GaussianBlur(mine.astype(np.float32) * 255, (0, 0), 0.6)
        rgba = np.zeros((*label.shape, 4), np.uint8)
        rgba[..., :3] = [int(colour[k:k + 2], 16) for k in (1, 3, 5)]
        rgba[..., 3] = np.where(alpha > 8, alpha + 0.5, 0)
        out.append((colour, lab, int(areas[shapes].sum()), rgba))
    inner = inside_of(label, areas, is_bg)
    inside = None
    if inner.any():
        alpha = cv2.GaussianBlur(inner[label].astype(np.float32) * 255, (0, 0), 0.6)
        inside = np.where(alpha > 8, alpha + 0.5, 0).astype(np.uint8)
    return out, {"shapes": int((~is_bg).sum()), "inside": inside, "found": edges_found(photo, label), "label": label,
                 "layer": layer, "background": bg}
