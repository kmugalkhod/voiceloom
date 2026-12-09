#!/usr/bin/env python3
"""Design fidelity: does the live app look like the approved mockup? Tests passing doesn't say that.

  python3 .sdlc/bin/fidelity.py <TASK-KEY> --url http://127.0.0.1:8601    compare the task's mockup frames to the app
  python3 .sdlc/bin/fidelity.py shot <url> <out.png> [--width 1440] [--dark]   one screenshot (QA's browser fallback)

The designer tags each frame of the mockup (<change>/design/mockup.html) with where it lives in the app:
  <section data-frame="Scores – populated" data-route="/scores" data-state="populated" data-task="T-7"
           data-width="1440" data-theme="dark"> … </section>
data-route is required; data-state names the data the frame shows (team.qa.seed_cmd must create it); data-task limits
a frame to tasks; data-width and data-theme pin a size or theme (else: every --viewports width, light and dark).

For each frame, size and theme it screenshots the mockup frame and the live page at the same viewport, scores the
difference (0 = identical, 1 = nothing alike; mean colour difference after scaling both to the same size) and writes
.sdlc/evidence/fidelity-<KEY>.html: side by side, with the difference highlighted, and the result as JSON inside.
A frame over the threshold (team.design.fidelity_threshold) fails unless the designer signed the difference off:
  python3 .sdlc/bin/board.py fidelity-ok <KEY> "<frame name>" "why the difference is right"
QA attaches the report to the PASS of every UI task; the board refuses a PASS whose report failed.
Needs Python Playwright with Chromium: add `playwright` to the dev dependencies and `python -m playwright install
chromium` to the setup command. Exit codes: 0 all frames match, 1 a frame differs, 2 could not run.
"""
from __future__ import annotations

import os as _os, sys as _sys  # noqa: E401,E402  sdlc-kit-trampoline
if __name__ == "__main__" and _os.environ.get("SDLC_KIT"):  # a teammate: run the team's current kit, not this branch's copy
    _kit = _os.path.join(_os.environ["SDLC_KIT"], _os.path.basename(__file__))
    if _os.path.isfile(_kit) and _os.path.realpath(_kit) != _os.path.realpath(__file__):
        import subprocess as _sp
        _sys.exit(_sp.call([_sys.executable, _kit, *_sys.argv[1:]]))

import argparse
import base64
import html
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

DEFAULT_THRESHOLD = 0.12
DATA_STATES_WITHOUT_SEED = ("", "empty", "default", "static")

FRAMES_JS = """() => [...document.querySelectorAll('[data-route]')].map((el, i) => {
  el.setAttribute('data-fidelity-id', String(i));
  const r = el.getBoundingClientRect();
  return {id: i, name: el.dataset.frame || el.getAttribute('aria-label') || ('frame ' + (i + 1)),
          route: el.dataset.route, state: el.dataset.state || '', tasks: (el.dataset.task || '').split(/[ ,]+/).filter(Boolean),
          width: parseInt(el.dataset.width || '0', 10) || 0, theme: el.dataset.theme || '',
          w: Math.round(r.width), h: Math.round(r.height)};
})"""

DIFF_JS = """async ([a, b]) => {
  const load = src => new Promise((ok, bad) => { const i = new Image(); i.onload = () => ok(i); i.onerror = bad; i.src = src; });
  const [ia, ib] = await Promise.all([load(a), load(b)]);
  const W = ia.width, H = ia.height;
  const px = img => { const c = document.createElement('canvas'); c.width = W; c.height = H;
    const x = c.getContext('2d'); x.drawImage(img, 0, 0, W, H); return x.getImageData(0, 0, W, H); };
  const A = px(ia), B = px(ib), out = document.createElement('canvas'); out.width = W; out.height = H;
  const o = out.getContext('2d'), D = o.createImageData(W, H);
  let sum = 0;
  for (let k = 0; k < A.data.length; k += 4) {
    const d = (Math.abs(A.data[k] - B.data[k]) + Math.abs(A.data[k + 1] - B.data[k + 1]) + Math.abs(A.data[k + 2] - B.data[k + 2])) / 765;
    sum += d;
    const g = (A.data[k] + A.data[k + 1] + A.data[k + 2]) / 3;
    D.data[k] = d > 0.1 ? 255 : g * 0.35; D.data[k + 1] = d > 0.1 ? 40 : g * 0.35; D.data[k + 2] = d > 0.1 ? 40 : g * 0.35;
    D.data[k + 3] = 255;
  }
  o.putImageData(D, 0, 0);
  return {score: sum / (W * H), diff: out.toDataURL('image/png')};
}"""


def find_mockup(root: Path, cfg: dict, change: str | None) -> Path | None:
    d = root / cfg.get("changes_dir", "sdlc/changes")
    names = [change] if change else sorted((p.name for p in d.iterdir() if p.is_dir()), reverse=True) if d.is_dir() else []
    for n in names:
        p = d / n / "design" / "mockup.html"
        if p.is_file():
            return p
    return None


