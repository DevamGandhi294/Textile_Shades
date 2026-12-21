"""Measures the colour layers on the test design (make_layer_test.py), where the right answer is known.

    python tools/score_layers.py [folder for pictures]

For each of the 12 cells, for the method in use (region_layers.py) and the older one (colour_black_outlines.py):
   outlined  % of the edges of all shapes that have an outline in THAT shape's own colour (each shape counts the same)
   wrong     % of the drawn outline pixels whose colour belongs to no shape near them (the client's complaint)
The older method needs the AI's black drawing. Here it gets one made from the right answer, so it is judged on its
colouring only: once perfect (better than a real AI drawing) and once with small gaps in the lines.
"""
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import colour_black_outlines  # noqa: E402
import make_layer_test  # noqa: E402
import region_layers  # noqa: E402

NEAR = 6        # px at the working size: an outline this close to a shape's edge is that edge's outline
MATCH = 18.0    # Lab distance: an outline this close to one of the shape's colours has its colour


def truth(ids, lab):
    """Per shape: where its edge is, and the colours it has (a gradient has many)."""
    k = np.ones((3, 3), np.uint8)
    out = {}
    for s in np.unique(ids[ids > 0]):
        m = (ids == s).astype(np.uint8)
        x, y, w, h = cv2.boundingRect(m)
        box = np.s_[max(0, y - 9):y + h + 9, max(0, x - 9):x + w + 9]
        m = m[box]
        inner = cv2.erode(m, k, iterations=2)
        px = lab[box][(inner if inner.sum() > 20 else m) > 0]
        out[s] = box, (m > 0) & (cv2.erode(m, k) == 0), px[:: max(1, len(px) // 300)]
    return out


def score(layers, ids, where, lab):
    shapes = truth(ids, lab)
    cells = len(make_layer_test.CASES)
    disc = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * NEAR + 1,) * 2)
    good = np.zeros(ids.shape, bool)
    per_cell = [[] for _ in range(cells)]
    on = [rgba[..., 3] > 127 for _, _, _, rgba in layers]
    for s, (box, edge, colours) in shapes.items():
        mine = np.zeros(edge.shape, bool)
        for (_, c, _, _), o in zip(layers, on):
            if region_layers._dist(colours, np.asarray(c)).min() < MATCH:
                mine |= o[box]
        near = cv2.dilate(mine.astype(np.uint8), disc) > 0
        per_cell[int(where[box][edge][0])].append((edge & near).sum() / edge.sum())
        good[box] |= mine & (cv2.dilate(edge.astype(np.uint8), disc) > 0)
    drawn = np.any(on, axis=0)
    rows = []
    for k in range(cells):
        d = drawn & (where == k)
        rows.append((100 * np.mean(per_cell[k]), 100 * (d & ~good).sum() / max(1, d.sum())))
    return rows


def ai_like_drawing(ids, gaps):
    rng = np.random.default_rng(1)
    line = cv2.morphologyEx(ids.astype(np.float32), cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8)) > 0
    ys, xs = np.nonzero(line)
    for n in rng.choice(len(ys), len(ys) // 600 if gaps else 0, replace=False):
        line[max(0, ys[n] - 5):ys[n] + 5, max(0, xs[n] - 5):xs[n] + 5] = False
    return np.where(line, 0, 255).astype(np.uint8)[..., None].repeat(3, axis=2)


def picture(layers, shape):
    page = np.full((*shape, 3), 255, np.float32)
    for _, _, _, rgba in layers:
        a = rgba[..., 3:4].astype(np.float32) / 255
        page = page * (1 - a) + rgba[..., :3] * a
    return page.astype(np.uint8)


def prepare():
    rgb, ids, where = make_layer_test.make()
    size = (2400, 1800)                                        # the working size of the website
    photo = cv2.resize(rgb, size, interpolation=cv2.INTER_CUBIC)
    ids = cv2.resize(ids, size, interpolation=cv2.INTER_NEAREST)
    where = cv2.resize(where, size, interpolation=cv2.INTER_NEAREST)
    lab = region_layers.lab_of(photo)
    cream = region_layers.lab_of(np.uint8([[make_layer_test.CREAM]]))[0, 0]
    return size, photo, ids, where, lab, cream


def score_now():
    """(outlined %, wrong %) of every cell for the method in use."""
    _, photo, ids, where, lab, cream = prepare()
    return score(region_layers.colour_layers(photo, cream)[0], ids, where, lab)


def main(folder=None):
    size, photo, ids, where, lab, cream = prepare()
    t = time.time()
    new, info = region_layers.colour_layers(photo, cream)
    took = time.time() - t
    columns = {}
    for title, gaps in (("OLDER, perfect lines", False), ("OLDER, small gaps", True)):
        old = colour_black_outlines.colour_layers(photo[..., ::-1].copy(), ai_like_drawing(ids, gaps), cream)
        columns[title] = [(h, c, a, cv2.cvtColor(p, cv2.COLOR_BGRA2RGBA)) for h, c, a, p in old]
    columns["NOW"] = new
    scores = {title: score(layers, ids, where, lab) for title, layers in columns.items()}
    print(" " * 24 + "".join(f"{t:>24}" for t in scores) + "\n" + " " * 24 + "       outlined    wrong" * len(scores))
    for k, name in enumerate(make_layer_test.CASES + ["AVERAGE"]):
        row = [s[k] if k < len(s) else np.mean(s, 0) for s in scores.values()]
        print(f"{name:24}" + "".join(f"{x[0]:14.1f}%{x[1]:8.1f}%" for x in row))
    print(f"layers: {[len(x) for x in columns.values()]}, shapes now {info['shapes']} "
          f"(right answer {len(np.unique(ids)) - 1}), edges found {info['found']}%, {took:.0f} s")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        for name, layers in columns.items():
            cv2.imwrite(str(Path(folder) / f"{name}.png"), picture(layers, size[::-1])[..., ::-1])
    return scores["NOW"]


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
