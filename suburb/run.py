"""Run the Cranberry-style pipeline in resumable chunks.

  python3 suburb/run.py <area> <step> [<step> ...] [--region core] [--chunks 3_4,3_5] [--force]

Steps, in order (`build` = lidar ortho scene render):
  sources   township boundary and building footprints from Overture Maps        (free)
  grid      tile grid and chunks -> grid.json                                     (free)
  lidar     USGS LiDAR nodes for each chunk -> lidar/nodes/, chunks/<id>/lidar.json (free)
  ortho     straight-down Google photo tiles -> ortho/<i>_<j>.png                 (Map Tiles API)
  scene     each chunk's 3D scene -> chunks/<id>/scene.json, photo.jpg, stats.json (free)
  render    45-degree tiles of each scene -> out/render/<r>_<c>.png               (free)
  draw      Nano Banana, one request per tile -> out/drawn/<r>_<c>.png           (Gemini API)
            (for half-price batch drawing use suburb/draw_batch.py instead)
  stitch    deep-zoom pyramids -> site/<area>/tiles/                             (free)

Every step skips work whose output already exists, so an interrupted run is resumed by running
the same command again. --force redoes the step for the selected chunks. With --region only the
chunks and tiles of that region (area.json "regions") are processed.
"""
import argparse, json, os, subprocess, sys, time
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
from geo import ROOT, Frame, load_area, load_grid

STEPS = ["sources", "grid", "lidar", "ortho", "scene", "render", "draw", "stitch"]


