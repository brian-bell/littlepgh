"""Stitch an area's tiles straight into a Deep Zoom pyramid, a few tiles at a time.

  python3 suburb/pyramid.py <area> drawn|render [--region core] [--dzi-tile 1024]

Writes site/<area>/tiles/<layer>.dzi and <layer>_files/. The whole township is several gigapixels,
far more than fits in memory, so this never builds the full mosaic:

1. Seams. For each tile, the cut through its overlap with the tile to its left and the tile above
   follows the path where the two pictures agree most (as in stitch.py). Only the cut positions
   are kept, one number per row or column.
2. Base level. Each output tile is composited from the few source tiles that cover it, in row and
   column order, using the cuts with a short feather.
3. Upper levels. Each is made by halving the level below, four tiles at a time.

Output tiles that no source tile covers are not written (the viewer shows the background there),
which keeps the file count down for an irregular boundary. For the drawn layer, tiles not drawn
yet fall back to the 3D render, scaled up.
"""
import argparse, json, math, os, sys, time
from collections import OrderedDict

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(__file__))
from geo import ROOT, load_area, load_grid
from run import selection

Image.MAX_IMAGE_PIXELS = None
FEATHER = 14
BG = (233, 228, 216)


def box_blur(a, k):
    pad = k // 2
    for axis in (0, 1):
        c = np.cumsum(np.pad(a, [(pad + 1, pad) if i == axis else (0, 0) for i in (0, 1)], mode="edge"), axis=axis)
        a = (np.take(c, range(k, c.shape[axis]), axis=axis) - np.take(c, range(0, c.shape[axis] - k), axis=axis)) / k
    return a


def seam(cost):
    """Lowest-cost top-to-bottom path through cost[h, w]; returns the column for each row."""
    h, w = cost.shape
    acc = cost.copy()
    for y in range(1, h):
        prev = acc[y - 1]
        acc[y] += np.minimum(prev, np.minimum(np.concatenate(([np.inf], prev[:-1])), np.concatenate((prev[1:], [np.inf]))))
    path = np.empty(h, dtype=np.int64)
    x = int(np.argmin(acc[-1]))
    for y in range(h - 1, -1, -1):
        path[y] = x
        if y:
            lo, hi = max(0, x - 1), min(w, x + 2)
            x = lo + int(np.argmin(acc[y - 1, lo:hi]))
    return path


def ramp(dist):
    return np.clip(dist / (2.0 * FEATHER) + 0.5, 0.0, 1.0)


