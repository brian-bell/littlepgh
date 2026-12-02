"""Turn the downloaded LiDAR points into height grids for the model area.

Writes model/lidar/rasters.npz with 1-metre grids in the model's local frame (x east, y north):
  ground  bare-earth height (LiDAR class 2), gaps filled from the nearest ground
  surface highest return (roofs, tree tops, bridge decks)
  deck    highest return classified as bridge deck (class 17), NaN elsewhere
Heights are metres above the vertical datum the survey uses (NAVD88).
"""
import json, math, glob
from pathlib import Path
import numpy as np
import laspy
from scipy import ndimage

HERE = Path(__file__).resolve().parent
CFG = json.loads((HERE.parent / "config.json").read_text())
LAT0, LON0 = CFG["origin"]["lat"], CFG["origin"]["lon"]
BBOX = (-80.0220, 40.4350, -79.9960, 40.4490)
KX, KY = math.cos(math.radians(LAT0)) * 111320.0, 110574.0
R = 6378137.0
CELL = 1.0

x0, y0 = (BBOX[0] - LON0) * KX, (BBOX[1] - LAT0) * KY
x1, y1 = (BBOX[2] - LON0) * KX, (BBOX[3] - LAT0) * KY
W, H = int(math.ceil((x1 - x0) / CELL)), int(math.ceil((y1 - y0) / CELL))
ground_sum = np.zeros((H, W)); ground_n = np.zeros((H, W), dtype=np.int32)
surface = np.full((H, W), -np.inf); deck = np.full((H, W), -np.inf)
classes = {}

files = sorted(glob.glob(str(HERE / "lidar" / "nodes" / "*.laz")))
for i, f in enumerate(files):
    las = laspy.read(f)
    lon = np.degrees(np.asarray(las.x) / R)
    lat = np.degrees(2 * np.arctan(np.exp(np.asarray(las.y) / R)) - math.pi / 2)
    px = ((lon - LON0) * KX - x0) / CELL
    py = ((lat - LAT0) * KY - y0) / CELL
    z = np.asarray(las.z, dtype=np.float64)
    c = np.asarray(las.classification)
    ok = (px >= 0) & (px < W) & (py >= 0) & (py < H) & (c != 7) & (c != 18)      # drop noise classes
    ix, iy, z, c = px[ok].astype(np.int64), py[ok].astype(np.int64), z[ok], c[ok]
    for k, n in zip(*np.unique(c, return_counts=True)):
        classes[int(k)] = classes.get(int(k), 0) + int(n)
    g = c == 2
    np.add.at(ground_sum, (iy[g], ix[g]), z[g]); np.add.at(ground_n, (iy[g], ix[g]), 1)
    np.maximum.at(surface, (iy, ix), z)
    d = c == 17
    np.maximum.at(deck, (iy[d], ix[d]), z[d])

print("points by class:", dict(sorted(classes.items())))
have = ground_n > 0
ground = np.where(have, ground_sum / np.maximum(ground_n, 1), np.nan)
# Fill cells with no ground return (under buildings, water) from the nearest cell that has one.
idx = ndimage.distance_transform_edt(~have, return_distances=False, return_indices=True)
ground = ground[tuple(idx)]
ground = ndimage.median_filter(ground, 3)
surface = np.where(np.isfinite(surface), surface, ground)
deck = np.where(np.isfinite(deck), deck, np.nan)
np.savez_compressed(HERE / "lidar" / "rasters.npz", ground=ground.astype(np.float32), surface=surface.astype(np.float32),
                    deck=deck.astype(np.float32), origin=np.array([x0, y0]), cell=CELL)
print(f"grid {W} x {H}, cells with a ground return {have.mean():.0%}, ground {np.nanmin(ground):.1f}..{np.nanmax(ground):.1f} m, "
      f"surface up to {surface.max():.1f} m, bridge-deck cells {np.isfinite(deck).sum()}")
