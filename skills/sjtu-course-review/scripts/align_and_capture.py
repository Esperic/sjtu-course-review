#!/usr/bin/env python3
"""Step 2: Smart multi-classroom blackboard capture + DEFAULT-ON view-5 PPT auto-alignment (0 LLM tokens).
Features:
  - Reusable classroom camera profile engine (references/camera_profiles.json):
      * fixed_single_board     (e.g. 陈瑞球楼430)
      * fixed_double_decker    (e.g. 陈瑞球楼310, high-pass lighting-invariant stroke map + occlusion score + left-board check)
      * auto_tracking_dual     (e.g. 上院215, WIDE + ZOOM_L/ZOOM_R gap-fill)
      * slides_only            (no physical chalkboard)
  - `probe`: captures 3 sample frames (view 1 & view 5) with a 10% coordinate calibration grid for ANY new classroom
  - `capture`:
      * view 1: pre-erase blackboard capture (skipping empty rooms, refreshing signed URLs automatically)
      * view 5 (default ON): samples tiny thumbnails every 75s, auto-crops letterbox, matches against Canvas PPT _pages/
        to produce exact [PPT tag, P_start..P_end], dwell-time high-priority pages, skipped pages, and 1-line header hint!
      * Auto-detects non-PPT screen windows (TA homework slides, extra PDFs, live demos) and deduplicates them into 2x2 sheets!
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import math
import re
import subprocess
import sys
from pathlib import Path
from typing import Any
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageStat

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (  # noqa: E402
    CourseLayout,
    REFERENCES_DIR,
    find_ffmpeg,
    load_json,
    render_dashboard,
    run_sjtu_canvas,
    save_json_atomic,
)


def get_streams(vid: int) -> dict[int, tuple[str, int]]:
    data = run_sjtu_canvas(["classroom", "streams", str(vid)], timeout=30) or []
    return {int(item["view"]): (item["url"], int(item.get("duration") or 3000)) for item in data}


def grab_frame(ffmpeg: str, url: str, sec: int, out_path: Path) -> bool:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg, "-y", "-loglevel", "error",
        "-rw_timeout", "15000000",
        "-ss", str(max(0, sec)), "-i", url,
        "-frames:v", "1", "-q:v", "2", str(out_path),
    ]
    for _ in range(2):
        try:
            res = subprocess.run(cmd, capture_output=True, timeout=25)
            if res.returncode == 0 and out_path.exists() and out_path.stat().st_size > 1000:
                return True
        except subprocess.TimeoutExpired:
            pass
    return False


# ==================== Chalk & Occlusion Primitives ====================

def stroke_map(img: Image.Image) -> Image.Image:
    """Lighting-invariant high-pass positive chalk stroke map."""
    g = img.convert("L")
    return ImageChops.subtract(g, g.filter(ImageFilter.BoxBlur(9)))


def stroke_density(smap: Image.Image, thresh: int = 14) -> float:
    px = smap.tobytes()
    return sum(1 for v in px if v >= thresh) / max(1, len(px))


def smap_diff(sm1: Image.Image, sm2: Image.Image) -> float:
    a = sm1.resize((240, 120), Image.BILINEAR).point(lambda v: 255 if v >= 14 else 0)
    b = sm2.resize((240, 120), Image.BILINEAR).point(lambda v: 255 if v >= 14 else 0)
    return ImageStat.Stat(ImageChops.difference(a, b)).mean[0]


def img_luma_diff(im1: Image.Image, im2: Image.Image) -> float:
    a = im1.convert("L").resize((240, 180), Image.BILINEAR)
    b = im2.convert("L").resize((240, 180), Image.BILINEAR)
    return ImageStat.Stat(ImageChops.difference(a, b)).mean[0]


def occlusion_score(rgb: Image.Image) -> float:
    """Estimate fraction of chalkboard occluded by instructor standing in front of it."""
    small = rgb.resize((160, 80), Image.BILINEAR).filter(ImageFilter.BoxBlur(5))
    rb, gb, bb = (ch.tobytes() for ch in small.split())
    occ = 0
    for rv, gv, bv in zip(rb, gb, bb):
        lum = 0.3 * rv + 0.59 * gv + 0.11 * bv
        if lum > 95 or rv > gv + 4 or lum < 38:
            occ += 1
    return occ / max(1, len(rb))


def crop_frac(im: Image.Image, box: list[float]) -> Image.Image:
    w, h = im.size
    return im.crop((int(w * box[0]), int(h * box[1]), int(w * box[2]), int(h * box[3])))


def draw_safe_text(dr: ImageDraw.ImageDraw, xy: tuple[int, int], text: str, fill=(255, 255, 255)) -> None:
    try:
        dr.text(xy, text, fill=fill)
    except UnicodeEncodeError:
        dr.text(xy, re.sub(r"[^\x20-\x7e]+", "_", text).strip("_") or "Frame", fill=fill)


def save_labeled(im: Image.Image, dst: Path, label: str, max_w: int = 1400) -> None:
    if im.width > max_w:
        im = im.resize((max_w, int(im.height * max_w / im.width)), Image.LANCZOS)
    pad, lh = 8, 28
    out = Image.new("RGB", (im.width + 2 * pad, im.height + lh + 2 * pad), (235, 235, 235))
    dr = ImageDraw.Draw(out)
    dr.rectangle([pad, pad, pad + im.width, pad + lh], fill=(25, 45, 75))
    draw_safe_text(dr, (pad + 10, pad + 6), label, fill=(255, 255, 255))
    out.paste(im, (pad, pad + lh))
    out.save(dst, quality=90)


def save_side_by_side(left: Image.Image, right: Image.Image, dst: Path, l_lbl: str, r_lbl: str) -> None:
    if left.height != right.height:
        th = min(left.height, right.height)
        left = left.resize((int(left.width * th / left.height), th), Image.LANCZOS)
        right = right.resize((int(right.width * th / right.height), th), Image.LANCZOS)
    pad, lh = 10, 28
    out = Image.new("RGB", (left.width + right.width + 3 * pad, max(left.height, right.height) + lh + 2 * pad), (235, 235, 235))
    dr = ImageDraw.Draw(out)
    dr.rectangle([pad, pad, pad + left.width, pad + lh], fill=(25, 45, 75))
    draw_safe_text(dr, (pad + 8, pad + 6), l_lbl, fill=(255, 255, 255))
    out.paste(left, (pad, pad + lh))
    rx = 2 * pad + left.width
    dr.rectangle([rx, pad, rx + right.width, pad + lh], fill=(25, 45, 75))
    draw_safe_text(dr, (rx + 8, pad + 6), r_lbl, fill=(255, 255, 255))
    out.paste(right, (rx, pad + lh))
    out.save(dst, quality=90)


# ==================== Classroom Profile Resolution ====================

def resolve_camera_profile(cfg: dict) -> tuple[str, dict]:
    if isinstance(cfg.get("camera_profile"), dict):
        return cfg.get("room", "custom"), cfg["camera_profile"]
    profiles = load_json(REFERENCES_DIR / "camera_profiles.json", {}) or {}
    room = (cfg.get("room") or "").strip()
    if room in profiles:
        return room, profiles[room]
    # Substring match (e.g. "陈瑞球楼310" inside longer string)
    for k, v in profiles.items():
        if k != "_default" and k in room:
            return k, v
    return room or "_default", profiles.get("_default", {
        "mode": "fixed_double_decker",
        "right_roi": [0.49, 0.02, 0.92, 0.68],
        "left_roi": [0.08, 0.02, 0.49, 0.65],
        "upper_split": 0.48,
        "probe_interval_sec": 240,
    })


# ==================== Part A: View-1 Blackboard Capture ====================

def capture_boards_fixed(
    ffmpeg: str,
    url: str,
    dur: int,
    vid: int,
    date_str: str,
    period: int,
    out_dir: Path,
    profile: dict,
) -> list[dict]:
    probe_dir = out_dir / f"_probe_v1_p{period}_{vid}"
    probe_dir.mkdir(parents=True, exist_ok=True)
    interval = int(profile.get("probe_interval_sec", 240))
    right_roi = profile.get("right_roi", [0.49, 0.02, 0.92, 0.68])
    left_roi = profile.get("left_roi")
    is_double = profile.get("mode") == "fixed_double_decker"
    split_y = float(profile.get("upper_split", 0.48))

    times = list(range(240, max(241, dur - 120), interval))
    for tail_t in (max(180, dur - 120), max(240, dur - 45)):
        if all(abs(tail_t - x) > 50 for x in times):
            times.append(tail_t)
    times = sorted(set(times))

    def analyze_one(t: int, cur_url: str):
        raw_fp = probe_dir / f"raw_{t:04d}.jpg"
        if not grab_frame(ffmpeg, cur_url, t, raw_fp):
            return None
        with Image.open(raw_fp) as raw:
            im = raw.convert("RGB")
            rb = crop_frac(im, right_roi)
            rw, rh = rb.size
            if is_double:
                up = rb.crop((int(rw * 0.03), int(rh * 0.03), int(rw * 0.96), int(rh * (split_y - 0.02))))
                lo = rb.crop((int(rw * 0.03), int(rh * (split_y + 0.02)), int(rw * 0.96), int(rh * 0.93)))
            else:
                up = rb.crop((int(rw * 0.03), int(rh * 0.03), int(rw * 0.96), int(rh * 0.95)))
                lo = up
            sm_u, sm_l = stroke_map(up), stroke_map(lo)
            du, dl = stroke_density(sm_u), stroke_density(sm_l)
            occ = occlusion_score(lo)

            has_left, dl_left = False, 0.0
            final_im = rb
            if left_roi:
                lr = crop_frac(im, left_roi)
                if ImageStat.Stat(lr.convert("L")).mean[0] < 105:
                    lw, lh = lr.size
                    dl_left = stroke_density(stroke_map(lr.crop((int(lw * 0.05), int(lh * 0.14), int(lw * 0.95), int(lh * 0.90)))))
                    if dl_left > 0.010:
                        has_left = True
                        pad = 10
                        comb = Image.new("RGB", (lr.width + rb.width + 3 * pad, max(lr.height, rb.height) + 2 * pad), (235, 235, 235))
                        comb.paste(lr, (pad, pad))
                        comb.paste(rb, (2 * pad + lr.width, pad))
                        final_im = comb
        raw_fp.unlink(missing_ok=True)
        bp = probe_dir / f"b_{t:04d}.jpg"
        up_p = probe_dir / f"su_{t:04d}.png"
        lo_p = probe_dir / f"sl_{t:04d}.png"
        final_im.save(bp, quality=91)
        sm_u.save(up_p)
        sm_l.save(lo_p)
        return {"t": t, "bp": bp, "up": up_p, "lp": lo_p, "du": du, "dl": dl, "occ": occ, "has_left": has_left, "tot": du + dl + dl_left}

    probed = []
    with ThreadPoolExecutor(max_workers=3) as ex:
        for fut in as_completed([ex.submit(analyze_one, t, url) for t in times]):
            r = fut.result()
            if r is not None:
                probed.append(r)

    # Refresh signed URL once if network hiccupped
    if len(probed) < max(3, len(times) // 2):
        try:
            st2 = get_streams(vid)
            if 1 in st2:
                url2 = st2[1][0]
                got = {x["t"] for x in probed}
                with ThreadPoolExecutor(max_workers=2) as ex:
                    for fut in as_completed([ex.submit(analyze_one, t, url2) for t in times if t not in got]):
                        r = fut.result()
                        if r is not None:
                            probed.append(r)
        except Exception:
            pass

    probed.sort(key=lambda x: x["t"])
    saved: list[dict] = []
    if len(probed) >= 3 and max(x["tot"] for x in probed) >= 0.006:
        cands = []
        for i, cur in enumerate(probed):
            if i + 1 < len(probed):
                nxt = probed[i + 1]
                with Image.open(cur["up"]) as u1, Image.open(nxt["up"]) as u2, Image.open(cur["lp"]) as l1, Image.open(nxt["lp"]) as l2:
                    diff_u, diff_l = smap_diff(u1, u2), smap_diff(l1, l2)
                u_chg = (cur["du"] > 0.008 and nxt["du"] < cur["du"] * 0.78) or (cur["du"] > 0.010 and diff_u >= 11.0)
                l_chg = (cur["dl"] > 0.008 and nxt["dl"] < cur["dl"] * 0.78) or (cur["dl"] > 0.010 and diff_l >= 14.0)
                if u_chg or l_chg:
                    cands.append((cur, f"pre_chg_U{cur['du']:.3f}_L{cur['dl']:.3f}_occ{cur['occ']:.2f}"))
        tail = probed[-1]
        if len(probed) >= 2 and probed[-2]["tot"] >= tail["tot"] * 0.88 and probed[-2]["occ"] + 0.04 < tail["occ"]:
            with Image.open(probed[-2]["up"]) as u1, Image.open(tail["up"]) as u2:
                if smap_diff(u1, u2) < 7.0:
                    tail = probed[-2]
        if tail["tot"] >= 0.008 and (not cands or cands[-1][0]["t"] != tail["t"]):
            cands.append((tail, f"final_U{tail['du']:.3f}_L{tail['dl']:.3f}_occ{tail['occ']:.2f}"))
        if not cands:
            best = max(probed, key=lambda x: x["tot"] - 0.15 * x["occ"])
            cands.append((best, f"peak_U{best['du']:.3f}_L{best['dl']:.3f}"))

        dedup = []
        for cur, reason in cands:
            if dedup:
                prev, _ = dedup[-1]
                with Image.open(prev["up"]) as u1, Image.open(cur["up"]) as u2, Image.open(prev["lp"]) as l1, Image.open(cur["lp"]) as l2:
                    if smap_diff(u1, u2) < 6.5 and smap_diff(l1, l2) < 8.5:
                        if (cur["tot"] - 0.12 * cur["occ"]) >= (prev["tot"] - 0.12 * prev["occ"]):
                            dedup[-1] = (cur, reason)
                        continue
            dedup.append((cur, reason))
        if len(dedup) > 4:
            idxs = sorted(set([0, len(dedup) // 3, (2 * len(dedup)) // 3, len(dedup) - 1]))
            dedup = [dedup[i] for i in idxs]

        for cur, reason in dedup:
            t = cur["t"]
            dst = out_dir / f"p{period:02d}_v1_{t//60:02d}{t%60:02d}_{'dual' if cur['has_left'] else 'board'}.jpg"
            with Image.open(cur["bp"]) as bim:
                save_labeled(bim, dst, f"{date_str} P{period} @{t//60:02d}:{t%60:02d}")
            saved.append({
                "date": date_str, "period": period, "videoId": vid, "view": 1,
                "sec": t, "mmss": f"{t//60:02d}:{t%60:02d}", "reason": reason, "path": str(dst),
            })

    for f in probe_dir.glob("*"):
        f.unlink(missing_ok=True)
    try:
        probe_dir.rmdir()
    except OSError:
        pass
    return saved


def capture_boards_auto_tracking(
    ffmpeg: str,
    url: str,
    dur: int,
    vid: int,
    date_str: str,
    period: int,
    out_dir: Path,
    profile: dict,
) -> list[dict]:
    """Handle auto-tracking dual-blackboard rooms (like 上院215: WIDE / ZOOM_L / ZOOM_R)."""
    probe_dir = out_dir / f"_probe_v1_p{period}_{vid}"
    probe_dir.mkdir(parents=True, exist_ok=True)
    interval = int(profile.get("probe_interval_sec", 240))
    left_w_roi = profile.get("wide_left_roi", [0.022, 0.258, 0.276, 0.706])
    right_w_roi = profile.get("wide_right_roi", [0.730, 0.258, 0.978, 0.706])
    top_roi = profile.get("wide_top_roi", [0.30, 0.00, 0.70, 0.10])
    zoom_l_roi = profile.get("zoom_left_roi", [0.00, 0.00, 0.60, 0.78])
    zoom_r_roi = profile.get("zoom_right_roi", [0.40, 0.00, 1.00, 0.78])

    times = list(range(300, max(301, dur - 150), interval))
    for tail_t in (max(180, dur - 150), max(240, dur - 45)):
        if all(abs(tail_t - x) > 60 for x in times):
            times.append(tail_t)
    times = sorted(set(times))

    def probe_one(t: int):
        fp = probe_dir / f"raw_{t:04d}.jpg"
        if not grab_frame(ffmpeg, url, t, fp):
            return None
        with Image.open(fp) as raw:
            im = raw.convert("RGB")
        with im:
            lw, rw, tc = crop_frac(im, left_w_roi), crop_frac(im, right_w_roi), crop_frac(im, top_roi)
            ml = ImageStat.Stat(lw.convert("L")).mean[0]
            mr = ImageStat.Stat(rw.convert("L")).mean[0]
            mt = ImageStat.Stat(tc.convert("L")).mean[0]
            fp.unlink(missing_ok=True)
            if ml < 105 and mr < 105 and mt > 135:
                lp, rp = probe_dir / f"w_{t:04d}_L.jpg", probe_dir / f"w_{t:04d}_R.jpg"
                lw.save(lp, quality=91)
                rw.save(rp, quality=91)
                return ("WIDE", t, lp, rp, stroke_density(stroke_map(lw)), stroke_density(stroke_map(rw)))
            if ml < 105 and mr > 145:
                zl = crop_frac(im, zoom_l_roi)
                lp = probe_dir / f"zl_{t:04d}.jpg"
                zl.save(lp, quality=90)
                return ("ZOOM_L", t, lp, None, stroke_density(stroke_map(zl)), 0.0)
            if mr < 105 and ml > 145:
                zr = crop_frac(im, zoom_r_roi)
                rp = probe_dir / f"zr_{t:04d}.jpg"
                zr.save(rp, quality=90)
                return ("ZOOM_R", t, None, rp, 0.0, stroke_density(stroke_map(zr)))
            return None

    probed = []
    with ThreadPoolExecutor(max_workers=3) as ex:
        for fut in as_completed([ex.submit(probe_one, t) for t in times]):
            r = fut.result()
            if r is not None:
                probed.append(r)

    wides = sorted([x for x in probed if x[0] == "WIDE"], key=lambda x: x[1])
    zls = sorted([(x[1], x[2], x[4]) for x in probed if x[0] == "ZOOM_L"], key=lambda x: x[0])
    zrs = sorted([(x[1], x[3], x[5]) for x in probed if x[0] == "ZOOM_R"], key=lambda x: x[0])

    saved = []
    wide_kept = []
    for i, (_, t, lp, rp, dl, dr) in enumerate(wides):
        if i + 1 < len(wides):
            _, _, nlp, nrp, ndl, ndr = wides[i + 1]
            with Image.open(lp) as il, Image.open(nlp) as inl, Image.open(rp) as ir, Image.open(nrp) as inr:
                diffl, diffr = img_luma_diff(il, inl), img_luma_diff(ir, inr)
            if (dl > 0.010 and (ndl < dl * 0.80 or diffl >= 8.5)) or (dr > 0.010 and (ndr < dr * 0.80 or diffr >= 8.5)):
                wide_kept.append((t, lp, rp, dl, dr, f"wide_pre_L{dl:.3f}_R{dr:.3f}"))
    if wides:
        _, lt, llp, lrp, ldl, ldr = wides[-1]
        if max(ldl, ldr) > 0.008 and (not wide_kept or wide_kept[-1][0] != lt):
            wide_kept.append((lt, llp, lrp, ldl, ldr, f"wide_final_L{ldl:.3f}_R{ldr:.3f}"))
    if len(wide_kept) > 3:
        wide_kept = [wide_kept[0], wide_kept[len(wide_kept) // 2], wide_kept[-1]]

    wide_times = [x[0] for x in wide_kept]
    for t, lp, rp, _, _, reason in wide_kept:
        dst = out_dir / f"p{period:02d}_v1_{t//60:02d}{t%60:02d}_dualboard.jpg"
        lbl = f"{date_str} P{period} @{t//60:02d}:{t%60:02d}"
        with Image.open(lp) as il, Image.open(rp) as ir:
            save_side_by_side(il, ir, dst, f"LEFT | {lbl}", f"RIGHT | {lbl}")
        saved.append({"date": date_str, "period": period, "videoId": vid, "view": 1, "sec": t, "mmss": f"{t//60:02d}:{t%60:02d}", "reason": reason, "path": str(dst)})

    # Gap-fill uncovered time windows with peak ZOOM_L / ZOOM_R
    def pick_zoom(arr):
        unc = [x for x in arr if not any(0 <= wt - x[0] <= 360 for wt in wide_times)]
        if not unc:
            return []
        best = [max(unc, key=lambda x: x[2])]
        return [x for x in best if x[2] > 0.012]

    zl_pick, zr_pick = pick_zoom(zls), pick_zoom(zrs)
    if zl_pick and zr_pick:
        tl, fpl, _ = zl_pick[0]
        tr, fpr, _ = zr_pick[0]
        dst = out_dir / f"p{period:02d}_v1_{max(tl,tr)//60:02d}{max(tl,tr)%60:02d}_zoompair.jpg"
        with Image.open(fpl) as il, Image.open(fpr) as ir:
            save_side_by_side(il, ir, dst, f"ZOOM L @{tl//60:02d}:{tl%60:02d}", f"ZOOM R @{tr//60:02d}:{tr%60:02d}")
        saved.append({"date": date_str, "period": period, "videoId": vid, "view": 1, "sec": max(tl, tr), "mmss": f"{max(tl,tr)//60:02d}:{max(tl,tr)%60:02d}", "reason": "zoom_gapfill", "path": str(dst)})
    else:
        for side, arr in (("L", zl_pick), ("R", zr_pick)):
            for t, fp, _ in arr:
                dst = out_dir / f"p{period:02d}_v1_{t//60:02d}{t%60:02d}_zoom{side}.jpg"
                with Image.open(fp) as im:
                    save_labeled(im, dst, f"ZOOM {side} | {date_str} P{period} @{t//60:02d}:{t%60:02d}", max_w=960)
                saved.append({"date": date_str, "period": period, "videoId": vid, "view": 1, "sec": t, "mmss": f"{t//60:02d}:{t%60:02d}", "reason": f"zoom_{side}_gapfill", "path": str(dst)})

    saved.sort(key=lambda x: x["sec"])
    for f in probe_dir.glob("*"):
        f.unlink(missing_ok=True)
    try:
        probe_dir.rmdir()
    except OSError:
        pass
    return saved


# ==================== Part B: View-5 PPT Auto-Alignment (0 LLM Tokens) ====================

def strip_letterbox(im: Image.Image) -> Image.Image:
    """Remove black/dark HDMI letterbox bars + 1.5% outer bezel so 4:3 slides on 16:9 match PDF renders."""
    g = im.convert("L")
    w, h = g.size
    sw, sh = 160, 90
    sm = g.resize((sw, sh), Image.BILINEAR)
    px = sm.load()
    col_means = [sum(px[x, y] for y in range(sh)) / sh for x in range(sw)]
    row_means = [sum(px[x, y] for x in range(sw)) / sw for y in range(sh)]

    left = next((i for i, m in enumerate(col_means) if m > 45), 0)
    right = sw - next((i for i, m in enumerate(reversed(col_means)) if m > 45), 0)
    top = next((i for i, m in enumerate(row_means) if m > 45), 0)
    bottom = sh - next((i for i, m in enumerate(reversed(row_means)) if m > 45), 0)
    if right - left < sw * 0.4 or bottom - top < sh * 0.4:
        return im
    x0, x1 = int(left * w / sw), int(right * w / sw)
    y0, y1 = int(top * h / sh), int(bottom * h / sh)
    dx, dy = int((x1 - x0) * 0.015), int((y1 - y0) * 0.015)
    return im.crop((x0 + dx, y0 + dy, x1 - dx, y1 - dy))


def image_fingerprint(im: Image.Image) -> list[float] | None:
    """Background-invariant 32x24 ink-region fingerprint (pure Python, robust to HDMI shift & partial PPT animation)."""
    g = strip_letterbox(im).convert("L")
    if ImageStat.Stat(g).stddev[0] < 8.0:
        return None  # Blank/black/blue no-signal screen
    sm = g.filter(ImageFilter.BoxBlur(2)).resize((32, 24), Image.BILINEAR)
    vals = list(sm.tobytes())
    sv = sorted(vals)
    bg = sv[int(len(sv) * 0.85)]
    if bg > 128:
        ink = [max(0.0, bg - v) for v in vals]
    else:
        bg_dark = sv[int(len(sv) * 0.15)]
        ink = [max(0.0, v - bg_dark) for v in vals]
    norm = math.sqrt(sum(x * x for x in ink))
    if norm < 1e-6:
        return None
    return [x / norm for x in ink]


def cosine_sim(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def build_ppt_fingerprint_index(ly: CourseLayout) -> list[dict]:
    """Load or build cached fingerprints for all rendered Canvas slide _pages/*.png."""
    cache_fp = ly.alignment_dir / "ppt_fingerprints.json"
    from cache import restore
    restore(ly)
    pdf_index = ly.load_index(ly.ppt_sheets_dir / "pdf_index.json", []) or []

    # Discover slide dirs either from pdf_index.json or directly from ppt_sheets/*/_pages
    tag_dirs: list[tuple[str, Path]] = []
    if pdf_index:
        for item in pdf_index:
            if item.get("skipped_textbook"):
                continue
            pdir = Path(item["sheets_dir"]) / "_pages"
            if pdir.exists():
                tag_dirs.append((item["tag"], pdir))
    elif ly.ppt_sheets_dir.exists():
        for d in sorted(ly.ppt_sheets_dir.iterdir()):
            if d.is_dir() and (d / "_pages").exists():
                tag_dirs.append((d.name, d / "_pages"))

    if not tag_dirs:
        return []

    cached = load_json(cache_fp, {}) or {}
    entries = []
    dirty = False
    for tag, pdir in tag_dirs:
        recorded = load_json(pdir.parent / "rendered.json", {}).get("files", {})
        for pf in sorted(pdir.glob("*.png")):
            m = re.search(r"(\d+)\.png$", pf.name)
            if not m:
                continue
            pno = int(m.group(1))
            key = f"{tag}:{pno}"
            if recorded:
                signature = recorded.get("_pages/" + pf.name)
                if not signature:
                    continue
                key += ":" + signature[:16]
            vec = cached.get(key)
            if vec is None:
                with Image.open(pf) as im:
                    vec = image_fingerprint(im)
                if vec is None:
                    continue
                # Round to 4 decimals to keep cache tiny
                vec = [round(v, 4) for v in vec]
                cached[key] = vec
                dirty = True
            entries.append({"tag": tag, "page": pno, "path": str(pf), "vec": vec})
    if dirty:
        save_json_atomic(cache_fp, cached)
    return entries


