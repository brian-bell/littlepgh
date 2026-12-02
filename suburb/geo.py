"""Shared geometry for an area drawn from our own 3D model (see docs/CRANBERRY.md).

Frames, all in metres:

- ENU: east-north-up tangent plane at the area origin. Google's 3D Tiles renderer
  (src/render-page.js) uses the same frame, so the straight-down photo lines up with the
  OpenStreetMap footprints and the LiDAR across the whole township, not just near the origin.
- Map frame (a, b): ENU rotated to the view. `a` runs left to right across the picture and `b`
  runs away from the viewer along the ground. A ground point at height z above the area's
  datum appears at screen x = a, screen y = b*sin(pitch) + z*cos(pitch).
- Chunk frame: the map frame shifted to a chunk's centre. Each 3D scene is built in this frame.

Tiles sit on one grid for the whole area, so tiles from different chunks and runs stitch together.
"""
import json, math
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent

# WGS84
A_WGS = 6378137.0
F_WGS = 1 / 298.257223563
E2 = F_WGS * (2 - F_WGS)
MERC_R = 6378137.0


def load_area(area):
    area = Path(area)
    if not area.is_absolute():
        area = (ROOT / area) if (ROOT / area).exists() else area.resolve()
    cfg = json.loads((area / "area.json").read_text())
    return area, cfg


def geodetic_to_ecef(lon, lat, h):
    lon, lat = np.radians(lon), np.radians(lat)
    n = A_WGS / np.sqrt(1 - E2 * np.sin(lat) ** 2)
    return ((n + h) * np.cos(lat) * np.cos(lon), (n + h) * np.cos(lat) * np.sin(lon), (n * (1 - E2) + h) * np.sin(lat))


class Frame:
    """Projection between lon/lat, ENU at the origin, the map frame, and screen coordinates."""

    def __init__(self, cfg):
        o = cfg["origin"]
        self.lon0, self.lat0 = o["lon"], o["lat"]
        # Ellipsoid height of the datum. LiDAR and the datum are orthometric (NAVD88); the geoid sits
        # about 33 m below the ellipsoid around Pittsburgh. Only matters for the photo camera's height.
        self.datum = cfg["zDatum"]
        self.h0 = cfg["zDatum"] + cfg.get("geoidHeight", -33.0)
        self.x0, self.y0, self.z0 = geodetic_to_ecef(self.lon0, self.lat0, self.h0)
        lo, la = math.radians(self.lon0), math.radians(self.lat0)
        self.E = np.array([-math.sin(lo), math.cos(lo), 0.0])
        self.N = np.array([-math.sin(la) * math.cos(lo), -math.sin(la) * math.sin(lo), math.cos(la)])
        self.U = np.array([math.cos(la) * math.cos(lo), math.cos(la) * math.sin(lo), math.sin(la)])
        az = math.radians(cfg["view"]["azimuthDeg"])
        self.pitch = math.radians(cfg["view"]["pitchDeg"])
        self.sinp, self.cosp = math.sin(self.pitch), math.cos(self.pitch)
        self.r = (math.cos(az), -math.sin(az))      # screen right, on the ground
        self.fg = (math.sin(az), math.cos(az))      # away from the viewer, on the ground

    # lon/lat <-> ENU (horizontal only; points are taken at the datum height)
    def enu(self, lon, lat, h=None):
        lon, lat = np.asarray(lon, dtype=np.float64), np.asarray(lat, dtype=np.float64)
        X, Y, Z = geodetic_to_ecef(lon, lat, self.h0 if h is None else h)
        d = (X - self.x0, Y - self.y0, Z - self.z0)
        e = d[0] * self.E[0] + d[1] * self.E[1] + d[2] * self.E[2]
        n = d[0] * self.N[0] + d[1] * self.N[1] + d[2] * self.N[2]
        return e, n

    def lonlat(self, e, n):
        """ENU (on the tangent plane, at the datum height) back to lon/lat."""
        e, n = np.asarray(e, dtype=np.float64), np.asarray(n, dtype=np.float64)
        X = self.x0 + e * self.E[0] + n * self.N[0]
        Y = self.y0 + e * self.E[1] + n * self.N[1]
        Z = self.z0 + e * self.E[2] + n * self.N[2]
        lon = np.arctan2(Y, X)
        p = np.hypot(X, Y)
        lat = np.arctan2(Z, p * (1 - E2))
        for _ in range(5):
            nn = A_WGS / np.sqrt(1 - E2 * np.sin(lat) ** 2)
            h = p / np.cos(lat) - nn
            lat = np.arctan2(Z, p * (1 - E2 * nn / (nn + h)))
        return np.degrees(lon), np.degrees(lat)

    # ENU <-> map frame
    def ab(self, e, n):
        e, n = np.asarray(e, dtype=np.float64), np.asarray(n, dtype=np.float64)
        return e * self.r[0] + n * self.r[1], e * self.fg[0] + n * self.fg[1]

    def en(self, a, b):
        a, b = np.asarray(a, dtype=np.float64), np.asarray(b, dtype=np.float64)
        return a * self.r[0] + b * self.fg[0], a * self.r[1] + b * self.fg[1]

    def ab_lonlat(self, lon, lat):
        return self.ab(*self.enu(lon, lat))

    def lonlat_ab(self, a, b):
        return self.lonlat(*self.en(a, b))

    def ab_mercator(self, x, y):
        """EPSG:3857 metres (the LiDAR's horizontal frame) to the map frame."""
        lon = np.degrees(np.asarray(x) / MERC_R)
        lat = np.degrees(2 * np.arctan(np.exp(np.asarray(y) / MERC_R)) - math.pi / 2)
        return self.ab_lonlat(lon, lat)

    def ab_geom(self, geom):
        """A shapely geometry in lon/lat to the map frame."""
        import shapely
        return shapely.transform(geom, lambda xy: np.column_stack(self.ab_lonlat(xy[:, 0], xy[:, 1])))

    def screen(self, a, b, z=0.0):
        return a, b * self.sinp + z * self.cosp


def tile_size_m(cfg):
    return cfg["renderPx"] * cfg["metersPerPx"]


def step_m(cfg):
    return (cfg["renderPx"] - cfg["overlapPx"]) * cfg["metersPerPx"]


def load_grid(area):
    return json.loads((Path(area) / "grid.json").read_text())


def tile_name(r, c):
    return f"{r}_{c}"
