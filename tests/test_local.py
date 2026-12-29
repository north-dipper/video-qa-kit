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

from vqa import local, workspace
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

    def test_pins_preserve_events_and_both_ends(self):
        t = SimpleNamespace(times=np.arange(240)/24, count=240, width=1920, height=1080)
        measured = dict(signals=[dict(frames=[100,101,102]),dict(frames=[148,149,150])],
                        findings=[dict(evidence=[f"frame-{n:08d}.png" for n in [60,61,62]])],
                        cuts=[dict(frame=180)])
        ns = workspace.select_frames(t,measured)
        self.assertEqual(ns, sorted(set(ns)))
        self.assertEqual(len(ns),144)
        self.assertTrue({0,60,61,62,100,101,102,148,149,150,179,180,239} <= set(ns))

    def test_real_exports_and_direct_observation(self):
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
            run("review",video,"--out",work)
            packet = json.loads((work/"report.json").read_bytes())
            signal, = packet["detector"]["signals"]
            self.assertEqual(signal["frames"],[39,40,41])
            self.assertFalse((work/"second").exists())
            run("record",work,"--source","human","--seen","3","--frames",39,40,41,
                "--type","visual","--subject","Upper right","--action","decide","--reason","A square appears.")
            run("report",work)
            report = json.loads((work/"final/report.json").read_bytes())
            self.assertEqual(report["findings"][0]["evidence"],["first/sheet-003.png"])
            self.assertFalse(report["coverage"]["complete"])
            self.assertEqual(report["coverage"]["full_frames"],16)
