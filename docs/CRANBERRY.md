# Cranberry Township pipeline

Cranberry Township gets its own page (`site/cranberry/`, served as littlepgh.com/cranberry). Google
has no real 3D model there, so each tile is rendered from a 3D model we build ourselves and then
redrawn by Nano Banana 2.1 in the Pittsburgh style. The plan is in
[issue #2](https://github.com/brian-bell/littlepgh/issues/2).

## Quick start

```bash
npm install && npm run setup
pip install pillow numpy scipy shapely laspy lazrs pyarrow
```

```bash
python3 suburb/run.py cranberry sources grid          # boundary, footprints, tile grid (free)
python3 suburb/run.py cranberry build --region core   # LiDAR, photo, scenes, renders for Phase 1
python3 suburb/draw_batch.py cranberry submit --region core
python3 suburb/draw_batch.py cranberry collect        # later; repeat until every job is collected
python3 suburb/run.py cranberry stitch --region core
```

Then serve `site/` over HTTP and open `/cranberry/`. Every step skips finished work, so after an
interruption run the same command again. Leave out `--region core` to do the whole township.

## Steps and costs

| Step | What it does | Output | Cost |
|---|---|---|---|
| `sources` | Township boundary and building footprints from Overture Maps | `cranberry/data/` | free |
| `grid` | Tile grid, chunks and photo tiles for the township | `cranberry/grid.json` (committed) | free |
| `lidar` | USGS 3DEP LiDAR nodes for each chunk (depth 11, the full density) | `cranberry/lidar/nodes/` | free |
| `ortho` | Straight-down Google photo tiles, shared between chunks | `cranberry/ortho/` | Map Tiles API |
| `scene` | Each chunk's 3D scene (terrain, canopy, buildings, photo texture) | `cranberry/chunks/<id>/` | free |
| `render` | 45° tiles of each scene, 2048 px at 15 cm per pixel | `cranberry/out/render/` | free |
| `draw` | Nano Banana 2.1 at 4K, one request per tile | `cranberry/out/drawn/` | about $0.12 a tile |
| `draw_batch.py` | Same requests through the Batch API | `cranberry/out/drawn/` | about half that, if the discount holds |
| `stitch` | Deep-zoom pyramids built a few tiles at a time | `site/cranberry/tiles/` | free |

Sizes from `grid.json` with the settings in `cranberry/area.json`:

| Region | Tiles | Chunks | Photo tiles | Drawing, standard / batch |
|---|---|---|---|---|
| `core` (Phase 1, 2 × 2 km around Routes 19 and 228) | 56 | 18 | 140 | about $7 / $3.50 |
| Whole township | 645 | 178 | 1,061 | about $77 / $39 |

Add roughly 20% for redraws. There are more photo tiles than the plan's estimate of 800 because each
chunk's scene reaches past its tiles to cover the township's 290–460 m range of ground, tree and roof
heights, and edge tiles reach outside the boundary.

## Phase 1 results (2026-12-02)

Run on a Mac with the keys in `.env` (`set -a; . ./.env; set +a` before the paid steps):

- 140 photo tiles, all loaded on the first pass; 18 scenes; 56 renders.
- 56 drawings: 2 interactive (about 27 s each, 3,780 image output tokens, about $0.12) and 54 through
  four batch jobs, which all finished within 30 minutes with no failed tiles.
- Footprints cover 96–100% of the LiDAR's building area in every chunk; 83 LiDAR boxes were added.
- The stitched drawing is 36,352 × 29,184 px, 187 MB of pyramid tiles.

## How it fits together

**One map frame.** Everything is placed in an east-north-up frame at the township centre, the same
frame Google's renderer uses (`suburb/geo.py`). The photo, footprints and LiDAR therefore line up
across the whole township, not only near the centre; a flat latitude/longitude scale would drift
2–3 m by the edges. The frame is turned to the view (azimuth 70°), so tile rows and columns, chunk
rectangles and photo tiles are all aligned with the picture.

**Tiles and chunks.** Tiles sit on one grid for the township, named `<row>_<col>` with row 0 at the
far edge. A chunk is a block of 2 × 2 tiles. Each chunk is built as its own 3D scene, which keeps the
photo texture under the renderer's 8192 px limit and makes the chunk the unit of resumable work.
Tiles rendered from neighbouring chunks agree to the pixel in their overlaps. The grid is
committed so tile names stay fixed while regions are added.

**Footprints.** Overture's buildings layer merges OpenStreetMap with Microsoft's machine-learned
footprints. In Cranberry OSM has about 3,100 of the 13,900 buildings; the housing areas are almost
entirely Microsoft footprints. Overture is read straight from its public S3 bucket, which also
avoids the OSM API and Overpass, both unreachable from the cloud environment.

**Heights.** A building's height is the 75th percentile of the LiDAR surface inside its footprint
above the 5th percentile of the ground around it. Buildings too new or small to measure fall back to
Overture's height, then floors, then 4.5 m.

**Buildings with no footprint.** The survey does not classify buildings, so roofs are told from trees
by their echoes: a roof returns one echo per laser pulse, a tree crown several. Solid raised areas at
least 3 m wide and 40 m² that no footprint covers become extruded boxes (`scene.lidarFootprints`).
Bridge decks (LiDAR class 17) are kept out of this. Each chunk's `stats.json` reports how much of the
building area found in the LiDAR the footprints cover, and `coverage.png` shows it.

**Wires and gantries.** Points classified as wires are dropped, then the canopy layer is opened with a
3 m window (`scene.clutterOpeningM`), which removes anything narrower than that in every direction:
power lines, sign gantries, light poles. Tree crowns stay.

**Stitching.** `suburb/pyramid.py` never builds the full mosaic, which would be several gigapixels.
It finds the seams between neighbouring tiles, composites each 1024 px output tile from the few
source tiles under it, then halves level by level. Output tiles outside the township are not
written.

## Reviewing and redrawing

Look at the stitched page or at `cranberry/out/drawn/`. To redraw tiles, delete their PNGs and submit
again (`draw_batch.py submit` only sends tiles that have no drawing), or redraw immediately with
`python3 suburb/run.py cranberry draw --chunks <id> --force`.

## Checks

- `docs/samples/cranberry_core_model-grey.jpg` is the Phase 1 area stitched from all 56 rendered
  tiles with grey stand-in photos, as a check of the grid, chunks and stitching.

- `PLACEHOLDER_PHOTO=1 python3 suburb/build_scene.py cranberry <chunk>` builds a scene with a grey
  texture, for checking geometry without paying for photo tiles.
- `cranberry/chunks/<id>/coverage.png`: blue mapped footprints, red LiDAR-only buildings, green
  canopy, magenta clutter removed.

## Open questions

- **Final scale.** 15 cm per pixel was chosen on a commercial tile; check a residential tile once the
  photos exist.
- **Hosting.** At 4K drawings and 1024 px pyramid tiles, the township is roughly 8,000 base tiles plus
  a third more for the upper levels, about 10,500 files and 3 GB. That fits Cloudflare Pages' 20,000
  file limit but is close enough that R2 may be the safer home.
- **Terms.** The Google Map Tiles API terms for using the imagery as a texture have not been reviewed.
- **Batch discount.** The batch jobs ran fine; check the Gemini billing page to confirm they were
  charged at the batch rate.
