"""Animal avatar generator —— 原型。

思路和 Multiavatar 不同：它靠 48 张手绘底图混搭，我们靠**参数化几何**——
物种不是一张画，而是一组参数（耳朵形状 / 花纹 / 口鼻 / 配色）。
好处是不需要画师也能出无限变体；代价是画风更"几何插画"，不是"手绘插画"。

种子 → sha256 → 依次抽取：物种、配色、眼睛、配饰、背景。
同一个字符串永远得到同一只动物（可复现）。
"""
from __future__ import annotations

import hashlib
import html
from pathlib import Path

# ---------------- 配色 ----------------
PALETTES = {
    "teal":   {"bg": "#0f766e", "fur": "#f0fdfa", "dark": "#134e4a", "accent": "#14b8a6"},
    "amber":  {"bg": "#b45309", "fur": "#fff7ed", "dark": "#7c2d12", "accent": "#f59e0b"},
    "slate":  {"bg": "#334155", "fur": "#f8fafc", "dark": "#1e293b", "accent": "#94a3b8"},
    "rose":   {"bg": "#9f1239", "fur": "#fff1f2", "dark": "#881337", "accent": "#fb7185"},
    "indigo": {"bg": "#3730a3", "fur": "#eef2ff", "dark": "#312e81", "accent": "#818cf8"},
    "moss":   {"bg": "#3f6212", "fur": "#f7fee7", "dark": "#365314", "accent": "#a3e635"},
}

# ---------------- 物种参数 ----------------
# ears: 形状；pattern: 花纹；muzzle: 口鼻；头型 head
SPECIES = {
    "cat":     {"ears": "pointed", "pattern": "stripes", "muzzle": "small",  "head": "round",  "whisker": True},
    "fox":     {"ears": "tall",    "pattern": "blaze",   "muzzle": "long",   "head": "wedge",  "whisker": False},
    "panda":   {"ears": "round",   "pattern": "mask",    "muzzle": "none",   "head": "round",  "whisker": False},
    "rabbit":  {"ears": "long",    "pattern": "none",    "muzzle": "small",  "head": "oval",   "whisker": True},
    "bear":    {"ears": "tiny",    "pattern": "none",    "muzzle": "big",    "head": "round",  "whisker": False},
    "raccoon": {"ears": "round",   "pattern": "mask",    "muzzle": "point",  "head": "wedge",  "whisker": False},
    "owl":     {"ears": "tuft",    "pattern": "belly",   "muzzle": "beak",   "head": "round",  "whisker": False},
    "zebra":   {"ears": "pointed", "pattern": "zebra",   "muzzle": "long",   "head": "long",   "whisker": False},
}

EYES = ["dot", "wide", "closed", "sleepy"]
ALL_ACC = ["none", "cap", "glasses", "headphones", "scarf"]

# 配饰和耳朵形状的冲突规则（这一层是原型里最该先建的东西）：
# - 帽子只能给圆耳/小圆耳（熊猫、熊），尖耳/长耳戴帽子会从帽檐两侧戳出来
# - 耳罩会**替掉**真耳朵（画在耳朵位置），否则一眼是四个耳朵
ACC_ALLOW = {
    "cap":        {"round", "tiny"},
    "headphones": {"pointed", "round", "tiny"},
    "glasses":    {"pointed", "tall", "round", "tiny", "long", "tuft"},
    "scarf":      {"pointed", "tall", "round", "tiny", "long", "tuft"},
    "none":       {"pointed", "tall", "round", "tiny", "long", "tuft"},
}


def pick(seed: str, salt: str, options: list) -> str:
    h = hashlib.sha256(f"{seed}:{salt}".encode()).digest()
    return options[h[0] % len(options)]


def head_path(shape: str) -> str:
    if shape == "wedge":
        return "M64 34 C88 34 100 52 100 70 C100 92 84 106 64 106 C44 106 28 92 28 70 C28 52 40 34 64 34 Z"
    if shape == "oval":
        return "M64 32 C90 32 102 52 102 72 C102 94 86 108 64 108 C42 108 26 94 26 72 C26 52 38 32 64 32 Z"
    if shape == "long":
        return "M64 30 C86 30 96 48 96 68 C96 96 82 110 64 110 C46 110 32 96 32 68 C32 48 42 30 64 30 Z"
    return "M64 32 C90 32 102 48 102 68 C102 90 86 106 64 106 C42 106 26 90 26 68 C26 48 38 32 64 32 Z"


