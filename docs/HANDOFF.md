# Handoff: where LittlePGH stands

This document is for whoever picks the work up next. The plans are in the two issues:

- Pittsburgh: https://github.com/brian-bell/littlepgh/issues/1
- Cranberry Township: https://github.com/brian-bell/littlepgh/issues/2

Everything here was built and run as experiments. Nothing is deployed, and no generated tiles or
downloaded data are committed; the commands below regenerate them.

## Decisions made

- **Image model:** Nano Banana 2.1 (`gemini-nano-banana-2.1`), 4K output, original short prompt
  (`PROMPT` in `draw.py`), with one already-drawn tile as the style reference.
- **Site:** littlepgh.com on Cloudflare. Cranberry Township is a separate page.
- **Cranberry is drawn from our own 3D model**, because Google has no real 3D model there.

## Setup

```bash
npm install
```

```bash
npm run setup
```

```bash
pip install pillow numpy scipy shapely laspy lazrs
```

Headless rendering uses Playwright's Chromium with software WebGL. `render.mjs` and
`suburb/render_tiles.mjs` expect a `playwright` package that can launch Chromium.

Keys, read from the environment (never commit them):

| Variable | Used by | Notes |
|---|---|---|
| `GOOGLE_MAPS_API_KEY` | `render.mjs` | Needs the Map Tiles API enabled |
| `GEMINI_API_KEY` | `draw_gemini.py` | The project must be on a paid tier; the free tier has zero quota for image models |
| `OPENAI_API_KEY` | `draw.py` | Only for the GPT Image 2 comparison |

Each script also works with the variable unset when a network proxy injects the key as a header
(`X-Goog-Api-Key`, `x-goog-api-key`, `Authorization: Bearer`), which is how the experiments ran.

## Pipeline 1: Pittsburgh drawn map

Settings are in `config.json` (origin near the Point, 3×3 grid, 2048 px tiles at 10 cm per pixel,
256 px overlap, looking east-northeast at 45°).

| Step | Command | Output |
|---|---|---|
| Placement check | `node render.mjs overview` | `out/overview.png` |
| Render tiles | `node render.mjs tiles` | `out/render/` and `out/depth/` |
| Draw the seed tile | `python3 draw_gemini.py 1,1` | `out/drawn_gemini/1_1.png` |
| Draw the rest | `python3 draw_gemini.py --ref 1,1 0,0 0,1 ...` | `out/drawn_gemini/` |
| Stitch | `python3 stitch.py render` then `python3 stitch.py drawn` | mosaics and `site/tiles/` |
| View | serve `site/` over HTTP and open `index.html` | slider between render and drawing |

Things to know:

- `render.mjs` takes `CONFIG=<file>` and `OUTDIR=<folder>` to render other areas.
- `stitch.py drawn` reads `out/drawn/` (the GPT Image 2 tiles). To stitch Nano Banana tiles, point
  it at `out/drawn_gemini/` or copy them across; this was not wired up.
- `stitch.py depth` builds a depth mosaic. Each pixel packs the distance from the camera plane into
  RGB: `d = near + (R*65536 + G*256 + B) / 16777215 * (far - near)`. With `sy` the pixel's screen
  height in metres above the image centre and `p` the pitch, height is
  `sy*cos(p) - (d - cameraDistance)*sin(p)`. This is the basis for hiding vehicles behind buildings.
- Only the 9-tile test exists. There is no grid generator for a larger area, no water-tile skipping,
  no batch submission and no resume logic yet.

Known problems:

- **Water tone differs between tiles.** A fix that repainted water using the depth data also erased
  the low wharf at the Point and was removed. It needs a better water mask.
- **GPT Image 2 invented a pond** on tile `0,2`; Nano Banana 2.1 drew that tile correctly.
- **Nano Banana with the detailed prompt** (`prompt_detail.txt`) changed a truck into a bus. Kept
  only as a record; do not use it.

## Pipeline 2: free 3D model of Pittsburgh

A three.js model built from OpenStreetMap footprints and USGS LiDAR. It is independent of the drawn
map and costs nothing to generate.

