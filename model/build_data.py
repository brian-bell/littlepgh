"""Turn OpenStreetMap data plus USGS LiDAR heights into one compact scene file for the three.js model.

Reads  model/data/map*.osm (area extracts), model/data/rel*.osm (complete river outlines) and
       model/lidar/rasters.npz (ground, surface and bridge-deck height grids from make_rasters.py).
Writes model/scene.json with everything in local metres: x east, y north, z up, river surface at z = 0.
"""
import base64, glob, hashlib, heapq, json, math, re
import xml.etree.ElementTree as ET
from pathlib import Path
import numpy as np
import shapely
from shapely.geometry import Polygon, LineString, Point, box
from shapely.ops import polygonize, unary_union, nearest_points
from shapely.strtree import STRtree
from shapely import make_valid

HERE = Path(__file__).resolve().parent
CFG = json.loads((HERE.parent / "config.json").read_text())
LAT0, LON0 = CFG["origin"]["lat"], CFG["origin"]["lon"]
BBOX = (-80.0220, 40.4350, -79.9960, 40.4490)          # west, south, east, north (the downloaded area)
LEVEL_H = 7.5                                           # height between stacked bridge levels
MAX_GRADE = 0.06                                        # steepest ramp leading down from a bridge
STEP = 8.0                                              # spacing of road points, so roads follow the ground
TCELL = 4.0                                             # terrain mesh spacing
KX = math.cos(math.radians(LAT0)) * 111320.0
KY = 110574.0


def xy(lat, lon):
    return ((lon - LON0) * KX, (lat - LAT0) * KY)


def load(files):
    nodes, ways, rels = {}, {}, {}
    for f in files:
        for e in ET.parse(f).getroot():
            tags = {t.get("k"): t.get("v") for t in e.findall("tag")}
            if e.tag == "node":
                nodes[e.get("id")] = (xy(float(e.get("lat")), float(e.get("lon"))), tags)
            elif e.tag == "way":
                ways[e.get("id")] = ([n.get("ref") for n in e.findall("nd")], tags)
            elif e.tag == "relation":
                rels[e.get("id")] = ([(m.get("type"), m.get("ref"), m.get("role")) for m in e.findall("member")], tags)
    return nodes, ways, rels


nodes, ways, rels = load(sorted(glob.glob(str(HERE / "data" / "map*.osm"))))
rnodes, rways, rrels = load(sorted(glob.glob(str(HERE / "data" / "rel*.osm"))))
x0, y0 = xy(BBOX[1], BBOX[0])
x1, y1 = xy(BBOX[3], BBOX[2])
AREA = box(x0 + 5, y0 + 5, x1 - 5, y1 - 5)


def pts(refs, ns=nodes):
    return [ns[r][0] for r in refs if r in ns]


def way_poly(refs, ns=nodes):
    p = pts(refs, ns)
    if len(p) < 4 or refs[0] != refs[-1]:
        return None
    g = make_valid(Polygon(p))
    return g if not g.is_empty else None


def rel_poly(members, ws=ways, ns=nodes):
    """Assemble a multipolygon relation from its outer and inner ways."""
    outer = [LineString(pts(ws[r][0], ns)) for t, r, role in members if t == "way" and r in ws and role != "inner" and len(pts(ws[r][0], ns)) > 1]
    inner = [LineString(pts(ws[r][0], ns)) for t, r, role in members if t == "way" and r in ws and role == "inner" and len(pts(ws[r][0], ns)) > 1]
    if not outer:
        return None
    g = unary_union(list(polygonize(unary_union(outer))))
    if inner:
        g = g.difference(unary_union(list(polygonize(unary_union(inner)))))
    return make_valid(g) if not g.is_empty else None


def polys(g):
    """Flatten any geometry to a list of simple polygons."""
    if g is None or g.is_empty:
        return []
    if isinstance(g, Polygon):
        return [g]
    return [p for part in getattr(g, "geoms", []) for p in polys(part)]


def rings(p, tol=0.15):
    p = p.simplify(tol)
    if p.is_empty or not isinstance(p, Polygon) or p.area < 1:
        return None
    r = lambda c: [[round(x, 1), round(y, 1)] for x, y in list(c.coords)[:-1]]
    return [r(p.exterior)] + [r(i) for i in p.interiors if Polygon(i).area > 2]


def tagged_polys(test):
    out = []
    for refs, t in ways.values():
        if test(t):
            g = way_poly(refs)
            if g is not None:
                out.append((g, t))
    for members, t in rels.values():
        if t.get("type") == "multipolygon" and test(t):
            g = rel_poly(members)
            if g is not None:
                out.append((g, t))
    return out


