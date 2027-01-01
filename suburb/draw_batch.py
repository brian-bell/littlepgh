"""Draw tiles through the Gemini Batch API, which is billed at about half the interactive price.

  python3 suburb/draw_batch.py <area> submit [--region core] [--chunks ...] [--per-batch 50]
  python3 suburb/draw_batch.py <area> status
  python3 suburb/draw_batch.py <area> collect          save finished tiles into out/drawn/

Each submit writes the requests as JSONL, uploads it with the Files API and starts one batch job
per --per-batch tiles. Jobs are recorded in <area>/runs/batches.json, so status and collect can be
run from a later session. Tiles already drawn or already in a pending job are not submitted again.
Batch jobs usually finish within hours and are guaranteed within 24 hours.

Request and response shapes follow Google's Batch API docs (ai.google.dev/gemini-api/docs/batch-mode).
Used for all of Cranberry Township. If the account runs out of credit, jobs still end as SUCCEEDED but
collect reports tiles refused with "Precondition check failed"; top up and run submit again.
Auth: GEMINI_API_KEY, or a proxy that injects x-goog-api-key.
"""
import argparse, json, os, sys, time, urllib.request, urllib.error
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from geo import ROOT, load_area, load_grid
from run import selection
from draw_gemini import API, headers, request_body, save_image

DONE = {"BATCH_STATE_SUCCEEDED", "JOB_STATE_SUCCEEDED"}
ENDED = DONE | {"BATCH_STATE_FAILED", "BATCH_STATE_CANCELLED", "BATCH_STATE_EXPIRED",
                "JOB_STATE_FAILED", "JOB_STATE_CANCELLED", "JOB_STATE_EXPIRED"}


def call(method, url, body=None, extra=None, raw=False):
    data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method, headers=headers(extra))
    try:
        with urllib.request.urlopen(req, timeout=900) as r:
            return (r.read(), r.headers) if raw else json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        sys.exit(f"{method} {url.split('?')[0]}: HTTP {e.code} {e.read().decode()[:800]}")


def upload(path, name):
    size = path.stat().st_size
    _, h = call("POST", f"{API}/upload/v1beta/files", {"file": {"display_name": name}}, raw=True, extra={
        "X-Goog-Upload-Protocol": "resumable", "X-Goog-Upload-Command": "start",
        "X-Goog-Upload-Header-Content-Length": str(size), "X-Goog-Upload-Header-Content-Type": "application/jsonl"})
    up = h["x-goog-upload-url"]
    res = call("POST", up, path.read_bytes(), extra={"Content-Length": str(size), "X-Goog-Upload-Offset": "0",
                                                      "X-Goog-Upload-Command": "upload, finalize"})
    return res["file"]["name"]


def find(obj, key):
    """First value for key anywhere in a nested response (the batch status shape varies by version)."""
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            r = find(v, key)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = find(v, key)
            if r is not None:
                return r
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("area")
    ap.add_argument("action", choices=["submit", "status", "collect"])
    ap.add_argument("--region")
    ap.add_argument("--chunks")
    ap.add_argument("--per-batch", type=int, default=50)
    ap.add_argument("--limit", type=int, help="submit at most this many tiles")
    a = ap.parse_args()
    area, cfg = load_area(a.area)
    d = cfg["draw"]
    reg_path = area / "runs" / "batches.json"
    reg_path.parent.mkdir(exist_ok=True)
    reg = json.loads(reg_path.read_text()) if reg_path.exists() else []
    save = lambda: reg_path.write_text(json.dumps(reg, indent=1))
    drawn = area / "out" / "drawn"

    if a.action == "submit":
        grid = load_grid(area)
        _, tiles = selection(grid, a.region, set(a.chunks.split(",")) if a.chunks else None)
        pending = {t for j in reg if j["state"] not in ENDED or (j["state"] in DONE and not j.get("collected")) for t in j["tiles"]}
        todo = sorted((t for t in tiles if not (drawn / f"{t}.png").exists() and t not in pending
                       and (area / "out" / "render" / f"{t}.png").exists()), key=lambda t: tuple(map(int, t.split("_"))))
        missing = [t for t in tiles if not (area / "out" / "render" / f"{t}.png").exists()]
        if missing:
            print(f"{len(missing)} selected tiles are not rendered yet and are left out")
        todo = todo[:a.limit] if a.limit else todo
        ref = ROOT / d["styleRef"]
        for k in range(0, len(todo), a.per_batch):
            part = todo[k:k + a.per_batch]
            stamp = time.strftime("%Y%m%d-%H%M%S")
            jsonl = area / "runs" / f"batch-{stamp}-{k // a.per_batch}.jsonl"
            with open(jsonl, "w") as f:
                for t in part:
                    f.write(json.dumps({"key": t, "request": request_body(area / "out" / "render" / f"{t}.png", ref, d["size"])}) + "\n")
            fname = upload(jsonl, jsonl.name)
            res = call("POST", f"{API}/v1beta/models/{d['model']}:batchGenerateContent",
                       {"batch": {"display_name": jsonl.stem, "input_config": {"file_name": fname}}})
            reg.append({"name": res["name"], "tiles": part, "state": find(res, "state") or "BATCH_STATE_PENDING",
                        "input": fname, "model": d["model"], "submitted": stamp})
            save()
            jsonl.unlink()                                # the uploaded copy is what counts; these are large
            print(f"submitted {res['name']} with {len(part)} tiles")
        if not todo:
            print("nothing to submit")

    if a.action in ("status", "collect"):
        for j in reg:
            if j["state"] not in ENDED:
                res = call("GET", f"{API}/v1beta/{j['name']}")
                j["state"] = find(res, "state") or j["state"]
                if find(res, "done") and j["state"] not in ENDED:
                    j["state"] = "BATCH_STATE_FAILED" if find(res, "error") else "BATCH_STATE_SUCCEEDED"
                j["output"] = find(res, "responsesFile") or j.get("output")
        save()
        for j in reg:
            print(f"{j['name']}: {j['state']}, {len(j['tiles'])} tiles{', collected' if j.get('collected') else ''}")

    if a.action == "collect":
        for j in reg:
            if j["state"] not in DONE or j.get("collected"):
                continue
            if not j.get("output"):
                print(f"{j['name']}: finished but no responses file listed; check the job in AI Studio")
                continue
            body, _ = call("GET", f"{API}/download/v1beta/{j['output']}:download?alt=media", raw=True)
            ok, bad = 0, []
            for line in body.decode().splitlines():
                if not line.strip():
                    continue
                item = json.loads(line)
                key = item.get("key") or find(item, "key")
                if "response" not in item:
                    bad.append(f"{key}: {json.dumps(item.get('error') or item)[:200]}")
                    continue
                im = save_image(item["response"], drawn / f"{key}.png", {"batch": j["name"], "model": j["model"],
                                                                         "ref": cfg["draw"]["styleRef"]})
                if isinstance(im, str):
                    bad.append(f"{key}: {im[:200]}")
                else:
                    ok += 1
            j["collected"] = True
            j["failed_tiles"] = [b.split(":")[0] for b in bad]
            save()
            print(f"{j['name']}: saved {ok} tiles" + (f"; {len(bad)} failed and can be resubmitted:\n  " + "\n  ".join(bad) if bad else ""))


if __name__ == "__main__":
    main()