def ears(shape: str, p: dict) -> str:
    fur, dark = p["fur"], p["dark"]
    if shape == "pointed":
        return (f'<path d="M34 44 L26 14 L56 32 Z" fill="{fur}" stroke="{dark}" stroke-width="3" stroke-linejoin="round"/>'
                f'<path d="M94 44 L102 14 L72 32 Z" fill="{fur}" stroke="{dark}" stroke-width="3" stroke-linejoin="round"/>'
                f'<path d="M38 40 L34 24 L50 34 Z" fill="{p["accent"]}" opacity=".55"/>'
                f'<path d="M90 40 L94 24 L78 34 Z" fill="{p["accent"]}" opacity=".55"/>')
    if shape == "tall":
        return (f'<path d="M36 42 L22 8 L58 28 Z" fill="{fur}" stroke="{dark}" stroke-width="3" stroke-linejoin="round"/>'
                f'<path d="M92 42 L106 8 L70 28 Z" fill="{fur}" stroke="{dark}" stroke-width="3" stroke-linejoin="round"/>')
    if shape == "round":
        return (f'<circle cx="36" cy="34" r="14" fill="{fur}" stroke="{dark}" stroke-width="3"/>'
                f'<circle cx="92" cy="34" r="14" fill="{fur}" stroke="{dark}" stroke-width="3"/>')
    if shape == "tiny":
        return (f'<circle cx="40" cy="36" r="10" fill="{fur}" stroke="{dark}" stroke-width="3"/>'
                f'<circle cx="88" cy="36" r="10" fill="{fur}" stroke="{dark}" stroke-width="3"/>')
    if shape == "long":
        return (f'<rect x="44" y="2" width="14" height="46" rx="7" fill="{fur}" stroke="{dark}" stroke-width="3"/>'
                f'<rect x="70" y="2" width="14" height="46" rx="7" fill="{fur}" stroke="{dark}" stroke-width="3"/>'
                f'<rect x="47" y="8" width="8" height="30" rx="4" fill="{p["accent"]}" opacity=".6"/>'
                f'<rect x="73" y="8" width="8" height="30" rx="4" fill="{p["accent"]}" opacity=".6"/>')
    if shape == "tuft":
        return (f'<path d="M40 38 L34 16 L54 28 Z" fill="{fur}" stroke="{dark}" stroke-width="3" stroke-linejoin="round"/>'
                f'<path d="M88 38 L94 16 L74 28 Z" fill="{fur}" stroke="{dark}" stroke-width="3" stroke-linejoin="round"/>')
    return ""


def pattern(kind: str, p: dict, head: str) -> str:
    """花纹裁剪在头型里，避免出界"""
    dark, accent = p["dark"], p["accent"]
    clip = f'<clipPath id="hc"><path d="{head_path(head)}"/></clipPath>'
    if kind == "stripes":
        bars = "".join(f'<rect x="20" y="{y}" width="90" height="7" fill="{dark}" opacity=".35"/>' for y in (44, 60, 76))
        return f'{clip}<g clip-path="url(#hc)">{bars}</g>'
    if kind == "blaze":
        return f'<path d="M58 34 h12 v40 h-12 Z" fill="{p["fur"]}" opacity=".9"/>'
    if kind == "mask":
        return (f'<ellipse cx="46" cy="66" rx="17" ry="13" fill="{dark}" opacity=".85"/>'
                f'<ellipse cx="82" cy="66" rx="17" ry="13" fill="{dark}" opacity=".85"/>')
    if kind == "belly":
        return f'<ellipse cx="64" cy="86" rx="26" ry="18" fill="{p["fur"]}" opacity=".85"/>'
    if kind == "zebra":
        bars = "".join(f'<rect x="20" y="{y}" width="90" height="8" fill="{dark}" opacity=".75"/>' for y in (38, 54, 70, 86))
        return f'{clip}<g clip-path="url(#hc)">{bars}</g>'
    return ""


def muzzle(kind: str, p: dict) -> str:
    fur, dark, accent = p["fur"], p["dark"], p["accent"]
    if kind == "none":
        return ""
    if kind == "small":
        return (f'<ellipse cx="64" cy="84" rx="16" ry="12" fill="{fur}"/>'
                f'<path d="M58 78 h12 l-6 8 Z" fill="{dark}"/>')
    if kind == "long":
        return (f'<path d="M64 76 C74 76 80 84 80 92 C80 100 72 104 64 104 C56 104 48 100 48 92 C48 84 54 76 64 76 Z" fill="{fur}"/>'
                f'<ellipse cx="64" cy="88" rx="6" ry="5" fill="{dark}"/>')
    if kind == "big":
        return (f'<ellipse cx="64" cy="86" rx="22" ry="16" fill="{fur}"/>'
                f'<ellipse cx="64" cy="80" rx="7" ry="5" fill="{dark}"/>')
    if kind == "point":
        return (f'<path d="M64 80 C74 80 80 86 80 92 C80 100 72 106 64 106 C56 106 48 100 48 92 C48 86 54 80 64 80 Z" fill="{fur}"/>'
                f'<ellipse cx="64" cy="86" rx="5" ry="4" fill="{dark}"/>')
    if kind == "beak":
        return f'<path d="M64 74 L72 92 L64 98 L56 92 Z" fill="{accent}" stroke="{dark}" stroke-width="2" stroke-linejoin="round"/>'
    return ""


