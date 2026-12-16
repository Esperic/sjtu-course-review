#!/usr/bin/env python3
"""Zero-token figure cropping & verification sheet builder for Step 5 Chapter Handouts.
Fixes two recurring PIL pitfalls permanently:
  1. Uses Image.LANCZOS (compatible with older system Pillow lacking Image.Resampling)
  2. Alpha-composites transparent RGBA/LA/palette-PNG images onto pure white RGB canvas
     so diagrams NEVER turn into black boxes!

Usage:
  python3 crop_figure.py --spec crop_plan.json [--verify-sheet /tmp/verify_chXX.png]

Spec JSON format (list of objects):
[
  {
    "src": "/abs/path/to/_pages/page-010.png",
    "dst": "/abs/path/to/02_终极复习讲义/assets/ch03/fig01_bridge.png",
    "box": [0.51, 0.16, 0.90, 0.50],          // optional fractional [x0, y0, x1, y1]
    "masks": [[0.0, 0.0, 0.18, 0.12]],        // optional fractional rects painted white (on cropped region)
    "pad": 12                                 // optional white border padding after auto-trim
  }
]
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageOps


def load_rgb_white_bg(path: Path) -> Image.Image:
    im = Image.open(path)
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        return Image.alpha_composite(bg, rgba).convert("RGB")
    return im.convert("RGB")


def auto_trim(im: Image.Image, pad: int = 12, bg_thresh: int = 246) -> Image.Image:
    gray = im.convert("L")
    mask = gray.point(lambda p: 255 if p < bg_thresh else 0)
    bbox = mask.getbbox()
    if bbox:
        im = im.crop(bbox)
    return ImageOps.expand(im, border=pad, fill="white")


def main() -> None:
    ap = argparse.ArgumentParser(description="Crop clean textbook/PPT diagrams with alpha-white protection.")
    ap.add_argument("--spec", required=True, help="JSON file listing crop items")
    ap.add_argument("--verify-sheet", help="Optional path to save a combined visual verification sheet")
    args = ap.parse_args()

    items = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    cropped_list: list[tuple[str, Image.Image]] = []

    for it in items:
        src = Path(it["src"])
        dst = Path(it["dst"])
        dst.parent.mkdir(parents=True, exist_ok=True)
        im = load_rgb_white_bg(src)
        w, h = im.size
        if it.get("box"):
            x0, y0, x1, y1 = it["box"]
            im = im.crop((int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h)))
        if it.get("masks"):
            dr = ImageDraw.Draw(im)
            cw, ch = im.size
            for mx0, my0, mx1, my1 in it["masks"]:
                dr.rectangle([int(mx0 * cw), int(my0 * ch), int(mx1 * cw), int(my1 * ch)], fill="white")
        im = auto_trim(im, pad=int(it.get("pad", 12)))
        im.save(dst)
        print(f"OK {dst.name:36s} {im.size} ratio={im.width / max(1, im.height):.2f}")
        cropped_list.append((dst.name, im))

    if args.verify_sheet and cropped_list:
        cols = min(3, len(cropped_list))
        rows = math.ceil(len(cropped_list) / cols)
        cell_w, cell_h, pad, lh = 520, 360, 14, 28
        sheet = Image.new("RGB", (cols * (cell_w + pad) + pad, rows * (cell_h + lh + pad) + pad), (230, 230, 230))
        dr = ImageDraw.Draw(sheet)
        for idx, (name, im) in enumerate(cropped_list):
            r, c = divmod(idx, cols)
            x, y = pad + c * (cell_w + pad), pad + r * (cell_h + lh + pad)
            dr.rectangle([x, y, x + cell_w, y + lh], fill=(30, 60, 95))
            try:
                dr.text((x + 8, y + 6), name, fill=(255, 255, 255))
            except UnicodeEncodeError:
                dr.text((x + 8, y + 6), name.encode("ascii", "ignore").decode() or f"fig_{idx+1}", fill=(255, 255, 255))
            thumb = im.copy()
            thumb.thumbnail((cell_w, cell_h), Image.LANCZOS)
            dr.rectangle([x, y + lh, x + cell_w, y + lh + cell_h], fill=(255, 255, 255))
            sheet.paste(thumb, (x + (cell_w - thumb.width) // 2, y + lh + (cell_h - thumb.height) // 2))
        vp = Path(args.verify_sheet)
        vp.parent.mkdir(parents=True, exist_ok=True)
        sheet.save(vp)
        print(f"Verification sheet saved: {vp}")


if __name__ == "__main__":
    main()
