# Cranberry Township pipeline

Cranberry Township gets its own page (`site/cranberry/`, served as littlepgh.com/cranberry). Google
has no real 3D model there, so each tile is rendered from a 3D model we build ourselves and then
redrawn by Nano Banana 2.1 in the Pittsburgh style. The plan is in
[issue #2](https://github.com/brian-bell/littlepgh/issues/2).

**Status:** the whole township is drawn and stitched (645 of 645 tiles, finished 2026-12-03). The map
is not hosted yet, and the drawings and stitched tiles exist only on the machine that made them.

![The drawn township](samples/cranberry_township_drawn.jpg)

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

## Whole-township results (2026-12-03)

Run on the same Mac, without `--region`:

- **Photo tiles:** all 1,061 loaded.
- **Scenes and renders:** 178 scenes and 645 renders, no failures. Footprints cover a median 99% of
  the LiDAR's building area per chunk. The weakest are `4_3` (36%), `4_16` (80%) and `3_3` (81%);
  buildings found only in the LiDAR are drawn as boxes there.
- **Drawings:** 645 of 645 with Nano Banana 2.1, 643 of them through the Batch API. Commercial and
  housing areas are all at 15 cm per pixel.
- **Stitched drawing:** 136,704 × 93,696 px, 11,005 files, 2.05 GB. The render layer behind the
  slider is half that size each way: 2,875 files, 0.68 GB.
- **Gaps in the outline:** the notches near the right edge of the picture are outside the township
  boundary. They are not missing tiles.

Time for the steps that ran in one go: LiDAR 20 minutes, scenes 12, renders 8, each stitch 19. The
photo tiles took most of the evening. Disk use under `cranberry/` and `site/cranberry/tiles/` is about
33 GB: photos 8.2, renders and drawings 17, LiDAR 3.2, chunks 1.6, stitched tiles 2.6.

**When the Gemini credits run out.** Batch jobs still end as `BATCH_STATE_SUCCEEDED`, but `collect`
lists tiles refused with "Precondition check failed". This happened twice: 388 of 589 tiles were
refused, then 66 of those 388 on the second try. After topping up, run `submit` again; it sends only
tiles with no drawing. All of them drew in the end.

**Cost.** The Gemini spend seen just after Phase 1 was about $1.46 for 56 tiles, or $0.03 a tile. That
is below even the half-price batch estimate, and billing may have been lagging. The total for the
township was not recorded.

## Nano Banana 3 test (2026-12-09)

Four tiles were redrawn with `gemini-nano-banana-3`, using the same prompt, style reference and 4K
size: `14_28` and `14_29` (commercial), `14_15` and `15_15` (housing).

- **Sharper up close.** Storefronts, windows, rooftop units and houses have more real detail.
- **Strays from the style.** Lines are thinner and patchier, trees and car parks look like painted
  photos, and `14_29` has smeared patches along the road. Mixed with the 2.1 tiles it would leave a
  visible seam.
- **Costs about the same:** $0.12 to $0.14 a tile at the standard rate, against about $0.12 for 2.1.
  Both models also bill "thinking" tokens: 562 to 2,637 a tile here, and about 670 on average in the
  township's 2.1 batch drawings.

The township map stays on 2.1. A stricter prompt or a Nano Banana 3 style reference has not been tried.

- [Side by side, 2.1 left and 3 right](samples/cranberry_nano-banana-3_sheet.jpg)
- [Close-ups of `14_28` and `14_15`](samples/cranberry_nano-banana-3_detail.jpg)

To repeat it without touching the map's drawings:

```bash
python3 draw_gemini.py --render-dir cranberry/out/render --out-dir cranberry/out/drawn_nb3 \
  --ref-image docs/samples/point_nano-banana-2.1.jpg --model gemini-nano-banana-3 --size 4K \
  14_28 14_29 14_15 15_15
```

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

- **Hosting.** Both layers together are 13,880 files and 2.7 GB, and no file is over 0.5 MB. That fits
  Cloudflare Pages' [limits](https://developers.cloudflare.com/pages/platform/limits/) (20,000 files on
  the free plan, 100,000 on paid plans, 25 MiB a file). R2 is the alternative. Not decided.
- **Redraw pass.** Colour shifts between some neighbouring tiles, most visibly brown or dark patches of
  woodland in the lower half of the overview. No tiles have been redrawn for looks yet.
- **Backup.** The drawings and photo tiles cost money to remake, and they are not in git.
- **Terms.** The Google Map Tiles API terms for using the imagery as a texture have not been reviewed.
- **Batch discount.** The spend seen after Phase 1 fits a discount, but check the Gemini billing page
  for the township total to confirm the rate.
