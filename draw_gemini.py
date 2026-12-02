"""Redraw rendered tiles with Google's Nano Banana image model (same prompt as draw.py).

  python3 draw_gemini.py 1,1              draw the seed tile from the prompt alone
  python3 draw_gemini.py --ref 1,1 0,2    draw tiles using an already drawn tile as style reference

Saves out/drawn_gemini/<row>_<col>.png plus a .json with token usage.
Auth: GEMINI_API_KEY, or leave it unset when a network proxy injects x-goog-api-key.
"""
import argparse, base64, io, json, os, time, urllib.request, urllib.error
from pathlib import Path
from PIL import Image
from draw import PROMPT, REF_NOTE, ROOT

OUT = ROOT / "out" / "drawn_gemini"
REF_DIR = OUT            # where the style reference tile is read from


def jpeg_part(path, size=2048):
    im = Image.open(path).convert("RGB")
    if max(im.size) > size:
        im = im.resize((size, size), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=93)
    return {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(buf.getvalue()).decode()}}


def draw(tile, ref, args):
    dst = OUT / f"{tile}.png"
    if dst.exists() and not args.force:
        return "exists"
    parts = [{"text": PROMPT + (REF_NOTE if ref else "")}, jpeg_part(ROOT / "out" / "render" / f"{tile}.png")]
    if ref:
        parts.append(jpeg_part(REF_DIR / f"{ref}.png"))
    body = {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": "1:1", "imageSize": args.size}}}
    headers = {"Content-Type": "application/json"}
    if os.environ.get("GEMINI_API_KEY"):
        headers["x-goog-api-key"] = os.environ["GEMINI_API_KEY"]
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{args.model}:generateContent"
    t0 = time.time()
    try:
        res = json.loads(urllib.request.urlopen(urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers), timeout=600).read())
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code}: {e.read().decode()[:700]}"
    images = [p for c in res.get("candidates", []) for p in c.get("content", {}).get("parts", []) if "inlineData" in p or "inline_data" in p]
    if not images:
        return "no image returned: " + json.dumps(res)[:700]
    data = (images[-1].get("inlineData") or images[-1].get("inline_data"))["data"]
    OUT.mkdir(parents=True, exist_ok=True)
    im = Image.open(io.BytesIO(base64.b64decode(data)))
    im.save(dst)
    dst.with_suffix(".json").write_text(json.dumps({"usage": res.get("usageMetadata"), "seconds": round(time.time() - t0), "ref": ref, "model": args.model}))
    return f"ok {im.size} {round(time.time() - t0)}s usage={res.get('usageMetadata')}"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("tiles", nargs="+")
    ap.add_argument("--ref")
    ap.add_argument("--model", default="gemini-nano-banana-2.1")
    ap.add_argument("--size", default="4K")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--ref-dir", help="folder under out/ holding the style reference, e.g. drawn for the GPT tiles")
    ap.add_argument("--out-dir", help="folder under out/ to save into")
    ap.add_argument("--prompt-file", help="text file with a full replacement prompt")
    a = ap.parse_args()
    if a.out_dir:
        OUT = ROOT / "out" / a.out_dir
        REF_DIR = OUT
    if a.ref_dir:
        REF_DIR = ROOT / "out" / a.ref_dir
    if a.prompt_file:
        PROMPT, REF_NOTE = Path(a.prompt_file).read_text(), ""
    for t in a.tiles:
        print(t, draw(t.replace(",", "_"), a.ref.replace(",", "_") if a.ref else None, a), flush=True)