def png_url(b: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(b).decode()


def compare(mockup: Path, url: str, key: str, widths: list[int], threshold: float, signed: dict,
            seed_cmd: str = "", cwd: Path | None = None) -> dict:
    from playwright.sync_api import sync_playwright
    rep = {"key": key, "url": url, "mockup": str(mockup), "threshold": threshold, "frames": [], "at": time.time(),
           "error": ""}
    with sync_playwright() as pw:
        br = pw.chromium.launch()
        try:
            page = br.new_page(viewport={"width": 1440, "height": 900})
            page.goto(mockup.resolve().as_uri())
            frames = [f for f in page.evaluate(FRAMES_JS) if not f["tasks"] or key in f["tasks"]]
            if not frames:
                rep["error"] = (f"no frame in {mockup.name} has data-route" + (f" for {key}" if key else "") +
                                ": the designer tags each frame with data-route (and data-state, data-task)")
            for f in frames:
                for width in ([f["width"]] if f["width"] else widths):
                    for theme in ([f["theme"]] if f["theme"] else ["light", "dark"]):
                        rep["frames"].append(shoot(br, mockup, url, f, width, theme, threshold, signed, seed_cmd))
        finally:
            br.close()
    rep["pass"] = not rep["error"] and all(fr["ok"] for fr in rep["frames"])
    return rep


def shoot(br, mockup: Path, url: str, f: dict, width: int, theme: str, threshold: float, signed: dict,
          seed_cmd: str) -> dict:
    out = {"name": f["name"], "route": f["route"], "state": f["state"], "width": width, "theme": theme,
           "score": None, "ok": False, "signed_off": "", "reason": ""}
    if f["state"].lower() not in DATA_STATES_WITHOUT_SEED and not seed_cmd:
        out["reason"] = (f"the frame shows state '{f['state']}' but team.qa.seed_cmd is not set, so the app has no "
                         "such data: an empty page would be compared to a full mockup")
        return out
    ctx = br.new_context(viewport={"width": width, "height": 900}, color_scheme=theme, device_scale_factor=1)
    try:
        mp = ctx.new_page()
        mp.goto(mockup.resolve().as_uri())
        mp.evaluate(FRAMES_JS)
        el = mp.locator(f'[data-fidelity-id="{f["id"]}"]')
        mock = el.screenshot()
        box = el.bounding_box() or {"width": width, "height": 900}
        h = max(200, min(2400, int(box["height"])))
        lp = ctx.new_page()
        lp.set_viewport_size({"width": int(box["width"]) or width, "height": h})
        try:
            resp = lp.goto(url.rstrip("/") + "/" + f["route"].lstrip("/"), wait_until="networkidle", timeout=30000)
        except Exception as e:  # a page that doesn't load is the biggest difference of all
            out["reason"] = f"the live page did not load: {str(e)[:200]}"
            return out
        if resp is not None and resp.status >= 400:
            out["reason"] = f"the live page answered HTTP {resp.status}"
        live = lp.screenshot()
        d = mp.evaluate(DIFF_JS, [png_url(mock), png_url(live)])
        out.update(score=round(d["score"], 4), mock=png_url(mock), live=png_url(live), diff=d["diff"])
        why = (signed or {}).get(f["name"])
        out["signed_off"] = why or ""
        out["ok"] = not out["reason"] and (d["score"] <= threshold or bool(why))
        if not out["ok"] and not out["reason"]:
            out["reason"] = f"differs from the mockup (score {d['score']:.3f} > {threshold})"
        return out
    finally:
        ctx.close()


def report_html(rep: dict) -> str:
    e = html.escape
    rows = []
    for f in rep["frames"]:
        mark = "✓" if f["ok"] else "✗"
        imgs = "".join(f'<figure><img src="{f[k]}" alt="{e(k)}"><figcaption>{c}</figcaption></figure>'
                       for k, c in (("mock", "Mockup"), ("live", "Live app"), ("diff", "Difference (red)")) if f.get(k))
        rows.append(f'<section class="{"ok" if f["ok"] else "bad"}"><h2>{mark} {e(f["name"])} · {e(f["route"])} · '
                    f'{f["width"]}px · {e(f["theme"])}{" · state " + e(f["state"]) if f["state"] else ""}</h2>'
                    f'<p>score {f["score"] if f["score"] is not None else "–"} (≤ {rep["threshold"]} passes)'
                    f'{" · signed off: " + e(f["signed_off"]) if f["signed_off"] else ""}'
                    f'{" · " + e(f["reason"]) if f["reason"] and not f["ok"] else ""}</p><div class="row">{imgs}</div></section>')
    slim = {**rep, "frames": [{k: v for k, v in f.items() if k not in ("mock", "live", "diff")} for f in rep["frames"]]}
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Design fidelity {e(rep['key'])}</title>
<meta name="viewport" content="width=device-width,initial-scale=1"><style>
:root{{--bg:#f6f7fb;--panel:#fff;--text:#111827;--muted:#5b6475;--ok:#15803d;--bad:#dc2626;--line:#e3e6ef}}
@media (prefers-color-scheme:dark){{:root{{--bg:#0b0f17;--panel:#121826;--text:#eef2f8;--muted:#9aa4b7;--ok:#4ade80;--bad:#f87171;--line:#232b3b}}}}
body{{margin:0;background:var(--bg);color:var(--text);font:15px/1.45 system-ui,sans-serif}}main{{max-width:1500px;margin:0 auto;padding:24px 16px}}
section{{background:var(--panel);border:1px solid var(--line);border-left:5px solid var(--ok);border-radius:12px;padding:12px 16px;margin:14px 0}}
section.bad{{border-left-color:var(--bad)}}h1{{margin:0 0 4px}}h2{{font-size:16px;margin:0 0 4px}}p{{color:var(--muted);margin:0 0 10px}}
.row{{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:10px}}figure{{margin:0}}img{{width:100%;border:1px solid var(--line);border-radius:6px}}
figcaption{{font-size:12px;color:var(--muted)}}</style></head><body><main>
<h1>Design fidelity · {e(rep['key'])}: {"PASS" if rep['pass'] else "FAIL"}</h1>
<p>{len(rep['frames'])} frame shots · {e(rep['url'])} vs {e(Path(rep['mockup']).name)}{" · " + e(rep['error']) if rep['error'] else ""}</p>
{''.join(rows)}
<script type="application/json" id="fidelity">{json.dumps(slim).replace("</", "<\\/")}</script>
</main></body></html>"""


def read_report(path: Path) -> dict | None:
    """The JSON a fidelity report carries (None when the file is not one)."""
    try:
        t = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    i = t.find('<script type="application/json" id="fidelity">')
    if i < 0:
        return None
    j = t.find("</script>", i)
    try:
        return json.loads(t[i + len('<script type="application/json" id="fidelity">'):j].replace("<\\/", "</"))
    except ValueError:
        return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("key", help="the task key, or 'shot'")
    ap.add_argument("rest", nargs="*")
    ap.add_argument("--url", help="the running app, e.g. http://127.0.0.1:8601")
    ap.add_argument("--mockup", help="default: <change>/design/mockup.html in this checkout")
    ap.add_argument("--viewports", default="1440,390")
    ap.add_argument("--threshold", type=float)
    ap.add_argument("--out")
    ap.add_argument("--width", type=int, default=1440)
    ap.add_argument("--dark", action="store_true")
    a = ap.parse_args()
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError:
        print("Python Playwright is not installed here: add `playwright` to the dev dependencies and "
              "`python -m playwright install chromium` to the setup command, then run verify setup.")
        return 2
    if a.key == "shot":
        if len(a.rest) != 2:
            print("usage: fidelity.py shot <url> <out.png> [--width 1440] [--dark]")
            return 2
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            br = pw.chromium.launch()
            pg = br.new_page(viewport={"width": a.width, "height": 900}, color_scheme="dark" if a.dark else "light")
            pg.goto(a.rest[0], wait_until="networkidle", timeout=30000)
            Path(a.rest[1]).parent.mkdir(parents=True, exist_ok=True)
            pg.screenshot(path=a.rest[1], full_page=True)
            br.close()
        print(f"saved {a.rest[1]}")
        return 0
    from sdlc_core import find_root, load_config
    root = find_root(Path.cwd()) or Path.cwd()
    cfg = load_config(root) if (root / ".sdlc" / "config.json").is_file() else {}
    meta = {}
    try:
        from board import Board
        meta = Board().meta()
    except Exception:
        pass
    mockup = Path(a.mockup) if a.mockup else find_mockup(root, cfg, meta.get("change"))
    if not mockup or not mockup.is_file():
        print("no mockup found (<change>/design/mockup.html): pass --mockup")
        return 2
    if not a.url:
        print("pass --url: the running app (the QA assignment says where it runs)")
        return 2
    team = cfg.get("team", {})
    threshold = a.threshold if a.threshold is not None else float(team.get("design", {}).get("fidelity_threshold",
                                                                                              DEFAULT_THRESHOLD))
    widths = [int(w) for w in a.viewports.split(",") if w.strip().isdigit()] or [1440, 390]
    rep = compare(mockup, a.url, a.key, widths, threshold, meta.get(f"fidelity_ok:{a.key}") or {},
                  team.get("qa", {}).get("seed_cmd", ""), root)
    out = Path(a.out or root / ".sdlc" / "evidence" / f"fidelity-{a.key}.html")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report_html(rep), encoding="utf-8")
    bad = [f for f in rep["frames"] if not f["ok"]]
    print(f"{'PASS' if rep['pass'] else 'FAIL'}: {len(rep['frames']) - len(bad)}/{len(rep['frames'])} frame shots match"
          + (f" · {rep['error']}" if rep["error"] else "") + f"\nreport: {out}")
    for f in bad[:12]:
        print(f"  x {f['name']} {f['route']} {f['width']}px {f['theme']}: {f['reason']}")
    return 0 if rep["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
