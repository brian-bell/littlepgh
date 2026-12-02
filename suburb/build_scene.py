"""Build one chunk's textured 3D scene, for an area with no photogrammetric 3D model.

  python3 suburb/build_scene.py <area folder> <chunk>        e.g. cranberry 7_9

Inputs (see suburb/run.py, which produces them):
  grid.json                      the chunk's rectangle in the map frame and its photo tiles
  data/buildings.geojson         Overture footprints (OpenStreetMap plus machine-learned)
  lidar/nodes/*.laz              USGS LiDAR nodes, listed per chunk in chunks/<id>/lidar.json
  ortho/<i>_<j>.png              straight-down photo tiles
Outputs in chunks/<id>/:
  photo.jpg      the aerial photo cropped to the chunk, the texture for ground and roofs
  scene.json     terrain (ground plus tree canopy) and buildings with measured heights
  coverage.png   blue: mapped footprints; red: buildings found in the LiDAR with no footprint;
                 green: canopy kept; magenta: thin clutter (wires, gantries, poles) removed
  stats.json     counts, including how much of the LiDAR's building area the footprints cover

Coordinates are the chunk frame: x across the picture, y away from the viewer, both in metres
from the chunk centre; z in metres above the area's datum (zDatum), so chunks line up.
"""
import base64, json, math, os, sys, time

import laspy
import numpy as np
import shapely
from PIL import Image
from scipy import ndimage
from shapely.geometry import Polygon, shape
from shapely import make_valid

sys.path.insert(0, os.path.dirname(__file__))
from geo import Frame, load_area, load_grid

Image.MAX_IMAGE_PIXELS = None
SKIP_CLASSES = (7, 13, 14, 18)        # noise, wire guard, wire conductor, high noise


def photo_mosaic(area, cfg, grid, rect):
    """Crop the straight-down photo tiles to the chunk; returns the image and its extent (a0, b0, a1, b1)."""
    a0, b0, a1, b1 = rect
    L, P = grid["orthoTileM"], cfg["ortho"]["renderPx"]
    i0, i1 = math.floor(a0 / L), math.floor(a1 / L)
    j0, j1 = math.floor(b0 / L), math.floor(b1 / L)
    mosaic = Image.new("RGB", ((i1 - i0 + 1) * P, (j1 - j0 + 1) * P), (128, 128, 128))
    missing = []
    for j in range(j0, j1 + 1):
        for i in range(i0, i1 + 1):
            p = area / "ortho" / f"{i}_{j}.png"
            if not p.exists():
                missing.append(p.name)
                continue
            mosaic.paste(Image.open(p).convert("RGB"), ((i - i0) * P, (j1 - j) * P))   # row 0 is the far edge
    if missing and not os.environ.get("PLACEHOLDER_PHOTO"):      # PLACEHOLDER_PHOTO=1 tests geometry without photos
        sys.exit(f"missing photo tiles: {' '.join(missing)} (run the ortho step)")
    k = P / L
    crop = (round((a0 - i0 * L) * k), round(((j1 + 1) * L - b1) * k), round((a1 - i0 * L) * k), round(((j1 + 1) * L - b0) * k))
    im = mosaic.crop(crop)
    cap = cfg["ortho"].get("maxTexturePx", 8192)
    if max(im.size) > cap:
        s = cap / max(im.size)
        im = im.resize((max(1, round(im.width * s)), max(1, round(im.height * s))), Image.LANCZOS)
    return im