def eyes(kind: str, p: dict, masked: bool) -> str:
    dark = p["dark"]
    ink = "#ffffff" if masked else dark
    if kind == "dot":
        return f'<circle cx="50" cy="62" r="5" fill="{ink}"/><circle cx="78" cy="62" r="5" fill="{ink}"/>'
    if kind == "wide":
        return (f'<circle cx="50" cy="62" r="8" fill="#fff" stroke="{dark}" stroke-width="2"/>'
                f'<circle cx="52" cy="63" r="4" fill="{dark}"/>'
                f'<circle cx="78" cy="62" r="8" fill="#fff" stroke="{dark}" stroke-width="2"/>'
                f'<circle cx="80" cy="63" r="4" fill="{dark}"/>')
    if kind == "closed":
        return (f'<path d="M44 62 q6 7 12 0" fill="none" stroke="{ink}" stroke-width="3" stroke-linecap="round"/>'
                f'<path d="M72 62 q6 7 12 0" fill="none" stroke="{ink}" stroke-width="3" stroke-linecap="round"/>')
    return (f'<path d="M43 60 q7 8 14 0" fill="{ink}"/>'
            f'<path d="M71 60 q7 8 14 0" fill="{ink}"/>')


def accessory(kind: str, p: dict) -> str:
    accent, dark = p["accent"], p["dark"]
    if kind == "cap":
        return (f'<path d="M30 38 A34 34 0 0 1 98 38 Z" fill="{accent}" stroke="{dark}" stroke-width="3"/>'
                f'<rect x="24" y="36" width="80" height="7" rx="3.5" fill="{dark}"/>')
    if kind == "glasses":
        return (f'<g fill="none" stroke="{dark}" stroke-width="3">'
                f'<circle cx="50" cy="62" r="13"/><circle cx="78" cy="62" r="13"/>'
                f'<path d="M63 62 h2"/><path d="M37 60 L28 56"/><path d="M91 60 L100 56"/></g>')
    if kind == "headphones":
        return (f'<path d="M30 50 A36 36 0 0 1 98 50" fill="none" stroke="{dark}" stroke-width="7" stroke-linecap="round"/>'
                f'<rect x="20" y="44" width="16" height="28" rx="8" fill="{accent}" stroke="{dark}" stroke-width="2.5"/>'
                f'<rect x="92" y="44" width="16" height="28" rx="8" fill="{accent}" stroke="{dark}" stroke-width="2.5"/>')
    if kind == "scarf":
        return (f'<path d="M34 96 q30 14 60 0 l4 14 q-34 16 -68 0 Z" fill="{accent}" stroke="{dark}" stroke-width="2"/>')
    return ""


def avatar(seed: str) -> str:
    species = pick(seed, "species", list(SPECIES))
    sp = SPECIES[species]
    pal_name = pick(seed, "palette", list(PALETTES))
    p = PALETTES[pal_name]
    eye = pick(seed, "eyes", EYES)
    allowed = [a for a in ALL_ACC if sp["ears"] in ACC_ALLOW[a]]
    acc = pick(seed, "acc", allowed)
    masked = sp["pattern"] == "mask"

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width="128" height="128">
  <rect width="128" height="128" rx="28" fill="{p["bg"]}"/>
  <circle cx="64" cy="64" r="52" fill="#ffffff" opacity=".06"/>
  {"" if acc == "headphones" else ears(sp["ears"], p)}
  <path d="{head_path(sp["head"])}" fill="{p["fur"]}" stroke="{p["dark"]}" stroke-width="3"/>
  {pattern(sp["pattern"], p, sp["head"])}
  {muzzle(sp["muzzle"], p)}
  {eyes(eye, p, masked)}
  {accessory(acc, p)}
</svg>'''


def main() -> None:
    seeds = ["chenwenming", "tuba", "zebra", "ops", "sre", "xiaoma", "chenwenming2",
             "alice", "bob", "carol", "dave", "erin", "frank", "grace", "heidi",
             "ivan", "judy", "ken", "laura", "mallory", "niaj", "olivia",
             "peggy", "rupert"]
    cards = []
    for s in seeds:
        svg = avatar(s)
        cards.append(f'<figure><div class="box">{svg}</div><figcaption>{html.escape(s)}</figcaption></figure>')
    doc = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>Animal avatars</title>
<style>
  body {{ margin:0; padding:28px; background:#f8fafc; font-family: Inter, "PingFang SC", system-ui, sans-serif; }}
  h1 {{ font-size:20px; margin:0 0 4px; color:#0f172a; }}
  p.sub {{ margin:0 0 20px; color:#64748b; font-size:12px; }}
  .grid {{ display:grid; grid-template-columns:repeat(8, 1fr); gap:16px; }}
  figure {{ margin:0; text-align:center; }}
  .box svg {{ width:100%; height:auto; border-radius:22px; box-shadow:0 6px 18px rgba(15,23,42,.10); }}
  figcaption {{ margin-top:6px; font-size:11px; color:#94a3b8; font-family: ui-monospace, Consolas, monospace; }}
</style></head><body>
<h1>Animal avatars · 参数化原型</h1>
<p class="sub">同一个字符串永远生成同一只动物：种子 → sha256 → 物种 / 配色 / 眼睛 / 配饰</p>
<div class="grid">{''.join(cards)}</div>
</body></html>"""
    out = Path(__file__).with_name("preview.html")
    out.write_text(doc, encoding="utf-8")
    print("written:", out, "| 种子数:", len(seeds))


if __name__ == "__main__":
    main()
