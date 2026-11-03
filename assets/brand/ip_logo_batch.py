#!/usr/bin/env python3
"""Text-to-image batch runner for Gemini's free web UI (IP logo candidates).

Why this exists: `gemini_window.py run` in the gemini-web-image-edit skill always
uploads a source image; the IP-as-Logo workflow is prompt-only. Everything else is
the same: attach to the dedicated Chrome profile over CDP, send the prompt, poll for
a *new* blob <img>, export it through a canvas (fetch(blob:) is blocked cross-origin).

  python ip_logo_batch.py --check
  python ip_logo_batch.py --prompts assets/brand/ip-logo-prompts.json --out assets/brand/generated
  python ip_logo_batch.py --prompts ... --only A1,B1

One pass, no filtering, no retries beyond a transport-level re-navigate.
"""
import argparse
import base64
import json
import pathlib
import sys
import time

PORT = 9222
APP = "https://gemini.google.com/app"


def connect():
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start()
    br = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
    return pw, br


def gemini_page(ctx):
    for p in ctx.pages:
        if "gemini.google.com" in (p.url or ""):
            return p
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto(APP, wait_until="domcontentloaded", timeout=90000)
    return page


def signed_in(page):
    page.wait_for_timeout(3000)
    txt = page.inner_text("body")
    return "发起新对话" in txt and "登录即可保存活动记录" not in txt, txt


def blob_set(page):
    out = set()
    for el in page.query_selector_all("img"):
        src = el.get_attribute("src") or ""
        if src.startswith("blob:"):
            out.add(src)
    return out


def find_box(page, tries=20):
    """Gemini 的输入框不是导航完就立刻存在，固定等 6 秒会偶发拿不到。"""
    for _ in range(tries):
        box = (page.query_selector("rich-textarea")
               or page.query_selector('div[contenteditable="true"]')
               or page.query_selector('[contenteditable="true"]'))
        if box:
            return box
        page.wait_for_timeout(1500)
    return None


def send_prompt(page, prompt):
    box = find_box(page)
    if not box:
        raise RuntimeError("no prompt box")
    box.click()
    page.wait_for_timeout(300)
    page.keyboard.insert_text(prompt)
    page.wait_for_timeout(800)
    for sel in ('button[aria-label="发送"]', 'button[aria-label*="Send"]',
                '[data-testid="send-button"]', ".send-button"):
        btn = page.query_selector(sel)
        if btn:
            btn.click()
            return "click"
    page.keyboard.press("Enter")
    return "enter"


def wait_image(page, seen, timeout):
    deadline = time.time() + timeout
    while time.time() < deadline:
        page.wait_for_timeout(5000)
        best = None
        for el in page.query_selector_all("img"):
            src = el.get_attribute("src") or ""
            if not src.startswith("blob:") or src in seen:
                continue
            try:
                w = el.evaluate("e => e.naturalWidth") or 0
                h = el.evaluate("e => e.naturalHeight") or 0
            except Exception:
                continue
            if w >= 300 and (best is None or w * h > best[0]):
                best = (w * h, el, w, h)
        if best:
            return best[1], best[2], best[3]
    return None, 0, 0


def save_png(el, path):
    data = el.evaluate("""e => { const c = document.createElement('canvas');
        c.width = e.naturalWidth; c.height = e.naturalHeight;
        c.getContext('2d').drawImage(e, 0, 0); return c.toDataURL('image/png'); }""")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(base64.b64decode(data.split(",", 1)[1]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prompts", default="assets/brand/ip-logo-prompts.json")
    ap.add_argument("--out", default="assets/brand/generated")
    ap.add_argument("--only", default="")
    ap.add_argument("--timeout", type=int, default=420)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--wait-auth", type=int, default=0, help="先等用户在窗口里登录，最多等这么多秒")
    a = ap.parse_args()

    prompts = json.loads(pathlib.Path(a.prompts).read_text(encoding="utf-8"))
    if a.only:
        keep = {x.strip().upper() for x in a.only.split(",")}
        prompts = [p for p in prompts if p["label"].upper() in keep]

    pw, br = connect()
    try:
        ctx = br.contexts[0]
        page = gemini_page(ctx)
        ok, txt = signed_in(page)
        if not ok and a.wait_auth:
            deadline = time.time() + a.wait_auth
            print(f"[auth] 等待登录（最多 {a.wait_auth}s）…")
            while time.time() < deadline:
                page.wait_for_timeout(5000)
                ok, txt = signed_in(page)
                if ok:
                    break
            print(f"[auth] 等待结束 signed_in={ok}")
        print(f"[auth] signed_in={ok} url={page.url}")
        if not ok:
            print("[auth] text:", txt[:160].replace("\n", " | "))
            sys.exit("Gemini 未登录：先在那个 Chrome 窗口里登录后再跑")
        if a.check:
            return

        out = pathlib.Path(a.out)
        done, failed = [], []
        for item in prompts:
            label = item["label"]
            print(f"\n=== {label} {item['direction']} / {item['variant']}")
            try:
                page.goto(APP, wait_until="domcontentloaded", timeout=90000)
                page.wait_for_timeout(6000)
                seen = blob_set(page)
                how = send_prompt(page, item["prompt"])
                print(f"[{label}] sent via {how}, waiting…")
                el, w, h = wait_image(page, seen, a.timeout)
                if el is None:
                    page.screenshot(path=str(out / f"{label}_failed.png"))
                    failed.append(label)
                    print(f"[{label}] NO IMAGE (screenshot saved)")
                    continue
                f = out / f"{label}.png"
                save_png(el, f)
                done.append((label, w, h, f))
                print(f"[{label}] saved {f} ({w}x{h})")
            except Exception as exc:                     # noqa: BLE001 - keep the batch alive
                failed.append(label)
                print(f"[{label}] ERROR {exc}")
            page.wait_for_timeout(3000)

        print("\n=== summary")
        for label, w, h, f in done:
            print(f"  {label}: {w}x{h} -> {f}")
        if failed:
            print("  failed:", ", ".join(failed))
    finally:
        pw.stop()     # detach only; never close the user's browser


if __name__ == "__main__":
    main()
