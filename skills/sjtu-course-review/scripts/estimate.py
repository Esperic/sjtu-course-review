#!/usr/bin/env python3
"""Offline workload forecasts. No account API or credentials."""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import time
from pathlib import Path

from _common import CourseLayout, load_json, save_json_atomic
from _review import coverage, inventory, period_key


def codex_rates(path, now):
    """Use only consecutive observations for this model, plan and reset window."""
    samples = {}
    model = None
    plan = None
    with path.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"token_count"' not in line and '"turn_context"' not in line:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            p = event.get("payload") or {}
            if event.get("type") == "turn_context":
                current = (p.get("model"), p.get("effort"))
                if model != current:
                    samples.clear()
                model = current
                continue
            if event.get("type") != "event_msg" or p.get("type") != "token_count":
                continue
            r = p.get("rate_limits") or {}
            usage = (p.get("info") or {}).get("total_token_usage") or {}
            if r.get("limit_id") != "codex" or not usage.get("total_tokens"):
                continue
            if plan != r.get("plan_type"):
                samples.clear()
                plan = r.get("plan_type")
            tokens = usage["total_tokens"] - (usage.get("cached_input_tokens") or 0)
            for key in ("primary", "secondary"):
                w = r.get(key) or {}
                minutes, reset, used = (w.get(k) for k in ("window_minutes", "resets_at", "used_percent"))
                if not minutes or not reset or reset <= now or used is None:
                    samples.pop(key, None)
                    continue
                prev = samples.get(key)
                if not prev or prev[:2] != (minutes, reset) or used < prev[-1] or tokens < prev[-2]:
                    samples[key] = minutes, reset, tokens, used, tokens, used
                else:
                    samples[key] = *prev[:4], tokens, used
    rates = []
    for minutes, reset, t0, p0, t1, p1 in samples.values():
        label = {300: "5h", 10080: "weekly"}.get(minutes, f"{minutes}min")
        rates.append(dict(window=label, sample_tokens=t1-t0, sample_percent=p1-p0,
                          remaining=max(0, 100-p1), reset=reset))
    return f"Codex {plan or '?'}", "/".join(str(v) for v in model or () if v), rates


def current_session():
    thread = os.environ.get("CODEX_THREAD_ID", "")
    if not re.fullmatch(r"[a-f0-9-]{32,40}", thread):
        return None
    root = Path(os.environ.get("CODEX_HOME", "~/.codex")).expanduser() / "sessions"
    return next(root.glob(f"*/*/*/rollout-*-{thread}.jsonl"), None)


def forecast(ly, task, dates, chapters, redo):
    vs, problems = inventory(ly, dates)
    check = coverage(ly, dates)
    pending = set(check["missing_notes"]) | {x["key"] for x in check["needs_patch"]}
    if not vs or any(x.startswith(("重复课次", "字幕已变更")) for x in problems):
        raise ValueError("请先同步并 preprocess。 " + "；".join(problems[:3]))
    work = vs if redo else [v for v in vs if period_key(v) in pending]
    if task in ("summary", "chapter", "quick"):
        work = []
    if any(not v.get("paraMeta") or "candidates" not in v for v in vs):
        raise ValueError("索引缺少段落或候选，先运行 preprocess")
    def size(v):
        return sum(p["chars"] for p in v["paraMeta"])
    total = sum(map(size, vs))
    chars = sum(map(size, work))
    n = len(work)
    candidates = sum(len(v["candidates"]) for v in vs)
    boards = load_json(ly.frames_dir / "boards_manifest.json", {}) or {}
    extras = load_json(ly.frames_dir / "extra_slides_manifest.json", {}) or {}
    images = sum(sum(b.get("period")==v["period"] for b in boards.get(v["date"], []))
                 +len(extras.get(period_key(v), [])) for v in work)
    # Planning ranges for new context (incl. prompts, selective slides) and generated work.
    stages = {}
    if n:
        stages["extract"] = [int(chars*.75) + n*900 + images*300,
                             int(chars*1.55) + n*3000 + images*2000,
                             n*900, n*4000]
    if task == "quick":
        snippets = sum(len(c["snippet"]) for v in vs for c in v["candidates"])
        stages["quick"] = [int(snippets*.5)+600, int(snippets*1.8)+3000, 600, 4500]
    if task in ("exam", "summary", "full"):
        stages["summary"] = [len(vs)*300+candidates*45, len(vs)*1100+candidates*150+4000,
                             1500, 6500]
    if task in ("chapter", "full"):
        count = chapters or (1 if task == "chapter" else max(1, math.ceil(len(vs)/6)))
        stages["chapter"] = [count*5000, count*24000, count*3500, count*16000]
    return dict(periods=len(vs), inventory_issues=problems, pending=n, chars=chars, total_chars=total, images=images,
                candidates=candidates, stages=stages)


def project(lo, hi, sample):
    tokens = sample["sample_tokens"]
    pct = sample["sample_percent"]
    if tokens < 1000 or pct < 2:
        return dict(sample, estimate=None)
    # One percentage point of uncertainty from rounded start/end readings.
    estimate = [round(lo*(pct-1)/tokens, 2), round(hi*(pct+1)/tokens, 2)]
    return dict(sample, estimate=estimate, may_exceed=estimate[1] > sample.get("remaining", 100))


