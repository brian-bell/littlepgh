"""Download the township boundary and building footprints from Overture Maps.

  python3 suburb/sources.py <area folder>          e.g. cranberry

Writes <area>/data/boundary.geojson and <area>/data/buildings.geojson.

Overture's buildings layer merges OpenStreetMap with Microsoft's and Google's machine-learned
footprints, which fills in houses OSM has not mapped. The files are public GeoParquet on S3 and
are read with row-group filtering on their bbox columns, so only the parts covering the area are
fetched. The township boundary comes from Overture's division areas.
"""
import json, os, sys, time
from urllib.parse import urlparse

import pyarrow.compute as pc
import pyarrow.dataset as ds
import pyarrow.fs as pfs
import shapely
from shapely.geometry import mapping, shape

sys.path.insert(0, os.path.dirname(__file__))
from geo import load_area

BUCKET = "overturemaps-us-west-2"


def s3():
    kw = {"anonymous": True, "region": "us-west-2"}
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    if proxy:
        p = urlparse(proxy)
        kw["proxy_options"] = {k: v for k, v in {"scheme": p.scheme, "host": p.hostname, "port": p.port,
                                                  "username": p.username, "password": p.password}.items() if v}
    return pfs.S3FileSystem(**kw)


def bbox_filter(w, s, e, n):
    return ((pc.field("bbox", "xmin") < e) & (pc.field("bbox", "xmax") > w) &
            (pc.field("bbox", "ymin") < n) & (pc.field("bbox", "ymax") > s))


def boundary(fs, release, spec, near):
    d = ds.dataset(f"{BUCKET}/release/{release}/theme=divisions/type=division_area/", filesystem=fs, format="parquet")
    lon, lat = near
    t = d.to_table(filter=bbox_filter(lon - 0.01, lat - 0.01, lon + 0.01, lat + 0.01) & (pc.field("subtype") == spec["subtype"]),
                   columns=["id", "names", "subtype", "class", "region", "geometry"])
    rows = [r for r in t.to_pylist() if (r["names"] or {}).get("primary") == spec["name"]
            and (not spec.get("region") or r["region"] == spec["region"]) and r["class"] == "land"]
    if len(rows) != 1:
        sys.exit(f"expected one boundary named {spec['name']!r}, found {len(rows)}")
    geom = shapely.from_wkb(rows[0]["geometry"])
    return geom, rows[0]["id"]


def buildings(fs, release, bounds):
    d = ds.dataset(f"{BUCKET}/release/{release}/theme=buildings/type=building/", filesystem=fs, format="parquet")
    t = d.to_table(filter=bbox_filter(*bounds),
                   columns=["id", "sources", "height", "num_floors", "class", "names", "is_underground", "geometry"])
    feats = []
    for r in t.to_pylist():
        if r["is_underground"]:
            continue
        src = (r["sources"] or [{}])[0].get("dataset", "")
        feats.append({"type": "Feature", "geometry": mapping(shapely.from_wkb(r["geometry"])),
                      "properties": {"id": r["id"], "source": src, "height": r["height"], "floors": r["num_floors"],
                                     "class": r["class"], "name": (r["names"] or {}).get("primary") or ""}})
    return feats


def main(area_arg):
    area, cfg = load_area(area_arg)
    release = cfg["overture"]["release"]
    fs = s3()
    (area / "data").mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    geom, bid = boundary(fs, release, cfg["boundary"]["overture"], (cfg["origin"]["lon"], cfg["origin"]["lat"]))
    (area / "data" / "boundary.geojson").write_text(json.dumps(
        {"type": "Feature", "geometry": mapping(geom), "properties": {"overture_id": bid, "release": release}}))
    w, s, e, n = geom.bounds
    pad = 0.006                     # about 500 m, for the parts of edge tiles outside the boundary
    print(f"boundary {cfg['boundary']['overture']['name']}: bounds {geom.bounds}, {time.time() - t0:.0f}s", flush=True)
    feats = buildings(fs, release, (w - pad, s - pad, e + pad, n + pad))
    (area / "data" / "buildings.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": feats}))
    by = {}
    for f in feats:
        by[f["properties"]["source"]] = by.get(f["properties"]["source"], 0) + 1
    print(f"buildings {len(feats)} {by}, {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main(sys.argv[1])
