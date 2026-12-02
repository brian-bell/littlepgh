"""Join tiles into one image, cutting each overlap along the path where the two tiles agree most.

  python3 stitch.py render   -> out/mosaic_render.jpg + site/tiles/render.dzi  (plain 3D render)
  python3 stitch.py drawn    -> out/mosaic_drawn.jpg  + site/tiles/drawn.dzi   (illustration)
  python3 stitch.py depth    -> out/depth_mosaic.png  (24-bit packed depth, no seam search)

Also writes a Deep Zoom pyramid per layer for the OpenSeadragon viewer.
"""
import json, math, sys
from pathlib import Path
import numpy as np
from PIL import Image

Image.MAX_IMAGE_PIXELS = None
ROOT = Path(__file__).resolve().parent
CFG = json.loads((ROOT / "config.json").read_text())
FEATHER = 14  # pixels softened on either side of a seam


def box_blur(a, k):
    """Cheap separable box blur on a 2D array."""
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
        left = np.concatenate(([np.inf], prev[:-1]))
        right = np.concatenate((prev[1:], [np.inf]))
        acc[y] += np.minimum(prev, np.minimum(left, right))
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


def stitch(layer):
    g, rp, ov = CFG["grid"], CFG["renderPx"], CFG["overlapPx"]
    src = ROOT / "out" / layer
    tiles = {}
    for r in range(g["rows"]):
        for c in range(g["cols"]):
            p = src / f"{r}_{c}.png"
            if not p.exists() and layer == "drawn":   # not drawn yet: show the 3D render there
                p = ROOT / "out" / "render" / f"{r}_{c}.png"
            if p.exists():
                tiles[(r, c)] = Image.open(p).convert("RGB")
    if not tiles:
        sys.exit(f"no tiles in {src}")
    T = max(im.width for im in tiles.values()) if layer != "depth" else rp
    scale = T / rp
    O = round(ov * scale)
    step = T - O
    W, H = step * (g["cols"] - 1) + T, step * (g["rows"] - 1) + T
    canvas = np.zeros((H, W, 3), dtype=np.float32)
    filled = np.zeros((H, W), dtype=bool)
    resample = Image.NEAREST if layer == "depth" else Image.LANCZOS
    for (r, c), im in sorted(tiles.items()):
        if im.size != (T, T):
            im = im.resize((T, T), resample)
        a = np.asarray(im, dtype=np.float32)
        x0, y0 = c * step, r * step
        mask = np.ones((T, T), dtype=np.float32)
        if layer != "depth":
            cur = canvas[y0:y0 + T, x0:x0 + T]
            diff = box_blur(np.abs(a - cur).sum(axis=2), 9)
            xs, ys = np.arange(T)[None, :], np.arange(T)[:, None]
            if c > 0 and filled[y0 + T // 2, x0 + O // 2]:
                path = seam(diff[:, :O])                 # column of the cut for each row
                mask *= ramp(xs - path[:, None])
            if r > 0 and filled[y0 + O // 2, x0 + T // 2]:
                path = seam(diff[:O, :].T)               # row of the cut for each column
                mask *= ramp(ys - path[None, :])
            mask = np.where(filled[y0:y0 + T, x0:x0 + T], mask, 1.0)
        elif layer == "depth":
            mask = np.where(filled[y0:y0 + T, x0:x0 + T], 0.0, 1.0)  # first tile wins; depth must not blend
        m = mask[:, :, None]
        canvas[y0:y0 + T, x0:x0 + T] = a * m + canvas[y0:y0 + T, x0:x0 + T] * (1 - m)
        filled[y0:y0 + T, x0:x0 + T] = True
    return Image.fromarray(np.clip(canvas + 0.5, 0, 255).astype(np.uint8))


def deep_zoom(im, dst, name, tile=1024):
    """Write a Deep Zoom (.dzi) pyramid: <dst>/<name>.dzi and <dst>/<name>_files/<level>/<col>_<row>.jpg"""
    levels = math.ceil(math.log2(max(im.size))) + 1
    (dst / f"{name}.dzi").parent.mkdir(parents=True, exist_ok=True)
    (dst / f"{name}.dzi").write_text(
        f'<?xml version="1.0" encoding="UTF-8"?><Image xmlns="http://schemas.microsoft.com/deepzoom/2008" '
        f'Format="jpg" Overlap="0" TileSize="{tile}"><Size Width="{im.width}" Height="{im.height}"/></Image>')
    cur, n = im, 0
    for level in range(levels - 1, -1, -1):
        if max(cur.size) > tile or level == levels - 1 or level >= levels - 4:
            d = dst / f"{name}_files" / str(level)
            d.mkdir(parents=True, exist_ok=True)
            for ty in range(math.ceil(cur.height / tile)):
                for tx in range(math.ceil(cur.width / tile)):
                    cur.crop((tx * tile, ty * tile, min(cur.width, (tx + 1) * tile), min(cur.height, (ty + 1) * tile))) \
                       .save(d / f"{tx}_{ty}.jpg", quality=88)
                    n += 1
        cur = cur.resize((max(1, math.ceil(cur.width / 2)), max(1, math.ceil(cur.height / 2))), Image.LANCZOS)
    return n


if __name__ == "__main__":
    layer = sys.argv[1] if len(sys.argv) > 1 else "drawn"
    out = stitch(layer)
    if layer == "depth":
        out.save(ROOT / "out" / "depth_mosaic.png")
        print("depth mosaic", out.size)
    else:
        out.save(ROOT / "out" / f"mosaic_{layer}.jpg", quality=92)
        n = deep_zoom(out, ROOT / "site" / "tiles", layer)
        print(layer, "mosaic", out.size, "deep zoom tiles", n)
