"""Independent fixtures for local motion cues and their viewing receipts."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

import numpy as np

from vqa import local, plan
from vqa.media import FFmpeg


def scan(length, paint):
    detector = local.Changes()
    timeline = SimpleNamespace(width=1600, height=900, times=np.arange(length)/24)
    for n in range(length):
        frame = np.full((90,160), 50, dtype=np.float32)
        paint(frame, n)
        detector.add(frame)
    return detector.select(timeline)


class Transitions(unittest.TestCase):
    def test_small_persistent_change_in_a_quiet_corner(self):
        def patch(frame, n):
            if n >= 8:
                frame[-5:, -5:] = 105
        item, = scan(24, patch)
        self.assertEqual(item["frames"], [7, 8, 9])
        self.assertEqual(item["kind"], "step")
        x, y, w, h = item["crop"]
        self.assertEqual((x+w, y+h), (1600, 900))

    def test_transient_and_step_use_separate_windows(self):
        def patch(frame, n):
            if n == 10:
                frame[10:23,20:33] = 200
            if n >= 38:
                frame[60:78,75:93] = 140
        items = scan(50, patch)
        self.assertEqual([(i["kind"],i["frame"]) for i in items], [("transient",10), ("step",38)])

    def test_whole_scene_cut_and_steady_movement_are_not_local_spikes(self):
        def cut(frame, n):
            if n >= 8:
                frame[:] = 152

        def motion(frame, n):
            frame[20:50, n:n+23] = 140
        self.assertEqual(scan(40, cut), [])
        self.assertEqual(scan(40, motion), [])
        self.assertEqual(scan(40, lambda a,n: a.fill(n+70)), [])

    def test_pins_respect_budget_and_overview(self):
        t = SimpleNamespace(times=np.arange(240)/24, end=10, count=240)
        signals = [dict(id="spot:1", frames=[100,101,102]), dict(id="spot:2", frames=[148,149,150])]
        for k in range(1, 50):
            first, rows = plan.sample(t, k, [(7.5,"end","test")], [], [], signals=signals)
            actual = {r["frame"] for r in rows}
            self.assertEqual(first, plan.sample(t, k, [], [], [])[0])
            self.assertEqual(len(actual), k)
            if k == 24:
                self.assertTrue({100,101,102,148,149,150,179,180,181} <= actual)

    def test_real_exports_and_cropped_receipts(self):
        def run(*args, code=0):
            res = subprocess.run([sys.executable, "-B", "-m", "vqa", *map(str,args)],
                                 capture_output=True, text=True, timeout=40)
            self.assertEqual(res.returncode, code, res.stderr)
            return res
        with tempfile.TemporaryDirectory() as tmp:
            video, work = Path(tmp)/"source.mp4", Path(tmp)/"review"
            ff = FFmpeg(os.getenv("FFMPEG", "ffmpeg"))
            ff.run("-f", "lavfi", "-i", "nullsrc=s=320x180:d=3:r=24,geq=lum='60+N':cb=128:cr=128,"
                   "drawbox=x=242:y=20:w=30:h=32:color=white:t=fill:enable='gte(n,40)'",
                   "-c:v", "libx264", "-threads", 2, video)
            run("review", video, "--out", work, "--budget", 17)
            run("focus", video, "--work", work)
            review = json.loads((work/"review.template.json").read_bytes())
            index = json.loads((work/"second/index.json").read_bytes())
            spot, = index["spots"]
            self.assertEqual(spot["frame"], 40)
            self.assertEqual(spot["frames"], [39, 40, 41])
            self.assertEqual(len(index["frames"])+3, 17)
            self.assertEqual(spot["sheets"][0]["crop"], spot["crop"])
            page = "second/" + spot["sheets"][0]["file"]
            first = "first/sheet-001.png"
            run("record", work, "--source", "human", "--seen", page, "--target", "spot:1",
                "--type", "continuity", "--subject", "corner", "--frames", 40, "--action", "decide",
                "--reason", "new patch", "--evidence", page)
            run("report", work, "--out", work/"recorded")
            entry = json.loads((work/"recorded/report.json").read_bytes())
            self.assertEqual(entry["resolutions"]["spot:1"], "review:1")
            self.assertEqual(entry["findings"][0]["frames"], [40])
            review.update(source="human", seen=[first], checked=["visual_semantics"], approve=True)
            path = work/"review.json"
            path.write_text(json.dumps(review))
            error = run("report", work, code=1)
            self.assertIn("spot:1",error.stderr)
            run("frames", video, "--frames", "39-41", "--crop", "0,96,48,56",
                "--sheet", "3", "--no-stills", "--out", work/"extra/unrelated")
            wrong = "extra/unrelated/sheet-001.png"
            review.update(seen=[first,wrong], approve=False)
            path.write_text(json.dumps(review))
            run("report", work, "--out", work/"other-corner")
            report = json.loads((work/"other-corner/report.json").read_bytes())
            self.assertEqual(report["suspects"][0]["unviewed_neighbors"], [39,40,41])
            review.update(approve=True, dismissed=[dict(target="spot:1", reason="Still", evidence=[wrong])])
            path.write_text(json.dumps(review))
            self.assertIn("affected region", run("report", work, code=1).stderr)
            review.update(seen=[first,page], scope_notes=["Sampled timeline"],
                          dismissed=[dict(target="spot:1", reason="Planned cue in test pattern", evidence=[page])])
            path.write_text(json.dumps(review))
            self.assertIn("full frames", run("report", work, code=1).stderr)
            path.write_text(json.dumps(dict(review,approve=False)))
            run("report", work, "--out", work/"partial")
            result = json.loads((work/"partial/report.json").read_bytes())
            self.assertEqual(result["decision"], "review")
            self.assertEqual(result["coverage"]["full_frames"], 3)
            self.assertEqual(result["coverage"]["planned_full"], 3)
            self.assertEqual(result["coverage"]["crop_only"], 3)
            self.assertEqual(result["coverage"]["viewed_ranges"], [[0,0],[24,24],[39,41],[48,48]])
            review["seen"] += ["second/" + x["file"] for x in index["sheets"]]
            path.write_text(json.dumps(review))
            run("report", work, "--require-ready")
            final = json.loads((work/"final/report.json").read_bytes())
            self.assertEqual(final["decision"], "ready")
            self.assertEqual(final["coverage"]["planned_full"], 17)
            self.assertTrue((work/"final"/page).is_file())
            self.assertIn("Sampled timeline", (work/"final/brief.txt").read_text(encoding="utf-8"))