class Sources:
    def __init__(self, area, layer, names, T, cache=16):
        self.area, self.layer, self.T = area, layer, T
        self.names, self.cache, self.max = names, OrderedDict(), cache

    def path(self, n):
        p = self.area / "out" / self.layer / f"{n}.png"
        if not p.exists() and self.layer == "drawn":
            p = self.area / "out" / "render" / f"{n}.png"
        return p if p.exists() else None

    def get(self, n):
        if n in self.cache:
            self.cache.move_to_end(n)
            return self.cache[n]
        p = self.path(n)
        im = None
        if p:
            im = Image.open(p).convert("RGB")
            if im.size != (self.T, self.T):
                im = im.resize((self.T, self.T), Image.LANCZOS)
            im = np.asarray(im)
        self.cache[n] = im
        if len(self.cache) > self.max:
            self.cache.popitem(last=False)
        return im


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("area")
    ap.add_argument("layer", choices=["drawn", "render"])
    ap.add_argument("--region")
    ap.add_argument("--dzi-tile", type=int, default=1024)
    a = ap.parse_args()
    t0 = time.time()
    area, cfg = load_area(a.area)
    grid = load_grid(area)
    _, sel = selection(grid, a.region, None)
    pos = {f"{t['r']}_{t['c']}": (t["r"], t["c"]) for t in grid["tiles"] if f"{t['r']}_{t['c']}" in sel}
    src = Sources(area, a.layer, pos, 0)
    have = {n for n in pos if src.path(n)}
    if not have:
        sys.exit(f"no {a.layer} tiles found for this selection")
    T = max(Image.open(src.path(n)).width for n in have) if a.layer == "drawn" else cfg["renderPx"]
    src.T = T
    O = round(cfg["overlapPx"] * T / cfg["renderPx"])
    step = T - O
    r0, c0 = min(pos[n][0] for n in have), min(pos[n][1] for n in have)
    r1, c1 = max(pos[n][0] for n in have), max(pos[n][1] for n in have)
    W, H = (c1 - c0) * step + T, (r1 - r0) * step + T
    at = {pos[n]: n for n in have}

    # 1. seams
    cuts = {}
    for (r, c), n in sorted(at.items()):
        me, left, up = None, at.get((r, c - 1)), at.get((r - 1, c))
        cl = cu = None
        if left or up:
            me = src.get(n).astype(np.float32)
        if left:
            diff = box_blur(np.abs(me[:, :O] - src.get(left)[:, T - O:].astype(np.float32)).sum(axis=2), 9)
            cl = seam(diff)
        if up:
            diff = box_blur(np.abs(me[:O, :] - src.get(up)[T - O:, :].astype(np.float32)).sum(axis=2), 9)
            cu = seam(diff.T)
        cuts[n] = (cl, cu)
    print(f"{len(have)} tiles of {T} px, seams in {time.time() - t0:.0f}s; mosaic {W} x {H}", flush=True)

    # 2. base level, walked column band by column band so the source cache stays small
    D = a.dzi_tile
    levels = math.ceil(math.log2(max(W, H))) + 1
    top = levels - 1
    out = ROOT / "site" / area.name / "tiles"
    files = out / f"{a.layer}_files"
    if files.exists():
        import shutil
        shutil.rmtree(files)
    written = {}
    nx, ny = math.ceil(W / D), math.ceil(H / D)
    (files / str(top)).mkdir(parents=True, exist_ok=True)
    for tx in range(nx):
        for ty in range(ny):
            X0, Y0 = tx * D, ty * D
            X1, Y1 = min(W, X0 + D), min(H, Y0 + D)
            cs = range(max(0, (X0 - T) // step + 1), min(c1 - c0, (X1 - 1) // step) + 1)
            rs = range(max(0, (Y0 - T) // step + 1), min(r1 - r0, (Y1 - 1) // step) + 1)
            canvas = np.zeros((Y1 - Y0, X1 - X0, 3), dtype=np.float32)
            filled = np.zeros((Y1 - Y0, X1 - X0), dtype=bool)
            for r in rs:
                for c in cs:
                    n = at.get((r + r0, c + c0))
                    if not n:
                        continue
                    x0, y0 = c * step, r * step
                    ix0, iy0, ix1, iy1 = max(X0, x0), max(Y0, y0), min(X1, x0 + T), min(Y1, y0 + T)
                    if ix1 <= ix0 or iy1 <= iy0:
                        continue
                    img = src.get(n)[iy0 - y0:iy1 - y0, ix0 - x0:ix1 - x0].astype(np.float32)
                    xs = np.arange(ix0 - x0, ix1 - x0)[None, :]
                    ys = np.arange(iy0 - y0, iy1 - y0)[:, None]
                    m = np.ones((iy1 - iy0, ix1 - ix0), dtype=np.float32)
                    cl, cu = cuts[n]
                    if cl is not None:
                        m *= ramp(xs - cl[iy0 - y0:iy1 - y0, None])
                    if cu is not None:
                        m *= ramp(ys - cu[None, ix0 - x0:ix1 - x0])
                    sub = (slice(iy0 - Y0, iy1 - Y0), slice(ix0 - X0, ix1 - X0))
                    m = np.where(filled[sub], m, 1.0)[:, :, None]
                    canvas[sub] = img * m + canvas[sub] * (1 - m)
                    filled[sub] = True
            if not filled.any():
                continue
            canvas[~filled] = BG
            Image.fromarray(np.clip(canvas + 0.5, 0, 255).astype(np.uint8)).save(files / str(top) / f"{tx}_{ty}.jpg", quality=88)
            written[(top, tx, ty)] = True

    # 3. upper levels
    lw, lh = W, H
    for level in range(top - 1, -1, -1):
        cw, ch = lw, lh
        lw, lh = math.ceil(lw / 2), math.ceil(lh / 2)
        (files / str(level)).mkdir(parents=True, exist_ok=True)
        for tx in range(math.ceil(lw / D)):
            for ty in range(math.ceil(lh / D)):
                kids = [(2 * tx + i, 2 * ty + j) for j in (0, 1) for i in (0, 1) if (level + 1, 2 * tx + i, 2 * ty + j) in written]
                if not kids:
                    continue
                w2, h2 = min(2 * D, cw - 2 * tx * D), min(2 * D, ch - 2 * ty * D)
                im = Image.new("RGB", (w2, h2), BG)
                for kx, ky in kids:
                    im.paste(Image.open(files / str(level + 1) / f"{kx}_{ky}.jpg"), ((kx - 2 * tx) * D, (ky - 2 * ty) * D))
                im.resize((math.ceil(w2 / 2), math.ceil(h2 / 2)), Image.LANCZOS).save(files / str(level) / f"{tx}_{ty}.jpg", quality=88)
                written[(level, tx, ty)] = True

    (out / f"{a.layer}.dzi").write_text(
        f'<?xml version="1.0" encoding="UTF-8"?><Image xmlns="http://schemas.microsoft.com/deepzoom/2008" '
        f'Format="jpg" Overlap="0" TileSize="{D}"><Size Width="{W}" Height="{H}"/></Image>')
    size = sum(p.stat().st_size for p in files.rglob("*.jpg"))
    print(f"{a.layer}: {W} x {H} px, {levels} levels, {len(written)} files, {size / 1e6:.0f} MB, {time.time() - t0:.0f}s -> {out}")


if __name__ == "__main__":
    main()
