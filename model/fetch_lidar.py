"""Download the USGS 3DEP LiDAR points covering an area.

The survey is published as an Entwine Point Tile (EPT) octree in the public bucket
usgs-lidar-public. This walks the octree down to DEPTH, keeps the nodes that overlap the
bounding box, and saves each node's .laz file. Files already on disk are not downloaded again,
so several overlapping areas can share one node folder.

  python3 model/fetch_lidar.py [survey] [depth]
      BBOX=west,south,east,north and LIDAR_OUT=<folder> override the Pittsburgh defaults.

Also importable: fetch(survey, bbox, depth, out) returns the paths of the nodes for that box.
"""
import json, math, os, sys, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
R = 6378137.0
_hierarchy = {}


def merc(lon, lat):
    return math.radians(lon) * R, math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)) * R


def get(url, tries=4):
    for i in range(tries):
        try:
            return urllib.request.urlopen(url, timeout=120).read()
        except Exception:
            if i == tries - 1:
                raise


def nodes(survey, bbox, depth):
    """EPT node keys with points that overlap bbox (west, south, east, north), down to depth."""
    base = "https://usgs-lidar-public.s3.us-west-2.amazonaws.com/" + survey
    if (survey, "ept") not in _hierarchy:
        _hierarchy[(survey, "ept")] = json.loads(get(base + "/ept.json"))
    bx0, by0, bz0, bx1, by1, bz1 = _hierarchy[(survey, "ept")]["bounds"]
    x0, y0 = merc(bbox[0], bbox[1]); x1, y1 = merc(bbox[2], bbox[3])
    x0 -= 40; y0 -= 40; x1 += 40; y1 += 40
    wanted = []

    def overlaps(d, x, y):
        size = (bx1 - bx0) / (1 << d)
        nx0, ny0 = bx0 + x * size, by0 + y * size
        return nx0 < x1 and nx0 + size > x0 and ny0 < y1 and ny0 + size > y0

    def walk(key, hier_key):
        """Depth-first over the hierarchy; `hier_key` names the hierarchy file that lists `key`."""
        if (survey, hier_key) not in _hierarchy:
            _hierarchy[(survey, hier_key)] = json.loads(get(f"{base}/ept-hierarchy/{hier_key}.json"))
        count = _hierarchy[(survey, hier_key)].get(key)
        if count is None:
            return
        d, x, y, z = map(int, key.split("-"))
        if not overlaps(d, x, y):
            return
        if count == -1:                                     # the subtree lives in its own hierarchy file
            return walk(key, key)
        if count > 0:
            wanted.append((key, count))
        if d < depth:
            for dx in (0, 1):
                for dy in (0, 1):
                    for dz in (0, 1):
                        walk(f"{d + 1}-{2 * x + dx}-{2 * y + dy}-{2 * z + dz}", hier_key)

    walk("0-0-0-0", "0-0-0-0")
    return base, wanted


def fetch(survey, bbox, depth, out, verbose=True):
    base, wanted = nodes(survey, bbox, depth)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)

    def one(item):
        key, _ = item
        dst = out / f"{key}.laz"
        if not dst.exists():
            tmp = dst.with_suffix(".part")
            tmp.write_bytes(get(f"{base}/ept-data/{key}.laz"))
            tmp.rename(dst)                                 # never leave a half-written node behind
        return dst

    with ThreadPoolExecutor(6) as ex:
        paths = list(ex.map(one, wanted))
    if verbose:
        print(f"{len(wanted)} nodes, {sum(c for _, c in wanted) / 1e6:.1f} million points, to depth {depth}, "
              f"{sum(p.stat().st_size for p in paths) / 1e6:.0f} MB in {out}", flush=True)
    return paths


if __name__ == "__main__":
    survey = sys.argv[1] if len(sys.argv) > 1 else "PA_WesternPA_1_2019"
    depth = int(sys.argv[2]) if len(sys.argv) > 2 else 11
    bbox = tuple(map(float, os.environ["BBOX"].split(","))) if os.environ.get("BBOX") else (-80.0220, 40.4350, -79.9960, 40.4490)
    fetch(survey, bbox, depth, Path(os.environ["LIDAR_OUT"]) if os.environ.get("LIDAR_OUT") else HERE / "lidar" / "nodes")
