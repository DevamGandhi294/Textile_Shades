"""Draws ONE textile design that holds every hard case of the colour layers (region_layers.py), plus the right answer.

    python tools/make_layer_test.py [folder]      (default: samples)

Writes 08_layer_test.png. make() also gives the shape every pixel belongs to, so tools/score_layers.py can measure
the layers instead of judging them by eye. 12 cells, left to right, top to bottom:
   1 flat flower, same-colour petals touching   2 gradient petals and leaves     3 watercolour, soft edges
   4 tiny dots and thin stems                   5 overlapping flowers            6 dark background
   7 fabric weave                               8 blurred, low-quality photo     9 black-outlined design
  10 outline-only design                       11 big colour around small ones  12 pale on pale, holes
"""
import sys
from pathlib import Path

import cv2
import numpy as np

CELL, COLS, ROWS, SS = 400, 4, 3, 3            # cell size in px, grid, supersampling (smooth edges)
CREAM = (246, 238, 220)
CASES = ["flat, petals touching", "gradients", "watercolour", "dots and stems", "overlapping", "dark background",
         "fabric weave", "blurred photo", "black outlines", "outline only", "big beside small", "pale and holes"]


class Cell:
    """One test cell: a picture and a map of shapes (0 = background), both drawn at SS times the size."""

    def __init__(self, background=CREAM):
        n = CELL * SS
        self.rgb = np.full((n, n, 3), background, np.float32)
        self.count = int(tuple(background) != CREAM)             # a panel of another colour is a shape of its own
        self.ids = np.full((n, n), self.count, np.int32)
        self.yy, self.xx = np.mgrid[0:n, 0:n].astype(np.float32) / SS

    def shape(self, mask, colour, colour2=None, centre=None, reach=1.0, new=True):
        """Paint a shape; with colour2 it is a gradient from colour (at `centre`) to colour2 (`reach` px away)."""
        if new:
            self.count += 1
        mask = mask > 0
        self.ids[mask] = self.count
        c = np.float32(colour)
        if colour2 is None:
            self.rgb[mask] = c
        else:
            t = np.clip(np.hypot(self.xx - centre[0], self.yy - centre[1]) / reach, 0, 1)[..., None]
            self.rgb[mask] = (c * (1 - t) + np.float32(colour2) * t)[mask]

    def blank(self):
        return np.zeros(self.ids.shape, np.uint8)

    def ellipse(self, x, y, a, b, angle=0, width=-1):
        m = self.blank()
        t = -1 if width < 0 else max(1, round(width * SS))
        cv2.ellipse(m, (round(x * SS), round(y * SS)), (round(a * SS), round(b * SS)), angle, 0, 360, 1, t)
        return m

    def curve(self, points, width):
        """A smooth line through the points (quadratic pieces)."""
        p = np.float32(points)
        t = np.linspace(0, 1, 60)[:, None]
        line = np.vstack([(1 - t) ** 2 * p[i] + 2 * t * (1 - t) * p[i + 1] + t ** 2 * p[i + 2]
                          for i in range(0, len(p) - 2, 2)])
        m = self.blank()
        cv2.polylines(m, [np.round(line * SS).astype(np.int32)], False, 1, max(1, round(width * SS)))
        return m

    def leaf(self, x, y, length, width, angle):
        s = np.linspace(0, np.pi, 50)
        side = np.sin(s) ** 1.3 * width / 2
        along = np.linspace(-length / 2, length / 2, 50)
        pts = np.vstack([np.c_[along, side], np.c_[along[::-1], -side[::-1]]])
        a = np.deg2rad(angle)
        pts = pts @ np.float32([[np.cos(a), np.sin(a)], [-np.sin(a), np.cos(a)]]) + (x, y)
        m = self.blank()
        cv2.fillPoly(m, [np.round(pts * SS).astype(np.int32)], 1)
        return m

    def flower(self, x, y, r, colour, centre, petals=5, colour2=None, turn=0, seam=None):
        for k in range(petals):
            a = 2 * np.pi * k / petals + turn
            px, py = x + np.cos(a) * r * 0.55, y + np.sin(a) * r * 0.55
            petal = self.ellipse(px, py, r * 0.48, r * 0.34, np.rad2deg(a))
            # petals with no line between them are ONE visible shape: nobody could tell them apart
            self.shape(petal, colour, colour2, (x, y), r, new=bool(seam) or k == 0)
            if seam:                                              # a thin darker rim, so touching petals can be told apart
                inner = cv2.erode(petal, np.ones((3, 3), np.uint8), iterations=round(1.0 * SS))
                self.shape((petal > 0) & (inner == 0), seam, new=False)
        self.shape(self.ellipse(x, y, r * 0.22, r * 0.22), centre)

    def done(self):
        n = CELL
        rgb = cv2.resize(self.rgb, (n, n), interpolation=cv2.INTER_AREA)
        return rgb, self.ids[SS // 2::SS, SS // 2::SS]


def cells(rng):
    c = Cell()                                                     # 1 flat, same-colour petals touching
    c.shape(c.leaf(90, 310, 130, 50, -40), (70, 130, 75))
    c.shape(c.leaf(315, 315, 130, 50, 40), (70, 130, 75))
    c.flower(200, 180, 130, (214, 62, 104), (240, 190, 60), seam=(160, 34, 72))
    yield c.done()

    c = Cell()                                                     # 2 gradients
    c.shape(c.leaf(80, 320, 150, 60, -35), (35, 95, 55), (165, 205, 120), (30, 355), 130)
    c.shape(c.leaf(325, 320, 150, 60, 35), (35, 95, 55), (165, 205, 120), (375, 355), 130)
    c.flower(200, 175, 140, (176, 28, 84), (235, 170, 40), colour2=(250, 190, 205), turn=0.3)
    yield c.done()

    c = Cell()                                                     # 3 watercolour: blotchy colour and soft edges
    c.shape(c.leaf(110, 300, 160, 70, -30), (110, 160, 120))
    c.shape(c.ellipse(150, 150, 80, 62, 20), (120, 130, 200))
    c.shape(c.ellipse(275, 210, 75, 58, -30), (225, 130, 120))
    rgb, ids = c.done()
    blotch = cv2.GaussianBlur(rng.normal(0, 1, (CELL, CELL)).astype(np.float32), (0, 0), 14)
    blotch = blotch / blotch.std() * 9
    yield cv2.GaussianBlur(rgb + blotch[..., None] * (ids > 0)[..., None], (0, 0), 1.6), ids

    c = Cell()                                                     # 4 dots and thin stems
    for pts, w in [([(30, 380), (120, 250), (70, 30)], 2.5), ([(200, 390), (160, 220), (230, 30)], 3.5),
                   ([(370, 380), (290, 260), (340, 40)], 5)]:
        c.shape(c.curve(pts, w), (92, 120, 60))
    for k in range(26):
        x, y, r = 30 + (k % 7) * 56 + (k // 7 % 2) * 24, 50 + (k // 7) * 92, 3 + k % 4 * 1.5
        c.shape(c.ellipse(x, y, r, r), [(205, 40, 50), (40, 80, 160)][k % 2])
    yield c.done()

    c = Cell()                                                     # 5 overlapping
    c.flower(140, 150, 115, (232, 150, 60), (120, 60, 40), turn=0.2)
    c.flower(265, 185, 115, (110, 70, 160), (245, 215, 90), turn=0.6)
    c.flower(185, 280, 105, (60, 150, 170), (250, 240, 225), turn=0.1)
    yield c.done()

    c = Cell((26, 30, 56))                                         # 6 dark background
    c.shape(c.leaf(95, 305, 140, 52, -40), (44, 84, 72))
    c.shape(c.leaf(310, 305, 140, 52, 40), (120, 40, 70))
    c.flower(200, 170, 125, (235, 215, 190), (200, 120, 40), turn=0.4, seam=(190, 160, 130))
    yield c.done()

    c = Cell()                                                     # 7 fabric weave
    c.shape(c.leaf(320, 300, 150, 60, 50), (60, 110, 100))
    c.flower(170, 180, 130, (190, 70, 50), (235, 200, 120), turn=0.5)
    rgb, ids = c.done()
    yy, xx = np.mgrid[0:CELL, 0:CELL]
    weave = np.where((xx // 2 + yy // 2) % 2 == 0, 1.0, -1.0) * 7 + rng.normal(0, 5, (CELL, CELL))
    yield rgb + weave[..., None], ids

    c = Cell()                                                     # 8 blurred, noisy, low-quality JPEG
    c.shape(c.leaf(90, 300, 150, 60, -50), (90, 130, 60))
    c.flower(220, 185, 130, (200, 90, 150), (250, 220, 120), turn=0.15)
    rgb, ids = c.done()
    bad = cv2.GaussianBlur(rgb, (0, 0), 2.0) + rng.normal(0, 4, rgb.shape)
    ok, jpg = cv2.imencode(".jpg", np.clip(bad, 0, 255).astype(np.uint8)[..., ::-1], [cv2.IMWRITE_JPEG_QUALITY, 35])
    yield cv2.imdecode(jpg, cv2.IMREAD_COLOR)[..., ::-1].astype(np.float32), ids

    c = Cell()                                                     # 9 black outlines around every fill
    parts = [(c.leaf(90, 305, 140, 60, -40), (130, 170, 80)), (c.leaf(315, 305, 140, 60, 40), (130, 170, 80))]
    for k in range(5):
        a = 2 * np.pi * k / 5 + 0.3
        parts.append((c.ellipse(200 + np.cos(a) * 70, 170 + np.sin(a) * 70, 60, 42, np.rad2deg(a)), (240, 150, 130)))
    parts.append((c.ellipse(200, 170, 28, 28), (90, 60, 130)))
    black = c.blank()
    for m, col in parts:
        c.shape(m, col)
        inner = cv2.erode(m, np.ones((3, 3), np.uint8), iterations=round(3 * SS))
        black[m > 0] = 0
        black[(m > 0) & (inner == 0)] = 1
    c.shape(black, (20, 18, 22))
    yield c.done()

    c = Cell((255, 255, 255))                                      # 10 coloured lines only, on white paper
    c.shape(c.ellipse(150, 170, 80, 125, -20, width=5), (230, 130, 30))
    c.shape(c.ellipse(265, 190, 70, 115, 25, width=5), (40, 130, 120))
    c.shape(c.ellipse(205, 185, 30, 30, 0, width=5), (200, 50, 120))
    c.shape(c.curve([(205, 390), (170, 340), (200, 300)], 4), (90, 70, 50))
    yield c.done()

    c = Cell()                                                     # 11 a big colour around small and similar ones
    c.shape(c.ellipse(200, 200, 180, 165), (170, 25, 40))
    c.shape(c.ellipse(130, 150, 55, 55), (245, 210, 90))
    c.shape(c.ellipse(130, 150, 32, 32), (40, 100, 150))
    c.shape(c.ellipse(130, 150, 12, 12), (250, 245, 235))
    c.shape(c.leaf(270, 150, 110, 40, 30), (60, 120, 70))
    c.shape(c.ellipse(150, 275, 45, 32, 20), (215, 80, 95))            # a lighter red on the red
    for k in range(6):
        c.shape(c.ellipse(225 + k * 22, 255 + (k % 2) * 22, 6, 6), (250, 170, 60))
    yield c.done()

    c = Cell()                                                     # 12 pale on pale, and background seen through holes
    c.shape(c.ellipse(140, 140, 95, 95), (214, 190, 160))
    c.ids[c.ellipse(140, 140, 45, 45) > 0] = 0                       # a hole: the background again
    c.rgb[c.ellipse(140, 140, 45, 45) > 0] = CREAM
    c.flower(280, 270, 110, (255, 255, 255), (240, 205, 110), seam=(222, 214, 208))
    c.shape(c.leaf(90, 320, 130, 50, -20), (222, 230, 205))
    yield c.done()


def make():
    """(rgb uint8, shapes int32: 0 = background, every shape its own number, cell number of every pixel)."""
    rng = np.random.default_rng(7)
    rgb = np.zeros((ROWS * CELL, COLS * CELL, 3), np.float32)
    ids = np.zeros(rgb.shape[:2], np.int32)
    where = np.zeros(rgb.shape[:2], np.int32)
    total = 0
    for k, (picture, shapes) in enumerate(cells(rng)):
        s = np.s_[k // COLS * CELL:(k // COLS + 1) * CELL, k % COLS * CELL:(k % COLS + 1) * CELL]
        rgb[s], where[s] = picture, k
        ids[s] = np.where(shapes > 0, shapes + total, 0)
        total += shapes.max()
    return np.clip(rgb + 0.5, 0, 255).astype(np.uint8), ids, where


def main(folder):
    rgb, ids, where = make()
    cv2.imwrite(str(Path(folder) / "08_layer_test.png"), rgb[..., ::-1])
    print(f"{rgb.shape[1]}x{rgb.shape[0]}, {len(np.unique(ids)) - 1} shapes -> {folder}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "samples")
