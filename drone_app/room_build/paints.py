"""Draws the patterns on things: carpet, wood, bed sheet and so on. All made from noise and lines
by this file, never from a photo. Each one repeats without a seam."""

import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

rng = np.random.default_rng(7)


def noise(size, cells, seed=0):
    """Soft random hills from 0 to 1, with `cells` of them across (x, y)."""
    r = np.random.default_rng(seed)
    cx, cy = cells
    grid = r.random((cy, cx))
    w, h = size
    x, y = np.arange(w) * cx / w, np.arange(h) * cy / h
    xi, yi = x.astype(int), y.astype(int)
    fx, fy = x - xi, y - yi
    fx, fy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
    a = grid[np.ix_(yi % cy, xi % cx)]
    b = grid[np.ix_(yi % cy, (xi + 1) % cx)]
    c = grid[np.ix_((yi + 1) % cy, xi % cx)]
    d = grid[np.ix_((yi + 1) % cy, (xi + 1) % cx)]
    top, low = a + (b - a) * fx, c + (d - c) * fx
    return top + (low - top) * fy[:, None]


def hills(size, cells, seed, layers=5, less=0.55):
    total, weight, out = 0.0, 1.0, 0.0
    for n in range(layers):
        k = 2 ** n
        if cells[0] * k > size[0] or cells[1] * k > size[1]:
            break
        out = out + weight * noise(size, (cells[0] * k, cells[1] * k), seed + n)
        total += weight
        weight *= less
    return out / total


def even(a):
    a = a - np.percentile(a, 1)
    return np.clip(a / np.percentile(a, 99), 0, 1)


def colors(a, *stops):
    """0 to 1 becomes a color between the stops (place, '#rrggbb')."""
    places = [p for p, _ in stops]
    rgb = np.array([[int(c[i:i + 2], 16) for i in (1, 3, 5)] for _, c in stops], float)
    return np.stack([np.interp(a, places, rgb[:, k]) for k in range(3)], -1)


def picture(rgb):
    return Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8))


def carpet(n=1024):
    """Cut pile seen from above: thousands of yarn ends, light on top and dark in between."""
    height = np.zeros((n, n))
    r = 9
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
    count = n * n // 15
    px, py = rng.integers(0, n, count), rng.integers(0, n, count)
    size, tall = rng.uniform(2.0, 4.2, count), rng.uniform(0.45, 1.0, count)
    turn, long = rng.uniform(0, math.pi, count), rng.uniform(1.0, 1.7, count)
    for k in range(count):
        c, s = math.cos(turn[k]), math.sin(turn[k])
        u, v = (xx * c + yy * s) / long[k], -xx * s + yy * c
        bump = tall[k] * np.clip(1 - (u * u + v * v) / size[k] ** 2, 0, 1) ** 0.6
        ix, iy = (px[k] + xx) % n, (py[k] + yy) % n
        height[iy, ix] = np.maximum(height[iy, ix], bump)
    slope = np.roll(height, 2, 1) - np.roll(height, -2, 1) + np.roll(height, 2, 0) - np.roll(height, -2, 0)
    shade = 0.46 + 0.54 * height ** 0.8 - 0.12 * slope + 0.10 * (hills((n, n), (5, 5), 3) - 0.5)
    return picture(colors(np.clip(shade, 0, 1), (0, '#85745f'), (0.4, '#a8957f'), (0.8, '#c3b19d'), (1, '#d3c4b2')))


def plaster(n=1024):
    """The ceiling: knocked-down plaster, flat islands with lit and shaded edges."""
    a = np.clip((hills((n, n), (22, 22), 11, 4) - 0.47) * 14, 0, 1)
    a = np.asarray(picture(np.repeat(a[..., None] * 255, 3, -1)).filter(ImageFilter.GaussianBlur(1.6)))[..., 0] / 255
    slope = np.roll(a, 2, 1) - np.roll(a, -2, 1) + np.roll(a, 2, 0) - np.roll(a, -2, 0)
    return picture(np.repeat((238 + 13 * slope + 3 * a)[..., None], 3, -1) * np.array([1.0, 0.992, 0.975]))


def paintwork(n=512):
    """Rolled wall paint: the faint orange-peel of a roller."""
    a = hills((n, n), (64, 64), 21, 3)
    slope = np.roll(a, 1, 1) - np.roll(a, -1, 1) + np.roll(a, 1, 0) - np.roll(a, -1, 0)
    return picture(np.repeat((226 + 16 * slope)[..., None], 3, -1) * np.array([1.0, 0.985, 0.962]))