| Step | Command |
|---|---|
| Map data | Download the four `api.openstreetmap.org/api/0.6/map?bbox=` quadrants into `model/data/map1.osm`…`map4.osm`, and relations 1080, 2097217, 7937544 (`/relation/<id>/full`) into `model/data/rel<id>.osm` |
| LiDAR | `python3 model/fetch_lidar.py PA_WesternPA_2_2019 10` |
| Height grids | `python3 model/make_rasters.py` |
| Scene | `python3 model/build_data.py` |
| Page | `node model/build.mjs` → `site/model.html` (self-contained) |

The bounding box (`BBOX`) is hard-coded in `fetch_lidar.py`, `make_rasters.py` and `build_data.py`
and must match the downloaded map quadrants: west -80.0220, south 40.4350, east -79.9960,
north 40.4490, split at -80.0090 and 40.4420. The map download step was done by hand with curl and
has no script.

Results: 914 of 971 building heights come from LiDAR and match published heights closely (BNY
Mellon Center 220.9 m measured against 221 m tagged). Known rough edges: lower bridge decks are
placed a fixed 7.5 m under the measured top deck, the shoreline is stepped at the 4 m terrain grid,
and landmarks are plain boxes. The local coordinate constants in the `model/` scripts are about
0.4% off north–south; `suburb/build_scene.py` uses corrected ones.

## Pipeline 3: Cranberry Township (drawn from our own 3D model)

Settings are in `cranberry/area.json` (test area, 520 m half-size, 15 cm per pixel) and
`cranberry/ortho.json` (straight-down photo render).

| Step | Command |
|---|---|
| Map data | Download `api.openstreetmap.org/api/0.6/map?bbox=<west,south,east,north>` into `cranberry/data/map.osm` |
| LiDAR | `BBOX=<west,south,east,north> LIDAR_OUT=cranberry/lidar/nodes python3 model/fetch_lidar.py PA_WesternPA_2_2019 10` |
| Aerial photo | `CONFIG=cranberry/ortho.json OUTDIR=cranberry/ortho node render.mjs tiles` |
| Scene | `python3 suburb/build_scene.py cranberry` |
| Render tiles | `node suburb/render_tiles.mjs cranberry 1,1` → `cranberry/out_model/render/` |
| Draw | Nano Banana 2.1 with a Pittsburgh tile as the style reference |

Things to know:

- The test bounding box was -80.110861, 40.680277, -80.097139, 40.690723.
- The draw step was run by pointing `draw_gemini`'s module paths at the Cranberry folders from a
  short inline script. `draw_gemini.py` needs proper `--render-dir` style options before a real run.
- Only tile `1,1` was drawn. `cranberry/config.json` is the earlier flat-imagery test and is kept
  for comparison.
- Power lines and sign gantries show up as spikes in the canopy layer. Buildings missing from the
  map stay as soft LiDAR bumps. Residential footprint coverage has not been checked.
- The photo render is the slow step: 16 photo tiles for the test area; about 800 for the township.

## Measured costs and model comparison

| Model | Per tile | Notes |
|---|---|---|
| GPT Image 2, high, 2880 px | $0.74 | Measured from 8 tiles; richest detail |
| Nano Banana 2.1, 4K | about $0.12 | From reported token counts (3,780 image tokens) and published rates |
| Nano Banana Pro, 4K | about $0.24 | Same look as 2.1 |

Batch mode is reported to halve all of these. Both providers' batch endpoints accept these models,
but no batch job has been run, so the discount is unverified. Sample outputs are in
`docs/samples/`.

## Data sources and terms

- Google Photorealistic 3D Tiles (Map Tiles API). The terms for redrawing, texturing and hosting
  derived imagery have not been reviewed.
- OpenStreetMap, © OpenStreetMap contributors (ODbL). `overpass-api.de` refused connections from the
  cloud environment used, so the official API was used instead.
- USGS 3DEP LiDAR, public domain, from the `usgs-lidar-public` bucket (Entwine EPT format).

## Suggested next steps

1. Wire `stitch.py` and `draw_gemini.py` to configurable input and output folders.
2. Write a grid generator for an arbitrary area that skips all-water tiles.
3. Add batch submission and resumable runs, storing tiles durably as they finish.
4. Build the Cranberry commercial core (about 40 tiles) as the first real page.
5. Fix river colour for Pittsburgh, then draw downtown outward from the Point.
