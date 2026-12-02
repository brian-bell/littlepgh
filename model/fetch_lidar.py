"""Download the USGS 3DEP LiDAR points covering the model area.

The survey is published as an Entwine Point Tile (EPT) octree in the public bucket
usgs-lidar-public. This walks the octree down to DEPTH, keeps the nodes that overlap the
model's bounding box, and saves each node's .laz file under model/lidar/nodes/.
"""
import json, math, sys, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = "https://usgs-lidar-public.s3.us-west-2.amazonaws.com/" + (sys.argv[1] if len(sys.argv) > 1 else "PA_WesternPA_1_2019")
DEPTH = int(sys.argv[2]) if len(sys.argv) > 2 else 11
import os
BBOX = tuple(map(float, os.environ["BBOX"].split(","))) if os.environ.get("BBOX") else (-80.0220, 40.4350, -79.9960, 40.4490)   # west, south, east, north
OUT = Path(os.environ["LIDAR_OUT"]) if os.environ.get("LIDAR_OUT") else HERE / "lidar" / "nodes"
R = 6378137.0


def merc(lon, lat):
    return math.radians(lon) * R, math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)) * R


def get(url, tries=4):
    for i in range(tries):
        try:
            return urllib.request.urlopen(url, timeout=120).read()
        except Exception as e:
            if i == tries - 1:
                raise
    return None


ept = json.loads(get(BASE + "/ept.json"))
bx0, by0, bz0, bx1, by1, bz1 = ept["bounds"]
x0, y0 = merc(BBOX[0], BBOX[1]); x1, y1 = merc(BBOX[2], BBOX[3])
x0 -= 40; y0 -= 40; x1 += 40; y1 += 40


def overlaps(d, x, y):
    size = (bx1 - bx0) / (1 << d)
    nx0, ny0 = bx0 + x * size, by0 + y * size
    return nx0 < x1 and nx0 + size > x0 and ny0 < y1 and ny0 + size > y0


wanted, cache = [], {}

def walk(key, hier_key):
    """Depth-first over the hierarchy; `hier_key` names the hierarchy file that lists `key`."""
    if hier_key not in cache:
        cache[hier_key] = json.loads(get(f"{BASE}/ept-hierarchy/{hier_key}.json"))
    count = cache[hier_key].get(key)
    if count is None:
        return
    d, x, y, z = map(int, key.split("-"))
    if not overlaps(d, x, y):
        return
    if count == -1:                                     # the subtree lives in its own hierarchy file
        return walk(key, key)
    if count > 0:
        wanted.append((key, count))
    if d < DEPTH:
        for dx in (0, 1):
            for dy in (0, 1):
                for dz in (0, 1):
                    walk(f"{d + 1}-{2 * x + dx}-{2 * y + dy}-{2 * z + dz}", hier_key)


walk("0-0-0-0", "0-0-0-0")
print(f"{len(wanted)} nodes, {sum(c for _, c in wanted) / 1e6:.1f} million points, to depth {DEPTH}", flush=True)
OUT.mkdir(parents=True, exist_ok=True)


def fetch(item):
    key, _ = item
    dst = OUT / f"{key}.laz"
    if not dst.exists():
        data = get(f"{BASE}/ept-data/{key}.laz")
        dst.write_bytes(data)
    return dst.stat().st_size


with ThreadPoolExecutor(6) as ex:
    total = sum(ex.map(fetch, wanted))
print(f"downloaded {total / 1e6:.0f} MB into {OUT}")