# ---- water and land ---------------------------------------------------------------------------
water_parts = [rel_poly(m, rways, rnodes) for m, t in rrels.values() if t.get("natural") == "water"]
water_parts += [g for g, t in tagged_polys(lambda t: t.get("natural") == "water")]
water = unary_union([g for g in water_parts if g is not None]).intersection(AREA)
ponds = unary_union([p for p in polys(water) if p.area < 5000] or [Polygon()])    # fountain basins and pools sit on the land
water = unary_union([p for p in polys(water) if p.area >= 5000])
land = AREA.difference(water)

# ---- LiDAR heights -----------------------------------------------------------------------------
ras = np.load(HERE / "lidar" / "rasters.npz")
GROUND, SURFACE, DECK = ras["ground"].astype(np.float64), ras["surface"].astype(np.float64), ras["deck"].astype(np.float64)
RX0, RY0 = ras["origin"]
RH, RW = GROUND.shape


def cells(xs, ys):
    return np.clip((np.asarray(ys) - RY0).astype(int), 0, RH - 1), np.clip((np.asarray(xs) - RX0).astype(int), 0, RW - 1)


# River level: the typical surface height well inside the rivers (the pool is level here).
deep = polys(water.buffer(-40))
sample = [p.representative_point() for p in deep] + [Point(x, y) for p in deep for x, y in list(p.exterior.coords)[::25]]
RIVER = float(np.percentile(SURFACE[cells([p.x for p in sample], [p.y for p in sample])], 20))


def bilinear(grid, x, y):
    fx = min(max((x - RX0) - 0.5, 0), RW - 1.001); fy = min(max((y - RY0) - 0.5, 0), RH - 1.001)
    ix, iy = int(fx), int(fy); tx, ty = fx - ix, fy - iy
    a = grid[iy, ix] * (1 - tx) + grid[iy, ix + 1] * tx
    b = grid[iy + 1, ix] * (1 - tx) + grid[iy + 1, ix + 1] * tx
    return a * (1 - ty) + b * ty


def T(x, y):
    """Ground height above the river at a point."""
    return max(bilinear(GROUND, x, y) - RIVER, 0.4)