def log(area, **kw):
    kw["time"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    (area / "runs").mkdir(exist_ok=True)
    with open(area / "runs" / "log.jsonl", "a") as f:
        f.write(json.dumps(kw) + "\n")


def selection(grid, region, chunks):
    cids = [c for c, v in grid["chunks"].items() if (not region or region in v["regions"]) and (not chunks or c in chunks)]
    tiles = {t: c for c in cids for t in grid["chunks"][c]["tiles"]}
    if region:
        keep = {f"{t['r']}_{t['c']}" for t in grid["tiles"] if region in t["regions"]}
        tiles = {t: c for t, c in tiles.items() if t in keep}
    return cids, tiles


def sh(cmd, env=None):
    print("+", " ".join(map(str, cmd)), flush=True)
    return subprocess.run(list(map(str, cmd)), cwd=ROOT, env={**os.environ, **(env or {})}).returncode


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("area")
    ap.add_argument("steps", nargs="+")
    ap.add_argument("--region")
    ap.add_argument("--chunks", help="comma-separated chunk ids")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    area, cfg = load_area(a.area)
    steps = [s for st in a.steps for s in (["lidar", "ortho", "scene", "render"] if st == "build" else [st])]
    for s in steps:
        if s not in STEPS:
            sys.exit(f"unknown step {s}; steps are {' '.join(STEPS)} and build")
    chunk_arg = set(a.chunks.split(",")) if a.chunks else None

    for step in sorted(steps, key=STEPS.index):
        t0 = time.time()
        if step == "sources":
            if a.force or not (area / "data" / "buildings.geojson").exists():
                if sh([sys.executable, "suburb/sources.py", area]):
                    sys.exit("sources failed")
            log(area, step=step, seconds=round(time.time() - t0))
            continue
        if step == "grid":
            if a.force or not (area / "grid.json").exists():
                if sh([sys.executable, "suburb/grid.py", area]):
                    sys.exit("grid failed")
            log(area, step=step, seconds=round(time.time() - t0))
            continue

        grid = load_grid(area)
        cids, tiles = selection(grid, a.region, chunk_arg)
        print(f"== {step}: {len(cids)} chunks, {len(tiles)} tiles", flush=True)
        failed = []

        if step == "lidar":
            sys.path.insert(0, str(ROOT / "model"))
            from fetch_lidar import nodes, fetch
            for n, cid in enumerate(cids, 1):
                dst = area / "chunks" / cid / "lidar.json"
                if dst.exists() and not a.force:
                    continue
                print(f"[{n}/{len(cids)}] chunk {cid}", flush=True)
                paths = fetch(cfg["lidar"]["survey"], grid["chunks"][cid]["bbox"], cfg["lidar"]["depth"], area / "lidar" / "nodes")
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(json.dumps([p.stem for p in paths]))

        elif step == "ortho":
            F = Frame(cfg)
            L = grid["orthoTileM"]
            o = cfg["ortho"]
            need = sorted({t for c in cids for t in grid["chunks"][c]["ortho"]})
            jobs = []
            for name in need:
                i, j = map(int, name.split("_"))
                out = area / "ortho" / f"{name}.png"
                if a.force and out.exists():
                    out.unlink()
                jobs.append({"out": str(out), "sx": (i + 0.5) * L, "sy": (j + 0.5) * L})
            todo = [j for j in jobs if not Path(j["out"]).exists()]
            print(f"{len(need)} photo tiles needed, {len(todo)} to render", flush=True)
            if todo:
                run = area / "runs"
                run.mkdir(exist_ok=True)
                (area / "ortho").mkdir(exist_ok=True)
                conf = {"name": f"{cfg['name']}-ortho", "origin": {"lat": cfg["origin"]["lat"], "lon": cfg["origin"]["lon"], "height": F.h0},
                        "view": {"azimuthDeg": cfg["view"]["azimuthDeg"], "pitchDeg": 90}, "grid": {"cols": 1, "rows": 1},
                        "renderPx": o["renderPx"], "overlapPx": 0, "metersPerPx": o["metersPerPx"], "errorTarget": 2,
                        "cameraDistance": 3000, "near": 100, "far": 6000}
                (run / "ortho-config.json").write_text(json.dumps(conf, indent=1))
                (run / "ortho-jobs.json").write_text(json.dumps(todo))
                if sh(["node", "render.mjs", "list", run / "ortho-jobs.json"], {"CONFIG": str(run / "ortho-config.json")}):
                    failed.append("ortho (some tiles did not load; run again)")

        elif step == "scene":
            for n, cid in enumerate(cids, 1):
                if (area / "chunks" / cid / "scene.json").exists() and not a.force:
                    continue
                print(f"[{n}/{len(cids)}] chunk {cid}", flush=True)
                if sh([sys.executable, "suburb/build_scene.py", area, cid]):
                    failed.append(cid)

        elif step == "render":
            for n, cid in enumerate(cids, 1):
                names = [t for t, c in tiles.items() if c == cid]
                if a.force:
                    for t in names:
                        (area / "out" / "render" / f"{t}.png").unlink(missing_ok=True)
                if all((area / "out" / "render" / f"{t}.png").exists() for t in names):
                    continue
                print(f"[{n}/{len(cids)}] chunk {cid}", flush=True)
                if sh(["node", "suburb/render_tiles.mjs", area, cid, *names]):
                    failed.append(cid)

        elif step == "draw":
            d = cfg["draw"]
            names = sorted(tiles, key=lambda t: tuple(map(int, t.split("_"))))
            cmd = [sys.executable, "draw_gemini.py", "--render-dir", area / "out" / "render", "--out-dir", area / "out" / "drawn",
                   "--ref-image", ROOT / d["styleRef"], "--model", d["model"], "--size", d["size"]]
            if a.force:
                cmd.append("--force")
            if sh(cmd + names):
                failed.append("draw")

        elif step == "stitch":
            extra = ["--region", a.region] if a.region else []
            for layer in ("render", "drawn"):
                if sh([sys.executable, "suburb/pyramid.py", area, layer, *extra]):
                    failed.append(layer)

        log(area, step=step, region=a.region, chunks=len(cids), failed=failed, seconds=round(time.time() - t0))
        if failed:
            sys.exit(f"{step}: failed for {', '.join(failed)}; fix and run again (finished work is kept)")


if __name__ == "__main__":
    main()