def align_and_capture_view5(
    ffmpeg: str,
    url: str,
    dur: int,
    vid: int,
    date_str: str,
    period: int,
    ly: CourseLayout,
    ppt_index: list[dict],
    step_sec: int = 75,
    cues: tuple[int, ...] = (),
) -> tuple[dict, list[str]]:
    """Sample view 5 every 75s -> align exact PPT page timeline + auto-capture non-PPT screens."""
    probe_dir = ly.frames_dir / date_str / f"_probe_v5_p{period}_{vid}"
    probe_dir.mkdir(parents=True, exist_ok=True)
    times = list(range(60, max(61, dur - 30), step_sec))

    def grab_and_match(t: int):
        fp = probe_dir / f"v5_{t:04d}.jpg"
        if not grab_frame(ffmpeg, url, t, fp):
            return None
        with Image.open(fp) as im:
            vec = image_fingerprint(im)
        if vec is None:
            fp.unlink(missing_ok=True)
            return {"sec": t, "kind": "blank", "tag": None, "page": None, "sim": 0.0, "fp": None}
        best_sim = -1.0
        best_entry = None
        for entry in ppt_index:
            s = cosine_sim(vec, entry["vec"])
            if s > best_sim:
                best_sim = s
                best_entry = entry
        if best_entry is not None and best_sim >= 0.76:
            fp.unlink(missing_ok=True)  # Matched Canvas PPT -> delete thumbnail immediately!
            return {"sec": t, "kind": "ppt", "tag": best_entry["tag"], "page": best_entry["page"], "sim": round(best_sim, 3), "fp": None}
        # Unmatched non-blank screen (potential TA slides / extra PDF / live demo / handwritten notes)
        return {"sec": t, "kind": "extra", "tag": None, "page": None, "sim": round(best_sim, 3), "fp": fp}

    samples = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        for fut in as_completed([ex.submit(grab_and_match, t) for t in times]):
            r = fut.result()
            if r is not None:
                samples.append(r)
    # A brief unrecognized slide may be a correction or a TA solution.
    # Locally refine around at most four cue times, without inflating dwell.
    def near_cue(sec):
        return any(abs(sec - cue) <= step_sec for cue in cues)
    probes = []
    for cue in cues:
        if not any(s["kind"] == "ppt" and abs(s["sec"]-cue) < 25 for s in samples):
            if 0 <= cue < dur and all(abs(cue-t) > 12 for t in times + probes):
                probes.append(cue)
        if len(probes) == 4:
            break
    for t in probes:
        item = grab_and_match(t)
        if item:
            item["refined"] = True
            samples.append(item)
    samples.sort(key=lambda x: x["sec"])

    # Aggregate PPT coverage & dwell times
    dwell: dict[tuple[str, int], int] = {}
    timeline_compact = []
    for s in samples:
        if s["kind"] == "ppt":
            k = (s["tag"], s["page"])
            dwell[k] = dwell.get(k, 0) + (0 if s.get("refined") else step_sec)
            if not timeline_compact or timeline_compact[-1]["tag"] != s["tag"] or timeline_compact[-1]["page"] != s["page"]:
                timeline_compact.append({"sec": s["sec"], "mmss": f"{s['sec']//60:02d}:{s['sec']%60:02d}", "tag": s["tag"], "page": s["page"]})

    by_tag: dict[str, list[int]] = {}
    for (tag, pno) in dwell:
        by_tag.setdefault(tag, []).append(pno)

    ppt_ranges = []
    skipped_pages = []
    for tag, pages in sorted(by_tag.items()):
        p_min, p_max = min(pages), max(pages)
        ppt_ranges.append({"tag": tag, "p_start": p_min, "p_end": p_max, "matched_pages": sorted(pages)})
        for p in range(p_min, p_max + 1):
            if p not in pages:
                skipped_pages.append(f"{tag}:P{p:02d}")

    high_dwell = [
        {"tag": tag, "page": pno, "dwell_sec": sec, "dwell_min": round(sec / 60.0, 1)}
        for (tag, pno), sec in sorted(dwell.items(), key=lambda kv: -kv[1])
        if sec >= 240
    ]

    # Auto-detect contiguous non-PPT screen runs (>= 2 consecutive extra samples) & deduplicate into 2x2 sheets
    extra_kept: list[tuple[int, Path]] = []
    run: list[dict] = []
    def flush_run(cur_run: list[dict]):
        if len(cur_run) < 2 and not any(near_cue(x["sec"]) for x in cur_run):
            for item in cur_run:
                if item["fp"]:
                    item["fp"].unlink(missing_ok=True)
            return
        for item in cur_run:
            fp = item["fp"]
            if not fp or not fp.exists():
                continue
            if extra_kept:
                with Image.open(extra_kept[-1][1]) as a, Image.open(fp) as b:
                    duplicate = img_luma_diff(a, b) < 4.5
                if duplicate:
                    fp.unlink(missing_ok=True)
                    continue
            extra_kept.append((item["sec"], fp))

    for s in samples:
        if s["kind"] == "extra":
            run.append(s)
        else:
            flush_run(run)
            run = []
    flush_run(run)

    extra_sheets: list[str] = []
    if extra_kept:
        ex_dir = ly.frames_dir / date_str / f"p{period:02d}_extra_slides"
        ex_dir.mkdir(parents=True, exist_ok=True)
        saved_ex = []
        for idx, (t, fp) in enumerate(extra_kept, 1):
            dst = ex_dir / f"p{period:02d}_v5_{t//60:02d}{t%60:02d}_extra{idx:02d}.jpg"
            dst.write_bytes(fp.read_bytes())
            saved_ex.append((f"{t//60:02d}:{t%60:02d}", dst))
        for idx in range(0, len(saved_ex), 4):
            batch = saved_ex[idx : idx + 4]
            imgs = [Image.open(p).convert("RGB") for _, p in batch]
            w, h = max(im.width for im in imgs), max(im.height for im in imgs)
            pad, lh = 18, 32
            cols, rows = 2, math.ceil(len(imgs) / 2)
            cv = Image.new("RGB", (cols * (w + pad) + pad, rows * (h + lh + pad) + pad), (240, 240, 240))
            dr = ImageDraw.Draw(cv)
            for k, ((mmss, p), im) in enumerate(zip(batch, imgs)):
                r, c = divmod(k, 2)
                x, y = pad + c * (w + pad), pad + r * (h + lh + pad)
                dr.rectangle([x, y, x + w, y + lh], fill=(20, 70, 50))
                dr.text((x + 10, y + 7), f"Extra Screen @{mmss} ({p.name})", fill=(255, 255, 255))
                cv.paste(im, (x, y + lh))
            sp = ex_dir / f"extra_sheet_{idx // 4 + 1:02d}.png"
            cv.save(sp, optimize=True)
            extra_sheets.append(str(sp))
            for im in imgs:
                im.close()

    for f in probe_dir.glob("*"):
        f.unlink(missing_ok=True)
    try:
        probe_dir.rmdir()
    except OSError:
        pass

    # Build 1-line compact header hint (<60 chars typical, zero noise!)
    range_str = ", ".join(f"{r['tag']} P{r['p_start']:02d}-P{r['p_end']:02d}" for r in ppt_ranges) or "无匹配Canvas PPT"
    hi_str = ", ".join(f"{h['tag']}:P{h['page']:02d}({h['dwell_min']}m)" for h in high_dwell[:5]) or "无"
    skip_str = ", ".join(skipped_pages[:8]) + ("..." if len(skipped_pages) > 8 else "") if skipped_pages else "无"
    one_line_hint = f"本节覆盖 PPT: {range_str} ｜ 高停留重点页: {hi_str} ｜ 采样未命中页（不代表跳过）: {skip_str}"
    if extra_sheets:
        one_line_hint += f" ｜ 检测到非PPT投屏: {len(extra_kept)}页 ({len(extra_sheets)}张拼图)"

    align_info = {
        "date": date_str,
        "period": period,
        "videoId": vid,
        "ppt_ranges": ppt_ranges,
        "high_dwell_pages": high_dwell,
        "skipped_pages": skipped_pages,
        "extra_slide_count": len(extra_kept),
        "extra_sheets": extra_sheets,
        "one_line_hint": one_line_hint,
        "timeline": timeline_compact,
    }
    return align_info, extra_sheets


