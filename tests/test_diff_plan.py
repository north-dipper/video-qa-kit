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
