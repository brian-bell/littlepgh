"""Redraw rendered tiles as illustrations with OpenAI's image model.

  python3 draw.py 1,1            draw the seed tile from the prompt alone
  python3 draw.py --ref 1,1 all  draw every remaining tile using tile 1,1 as the style reference

Each call sends the 3D render (plus the style reference, when given) and saves
out/drawn/<row>_<col>.png. Tiles that already exist are skipped unless --force.
Auth: OPENAI_API_KEY, or leave it unset when a network proxy injects the key.
"""
import argparse, base64, json, os, sys, time, uuid, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CFG = json.loads((ROOT / "config.json").read_text())

PROMPT = """Redraw the first image as a hand-illustrated isometric city map tile of Pittsburgh.

The first image is a 3D scan seen from above at 45 degrees. Keep the geometry exactly: every building, \
street, bridge, path, tree, vehicle and shoreline stays at the same position, size, angle and height, \
and the framing does not shift, crop or zoom. Do not add, remove or move anything, and do not invent \
buildings, roads or boats where the scan shows water, grass or pavement.

Style: clean detailed illustration with fine dark outlines, flat colours with soft shading, crisp \
windows and rooftop details, tidy rounded trees, calm flat river water in a muted green-blue with a \
few light ripple lines, even midday light with short soft shadows. Repair the scan's defects: melted \
trees become proper trees, blobby cars become neat little cars, sagging walls become straight.

No text, labels, borders, frames or watermarks. Fill the whole square edge to edge."""

REF_NOTE = """

The second image is an already finished neighbouring tile. Match its drawing style, line weight, \
palette, water and trees exactly, but take all content and layout from the first image only."""


def multipart(fields, files):
    bd = uuid.uuid4().hex
    out = b""
    for k, v in fields:
        out += f'--{bd}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    for k, name, data in files:
        out += (f'--{bd}\r\nContent-Disposition: form-data; name="{k}"; filename="{name}"\r\n'
                f"Content-Type: image/png\r\n\r\n").encode() + data + b"\r\n"
    return out + f"--{bd}--\r\n".encode(), bd


def draw(tile, ref, args):
    dst = ROOT / "out" / "drawn" / f"{tile}.png"
    if dst.exists() and not args.force:
        return tile, "exists"
    files = [("image[]", "render.png", (ROOT / "out" / "render" / f"{tile}.png").read_bytes())]
    prompt = PROMPT
    if ref:
        files.append(("image[]", "style.png", (ROOT / "out" / "drawn" / f"{ref}.png").read_bytes()))
        prompt += REF_NOTE
    size = f"{CFG['drawPx']}x{CFG['drawPx']}"
    body, bd = multipart([("model", args.model), ("prompt", prompt), ("size", size),
                          ("quality", args.quality), ("n", "1")], files)
    headers = {"Content-Type": f"multipart/form-data; boundary={bd}"}
    if os.environ.get("OPENAI_API_KEY"):
        headers["Authorization"] = "Bearer " + os.environ["OPENAI_API_KEY"]
    for attempt in range(3):
        req = urllib.request.Request("https://api.openai.com/v1/images/edits", data=body, headers=headers)
        try:
            t0 = time.time()
            res = json.loads(urllib.request.urlopen(req, timeout=900).read())
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(base64.b64decode(res["data"][0]["b64_json"]))
            (dst.with_suffix(".json")).write_text(json.dumps({"usage": res.get("usage"), "seconds": round(time.time() - t0), "ref": ref}))
            return tile, f"ok {round(time.time() - t0)}s usage={res.get('usage')}"
        except urllib.error.HTTPError as e:
            msg = e.read().decode()[:600]
            if e.code in (429, 500, 502, 503) and attempt < 2:
                time.sleep(20 * (attempt + 1))
                continue
            return tile, f"HTTP {e.code}: {msg}"
        except Exception as e:  # timeouts and dropped connections
            if attempt < 2:
                time.sleep(10)
                continue
            return tile, f"failed: {e}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tiles", nargs="+", help="row,col pairs, or 'all'")
    ap.add_argument("--ref", help="row,col of an already drawn tile to use as style reference")
    ap.add_argument("--model", default="gpt-image-2")
    ap.add_argument("--quality", default="high")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--parallel", type=int, default=4)
    args = ap.parse_args()
    g = CFG["grid"]
    names = [f"{r}_{c}" for r in range(g["rows"]) for c in range(g["cols"])] if args.tiles == ["all"] \
        else [t.replace(",", "_") for t in args.tiles]
    ref = args.ref.replace(",", "_") if args.ref else None
    names = [n for n in names if n != ref]
    with ThreadPoolExecutor(args.parallel) as ex:
        for tile, status in ex.map(lambda n: draw(n, ref, args), names):
            print(tile, status, flush=True)


if __name__ == "__main__":
    main()