def wood(dark, mid, light, seed, n=1024, rings=2.6, pores=0.5):
    """Grain along x."""
    wave = hills((n, n), (1, 4), seed, 3)
    bands = 0.5 + 0.5 * np.sin(2 * math.pi * (wave * rings + np.linspace(0, 9, n, endpoint=False)[:, None]))
    fine = hills((n, n), (4, 170), seed + 9, 2)
    line = np.clip((hills((n, n), (16, 256), seed + 17, 2) - 0.62) * 6, 0, 1)
    a = np.clip(0.5 * bands ** 1.6 + 0.5 * fine - pores * 0.35 * line, 0, 1)
    return picture(colors(even(a), (0, dark), (0.5, mid), (1, light)))


def sheet(n=1024):
    """Sage green cotton with white sprigs."""
    weave = 0.5 + 0.25 * np.sin(np.arange(n) * math.pi / 2)[:, None] + 0.25 * np.sin(np.arange(n) * math.pi / 2)[None]
    base = picture(colors(0.55 + 0.25 * weave + 0.3 * (hills((n, n), (6, 6), 31) - 0.5), (0, '#5f7a6b'), (1, '#93ab9b')))
    big = base.resize((n * 2, n * 2), Image.LANCZOS)
    pen = ImageDraw.Draw(big)
    r, N = np.random.default_rng(5), n * 2

    def everywhere(draw):
        for ox in (-N, 0, N):
            for oy in (-N, 0, N):
                draw(ox, oy)

    for gx in range(5):
        for gy in range(5):
            x, y = (gx + r.uniform(0.2, 0.8)) * N / 5, (gy + r.uniform(0.2, 0.8)) * N / 5
            way, bend, ends = r.uniform(0, 2 * math.pi), r.uniform(-0.035, 0.035), []
            points = [(x, y)]
            for k in range(44):
                way += bend + r.uniform(-0.04, 0.04)
                x, y = x + 8 * math.cos(way), y + 8 * math.sin(way)
                points.append((x, y))
                if k % 7 == 3:
                    side = way + (1 if (k // 7) % 2 else -1) * r.uniform(0.6, 1.1)
                    ends.append((x, y, x + 42 * math.cos(side), y + 42 * math.sin(side)))
            everywhere(lambda ox, oy: pen.line([(a + ox, b + oy) for a, b in points], '#e4eae2', 4))
            for x0, y0, x1, y1 in ends:
                everywhere(lambda ox, oy: pen.line([(x0 + ox, y0 + oy), (x1 + ox, y1 + oy)], '#dbe3da', 3))
                for p in range(5):
                    t = p * 2 * math.pi / 5
                    cx, cy = x1 + 8 * math.cos(t), y1 + 8 * math.sin(t)
                    everywhere(lambda ox, oy: pen.ellipse([cx + ox - 6, cy + oy - 6, cx + ox + 6, cy + oy + 6], '#f3f4ee'))
    return big.resize((n, n), Image.LANCZOS)


def fleece(n=768):
    """A heathered grey plush blanket."""
    a = 0.55 * hills((n, n), (90, 90), 41, 3) + 0.25 * hills((n, n), (200, 24), 45, 2) + 0.2 * hills((n, n), (9, 9), 47)
    return picture(colors(even(a), (0, '#59555a'), (0.45, '#9b969b'), (1, '#dcd8da')))


def cloth(n=512):
    """Office chair fabric."""
    y, x = np.mgrid[0:n, 0:n]
    a = 0.5 + 0.3 * np.sin(x * math.pi / 8) * np.sin(y * math.pi / 8) + 0.5 * (hills((n, n), (64, 64), 51, 3) - 0.5)
    return picture(colors(np.clip(a, 0, 1), (0, '#35343a'), (1, '#74727a')))


def board(n=512):
    """Cardboard, with the faint lines of its flutes."""
    a = 0.5 + 0.12 * np.sin(np.arange(n) * 2 * math.pi * 48 / n)[None] + 0.7 * (hills((n, n), (8, 30), 61) - 0.5)
    return picture(colors(np.clip(a, 0, 1), (0, '#84603d'), (1, '#c49a6c')))


PICTURES = {
    'carpet': carpet, 'ceiling': plaster, 'wall': paintwork, 'sheet': sheet, 'fleece': fleece, 'cloth': cloth, 'board': board,
    'oak': lambda: wood('#7c4522', '#985a2f', '#ad6f3f', 71),
    'cherry': lambda: wood('#260d0a', '#34130e', '#431a13', 81, pores=0.3),
}
