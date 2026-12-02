"""Build a textured 3D scene for an area that has no photogrammetric 3D model.

  python3 suburb/build_scene.py <area folder>      e.g. cranberry

Inputs in the area folder:
  area.json            origin, half size, view and tile settings
  data/map.osm         OpenStreetMap extract (building footprints)
  lidar/nodes/*.laz    USGS LiDAR points
  ortho/render/r_c.png straight-down aerial photo tiles (render.mjs with ortho.json)
Outputs:
  ortho.jpg            the aerial photo as one image, used as the texture for ground and roofs
  scene.json           terrain (ground plus tree canopy), buildings with measured heights
Everything is in local metres: x east, y north from the origin; z above the lowest ground.
"""
import base64, glob, json, math, sys
import xml.etree.ElementTree as ET
from pathlib import Path
import numpy as np
import laspy
import shapely
from scipy import ndimage
from shapely.geometry import Polygon
from shapely.ops import unary_union
from shapely import make_valid
from PIL import Image

Image.MAX_IMAGE_PIXELS = None
AREA = Path(sys.argv[1]).resolve()
A = json.loads((AREA / "area.json").read_text())
ORTHO = json.loads((AREA / "ortho.json").read_text())
LAT0, LON0, HALF = A["origin"]["lat"], A["origin"]["lon"], A["halfSize"]
phi = math.radians(LAT0)
KY = 111132.92 - 559.82 * math.cos(2 * phi) + 1.175 * math.cos(4 * phi)      # metres per degree of latitude
KX = 111412.84 * math.cos(phi) - 93.5 * math.cos(3 * phi)                     # metres per degree of longitude
R = 6378137.0
N = 2 * HALF                                                                    # 1 m grid, N x N cells

# ---- aerial photo mosaic ----------------------------------------------------------------------
g, px = ORTHO["grid"], ORTHO["renderPx"]
mosaic = Image.new("RGB", (g["cols"] * px, g["rows"] * px))
for r in range(g["rows"]):
    for c in range(g["cols"]):
        mosaic.paste(Image.open(AREA / "ortho" / "render" / f"{r}_{c}.png").convert("RGB"), (c * px, r * px))
mosaic.save(AREA / "ortho.jpg", quality=92)
ortho_half = g["cols"] * px * ORTHO["metersPerPx"] / 2

# ---- LiDAR grids ------------------------------------------------------------------------------
gsum = np.zeros((N, N)); gn = np.zeros((N, N), dtype=np.int32); surf = np.full((N, N), -np.inf)
multi = np.zeros((N, N), dtype=np.int32); total = np.zeros((N, N), dtype=np.int32)
for f in sorted(glob.glob(str(AREA / "lidar" / "nodes" / "*.laz"))):
    las = laspy.read(f)
    lon = np.degrees(np.asarray(las.x) / R)
    lat = np.degrees(2 * np.arctan(np.exp(np.asarray(las.y) / R)) - math.pi / 2)
    ix = ((lon - LON0) * KX + HALF).astype(np.int64); iy = ((lat - LAT0) * KY + HALF).astype(np.int64)
    z = np.asarray(las.z, dtype=np.float64); c = np.asarray(las.classification)
    ok = (ix >= 0) & (ix < N) & (iy >= 0) & (iy < N) & (c != 7) & (c != 18)
    ix, iy, z, c = ix[ok], iy[ok], z[ok], c[ok]
    nret = np.asarray(las.number_of_returns)[ok]
    gr = c == 2
    np.add.at(gsum, (iy[gr], ix[gr]), z[gr]); np.add.at(gn, (iy[gr], ix[gr]), 1)
    np.maximum.at(surf, (iy, ix), z)
    np.add.at(total, (iy, ix), 1); np.add.at(multi, (iy[nret > 1], ix[nret > 1]), 1)
