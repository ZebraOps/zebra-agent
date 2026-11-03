"""把官网范例的配色换成产品色板，并导出透明底 + 青绿底两套多尺寸资源。

做法：范例是纯色平涂三色图（珊瑚底/奶白身体/暖灰特征），先按颜色距离把像素归到
三个簇，再整簇换成目标色。这样不改动造型，也不会在有抗锯齿的边缘留下脏边——
边缘像素按到两个簇的距离做线性混合，所以缩小后不会出现彩边。
"""
import pathlib
import sys

from PIL import Image

SRC = pathlib.Path(__file__).resolve().parent / "ref" / "official-baby-zebra.png"
OUT = pathlib.Path(__file__).resolve().parent / "out"
BG, BODY, FEAT = (0xFD, 0xA9, 0x96), (0xFD, 0xFC, 0xF3), (0x76, 0x69, 0x6A)


def dist2(px, ref):
    return sum((px[i] - ref[i]) ** 2 for i in range(3))


def recolor(im, target_body, target_feat, target_bg=None):
    w, h = im.size
    src = im.convert("RGB").load()
    out = Image.new("RGBA", (w, h))
    dst = out.load()
    for y in range(h):
        for x in range(w):
            p = src[x, y]
            db, dy, df = dist2(p, BG), dist2(p, BODY), dist2(p, FEAT)
            total = 1.0 / (db + 1e-6) + 1.0 / (dy + 1e-6) + 1.0 / (df + 1e-6)
            wb, wy, wf = (1.0 / (db + 1e-6)) / total, (1.0 / (dy + 1e-6)) / total, (1.0 / (df + 1e-6)) / total
            if target_bg is None:
                # 透明底：背景簇转为 alpha，主体不透明，边缘按比例半透明
                a = max(0.0, min(1.0, 1.0 - wb))
                body_mix = wy / max(wy + wf, 1e-6)
                rgb = tuple(
                    int(target_body[i] * body_mix + target_feat[i] * (1 - body_mix)) for i in range(3)
                )
                dst[x, y] = (*rgb, int(round(255 * a)))
            else:
                rgb = tuple(
                    int(target_bg[i] * wb + target_body[i] * wy + target_feat[i] * wf) for i in range(3)
                )
                dst[x, y] = (*rgb, 255)
    return out


def main():
    im = Image.open(SRC)
    OUT.mkdir(parents=True, exist_ok=True)

    variants = {
        # 产品主用：奶白身体 + 石墨特征，青绿底
        "teal": dict(target_body=(0xF7, 0xF4, 0xEC), target_feat=(0x2A, 0x2C, 0x31), target_bg=(0xBF, 0xDD, 0xD6)),
        # 深色底（暗色主题 / favicon）
        "dark": dict(target_body=(0x2E, 0x31, 0x38), target_feat=(0xF2, 0xEF, 0xE7), target_bg=(0x0E, 0x11, 0x14)),
        # 透明底（放进任何容器）
        "alpha": dict(target_body=(0x2A, 0x2C, 0x31), target_feat=(0xF7, 0xF4, 0xEC), target_bg=None),
    }

    for name, kw in variants.items():
        img = recolor(im, **kw)
        img.save(OUT / f"zebra_{name}.png")
        for size in (512, 128, 64, 48, 32):
            img.resize((size, size), Image.LANCZOS).save(OUT / f"zebra_{name}_{size}.png")
        print(f"[recolor] {name} ok")

    # 32px 校验条：三种变体 × 三个尺寸
    strip = Image.new("RGBA", (3 * 200, 170), (255, 255, 255, 255))
    for i, name in enumerate(variants):
        base = Image.open(OUT / f"zebra_{name}.png")
        x = i * 200 + 20
        strip.alpha_composite(base.resize((128, 128), Image.LANCZOS), (x, 10))
        strip.alpha_composite(base.resize((48, 48), Image.LANCZOS), (x, 145 - 48))
        strip.alpha_composite(base.resize((32, 32), Image.LANCZOS), (x + 56, 145 - 32))
    strip.save(OUT / "zebra_sizes.png")
    print("[recolor] strip ->", OUT / "zebra_sizes.png")


if __name__ == "__main__":
    main()
