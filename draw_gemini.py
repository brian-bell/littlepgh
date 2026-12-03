"""Redraw rendered tiles with Google's Nano Banana image model (same prompt as draw.py).

  python3 draw_gemini.py 1,1              draw the seed tile from the prompt alone
  python3 draw_gemini.py --ref 1,1 0,2    draw tiles using an already drawn tile as style reference

Other areas (folders may be anywhere):
  python3 draw_gemini.py --render-dir cranberry/out/render --out-dir cranberry/out/drawn \\
      --ref-image docs/samples/point_nano-banana-2.1.jpg 14_28 14_29

Saves <out>/<row>_<col>.png plus a .json with token usage. Existing tiles are skipped unless --force.
Auth: GEMINI_API_KEY, or leave it unset when a network proxy injects x-goog-api-key.
"""
import argparse, base64, io, json, os, time, urllib.request, urllib.error
from pathlib import Path
from PIL import Image
from draw import PROMPT, REF_NOTE, ROOT

API = "https://generativelanguage.googleapis.com"


def jpeg_part(path, size=2048):
    im = Image.open(path).convert("RGB")
    if max(im.size) > size:
        im = im.resize((size, size), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=93)
    return {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(buf.getvalue()).decode()}}


def request_body(render_path, ref_path, size, prompt=None, ref_note=None):
    """The generateContent request for one tile; also used for batch jobs (suburb/draw_batch.py)."""
    prompt = PROMPT if prompt is None else prompt
    ref_note = REF_NOTE if ref_note is None else ref_note
    parts = [{"text": prompt + (ref_note if ref_path else "")}, jpeg_part(render_path)]
    if ref_path:
        parts.append(jpeg_part(ref_path))
    return {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": "1:1", "imageSize": size}}}


def headers(extra=None):
    h = {"Content-Type": "application/json", **(extra or {})}
    if os.environ.get("GEMINI_API_KEY"):
        h["x-goog-api-key"] = os.environ["GEMINI_API_KEY"]
    return h


def save_image(res, dst, meta):
    """Write the last image in a generateContent response to dst; returns the image or an error string."""
    images = [p for c in res.get("candidates", []) for p in c.get("content", {}).get("parts", []) if "inlineData" in p or "inline_data" in p]
    if not images:
        return "no image returned: " + json.dumps(res)[:700]
    data = (images[-1].get("inlineData") or images[-1].get("inline_data"))["data"]
    dst.parent.mkdir(parents=True, exist_ok=True)
    im = Image.open(io.BytesIO(base64.b64decode(data)))
    im.save(dst.with_suffix(".part.png"))
    dst.with_suffix(".part.png").rename(dst)
    dst.with_suffix(".json").write_text(json.dumps({"usage": res.get("usageMetadata"), **meta}))
    return im


def draw(tile, ref_path, args):
    dst = args.out / f"{tile}.png"
    if dst.exists() and not args.force:
        return "exists"
    body = request_body(args.render / f"{tile}.png", ref_path, args.size, args.prompt, args.ref_note)
    url = f"{API}/v1beta/models/{args.model}:generateContent"
    t0 = time.time()
    try:
        res = json.loads(urllib.request.urlopen(urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers()), timeout=600).read())
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code}: {e.read().decode()[:700]}"
    im = save_image(res, dst, {"seconds": round(time.time() - t0), "ref": str(ref_path) if ref_path else None, "model": args.model})
    if isinstance(im, str):
        return im
    return f"ok {im.size} {round(time.time() - t0)}s usage={res.get('usageMetadata')}"


def folder(p):
    """Absolute, or relative to the project; a bare name means a folder under out/, as before."""
    p = Path(p)
    if p.is_absolute():
        return p
    return ROOT / p if (len(p.parts) > 1 or (ROOT / p).exists()) else ROOT / "out" / p


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("tiles", nargs="+")
    ap.add_argument("--ref", help="an already drawn tile in the reference folder, e.g. 1,1")
    ap.add_argument("--ref-image", help="path to any image to use as the style reference")
    ap.add_argument("--model", default="gemini-nano-banana-2.1")
    ap.add_argument("--size", default="4K")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--render-dir", default="render", help="folder of rendered tiles (default out/render)")
    ap.add_argument("--out-dir", default="drawn_gemini", help="folder to save into (default out/drawn_gemini)")
    ap.add_argument("--ref-dir", help="folder holding the --ref tile (default: the output folder)")
    ap.add_argument("--prompt-file", help="text file with a full replacement prompt")
    a = ap.parse_args()
    a.render, a.out = folder(a.render_dir), folder(a.out_dir)
    a.prompt = a.ref_note = None
    if a.prompt_file:
        a.prompt, a.ref_note = Path(a.prompt_file).read_text(), ""
    ref = None
    if a.ref_image:
        ref = Path(a.ref_image)
    elif a.ref:
        ref = folder(a.ref_dir) / f"{a.ref.replace(',', '_')}.png" if a.ref_dir else a.out / f"{a.ref.replace(',', '_')}.png"
    failed = 0
    for t in a.tiles:
        r = draw(t.replace(",", "_"), ref, a)
        failed += not (r.startswith("ok") or r == "exists")
        print(t, r, flush=True)
    raise SystemExit(1 if failed else 0)