have = gn > 0
ground = np.where(have, gsum / np.maximum(gn, 1), np.nan)
ground = ground[tuple(ndimage.distance_transform_edt(~have, return_distances=False, return_indices=True))]
ground = ndimage.gaussian_filter(ndimage.median_filter(ground, 5), 1.5)
surf = np.where(np.isfinite(surf), surf, ground)
Z0 = float(ground.min())

# ---- buildings --------------------------------------------------------------------------------
nodes, ways = {}, []
for e in ET.parse(AREA / "data" / "map.osm").getroot():
    if e.tag == "node":
        nodes[e.get("id")] = ((float(e.get("lon")) - LON0) * KX, (float(e.get("lat")) - LAT0) * KY)
    elif e.tag == "way":
        tags = {t.get("k"): t.get("v") for t in e.findall("tag")}
        if "building" in tags:
            ways.append(([n.get("ref") for n in e.findall("nd")], tags))
box = shapely.box(-HALF + 2, -HALF + 2, HALF - 2, HALF - 2)
yy, xx = np.mgrid[0:N, 0:N]
cx, cy = xx.ravel() + 0.5 - HALF, yy.ravel() + 0.5 - HALF
buildings, footprints = [], []
for refs, tags in ways:
    p = [nodes[r] for r in refs if r in nodes]
    if len(p) < 4 or refs[0] != refs[-1]:
        continue
    poly = make_valid(Polygon(p)).intersection(box)
    for part in (poly.geoms if hasattr(poly, "geoms") else [poly]):
        if not isinstance(part, Polygon) or part.area < 12:
            continue
        part = part.simplify(0.2)
        bx0, by0, bx1, by1 = part.bounds
        sel = (cx >= bx0) & (cx <= bx1) & (cy >= by0) & (cy <= by1)
        inside = np.zeros(N * N, dtype=bool)
        inside[sel] = shapely.contains_xy(part, cx[sel], cy[sel])
        if inside.sum() < 6:
            continue
        m = inside.reshape(N, N)
        base = float(np.percentile(ground[m], 5))
        inner = ndimage.binary_erosion(m, iterations=2)
        top = float(np.percentile(surf[inner if inner.sum() >= 6 else m], 75))
        h = top - base
        if h < 2.2:
            h = 4.5 if tags.get("building") != "roof" else 4.0      # built after the survey, or too small to measure
        buildings.append({"p": [[round(x, 2), round(y, 2)] for x, y in list(part.exterior.coords)[:-1]],
                          "g": round(base - Z0, 2), "h": round(h, 2), "n": tags.get("name", "")})
        footprints.append(part)

# ---- tree canopy and anything else standing up that has no footprint --------------------------
mask = np.zeros(N * N, dtype=bool)
if footprints:
    mask = shapely.contains_xy(unary_union(footprints).buffer(2.0), cx, cy)
above = np.where(mask.reshape(N, N), 0.0, surf - ground)
above = ndimage.grey_closing(above, size=3)                      # fill single-cell gaps between returns
above[above < 2.0] = 0.0
above = np.clip(above, 0, 35)
canopy = ndimage.gaussian_filter(above, 1.0)
terrain = ground - Z0 + canopy

scene = {
    "half": HALF, "orthoHalf": round(ortho_half, 2), "n": N,
    "z": base64.b64encode(np.round(terrain * 20).astype("<u2").tobytes()).decode(),      # 5 cm steps
    "buildings": buildings, "view": A["view"],
}
(AREA / "scene.json").write_text(json.dumps(scene, separators=(",", ":")))
print(f"photo {mosaic.size}, covers +/-{ortho_half:.0f} m; grid {N} x {N}; ground return in {have.mean():.0%} of cells; "
      f"relief {ground.max() - Z0:.0f} m")
print(f"buildings {len(buildings)}, heights {sorted(round(b['h']) for b in buildings)[::max(1, len(buildings) // 12)]}; "
      f"cells raised as canopy {float((canopy > 2).mean()):.0%}")