# ---- terrain mesh ------------------------------------------------------------------------------
tw, th = int((x1 - x0) // TCELL) + 1, int((y1 - y0) // TCELL) + 1
gx, gy = np.meshgrid(x0 + np.arange(tw) * TCELL, y0 + np.arange(th) * TCELL)
in_water = shapely.contains_xy(water, gx.ravel(), gy.ravel()).reshape(th, tw)
ri, rj = cells(gx, gy)
tz = np.maximum(GROUND[ri, rj] - RIVER, 0.4)
tz[in_water] = -2.5
# Pull grid points that sit next to the river edge onto it, so the bank follows the mapped shoreline.
shore = water.boundary.intersection(AREA.buffer(-1))
dist = shapely.distance(shapely.points(gx.ravel(), gy.ravel()), shore).reshape(th, tw)
snaps = []
for j, i in zip(*np.nonzero(dist < TCELL * 0.52)):
    q = nearest_points(shore, Point(gx[j, i], gy[j, i]))[0]
    snaps.append([int(j * tw + i), round(q.x, 1), round(q.y, 1)])
    tz[j, i] = max(tz[j, i], T(q.x, q.y), 0.6) if not in_water[j, i] else max(T(q.x, q.y), 0.6)
terrain = {"x0": round(x0, 2), "y0": round(y0, 2), "cell": TCELL, "w": tw, "h": th,
           "z": base64.b64encode(np.round(tz * 10).astype("<i2").tobytes()).decode(), "snaps": snaps}

# ---- ground cover ------------------------------------------------------------------------------
def cover(test):
    found = tagged_polys(test)
    return unary_union([g for g, t in found]).intersection(land) if found else Polygon()

wood = cover(lambda t: t.get("natural") in ("wood", "scrub"))
grass = cover(lambda t: t.get("landuse") in ("grass", "cemetery", "meadow") or t.get("leisure") in ("park", "garden", "common", "dog_park", "nature_reserve"))
pitch = cover(lambda t: t.get("leisure") == "pitch")
parking = cover(lambda t: t.get("amenity") == "parking" and t.get("parking", "surface") == "surface" and "building" not in t)
plaza = cover(lambda t: t.get("highway") == "pedestrian" or t.get("man_made") == "pier")
piers = unary_union([g for g, t in tagged_polys(lambda t: t.get("man_made") == "pier")] or [Polygon()]).intersection(water)

# ---- buildings ---------------------------------------------------------------------------------
def num(v):
    m = re.match(r"\s*(-?[0-9.]+)", v or "")
    return float(m.group(1)) if m else None

def rnd(key, lo, hi):
    h = int(hashlib.md5(key.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
    return lo + (hi - lo) * h

def inside_cells(p):
    """Row and column indices of the 1 m LiDAR cells whose centres fall inside a polygon."""
    bx0, by0, bx1, by1 = p.bounds
    xs = np.arange(math.floor(bx0 - RX0), math.ceil(bx1 - RX0)) + RX0 + 0.5
    ys = np.arange(math.floor(by0 - RY0), math.ceil(by1 - RY0)) + RY0 + 0.5
    if not len(xs) or not len(ys):
        return None
    X, Y = np.meshgrid(xs, ys)
    m = shapely.contains_xy(p, X.ravel(), Y.ravel())
    return cells(X.ravel()[m], Y.ravel()[m]) if m.any() else None

raw = [(g, t, i) for i, (g, t) in enumerate(tagged_polys(lambda t: "building" in t or "building:part" in t))]
parts = [g for g, t, _ in raw if "building:part" in t]
part_union = unary_union(parts) if parts else Polygon()
buildings, source = [], {"lidar": 0, "tag": 0, "guess": 0}
for g, t, i in raw:
    is_part = "building:part" in t
    if not is_part and g.intersection(part_union).area > 0.5 * g.area:
        continue                                   # the outline is replaced by its detailed parts
    kind = t.get("building") if t.get("building") not in (None, "yes") else t.get("building:part", "yes")
    tag_h, levels = num(t.get("height")), num(t.get("building:levels"))
    if tag_h is None and levels is not None:
        tag_h = levels * (3.0 if kind == "parking" else 3.7) + 2
    for p in polys(g.intersection(AREA)):
        r = rings(p)
        if not r:
            continue
        foot = inside_cells(p)
        base_z = float(np.percentile(GROUND[foot], 5)) - RIVER if foot is not None else T(p.centroid.x, p.centroid.y)
        base_z = max(base_z, 0.4)
        inner = p.buffer(-1.5)
        roof_cells = inside_cells(inner) if not inner.is_empty else foot
        lidar_h = float(np.percentile(SURFACE[roof_cells], 80)) - RIVER - base_z if roof_cells is not None and len(roof_cells[0]) >= 4 else None
        if lidar_h is not None and lidar_h >= 2.5:
            h, src = lidar_h, "lidar"
        elif tag_h is not None:                    # not standing when the survey was flown, or too small to measure
            h, src = tag_h, "tag"
        else:
            a = p.area
            h = {"stadium": 30, "church": 18, "cathedral": 28, "train_station": 7, "roof": 5}.get(kind) or \
                (rnd(str(i), 5, 9) if a < 150 else rnd(str(i), 9, 16) if a < 700 else rnd(str(i), 8, 16))
            src = "guess"
        source[src] += 1
        base = num(t.get("min_height")) or 0.0
        if kind == "roof":
            base = max(base, h - 0.6)
        if base >= h:
            base = 0.0
        b = {"p": r, "g": round(base_z, 1), "h": round(h, 1), "b": round(base, 1), "k": kind}
        if t.get("name"):
            b["n"] = t["name"]
        if t.get("building:colour"):
            b["c"] = t["building:colour"]
        if h - base > 25 and p.area > 250:         # a set-back rooftop block on taller buildings
            top = max(polys(p.buffer(-max(3.0, 0.13 * math.sqrt(p.area)))), key=lambda q: q.area, default=None)
            tr = rings(top, 0.4) if top is not None else None
            if tr:
                b["t"] = tr[:1]
        buildings.append(b)

# ---- roads -------------------------------------------------------------------------------------
WIDTH = {"motorway": 11, "trunk": 11, "primary": 12, "secondary": 10, "tertiary": 9, "residential": 8, "unclassified": 7,
         "living_street": 6, "motorway_link": 6.5, "trunk_link": 6.5, "primary_link": 6, "secondary_link": 6, "service": 4.5,
         "pedestrian": 5, "footway": 2.2, "path": 2.0, "cycleway": 2.6, "steps": 2.2, "track": 3}
DRIVE = {"motorway", "trunk", "primary", "secondary", "tertiary", "residential", "unclassified", "motorway_link",
         "trunk_link", "primary_link", "secondary_link", "living_street"}
road_ways = {}
for wid, (refs, t) in ways.items():
    kind = t.get("highway") or ("rail" if t.get("railway") in ("rail", "light_rail") else None)
    if kind is None or kind == "construction" or (kind not in WIDTH and kind != "rail"):
        continue
    if t.get("tunnel") not in (None, "no") or t.get("area") == "yes" or t.get("indoor") == "yes":
        continue
    if num(t.get("layer")) is not None and num(t.get("layer")) < 0:
        continue
    refs = [r for r in refs if r in nodes]
    if len(refs) > 1:
        road_ways[wid] = (refs, t, kind)

is_bridge = lambda t: t.get("bridge") not in (None, "no")
layer_of = lambda t: max(1.0, num(t.get("layer")) or 1.0)
bridge_lines = [(LineString(pts(refs)), layer_of(t)) for refs, t, kind in road_ways.values() if is_bridge(t)]
tree = STRtree([l for l, _ in bridge_lines])
ground_at = {}
def node_ground(r):
    if r not in ground_at:
        ground_at[r] = T(*nodes[r][0])
    return ground_at[r]

def deck_height(x, y):
    """Highest bridge-deck return within a few metres of a point, above the river; None when there is none."""
    iy, ix = int(y - RY0), int(x - RX0)
    win = DECK[max(0, iy - 3):iy + 4, max(0, ix - 3):ix + 4]
    return float(np.nanpercentile(win, 80)) - RIVER if win.size and np.isfinite(win).any() else None

# Heights: nodes on a bridge are pinned to the measured deck; everything else ramps down from there.
pinned, measured = {}, 0
for refs, t, kind in road_ways.values():
    if not is_bridge(t):
        continue
    layer = layer_of(t)
    for r in refs:
        x, y = nodes[r][0]
        top = deck_height(x, y)
        if top is not None:
            near = max(bridge_lines[i][1] for i in tree.query(Point(x, y).buffer(12)))
            z = top - LEVEL_H * max(0.0, near - layer)       # a lower deck sits below the one the survey saw
            measured += 1
        else:
            z = node_ground(r) + 6.5 * layer
        pinned.setdefault(r, []).append(max(z, node_ground(r) + 2.0))
height = {r: sum(v) / len(v) for r, v in pinned.items()}
graph = {}
for refs, t, kind in road_ways.values():
    for a, b in zip(refs, refs[1:]):
        d = math.dist(nodes[a][0], nodes[b][0])
        graph.setdefault(a, []).append((b, d))
        graph.setdefault(b, []).append((a, d))
heap = [(-h, r) for r, h in height.items()]
heapq.heapify(heap)
ramp = dict(height)
while heap:                                             # highest-first spread with a maximum downhill grade
    nh, r = heapq.heappop(heap)
    if -nh < ramp.get(r, -1e9) - 1e-9:
        continue
    for nb, d in graph.get(r, []):
        cand = -nh - MAX_GRADE * d
        if nb not in pinned and cand > max(ramp.get(nb, -1e9), node_ground(nb) + 0.3) + 1e-6:
            ramp[nb] = cand
            heapq.heappush(heap, (-cand, nb))

inside = lambda p: x0 <= p[0] <= x1 and y0 <= p[1] <= y1
roads = []
for wid, (refs, t, kind) in road_ways.items():
    bridge = is_bridge(t)
    out, run = [], []
    def flush():
        if len(run) > 1:
            lanes = num(t.get("lanes"))
            w = WIDTH.get(kind, 3.0) if lanes is None or kind not in DRIVE else max(3.6 * lanes + 1.5, 5.0)
            r = {"k": kind, "w": round(w, 1), "p": [[round(a, 1), round(b, 1), round(c, 2), round(e, 1)] for a, b, c, e in run]}
            if kind in DRIVE:
                r["d"] = 1 if t.get("oneway") in ("yes", "1", "true") or kind.startswith("motorway") else 2
            if bridge:
                r["br"] = 1
            roads.append(r)
    for a, b in zip(refs, refs[1:]):
        (ax, ay), (bx, by) = nodes[a][0], nodes[b][0]
        za, zb = ramp.get(a), ramp.get(b)                # None means the node sits on the ground
        ea = 0.0 if za is None else za - node_ground(a)
        eb = 0.0 if zb is None else zb - node_ground(b)
        n = max(1, int(math.dist((ax, ay), (bx, by)) // STEP))
        for k in range(n + (1 if b == refs[-1] else 0)):
            f = k / n
            x, y = ax + (bx - ax) * f, ay + (by - ay) * f
            g = T(x, y)
            if bridge and za is not None and zb is not None:
                z = za + (zb - za) * f                   # a deck runs straight between its ends
            else:
                z = g + ea + (eb - ea) * f               # everything else follows the ground
            out.append((x, y, max(z, g), max(z - g, 0.0)))
    for p in out:
        if inside(p):
            run.append(p)
        else:
            flush(); run = []
    flush()

# ---- the two tied-arch bridges -----------------------------------------------------------------
arches = []
for name in ("Fort Pitt Bridge", "Fort Duquesne Bridge"):
    P, top, best = [], 0.0, None
    for refs, t, kind in road_ways.values():
        if name in (t.get("name"), t.get("bridge:name")) and is_bridge(t):
            over = [nodes[r][0] for r in refs if water.contains(Point(nodes[r][0]))]
            P += over
            if over:
                top = max(top, max(ramp.get(r, 0.0) for r in refs))
                if best is None or math.dist(over[0], over[-1]) > math.dist(best[0], best[-1]):
                    best = over                         # the longest straight run over water sets the direction
    if best is None or math.dist(best[0], best[-1]) < 40:
        continue
    L = math.dist(best[0], best[-1])
    ux, uy = (best[-1][0] - best[0][0]) / L, (best[-1][1] - best[0][1]) / L
    cx, cy = (best[0][0] + best[-1][0]) / 2, (best[0][1] + best[-1][1]) / 2
    keep = [p for p in P if abs(-(p[0] - cx) * uy + (p[1] - cy) * ux) <= 16]   # ignore ramps that fan out
    off = [-(p[0] - cx) * uy + (p[1] - cy) * ux for p in keep]
    mid_off = (max(off) + min(off)) / 2
    cx, cy = cx - mid_off * uy, cy + mid_off * ux
    s = [(p[0] - cx) * ux + (p[1] - cy) * uy for p in keep]
    w = min(28.0, max(16.0, max(off) - min(off) + 6))
    arches.append({"n": name, "a": [round(cx + min(s) * ux, 1), round(cy + min(s) * uy, 1)],
                   "b": [round(cx + max(s) * ux, 1), round(cy + max(s) * uy, 1)],
                   "z": round(top, 1), "w": round(w, 1)})

# ---- trees and fountains -----------------------------------------------------------------------
trees = [[round(p[0], 1), round(p[1], 1)] for p, t in nodes.values() if t.get("natural") == "tree" and inside(p) and land.contains(Point(p))]
for refs, t in ways.values():
    if t.get("natural") == "tree_row":
        line = LineString(pts(refs))
        for i in range(int(line.length // 8) + 1):
            q = line.interpolate(i * 8)
            if land.contains(q):
                trees.append([round(q.x, 1), round(q.y, 1)])
for p in polys(wood):                                   # fill woods with scattered trees
    bx0, by0, bx1, by1 = p.bounds
    for i in range(int(p.area / 55)):
        q = Point(rnd(f"wx{i}{bx0}", bx0, bx1), rnd(f"wy{i}{by0}", by0, by1))
        if p.contains(q):
            trees.append([round(q.x, 1), round(q.y, 1)])
fountains = []
for g, t in tagged_polys(lambda t: t.get("amenity") == "fountain"):
    c = g.centroid
    if inside((c.x, c.y)):
        fountains.append([round(c.x, 1), round(c.y, 1), round(math.sqrt(g.area / math.pi), 1)])

flat = lambda g, tol=0.3: [r for r in (rings(p, tol) for p in polys(g)) if r]
scene = {
    "bounds": [round(v, 1) for v in (x0, y0, x1, y1)], "terrain": terrain,
    "grass": flat(grass), "wood": flat(wood), "pitch": flat(pitch), "parking": flat(parking), "plaza": flat(plaza),
    "piers": flat(piers), "ponds": flat(ponds), "buildings": buildings, "roads": roads, "arches": arches, "trees": trees, "fountains": fountains,
}
out = HERE / "scene.json"
out.write_text(json.dumps(scene, separators=(",", ":")))
print(f"river level {RIVER:.1f} m, ground up to {tz.max():.0f} m above it")
print(f"buildings {len(buildings)}: heights from lidar {source['lidar']}, map tags {source['tag']}, guessed {source['guess']}")
print(f"bridge nodes {len(pinned)}, {measured} with a measured deck height; arches {[(a['n'], a['z']) for a in arches]}")
print(f"roads {len(roads)}, trees {len(trees)}, terrain {tw} x {th}, snapped shore points {len(snaps)}, file {out.stat().st_size / 1e6:.2f} MB")