# ==================== Probe Mode for New Classrooms ====================

def cmd_probe(args: argparse.Namespace) -> None:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        sys.exit("ERROR: ffmpeg / imageio-ffmpeg not found. Run sjtu-review preflight --repair")
    ly = CourseLayout(args.course_dir)
    ly.ensure_dirs()
    weeks = ly.load_index(ly.weeks_index_path, {}) or {}
    vid = args.video_id
    if not vid:
        # Pick the middle period of the latest week
        latest_dt = sorted(weeks.keys())[-1]
        vlist = weeks[latest_dt]
        vid = vlist[min(1, len(vlist) - 1)]["videoId"]
    streams = get_streams(vid)
    out_dir = ly.frames_dir / "_probe"
    out_dir.mkdir(parents=True, exist_ok=True)

    tiles = []
    for vnum, (url, dur) in sorted(streams.items()):
        for frac in (0.35, 0.70, 0.90):
            sec = min(dur - 45, int(dur * frac))
            fp = out_dir / f"vid{vid}_v{vnum}_{sec:04d}.jpg"
            if grab_frame(ffmpeg, url, sec, fp):
                with Image.open(fp) as im:
                    rgb = im.convert("RGB")
                    if vnum == 1:
                        # Overlay 10% coordinate calibration grid
                        dr = ImageDraw.Draw(rgb)
                        w, h = rgb.size
                        for k in range(1, 10):
                            x, y = int(w * k / 10), int(h * k / 10)
                            dr.line([(x, 0), (x, h)], fill=(255, 220, 40), width=1)
                            dr.line([(0, y), (w, y)], fill=(255, 220, 40), width=1)
                            dr.text((x + 3, 4), f"0.{k}", fill=(255, 220, 40))
                            dr.text((4, y + 3), f"0.{k}", fill=(255, 220, 40))
                        rgb.save(fp, quality=88)
                    tiles.append((f"view {vnum} @{sec//60:02d}:{sec%60:02d}", fp))

    if tiles:
        imgs = [Image.open(p).convert("RGB").resize((640, 360), Image.LANCZOS) for _, p in tiles]
        cols, rows = 3, math.ceil(len(imgs) / 3)
        pad, lh = 12, 26
        sheet = Image.new("RGB", (cols * (640 + pad) + pad, rows * (360 + lh + pad) + pad), (235, 235, 235))
        dr = ImageDraw.Draw(sheet)
        for idx, ((lbl, _), im) in enumerate(zip(tiles, imgs)):
            r, c = divmod(idx, cols)
            x, y = pad + c * (640 + pad), pad + r * (360 + lh + pad)
            dr.rectangle([x, y, x + 640, y + lh], fill=(25, 45, 75))
            dr.text((x + 8, y + 6), lbl, fill=(255, 255, 255))
            sheet.paste(im, (x, y + lh))
        cal_path = out_dir / f"calibration_vid{vid}.png"
        sheet.save(cal_path)
        print(f"Probe calibration sheet saved: {cal_path}")
        print(f"Available views for video {vid}: { {k: d for k, (_, d) in streams.items()} }")


