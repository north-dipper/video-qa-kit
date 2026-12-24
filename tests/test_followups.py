import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from vqa import plan
from vqa.cli import parser


def movie(count=120):
    return SimpleNamespace(count=count, times=np.arange(count) / 24, end=count / 24, has_audio=True)


class FollowupTests(unittest.TestCase):
    def test_keep_overview_and_rotate_suspects(self):
        t = movie(96)
        suspects = [dict(id="a", frames=[24, 72]), dict(id="b", frames=[48])]
        for policy in ("balanced", "legacy"):
            overview, frames = plan.sample(t, 8, [(.5, "switch", "f")], [], [], policy, suspects)
            self.assertEqual(overview, [0, 24, 48, 72])
            self.assertEqual([f["frame"] for f in frames], [0, 23, 24, 25, 47, 48, 49, 72])

    def test_interval_after_neighbors_reclaims_unused_event_slots(self):
        suspects = [dict(id="a", frames=[24, 48], search=[24, 48])]
        for budget, extra in ((8, []), (9, [36]), (11, [30, 36, 42])):
            _, frames = plan.sample(movie(96), budget, [], [], [], suspects=suspects)
            self.assertEqual({f["frame"] for f in frames}, {0, 24, 48, 72, 23, 25, 47, 49, *extra})

    def test_interval_and_event_share_remaining_slots(self):
        suspects = [dict(id="a", frames=[24, 48], search=[24, 48])]
        for budget, extra in ((8, []), (9, [54]), (10, [36, 54]), (11, [36, 53, 54]),
                              (14, [30, 36, 42, 53, 54, 55])):
            _, frames = plan.sample(movie(96), budget, [(2.25, "contact", "x")], [], [], suspects=suspects)
            self.assertEqual({f["frame"] for f in frames}, {0, 24, 48, 72, 23, 25, 47, 49, *extra})

    def test_edges_shared_neighbors_and_degenerate_intervals(self):
        req = plan.followups([dict(id="a", frames=[0, 0, 2], search=[0, 2]),
                              dict(id="b", frames=[1, 2], search=[1, 2])], [0, 1, 2], 3)
        self.assertEqual(req["a"]["neighbors"], [1])
        self.assertEqual(req["b"]["probes"], [])
        for budget in range(1, 20):
            t = movie(97)
            first, _ = plan.sample(t, budget, [], [], [])
            new, rows = plan.sample(t, budget, [], [], [], suspects=[dict(id="x", frames=first)])
            self.assertEqual(first, new)
            nums = [r["frame"] for r in rows]
            self.assertEqual(len(nums), budget)
            self.assertEqual(nums, sorted(set(nums) & set(range(t.count))))

    def test_bad_evidence(self):
        good = dict(id="a", frames=[0, 24])
        for data in [[good, good], [None], [{}], [dict(good, frames=[])],
                     [dict(good, frames=[True])], [dict(good, frames=[1])],
                     [dict(good, search=[24, 0])], [dict(good, search=[0, 3])]]:
            with self.subTest(data=data), self.assertRaises(ValueError):
                plan.sample(movie(), 24, [], [], [], suspects=data)

    def test_missing_probes_and_unplanned_runs_use_final_plan(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(plan, "decode", return_value=movie(96)), \
                patch.object(plan.probe.Pictures, "analyse", return_value=([], [dict(frame=36)])):
            src = Path(tmp) / "clip"
            src.write_bytes(b"film")
            s = Path(tmp) / "suspects.json"
            s.write_text(json.dumps([dict(id="x", frames=[24, 48], search=[24, 48])]))
            for budget, missing, gaps in (
                (9, [30, 42], [[26, 35], [37, 46]]),
                (13, [], [[26, 29], [31, 34], [38, 41], [43, 46]]),
            ):
                out = Path(tmp) / str(budget)
                args = parser().parse_args(["plan", str(src), "--budget", str(budget), "--out", str(out),
                                            "--suspects", str(s), "--visual-only"])
                plan.run(None, args, out)
                request = json.loads(out.read_text())["followups"]["x"]
                self.assertEqual(request["missing"], missing)
                self.assertEqual(request["unplanned_ranges"], gaps)
                self.assertEqual(request["longest_unplanned"], max(b-a+1 for a,b in gaps))

    def test_skip_audio_only_on_request_and_write_missing(self):
        t = movie(96)
        with tempfile.TemporaryDirectory() as tmp, patch.object(plan, "decode", return_value=t), \
                patch.object(plan.probe.Pictures, "analyse", return_value=([], [])), \
                patch.object(plan.audio, "inspect", return_value={"clipping": [], "silence": []}) as sound:
            src = Path(tmp) / "clip"
            src.write_bytes(b"film")
            s = Path(tmp) / "suspects.json"
            s.write_text(json.dumps(dict(sha256="wrong", suspects=[])))
            with self.assertRaises(ValueError):
                plan.read_suspects(s, plan.fingerprint(src))
            s.write_text(json.dumps(dict(sha256=plan.fingerprint(src), suspects=[dict(id="x", frames=[24, 48])])))
            for visual in (True, False):
                out = Path(tmp) / str(visual)
                args = parser().parse_args(["plan", str(src), "--budget", "7", "--out", str(out),
                                            "--suspects", str(s)] + (["--visual-only"] if visual else []))
                plan.run(None, args, out)
                self.assertEqual(sound.call_count, int(not visual))
                data = json.loads(out.read_text())
                self.assertEqual(data.get("visual_only", False), visual)
                self.assertEqual(data["followups"]["x"]["missing"], [49])
