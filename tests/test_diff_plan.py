"""Version checks use real generated media. No film assets or API calls."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from vqa.media import FFmpeg


class ReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        ff = FFmpeg(os.getenv("FFMPEG", "ffmpeg"))
        for name, fps, seconds, effect in [
            ("base", 24, 3, ""),
            ("slower", 12, 2, ""),
            ("flash", 24, 3, ",drawbox=color=white:t=fill:enable='eq(n,14)'"),
            ("detail", 24, 3, ",drawbox=x=8:y=8:w=12:h=12:color=white:t=fill:enable='eq(n,30)'"),
        ]:
            path = cls.root / (name + ".mp4")
            ff.run("-f", "lavfi", "-i", f"color=gray:s=320x180:r={fps}:d={seconds}{effect}",
                   "-c:v", "libx264", "-crf", 10, path)
            setattr(cls, name, path)

    def cli(self, *args, ok=True):
        p = subprocess.run([sys.executable, "-m", "vqa", *map(str, args)],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0 if ok else 1, p.stderr)
        return p

    def test_reject_type_typo_before_comparison(self):
        path = self.root / "typo.json"
        path.write_text('[{"type":"black_frame","frame":11}]')
        out = self.root/"typo"
        err = self.cli("diff", self.flash, self.base, "--issues", path, "--out", out, ok=False)
        self.assertIn("Issue 1", err.stderr)
        self.assertIn("Did you mean black_frames?", err.stderr)
        self.assertIn("flash_frame", err.stderr)
        self.assertFalse(list(out.iterdir()))
        path.write_text('[{"type":"visual","segment":[1,2],"frame":0}]')
        err = self.cli("diff", self.flash, self.base, "--issues", path, "--out", out, ok=False)
        self.assertIn("Frame outside", err.stderr)

    def test_revision_receipts_cannot_close_unrelated_or_unseen_rows(self):
        folder = self.root/"decisions"
        data = self.compare(self.flash, self.detail, [
            {"type": "text_cut", "frame": 30}, {"type": "flash_frame", "frame": 14}], "decisions")
        row, flash = data["findings"]
        file, other = row["evidence"][0], flash["evidence"][0]
        self.assertEqual(row["status"], "unconfirmed")
        args = ("--source", "ai:test", "--issue", "issue:1", "--verdict", "fixed",
                "--reason", "Restored lettering. [link](https://example.org/)")
        self.assertIn(file, self.cli("record", folder, *args, "--evidence", file, ok=False).stderr)
        self.cli("record", folder, *args, "--seen", other, "--evidence", other, ok=False)
        self.cli("record", folder, *args, "--seen", "../x.png", "--evidence", "../x.png", ok=False)
        self.assertFalse((folder/"review.json").exists())
        self.cli("record", folder, *args, "--seen", file, "--evidence", file)
        self.cli("queue", folder, "--out", folder/"batch", "--limit", 1)
        batch = json.loads((folder/"batch/queue.json").read_bytes())
        self.assertEqual(batch["viewed"], 1)
        self.assertEqual(batch["left"], 19)
        self.assertNotIn(file, [x["path"] for x in batch["next"]])
        original = (folder/"review.json").read_bytes()
        self.cli("record", folder, *args, "--evidence", file, ok=False)
        self.assertEqual(original, (folder/"review.json").read_bytes())
        self.cli("report", folder)
        out = folder/"final"
        final = json.loads((out/"diff.json").read_bytes())["findings"][0]
        self.assertEqual((final["status"], final["source"]), ("fixed", "ai:test"))
        self.assertEqual(final["automatic"]["status"], "unconfirmed")
        self.assertEqual(json.loads((folder/"diff.json").read_bytes()), data)
        self.assertIn("Restored lettering", (out/"brief.txt").read_text(encoding="utf-8"))
        self.assertNotIn("[link](", (out/"report.md").read_text(encoding="utf-8"))
        self.assertEqual((out/file).read_bytes(), (folder/file).read_bytes())
        self.cli("report", folder, "--lang", "en", "--out", folder/"translated")
        self.assertNotRegex((folder/"translated/diff.json").read_text(encoding="utf-8"), r"[\u4e00-\u9fff]")
        self.assertEqual(json.loads((out/"issues.json").read_bytes())["issues"], [])
        self.cli("report", folder, "--out", folder/"gate", "--require-ready", ok=False)
        (folder/file).write_bytes(b"replaced")
        self.cli("report", folder, "--out", folder/"changed", ok=False)
        self.assertFalse(list((folder/"changed").iterdir()))

    def test_three_edits_remove_fixed_and_carry_new_black_run(self):
        ff = FFmpeg(os.getenv("FFMPEG", "ffmpeg"))
        movies = []
        for i, effect in enumerate([",drawbox=color=white:t=fill:enable='eq(n,24)'",
                                    ",drawbox=color=black:t=fill:enable='between(n,43,48)'", ""]):
            dest = self.root / f"edit{i}.mp4"
            ff.run("-f", "lavfi", "-i", f"nullsrc=s=160x90:d=3:r=24,geq=lum='60+N':cb=128:cr=128{effect}",
                   "-c:v", "libx264", "-threads", 1, "-g", 1, "-crf", 10, dest)
            movies.append(dest)
        v1, v2, v3 = movies
        a, b = self.root/"first-diff", self.root/"next-diff"
        self.cli("review", v1, "--out", self.root/"source")
        initial = json.loads((self.root/"source/plan.json").read_bytes())
        self.assertEqual(initial["overview"], [0, 25, 48])
        self.cli("focus", v1, "--work", self.root/"source")
        self.cli("diff", v1, v2, "--issues", self.root/"source/report.json", "--out", a)
        comparison = json.loads((a/"diff.json").read_bytes())
        self.assertEqual(comparison["findings"][0]["status"], "fixed")
        fresh, = comparison["new_findings"]
        self.assertEqual(fresh["status"], "pending")
        self.assertLessEqual(fresh["mean_luma_range"][1], 16)
        next_list = json.loads((a/"issues.json").read_bytes())
        self.assertEqual(next_list["sha256"], comparison["new"]["sha256"])
        event, = next_list["issues"]
        self.assertEqual((event["type"], event["frames"]), ("black_frames", list(range(43, 49))))
        self.cli("diff", v1, v3, "--issues", a/"issues.json", "--out", self.root/"stale", ok=False)
        self.cli("diff", v2, v3, "--issues", a/"diff.json", "--out", self.root/"wrong-file", ok=False)
        self.cli("diff", v2, v3, "--issues", a/"issues.json", "--out", b, "--max-images", 5)
        self.assertEqual(json.loads((b/"issues.json").read_bytes())["issues"], [])
        self.assertEqual(json.loads((b/"diff.json").read_bytes())["findings"][0]["status"], "fixed")
        summary = (b/"brief.txt").read_text(encoding="utf-8")
        self.assertIn("黑场", summary)
        self.assertIn("已修复闪白", summary)
        self.assertIn("共对照 3 版", summary)
        self.assertEqual(summary.count("闪白"), 1)
        self.assertEqual(json.loads((b/"issues.json").read_bytes())["history"][0]["added"], ["black_frames"])
        self.assertNotIn("淡入淡出", summary)
        # Six pairs would exceed the five-image allowance. Verify the same
        # measurement from a single indexed sheet of the corrected cut.
        self.assertEqual(len(json.loads((b/"diff.json").read_bytes())["findings"][0]["points"]), 6)
        extra = "extra/recheck/sheet-001.png"
        self.cli("frames", v3, "--frames", "42-49", "--sheet", 4, "--no-stills", "--out", b/"extra/recheck")
        batch = json.loads(self.cli("queue", b, "--limit", 1).stdout)
        self.assertEqual(batch["next"], [dict(path=extra, reason="extra")])
        self.cli("record", b, "--source", "ai:test", "--seen", extra, "--issue", "issue:1",
                 "--verdict", "fixed", "--evidence", extra, "--reason", "All six frames have returned.")
        after = json.loads(self.cli("queue", b).stdout)
        self.assertEqual((after["viewed"], after["left"]), (1, 4))
        self.assertFalse(after["next"])
        self.cli("report", b)
        reviewed = json.loads((b/"final/diff.json").read_bytes())
        self.assertEqual(reviewed["findings"][0]["review_evidence"], [extra])
        self.assertEqual(reviewed["reviewer"]["seen"], [extra])
        self.assertIn(extra, (b/"final/report.md").read_text(encoding="utf-8"))
        self.assertEqual((b/"final"/extra).read_bytes(), (b/extra).read_bytes())
        self.assertIn("All six frames", (b/"final/brief.txt").read_text(encoding="utf-8"))
        index = b/"extra/recheck/index.json"
        prior = index.read_bytes()
        index.write_bytes(prior+b" ")
        self.cli("report", b, "--out", b/"changed-index", ok=False)
        index.write_bytes(prior)
        (b/extra).write_bytes(b"wrong")
        self.cli("report", b, "--out", b/"changed-sheet", ok=False)
        self.cli("report", a)
        stale = (a/"final/issues.json").read_bytes()
        proof = fresh["evidence"]
        args = ("--source", "human", "--issue", "new:1", "--reason", "Intentional blackout")
        self.cli("record", a, *args, "--verdict", "fixed", "--seen", *proof, "--evidence", *proof, ok=False)
        self.cli("record", a, *args, "--verdict", "dismissed", "--seen", *proof, "--evidence", *proof)
        run = self.cli("report", a)
        self.assertIn("final-2", run.stdout)
        self.assertEqual((a/"final/issues.json").read_bytes(), stale)
        self.assertEqual(json.loads((a/"final-2/issues.json").read_bytes())["issues"], [])
        self.cli("report", a, "--out", a/"final", ok=False)
        # Directory input consults the receipts, even with competing snapshots.
        self.cli("diff", v2, v3, "--issues", a, "--out", self.root/"live")
        self.assertFalse(json.loads((self.root/"live/diff.json").read_bytes())["findings"])

    def test_extra_sheets_bind_cut_region_time_and_seen_receipts(self):
        w = self.root/"supplement"
        self.compare(self.flash, self.detail, [{"type":"visual", "frame":30}], w.name)
        args = ["--source", "human", "--issue", "issue:1", "--verdict", "present",
                "--reason", "Check the new cut against the old cut"]
        def sheet(name, video, ns, *options):
            self.cli("frames", video, "--frames", ns, "--sheet", 3, "--no-stills",
                     "--out", w/"extra"/name, *options)
            return "extra/"+name+"/sheet-001.png"
        old = sheet("old", self.flash, "29-31")
        new = sheet("new", self.detail, "29-31")
        for invalid in (sheet("wrong", self.base, "29-31"), sheet("short", self.detail, "27-29"),
                        sheet("crop", self.detail, "29-31", "--crop", "0,0,60,60")):
            self.cli("record", w, *args, "--seen", old, invalid, "--evidence", old, invalid, ok=False)
        self.cli("record", w, *args, "--seen", new, "--evidence", new, ok=False)
        self.cli("record", w, *args, "--seen", old, "--evidence", old, new, ok=False)
        self.assertFalse((w/"review.json").exists())
        self.cli("record", w, *args, "--seen", old, new, "--evidence", old, new)
        self.cli("report", w)
        reviewed = json.loads((w/"final/diff.json").read_bytes())
        self.assertEqual(reviewed["findings"][0]["status"], "present")
        self.assertEqual(reviewed["findings"][0]["automatic"]["status"], "unconfirmed")
        handoff = json.loads((w/"final/issues.json").read_bytes())
        self.assertIn("detail.mp4", handoff["issues"][0]["reason"])
        self.assertIn("flash.mp4", handoff["issues"][0]["reason"])
        self.assertEqual(reviewed["findings"][0]["verdict"], args[-1])

    def compare(self, old, new, issues, name):
        out = self.root / name
        path = self.root / (name + ".json")
        path.write_text(json.dumps(issues))
        self.cli("diff", old, new, "--issues", path, "--out", out)
        data = json.loads((out / "diff.json").read_text())
        for item in data["findings"] + data["changes"]:
            for image in item["evidence"]:
                self.assertTrue((out / image).is_file())
        return data

    def test_measured_repairs_and_no_automatic_semantic_clearance(self):
        issues = [{"type": "flash_frame", "frame": 14}, {"type": "anatomy", "time": 14/24}]
        d = self.compare(self.flash, self.base, issues, "fixed")
        self.assertEqual([f["status"] for f in d["findings"]], ["fixed", "unconfirmed"])
        self.assertEqual(d["changes"][0]["frames"], [14, 14])
        d = self.compare(self.flash, self.flash, issues, "unchanged")
        self.assertEqual(d["findings"][0]["status"], "present")
        self.assertEqual(d["changes"], [])
        self.assertEqual(d["audio"]["state"], "absent")
        self.assertIn("内容完全相同", (self.root/"unchanged/brief.txt").read_text(encoding="utf-8"))

    def test_linked_content_needs_review_and_keeps_original_source(self):
        items = [dict(type="flash_frame", frame=14, source="human", linked_visual=True,
                      reason="Also check the cut after this flash")]
        d = self.compare(self.flash,self.base,items,"linked")
        self.assertEqual(d["findings"][0]["status"], "unconfirmed")
        self.assertEqual(d["findings"][0]["reported_by"], "human")
        folder = self.root/"linked"
        self.assertIn("审片人此前登记", (folder/"brief.txt").read_text(encoding="utf-8"))
        handoff = json.loads((folder/"issues.json").read_bytes())
        self.assertEqual(handoff["issues"][0]["source"], "human")
        self.assertTrue(handoff["issues"][0]["linked_visual"])
        handoff["history"][0]["sha256"] = "0"*64
        invalid = self.root/"broken-chain.json"
        invalid.write_text(json.dumps(handoff))
        self.assertIn("history",self.cli("diff", self.base,self.detail,"--issues",invalid,
                                        "--out",self.root/"broken",ok=False).stderr)

    def test_small_local_edit_between_discrete_issue_frames(self):
        d = self.compare(self.base, self.detail, [{"frames": [10, 50]}], "sparse")
        self.assertEqual(d["findings"][0]["max_block_delta"], 0)
        self.assertEqual(len(d["changes"]), 1)
        c = d["changes"][0]
        self.assertEqual(c["frames"], [30, 30])
        self.assertTrue(c["outside_issues"])
        picks = json.loads((self.root / "sparse/queue.json").read_bytes())
        self.assertTrue(any(p["reason"] == "outside" for p in picks["next"]))
        self.assertEqual(len({p["path"] for p in picks["next"]}), len(picks["next"]))
        self.assertEqual(c["points"][0]["block"][:2], [8, 8])
        self.assertIn("左上方", (self.root / "sparse/report.md").read_text())

    def test_different_frame_rates_and_trimmed_tail(self):
        d = self.compare(self.base, self.slower, [{"time": 1}, {"frame": 60}], "retimed")
        self.assertEqual(d["common_segment"], [0, 2])
        self.assertEqual(d["changes"], [])
        point = d["findings"][0]["points"][0]
        self.assertEqual((point["old_frame"], point["new_frame"]), (24, 12))
        self.assertEqual(d["findings"][1]["points"], [])
        self.assertEqual(d["findings"][1]["status"], "unconfirmed")
        handoff = json.loads((self.root/"retimed/issues.json").read_bytes())
        self.assertEqual(len(handoff["unmapped"]), 1)
        self.assertNotIn("frames", handoff["issues"][0])

    def test_plan_budget_context_and_round_trip(self):
        timeline = self.root / "events.json"
        timeline.write_text(json.dumps([dict(name="turn", start=.1, end=1.7,
                                            events=[dict(kind="switch", t=1.231)])]))
        plan = self.root / "plan.json"
        self.cli("plan", self.detail, "--timeline", timeline, "--budget", 9, "--out", plan)
        data = json.loads(plan.read_text())
        self.assertEqual(data["allocation"], "balanced")
        legacy = self.root / "legacy.json"
        self.cli("plan", self.detail, "--timeline", timeline, "--budget", 9,
                 "--allocation", "legacy", "--out", legacy)
        old = json.loads(legacy.read_text())
        self.assertEqual(old["allocation"], "legacy")
        self.assertEqual(old["overview"], data["overview"])
        ns = [f["frame"] for f in data["frames"]]
        self.assertEqual(len(ns), 9)
        self.assertEqual(ns, sorted(set(ns)))
        self.assertTrue(all(f["reasons"] for f in data["frames"]))
        self.assertTrue({0, 24, 48, 29, 30, 31} <= set(ns))
        out = self.root / "stills"
        self.cli("frames", self.detail, "--frames", data["frames_arg"], "--out", out)
        self.assertEqual([f["frame"] for f in json.loads((out/"index.json").read_text())["frames"]], ns)
        for part in ("overview", "detail"):
            folder = self.root / part
            self.cli("frames", self.detail, "--plan", plan, "--part", part,
                     "--sheet", 3, "--no-stills", "--out", folder)
            seen = json.loads((folder / "index.json").read_text())
            expected = [n for n in ns if (n in data["overview"]) == (part == "overview")]
            self.assertEqual([x["frame"] for x in seen["frames"]], expected)
        self.cli("frames", self.base, "--plan", plan, "--out", self.root / "wrong", ok=False)
        self.cli("plan", self.base, "--budget", 1, "--out", plan, ok=False)
        self.assertEqual(data, json.loads(plan.read_text()))

    def test_reject_stale_issue_report_and_invalid_timeline(self):
        request = self.root / "bad.json"
        request.write_text(json.dumps({"sha256": "oldfile", "findings": [{"frame": 1}]}))
        self.cli("diff", self.base, self.detail, "--issues", request, "--out", self.root/"bad", ok=False)
        request.write_text('[{"name":"past end","start":0,"end":3.5}]')
        self.cli("plan", self.base, "--timeline", request, "--out", self.root/"no.json", ok=False)
        self.assertFalse((self.root/"no.json").exists())

    def test_tiny_and_oversized_budgets(self):
        for budget, count in ((1, 1), (100, 24)):
            out = self.root / f"budget-{budget}.json"
            self.cli("plan", self.slower, "--budget", budget, "--out", out)
            plan = json.loads(out.read_text())
            self.assertEqual(len(set(x["frame"] for x in plan["frames"])), count)