# ==================== Main Capture & Alignment Runner ====================

def cmd_capture(args: argparse.Namespace) -> None:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        sys.exit("ERROR: ffmpeg / imageio-ffmpeg not found. Run sjtu-review preflight --repair")
    ly = CourseLayout(args.course_dir)
    ly.ensure_dirs()
    cfg = load_json(ly.config_path, {}) or {}
    weeks = ly.load_index(ly.weeks_index_path, {}) or {}
    if not weeks:
        sys.exit("ERROR: weeks_index.json not found. Run preprocess_course.py first.")

    prof_name, profile = resolve_camera_profile(cfg)
    print(f"[Step 2] Camera profile: {prof_name} (mode={profile.get('mode')})", flush=True)

    ppt_index = []
    if not args.no_align:
        ppt_index = build_ppt_fingerprint_index(ly)
        print(f"[Step 2] View-5 PPT auto-alignment ON ({len(ppt_index)} slide pages indexed)", flush=True)

    target_dates = args.dates if args.dates else sorted(weeks.keys())
    boards_manifest = ly.load_index(ly.frames_dir / "boards_manifest.json", {}) or {}
    extra_manifest = ly.load_index(ly.frames_dir / "extra_slides_manifest.json", {}) or {}
    align_all = load_json(ly.alignment_dir / "period_ppt_timeline.json", {}) or {}

    for dt_str in target_dates:
        vids = weeks.get(dt_str, [])
        if not vids:
            continue
        out_dir = ly.frames_dir / dt_str
        out_dir.mkdir(parents=True, exist_ok=True)
        week_boards = []

        for v in vids:
            period, vid = v["period"], v["videoId"]
            key = f"{dt_str}_p{period:02d}"
            b_meta = out_dir / f"p{period:02d}_{vid}_boards.json"
            need_board = (not args.no_boards) and (profile.get("mode") != "slides_only") and (not b_meta.exists())
            need_align = (not args.no_align) and (key not in align_all)

            if not need_board and not need_align:
                if b_meta.exists():
                    week_boards.extend(ly.load_index(b_meta, []) or [])
                print(f"  SKIP {key} (cached)", flush=True)
                continue

            streams = get_streams(vid)
            if need_board:
                if 1 in streams:
                    u1, d1 = streams[1]
                    if profile.get("mode") == "auto_tracking_dual":
                        bs = capture_boards_auto_tracking(ffmpeg, u1, d1, vid, dt_str, period, out_dir, profile)
                    else:
                        bs = capture_boards_fixed(ffmpeg, u1, d1, vid, dt_str, period, out_dir, profile)
                    ly.save_index(b_meta, bs)
                    week_boards.extend(bs)
                    print(f"  BOARD {key} ({vid}): {len(bs)} kept", flush=True)
                else:
                    ly.save_index(b_meta, [])
            elif b_meta.exists():
                week_boards.extend(ly.load_index(b_meta, []) or [])

            if need_align:
                v5_key = 5 if 5 in streams else None
                if v5_key is not None:
                    u5, d5 = streams[v5_key]
                    transcript = Path(v["cleanedPath"])
                    text = transcript.read_text(encoding="utf-8") if transcript.is_file() else ""
                    cues = tuple(int(m[1])*60 + int(m[2])+25 for m in re.finditer(
                        r"^\[§\d+ (\d+):(\d+)\].*(?:看屏幕|看投影|这里改一下|这页有误|看这个图|这道题的解答)", text, re.M))
                    a_info, ex_sheets = align_and_capture_view5(
                        ffmpeg, u5, d5, vid, dt_str, period, ly, ppt_index, step_sec=args.align_step, cues=cues
                    )
                    align_all[key] = a_info
                    if ex_sheets:
                        extra_manifest[key] = ex_sheets
                    print(f"  ALIGN {key}: {a_info['one_line_hint']}", flush=True)
                else:
                    align_all[key] = {
                        "date": dt_str, "period": period, "videoId": vid,
                        "ppt_ranges": [], "high_dwell_pages": [], "skipped_pages": [],
                        "extra_slide_count": 0, "extra_sheets": [],
                        "one_line_hint": "无 view 5 投屏流（纯板书/单机位教室）", "timeline": [],
                    }

        week_boards.sort(key=lambda x: (x["period"], x["sec"]))
        boards_manifest[dt_str] = week_boards
        ly.save_index(ly.frames_dir / "boards_manifest.json", boards_manifest)
        ly.save_index(ly.frames_dir / "extra_slides_manifest.json", extra_manifest)
        save_json_atomic(ly.alignment_dir / "period_ppt_timeline.json", align_all)

    render_dashboard(ly.root)
    print(f"Step 2 complete! Boards: {sum(len(v) for v in boards_manifest.values())}, Aligned periods: {len(align_all)}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Step 2: Blackboard pre-erase capture + view-5 PPT auto-alignment.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_pr = sub.add_parser("probe", help="Grab 3 sample frames with coordinate grid for a new classroom")
    p_pr.add_argument("--course-dir", required=True)
    p_pr.add_argument("--video-id", type=int, help="Optional specific videoId")

    p_cap = sub.add_parser("capture", help="Run blackboard capture and default-on view-5 PPT alignment")
    p_cap.add_argument("--course-dir", required=True)
    p_cap.add_argument("--dates", nargs="*", help="Only process specific date(s) YYYY-MM-DD (pilot/catch-up)")
    p_cap.add_argument("--no-align", action="store_true", help="Disable view-5 PPT auto-alignment")
    p_cap.add_argument("--no-boards", action="store_true", help="Disable view-1 blackboard capture")
    p_cap.add_argument("--align-step", type=int, default=75, help="View-5 sampling interval in seconds (default 75)")

    args = ap.parse_args()
    if args.cmd == "probe":
        cmd_probe(args)
    elif args.cmd == "capture":
        cmd_capture(args)


if __name__ == "__main__":
    main()
