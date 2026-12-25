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
        self.cli("record", folder, *args, "--evidence", file, ok=False)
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
        self.assertNotIn("text_cut", (out/"issues.json").read_text(encoding="utf-8"))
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
        self.cli("diff", v2, v3, "--issues", a/"issues.json", "--out", b)
        self.assertEqual(json.loads((b/"issues.json").read_bytes())["issues"], [])
        self.assertEqual(json.loads((b/"diff.json").read_bytes())["findings"][0]["status"], "fixed")
        summary = (b/"brief.txt").read_text(encoding="utf-8")
        self.assertIn("黑场", summary)
        self.assertNotIn("闪白", summary)
        self.assertNotIn("淡入淡出", summary)
        proof = fresh["evidence"]
        args = ("--source", "human", "--issue", "new:1", "--reason", "Intentional blackout")
        self.cli("record", a, *args, "--verdict", "fixed", "--seen", *proof, "--evidence", *proof, ok=False)
        self.cli("record", a, *args, "--verdict", "dismissed", "--seen", *proof, "--evidence", *proof)
        self.cli("report", a)
        self.assertEqual(json.loads((a/"final/issues.json").read_bytes())["issues"], [])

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