def main():
    ap = argparse.ArgumentParser(description="估算新增 Token 与额度占比。只读本地信息，非官方计费。")
    ap.add_argument("--course-dir")
    ap.add_argument("--task", choices=["extract", "quick", "exam", "summary", "chapter", "full"], default="full")
    ap.add_argument("--dates", nargs="+")
    ap.add_argument("--chapters", type=int, help="本次拟新写或重写的章节数")
    ap.add_argument("--redo", action="store_true", help="计入所有指定课次，含已通过的底稿")
    ap.add_argument("--tokens", type=int, help="直接换算预计新增 Token，跳过课程分析")
    ap.add_argument("--codex-session", action="store_true", help="仅从当前线程本地用量事件校准")
    ap.add_argument("--plan", help="例如 gemini-pro 或 codex-plus")
    ap.add_argument("--model", help="模型和推理档位")
    ap.add_argument("--window", help="例如 5h、weekly、baseline")
    ap.add_argument("--sample-tokens", type=int)
    ap.add_argument("--sample-percent", type=float, help="同窗口同模型样板任务消耗的百分点")
    ap.add_argument("--remaining", type=float, help="当前剩余额度百分比")
    ap.add_argument("--remember", action="store_true", help="保存当前课程本地校准样本")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    ly = CourseLayout(a.course_dir) if a.course_dir else None
    if a.chapters is not None and a.chapters < 1:
        ap.error("章节数须为正")
    if a.tokens is not None:
        if a.tokens < 1:
            ap.error("Token 数须为正")
        data = dict(stages={})
        lo = hi = a.tokens
    elif ly:
        try:
            data = forecast(ly, a.task, a.dates, a.chapters, a.redo)
        except ValueError as err:
            ap.error(str(err))
        lo = sum(i + o for i, _, o, _ in data["stages"].values())
        hi = sum(i + o for _, i, _, o in data["stages"].values())
    else:
        ap.error("需要 --course-dir 或 --tokens")
    rates = []
    plan, model = a.plan, a.model
    manual = any(v is not None for v in (a.sample_tokens, a.sample_percent, a.remaining, a.window, a.plan, a.model))
    if a.codex_session:
        if manual or a.remember:
            ap.error("自动与手动校准请分开使用")
        path = current_session()
        if path:
            plan, model, rates = codex_rates(path, time.time())
    elif manual or a.remember:
        if not (plan and model and a.window):
            ap.error("手动校准需指定 --plan --model --window")
        key = json.dumps([plan, model, a.window])
        fp = ly.cache / "quota_samples.json" if ly else None
        saved = load_json(fp, {}) if fp else {}
        sample = saved.get(key, {})
        if time.time() - sample.get("at", 0) > 30*86400:
            sample = {}
        if a.sample_tokens is not None or a.sample_percent is not None or a.remember:
            if not a.sample_tokens or a.sample_tokens < 1000 or not a.sample_percent or not 2 <= a.sample_percent <= 100:
                ap.error("同时提供样板 Token ≥1000 和消耗百分点 2–100")
            sample = dict(window=a.window, sample_tokens=a.sample_tokens, sample_percent=a.sample_percent, at=int(time.time()))
            if a.remember:
                if not fp:
                    ap.error("保存需指定 --course-dir")
                saved[key] = sample
                save_json_atomic(fp, saved)
        if sample:
            if a.remaining is not None:
                if not 0 <= a.remaining <= 100:
                    ap.error("剩余百分比范围 0–100")
                sample["remaining"] = a.remaining
            rates.append(sample)
    data.update(tokens=[lo,hi], plan=plan, model=model, quota=[project(lo,hi,s) for s in rates])
    if a.json:
        print(json.dumps(data, ensure_ascii=False))
        return
    if data.get("inventory_issues"):
        print("仅计已索引课次，资料有缺口：" + "；".join(data["inventory_issues"][:3]))
    for stage, (i,j,o,p) in data["stages"].items():
        print(f"{stage}  输入约 {i:,}–{j:,}，输出约 {o:,}–{p:,}")
    print(f"预计新增 Token {lo:,}–{hi:,}（粗估，含输入输出，未计缓存重读，重推理和大量图片可能超出）")
    for q in data["quota"]:
        desc = f"{plan} {model} · {q['window']}"
        if "remaining" in q:
            desc += f" · 当前约剩 {q['remaining']:g}%"
        if q["estimate"]:
            l, h = q["estimate"]
            desc += f" · 预计占整窗 {l:g}%–{h:g}%（样板 {q['sample_tokens']:,} Token / {q['sample_percent']:g} 个百分点）"
            if q["may_exceed"]:
                desc += "，建议分批"
        else:
            desc += " · 样本不足"
        print(desc)
    if not any(q["estimate"] for q in data["quota"]):
        print("额度待校准。可提供同模型样板 --plan --model --window --sample-tokens --sample-percent")
    else:
        print("按同模型同强度线性外推，非官方额度。并行任务、缓存、推理及模型切换会影响结果。")


if __name__ == "__main__":
    main()
