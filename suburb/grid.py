"""Lay out the tile grid and the chunks for an area.

  python3 suburb/grid.py <area folder>              e.g. cranberry

Reads <area>/area.json and <area>/data/boundary.geojson (suburb/sources.py) and writes
<area>/grid.json:

- tiles: every tile whose picture overlaps the township, by global row and column, with its
  screen centre (sx, sy) in metres, its chunk, and the regions it belongs to.
- chunks: blocks of chunk.cols x chunk.rows tiles. Each chunk is built and rendered as its own 3D
  scene, so a chunk is the unit of work that the runner resumes. Its rectangle in the map frame
  covers everything its tiles can see, given the area's elevation range.
- ortho: the straight-down photo tiles on their own grid in the map frame, and which ones each
  chunk needs. Neighbouring chunks share photo tiles, so each is rendered once.

Row 0 is the top of the picture (farthest from the viewer); rows and columns are fixed by the
township boundary, so a region drawn first keeps its tile names when the rest is added.
"""
import json, math, os, sys

import shapely
from shapely.geometry import shape, box
import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
from geo import Frame, load_area, step_m, tile_size_m

MARGIN = 20.0     # metres of scene beyond what the tiles strictly need


def region_polygon(frame, boundary_ab, spec):
    a, b = frame.ab_lonlat(spec["lon"], spec["lat"])
    e, n = frame.enu(spec["lon"], spec["lat"])
    h = spec["halfSize"]
    sq = shapely.Polygon([frame.ab(e + dx, n + dy) for dx, dy in ((-h, -h), (h, -h), (h, h), (-h, h))])
    return sq.intersection(boundary_ab)


def main(area_arg):
    area, cfg = load_area(area_arg)
    F = Frame(cfg)
    bnd = shape(json.loads((area / "data" / "boundary.geojson").read_text())["geometry"])
    bnd_ab = F.ab_geom(bnd)
    to_screen = lambda poly: shapely.transform(poly, lambda p: p * np.array([1.0, F.sinp]))   # at the datum
    bnd_scr = to_screen(bnd_ab)
    regions = {k: to_screen(region_polygon(F, bnd_ab, v)) for k, v in cfg.get("regions", {}).items()}

    T, S = tile_size_m(cfg), step_m(cfg)
    x0, y0, x1, y1 = bnd_scr.bounds
    c_lo, c_hi = math.floor((x0 - T / 2) / S), math.ceil((x1 + T / 2) / S)
    r_lo, r_hi = math.floor(-(y1 + T / 2) / S), math.ceil(-(y0 - T / 2) / S)
    min_frac = 0.02
    tiles = []
    for gr in range(r_lo, r_hi + 1):
        for gc in range(c_lo, c_hi + 1):
            sx, sy = gc * S, -gr * S
            rect = box(sx - T / 2, sy - T / 2, sx + T / 2, sy + T / 2)
            if rect.intersection(bnd_scr).area < min_frac * rect.area:
                continue
            tiles.append({"gr": gr, "gc": gc, "sx": sx, "sy": sy,
                          "regions": [k for k, p in regions.items() if rect.intersection(p).area > min_frac * rect.area]})
    r0, c0 = min(t["gr"] for t in tiles), min(t["gc"] for t in tiles)
    cc, cr = cfg["chunk"]["cols"], cfg["chunk"]["rows"]
    for t in tiles:
        t["r"], t["c"] = t.pop("gr") - r0, t.pop("gc") - c0
        t["chunk"] = f"{t['r'] // cr}_{t['c'] // cc}"

    # Chunk rectangles in the map frame. Screen y = b*sin(p) + z*cos(p), so for tiles spanning screen
    # y in [ylo, yhi] and heights z in [zlo, zhi] above the datum, b runs from
    # (ylo - zhi*cos p)/sin p to (yhi - zlo*cos p)/sin p.
    zlo, zhi = cfg["elevation"]["min"] - cfg["zDatum"], cfg["elevation"]["max"] - cfg["zDatum"]
    L = cfg["ortho"]["renderPx"] * cfg["ortho"]["metersPerPx"]
    chunks = {}
    for t in tiles:
        chunks.setdefault(t["chunk"], []).append(t)
    out_chunks = {}
    for cid, ts in sorted(chunks.items(), key=lambda kv: tuple(map(int, kv[0].split("_")))):
        sxs, sys_ = [t["sx"] for t in ts], [t["sy"] for t in ts]
        a0, a1 = min(sxs) - T / 2 - MARGIN, max(sxs) + T / 2 + MARGIN
        b0 = (min(sys_) - T / 2 - zhi * F.cosp) / F.sinp - MARGIN
        b1 = (max(sys_) + T / 2 - zlo * F.cosp) / F.sinp + MARGIN
        corners_ab = [(a0, b0), (a1, b0), (a1, b1), (a0, b1)]
        lon, lat = F.lonlat_ab([p[0] for p in corners_ab], [p[1] for p in corners_ab])
        ortho = [(i, j) for j in range(math.floor(b0 / L), math.floor(b1 / L) + 1)
                 for i in range(math.floor(a0 / L), math.floor(a1 / L) + 1)]
        out_chunks[cid] = {
            "tiles": [f"{t['r']}_{t['c']}" for t in ts],
            "rect": [round(v, 2) for v in (a0, b0, a1, b1)],
            "bbox": [round(float(min(lon)), 6), round(float(min(lat)), 6), round(float(max(lon)), 6), round(float(max(lat)), 6)],
            "ortho": [f"{i}_{j}" for i, j in ortho],
            "regions": sorted({k for t in ts for k in t["regions"]}),
        }
    grid = {"area": cfg["name"], "tileM": T, "stepM": S, "rows": max(t["r"] for t in tiles) + 1,
            "cols": max(t["c"] for t in tiles) + 1, "orthoTileM": L, "tiles": tiles, "chunks": out_chunks}
    (area / "grid.json").write_text(json.dumps(grid, indent=1))
    ortho_all = {o for c in out_chunks.values() for o in c["ortho"]}
    print(f"{len(tiles)} tiles in a {grid['rows']} x {grid['cols']} grid, {len(out_chunks)} chunks, {len(ortho_all)} photo tiles")
    for k in regions:
        rt = [t for t in tiles if k in t["regions"]]
        rc = [c for c in out_chunks.values() if k in c["regions"]]
        ro = {o for c in rc for o in c["ortho"]}
        print(f"  region {k}: {len(rt)} tiles, {len(rc)} chunks, {len(ro)} photo tiles")


if __name__ == "__main__":
    main(sys.argv[1])
