import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/sjtu-course-review/scripts"))
from _common import CourseLayout, load_json, save_json_atomic
from _review import coverage, parse_sections
from estimate import codex_rates, project
from preprocess_course import process_transcripts, TIGHT_EXAM_RE


class Review(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ly = CourseLayout(self.temp.name)
        self.ly.ensure_dirs()
        self.add("2026-09-01", 1, "不考虑摩擦，先分解。这道题一定考。")
        self.add("2026-12-09", 2, "框图互化可能考。")
        self.preprocess()

    def add(self, date, vid, text):
        (self.ly.raw_transcripts / f"{date}-{vid}.txt").write_text(
            f"示例 第 1 节\n录像 ID：{vid}\n[00:00:01–00:00:06] {text}\n")

    def preprocess(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.weeks = process_transcripts(self.ly, {})

    def cli(self, *args, ok=True):
        res = subprocess.run([sys.executable, str(ROOT / "bin/sjtu-review"), *args,
                              "--course-dir", self.temp.name],
                             text=True, capture_output=True)
        self.assertEqual(res.returncode == 0, ok, res.stderr + res.stdout)
        return res.stdout

    def note(self, date, row):
        digest = self.weeks[date][0]["digest"]
        path = self.ly.period_notes_dir / f"{date}_p01_lossless.md"
        path.write_text(f"""# 测试 {digest}
> 素材 §01–§04
## 1. 授课脉络
- [§01 00:01] 说明框图的画法 [P01–P03]
## 2. 口头补充
- [直觉] [§01 00:01] 先找积分器
## 3. 例题
本节无例题
## 4. 板书
本节无板书
## 5. 考试
| 编号 | 章节 | 主题 | 分类 | 优先级 | 引文 | 结论 |
|---|---|---|---|---|---|---|
{row}
## 6. 助教
本节无助教
## 7. 勘误
本节无勘误
""")
        return path

    def complete(self):
        self.note("2026-09-01", "| C01 | Ch01 | 分解 | 必考 | 高 | 这道题一定考 | 分解必考 |")
        return self.note("2026-12-09", "| C01 | Ch01 | 框图 | 可能考 | 高 | 框图互化可能考 | 双向练习 |")

    def test_candidate_and_short_paragraph(self):
        self.assertFalse(TIGHT_EXAM_RE.search("这里先不考虑"))
        for text in ["这道题一定考", "会考察", "不要求大家掌握", "怎么考", "这部分不用背"]:
            self.assertTrue(TIGHT_EXAM_RE.search(text), text)
        self.assertEqual(coverage(self.ly)["candidates"], 2)
        self.assertFalse(self.weeks["2026-12-09"][0]["paraMeta"][0]["noise"])

    def test_empty_timeline(self):
        p = self.complete()
        p.write_text(p.read_text().replace("- [§01 00:01] 说明框图的画法 [P01–P03]", "本节无"))
        self.assertIn("时间线缺失", str(coverage(self.ly)))
        self.cli("audit", "check-coverage", ok=False)
        self.cli("audit", "slice-summary", ok=False)

    def test_invalid_evidence(self):
        for typ, quote in [("必考", "可能考"), ("可能考", "老师没说过"), ("不考", "框图")]:
            self.note("2026-12-09", f"| C01 | Ch01 | 框图 | {typ} | 高 | {quote} | 练习 |")
            self.assertEqual(coverage(self.ly)["reviewed"], 0)
        self.note("2026-12-09", "本节无候选")
        self.assertIn("未核候选", str(coverage(self.ly)))

    def test_incremental(self):
        self.complete()
        self.assertTrue(coverage(self.ly)["ok"])
        self.add("2026-12-16", 3, "不考。")
        self.assertFalse(coverage(self.ly)["ok"])
        self.assertTrue(coverage(self.ly, ["2026-09-01"])["ok"])
        self.preprocess()
        self.assertEqual(coverage(self.ly)["missing_notes"], ["2026-12-16_p01"])
        self.add("2026-09-01", 1, "请注意，内容变了。")
        self.assertIn("字幕已变更", str(coverage(self.ly)))
        self.preprocess()
        self.assertIn("摘要值", str(coverage(self.ly)))

    def test_legacy(self):
        s, warnings = parse_sections("## 总览：时间线\n正文\n## 三、黑板\n图\n## 第四部分：考试\n题\n## 未知标题\n?")
        self.assertEqual(set(s), {1,4,5})
        self.assertEqual(warnings, ["未知标题"])

    def test_end_to_end(self):
        p = self.complete()
        self.cli("audit", "check-coverage")
        self.assertEqual(json.loads(self.cli("audit", "build-period-bundle", "--pending")), [])
        self.cli("audit", "slice-summary")
        self.assertIn("框图互化", self.cli("query", "--scope", "index", "-q", "框图"))
        self.cli("audit", "slice-chapter", "--chapter", "Ch01", "--periods", "2026-09-01_p01")
        cl = self.ly.slices_dir / "Ch01_checklist.md"
        self.assertIn("框图互化可能考", cl.read_text())
        cmd = ("audit", "check-chapter", "--chapter", "Ch01")
        self.cli(*cmd, ok=False)
        cl.write_text(cl.read_text().replace("- [ ]", "- [x]"))
        self.cli(*cmd)
        p.write_text(p.read_text().replace("双向练习", "双向互化练习"))
        self.cli(*cmd, ok=False)
        self.cli("audit", "refresh-dashboard")
        self.assertIn("已核 `2/2`", self.ly.dashboard.read_text())

    def test_estimate(self):
        args = ("estimate","--json","--plan","gemini-pro","--model","flash","--window","5h","--tokens","10000")
        r = json.loads(self.cli(*args, "--sample-tokens","20000","--sample-percent","20","--remember","--remaining","5"))
        self.assertEqual(r["quota"][0]["estimate"], [9.5,10.5])
        self.assertTrue(r["quota"][0]["may_exceed"])
        self.assertNotIn("remaining", json.loads(self.cli(*args))["quota"][0])
        self.assertEqual(json.loads(self.cli(*args,"--model","other"))["quota"], [])
        self.assertEqual(json.loads(self.cli("estimate","--task","extract","--json"))["pending"], 2)
        self.complete()
        self.assertEqual(json.loads(self.cli("estimate","--task","extract","--json"))["tokens"], [0,0])

    def test_quota_reset(self):
        fp = self.ly.root / "sample.jsonl"
        def event(tokens, pct, reset):
            return json.dumps(dict(type="event_msg", payload=dict(type="token_count",
                info=dict(total_token_usage=dict(total_tokens=tokens,cached_input_tokens=10)),
                rate_limits=dict(limit_id="codex",plan_type="plus",primary=dict(
                    window_minutes=300,resets_at=reset,used_percent=pct)))))
        fp.write_text("\n".join([event(1000,50,20),event(2000,3,60),event(12000,8,60)]))
        sample = codex_rates(fp, 10)[2][0]
        self.assertEqual(sample["sample_percent"],5)
        self.assertEqual(project(2000,2000,sample)["estimate"],[0.8,1.2])
        self.assertEqual(codex_rates(fp, 60)[2],[])

    def test_saved_batch_reads_only_target_page(self):
        save_json_atomic(self.ly.ppt_sheets_dir / "pdf_index.json", [{"name":"lecture.pdf","tag":"L"}])
        (self.ly.canvas_text / "lecture.txt").write_text("--- [P01] ---\nA\n--- [P02] ---\nB\n--- [P03] ---\nC")
        save_json_atomic(self.ly.alignment_dir / "period_ppt_timeline.json",
                         {"2026-09-01_p01":{"ppt_ranges":[dict(tag="L",p_start=2,p_end=2)]}})
        self.cli("audit","build-period-bundle","--save","--pending","--dates","2026-09-01")
        self.assertEqual(load_json(self.ly.slices_dir / "batch.json"), ["2026-09-01_p01_input.json"])
        self.assertEqual((self.ly.slices_dir / "2026-09-01_p01_slides.txt").read_text(),"L --- [P02] ---\nB")

    def test_explicit_exclusion_and_low_probability(self):
        self.add("2026-12-09", 2, "一般不考。")
        self.preprocess()
        self.note("2026-12-09","| C01 | Ch01 | 公式 | 不考 | 低 | 不考 | 不考公式 |")
        self.assertIn("强结论", str(coverage(self.ly)))
        self.note("2026-12-09","| C01 | Ch01 | 公式 | 低概率 | 低 | 一般不考 | 了解公式 |")
        self.assertTrue(coverage(self.ly, ["2026-12-09"])["ok"])
        self.add("2026-12-09", 2, "今天跳过这一页。")
        self.preprocess()
        self.note("2026-12-09","| C01 | - | 进度 | 排除 | - | 今天跳过 | 仅教学进度 |")
        self.assertTrue(coverage(self.ly, ["2026-12-09"])["ok"])

    def test_partial_inventory_and_missing_transcript(self):
        save_json_atomic(self.ly.canvas_meta / "classroom_videos.json", [dict(id=3,start="2026-12-10")])
        self.assertIn("缺录像字幕",str(coverage(self.ly)))
        self.assertEqual(len(json.loads(self.cli("audit","build-period-bundle","--pending"))),2)
        (self.ly.raw_transcripts / "2026-09-01-1.txt").write_text("示例 第 1 节\n录像 ID：1\n")
        self.preprocess()
        self.assertEqual(len(json.loads(self.cli("audit","build-period-bundle","--pending"))),1)