def lidar_grids(F, paths, rect, W, H, datum):
    """Per 1 m cell: mean ground height, highest return, returns, returns that were one of several, bridge-deck returns."""
    a0, b0 = rect[0], rect[1]
    n = W * H
    gsum, gn = np.zeros(n), np.zeros(n)
    surf = np.full(n, -np.inf)
    total, multi, bridge = np.zeros(n), np.zeros(n), np.zeros(n)
    for f in paths:
        las = laspy.read(f)
        c = np.asarray(las.classification)
        keep = ~np.isin(c, SKIP_CLASSES)
        if not keep.any():
            continue
        a, b = F.ab_mercator(np.asarray(las.x)[keep], np.asarray(las.y)[keep])
        ix, iy = np.floor(a - a0).astype(np.int64), np.floor(b - b0).astype(np.int64)
        ok = (ix >= 0) & (ix < W) & (iy >= 0) & (iy < H)
        if not ok.any():
            continue
        k = (iy * W + ix)[ok]
        z = np.asarray(las.z, dtype=np.float64)[keep][ok] - datum
        cc = c[keep][ok]
        nret = np.asarray(las.number_of_returns)[keep][ok]
        gr = cc == 2
        gsum += np.bincount(k[gr], z[gr], n); gn += np.bincount(k[gr], minlength=n)
        o = np.argsort(z)
        surf[k[o]] = np.maximum(surf[k[o]], z[o])           # last write per cell is its highest point
        total += np.bincount(k, minlength=n); multi += np.bincount(k[nret > 1], minlength=n)
        bridge += np.bincount(k[cc == 17], minlength=n)
    return [v.reshape(H, W) for v in (gsum, gn, surf, total, multi, bridge)]


def rasterize(poly, W, H, a0, b0):
    """Boolean mask of the 1 m cells whose centres fall inside poly (map-frame coordinates)."""
    x0, y0, x1, y1 = poly.bounds
    i0, i1 = max(0, int(x0 - a0)), min(W, int(math.ceil(x1 - a0)) + 1)
    j0, j1 = max(0, int(y0 - b0)), min(H, int(math.ceil(y1 - b0)) + 1)
    m = np.zeros((H, W), dtype=bool)
    if i1 <= i0 or j1 <= j0:
        return m
    jj, ii = np.mgrid[j0:j1, i0:i1]
    m[j0:j1, i0:i1] = shapely.contains_xy(poly, a0 + ii + 0.5, b0 + jj + 0.5)
    return m


def cells_to_polygon(mask, a0, b0):
    jj, ii = np.nonzero(mask)
    boxes = shapely.box(a0 + ii, b0 + jj, a0 + ii + 1, b0 + jj + 1)
    poly = shapely.union_all(boxes)
    rect = poly.minimum_rotated_rectangle
    if poly.area > 0.75 * rect.area:                    # most buildings: a clean rectangle, not a staircase
        return rect
    return poly.buffer(1.0, join_style="mitre").buffer(-1.0, join_style="mitre").simplify(1.0)


def main(area_arg, cid):
    t0 = time.time()
    area, cfg = load_area(area_arg)
    F = Frame(cfg)
    grid = load_grid(area)
    ch = grid["chunks"][cid]
    a0, b0, a1, b1 = ch["rect"]
    W, H = int(round(a1 - a0)), int(round(b1 - b0))
    a1, b1 = a0 + W, b0 + H
    Oa, Ob = (a0 + a1) / 2, (b0 + b1) / 2
    sc = cfg.get("scene", {})
    out = area / "chunks" / cid
    out.mkdir(parents=True, exist_ok=True)

    # ---- photo ----------------------------------------------------------------------------------
    photo = photo_mosaic(area, cfg, grid, (a0, b0, a1, b1))
    photo.save(out / "photo.jpg", quality=92)

    # ---- LiDAR ----------------------------------------------------------------------------------
    keys = json.loads((out / "lidar.json").read_text())
    paths = [area / "lidar" / "nodes" / f"{k}.laz" for k in keys]
    gsum, gn, surf, total, multi, bridge = lidar_grids(F, paths, (a0, b0), W, H, F.datum)
    have = gn > 0
    if not have.any():
        sys.exit("no ground returns in this chunk")
    ground = np.where(have, gsum / np.maximum(gn, 1), np.nan)
    ground = ground[tuple(ndimage.distance_transform_edt(~have, return_distances=False, return_indices=True))]
    ground = ndimage.gaussian_filter(ndimage.median_filter(ground, 5), 1.5)
    surf = np.where(np.isfinite(surf), surf, ground)
    above_raw = np.clip(surf - ground, 0, None)
    multi_frac = np.where(total > 0, multi / np.maximum(total, 1), 1.0)

    # ---- mapped buildings -----------------------------------------------------------------------
    lon0, lat0, lon1, lat1 = ch["bbox"]
    feats = json.loads((area / "data" / "buildings.geojson").read_text())["features"]
    clip = shapely.box(a0 + 2, b0 + 2, a1 - 2, b1 - 2)
    buildings, footprints = [], []
    for f in feats:
        g = shape(f["geometry"])
        x0, y0, x1, y1 = g.bounds
        if x1 < lon0 or x0 > lon1 or y1 < lat0 or y0 > lat1:
            continue
        g = make_valid(F.ab_geom(g)).intersection(clip)
        for part in (g.geoms if hasattr(g, "geoms") else [g]):
            if not isinstance(part, Polygon) or part.area < 12:
                continue
            part = part.simplify(0.2)
            m = rasterize(part, W, H, a0, b0)
            if m.sum() < 6:
                continue
            base = float(np.percentile(ground[m], 5))
            inner = ndimage.binary_erosion(m, iterations=2)
            top = float(np.percentile(surf[inner if inner.sum() >= 6 else m], 75))
            h, how = top - base, "lidar"
            if h < 2.2:                                         # built after the survey, or too small to measure
                p = f["properties"]
                if p.get("height"):
                    h, how = float(p["height"]), "tagged"
                elif p.get("floors"):
                    h, how = 3.2 * float(p["floors"]) + 1.0, "floors"
                else:
                    h, how = (4.0 if p.get("class") == "roof" else 4.5), "default"
            buildings.append({"p": [[round(x - Oa, 2), round(y - Ob, 2)] for x, y in list(part.exterior.coords)[:-1]],
                              "g": round(base, 2), "h": round(h, 2), "n": f["properties"].get("name", ""),
                              "src": f["properties"].get("source", ""), "how": how})
            footprints.append(part)
    fp_mask = np.zeros((H, W), dtype=bool)
    if footprints:
        fp_mask = rasterize(shapely.union_all(footprints).buffer(2.0), W, H, a0, b0)
    fp_core = np.zeros((H, W), dtype=bool)
    if footprints:
        fp_core = rasterize(shapely.union_all(footprints).buffer(0.5), W, H, a0, b0)

    # ---- thin clutter: wires, sign gantries, poles ----------------------------------------------
    # Close single-cell gaps between returns, then open with a window wider than a wire or gantry:
    # anything narrower than the window in every direction drops out, while tree crowns stay.
    above = np.where(fp_mask, 0.0, above_raw)
    closed = ndimage.grey_closing(above, size=3)
    k = max(1, int(round(sc.get("clutterOpeningM", 3))))
    opened = ndimage.grey_opening(closed, size=k) if k > 1 else closed
    clutter = (closed >= 2.0) & (opened < 2.0)

    # ---- buildings the footprints miss ----------------------------------------------------------
    # Roofs return one echo per pulse; tree crowns return several. Solid raised areas at least
    # 3 m wide and 40 m2 that no footprint covers are treated as unmapped buildings.
    solid = (opened >= 2.5) & (multi_frac < 0.25) & (total > 0)
    solid = ndimage.binary_opening(solid, structure=np.ones((3, 3)))
    covered_area = float(((above_raw >= 2.5) & (multi_frac < 0.25) & fp_core).sum())
    deck = ndimage.binary_dilation(bridge > 0, iterations=3)          # bridges stay in the terrain, not as buildings
    lab, nlab = ndimage.label(solid & ~fp_mask & ~deck)
    found, found_area = [], 0
    if nlab:
        sizes = ndimage.sum(np.ones_like(lab), lab, index=np.arange(1, nlab + 1))
        for idx in np.nonzero(sizes >= 40)[0] + 1:
            m = lab == idx
            h = float(np.percentile(surf[m], 75) - np.percentile(ground[m], 5))
            if h < 2.5:
                continue
            found_area += int(m.sum())
            found.append((m, h))
    lidar_buildings = 0
    if sc.get("lidarFootprints", True):
        for m, h in found:
            poly = cells_to_polygon(m, a0, b0)
            for part in (poly.geoms if hasattr(poly, "geoms") else [poly]):
                if not isinstance(part, Polygon) or part.area < 30:
                    continue
                pm = rasterize(part, W, H, a0, b0)
                if pm.sum() < 6:
                    continue
                buildings.append({"p": [[round(x - Oa, 2), round(y - Ob, 2)] for x, y in list(part.exterior.coords)[:-1]],
                                  "g": round(float(np.percentile(ground[pm], 5)), 2), "h": round(h, 2), "n": "",
                                  "src": "LiDAR", "how": "lidar"})
                lidar_buildings += 1
                above[ndimage.binary_dilation(pm, iterations=2)] = 0.0
        if found:
            closed = ndimage.grey_closing(above, size=3)
            opened = ndimage.grey_opening(closed, size=k) if k > 1 else closed

    # ---- tree canopy and anything else standing up without a footprint --------------------------
    canopy = np.where(opened < 2.0, 0.0, np.clip(opened, 0, 35))
    canopy = ndimage.gaussian_filter(canopy, 1.0)
    terrain = ground + canopy
    z_off = math.floor(float(terrain.min())) - 1

    scene = {
        "w": W, "h": H, "photo": [-W / 2, -H / 2, W / 2, H / 2], "zOffset": z_off,
        "z": base64.b64encode(np.round((terrain - z_off) * 20).astype("<u2").tobytes()).decode(),      # 5 cm steps
        "buildings": buildings, "view": {"azimuthDeg": 0, "pitchDeg": cfg["view"]["pitchDeg"]},
        "centre": [round(Oa, 3), round(Ob, 3)],
    }
    (out / "scene.json").write_text(json.dumps(scene, separators=(",", ":")))

    vis = np.full((H, W, 3), 235, dtype=np.uint8)
    vis[canopy > 2] = (120, 170, 110)
    vis[clutter] = (220, 40, 200)
    vis[fp_core] = (70, 110, 200)
    for m, _ in found:
        vis[m] = (220, 50, 40)
    Image.fromarray(vis[::-1]).save(out / "coverage.png")          # flip so the far edge is at the top

    tot = covered_area + found_area
    by_src = {}
    for b in buildings:
        by_src[b["src"]] = by_src.get(b["src"], 0) + 1
    stats = {
        "chunk": cid, "size_m": [W, H], "photo_px": list(photo.size),
        "photo_m_per_px": round(W / photo.width, 3), "lidar_nodes": len(paths),
        "ground_return_cells": round(float(have.mean()), 3),
        "relief_m": round(float(ground.max() - ground.min()), 1),
        "buildings": len(buildings), "buildings_by_source": by_src,
        "heights": {h: sum(b["how"] == h for b in buildings) for h in ("lidar", "tagged", "floors", "default")},
        "footprint_coverage": round(covered_area / tot, 3) if tot else None,
        "unmapped_building_m2": found_area, "lidar_buildings_added": lidar_buildings,
        "canopy_cells": round(float((canopy > 2).mean()), 3), "clutter_cells_removed": int(clutter.sum()),
        "seconds": round(time.time() - t0),
    }
    (out / "stats.json").write_text(json.dumps(stats, indent=1))
    print(json.dumps(stats))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
