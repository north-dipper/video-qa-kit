"""End-to-end acceptance against the separately authored cases/answer sheet."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import numpy as np

from cases.make_cases import SR, clipping_segments

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "cases" / "out"


def vqa(*args):
    return subprocess.run([sys.executable, "-m", "vqa", *map(str, args)],
                          cwd=ROOT, check=True, capture_output=True, text=True)


class FixtureTests(unittest.TestCase):
    def test_clipping_labels_keep_distinct_bursts_and_ignore_single_hits(self):
        samples = np.zeros((6 * SR, 2))
        samples[4 * SR:4 * SR + 48] = 1
        samples[4 * SR + SR // 2:4 * SR + SR // 2 + 96, 1] = -1
        samples[5 * SR - 1] = 1
        self.assertEqual(clipping_segments(samples), [[4.0, 4.001], [4.5, 4.502]])

    def test_clipping_labels_reject_unrelated_or_insufficient_hits(self):
        samples = np.zeros((6 * SR, 2))
        samples[4 * SR:4 * SR + 7] = 1
        with self.assertRaisesRegex(SystemExit, "No sustained clipping"):
            clipping_segments(samples)
        samples[:8] = 1
        with self.assertRaisesRegex(SystemExit, "outside the edit"):
            clipping_segments(samples)


@unittest.skipUnless((CASES / "answers.json").is_file(), "Generate the case suite first")
class CaseTests(unittest.TestCase):
    def test_probe_against_answers(self):
        answers = json.loads((CASES / "answers.json").read_text(encoding="utf-8"))
        for case in answers["cases"]:
            with self.subTest(file=case["file"]), tempfile.TemporaryDirectory() as tmp:
                vqa("probe", CASES / case["file"], "--reference", CASES / "base.wav", "--out", tmp)
                data = json.loads((Path(tmp) / "findings.json").read_text(encoding="utf-8"))
                want = case["expected"]
                got = data["findings"]
                self.assertEqual([item["type"] for item in got], [item["type"] for item in want])
                self.assertIn("av_offset", data["checked"])
                for item, expected in zip(got, want):
                    if "frames" in expected:
                        self.assertEqual(item["frames"], expected["frames"])
                        self.assertTrue(item["evidence"])
                    for image in item["evidence"]:
                        self.assertTrue((Path(tmp) / image).is_file())
                    if "offset_ms" in expected:
                        self.assertAlmostEqual(item["offset_ms"], expected["offset_ms"], delta=0.2)
                    for actual, target in zip(item["segment"], expected["segment"], strict=True):
                        self.assertAlmostEqual(actual, target, delta=0.005)

    def test_timing_after_gap(self):
        with tempfile.TemporaryDirectory() as tmp:
            vqa("frames", CASES / "dropped.mp4", "--frames", "139-141", "--sheet", 2, "--out", tmp)
            data = json.loads((Path(tmp) / "index.json").read_text(encoding="utf-8"))
            self.assertEqual([x["frame"] for x in data["frames"]], [139, 140, 141])
            for x, slot in zip(data["frames"], [139, 141, 142], strict=True):
                self.assertAlmostEqual(x["time"], slot / 24)

    def test_diff_real_reencoded_and_restored_tracks(self):
        for name, expected in (("flash", []), ("silence", [[6, 7]]), ("dropped", [])):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                source = CASES / f"{name}.mp4"
                vqa("probe", source, "--out", folder / "check")
                vqa("diff", source, CASES / "base.mp4", "--issues", folder / "check/findings.json",
                    "--out", folder / "comparison")
                data = json.loads((folder / "comparison/diff.json").read_text(encoding="utf-8"))
                self.assertEqual([x["status"] for x in data["findings"]], ["fixed"])
                self.assertEqual([x["segment"] for x in data["audio"]["changes"]], expected)
                for event in data["audio"]["changes"]:
                    self.assertEqual(len(event["evidence"]), 2)
                    for filename in event["evidence"]:
                        self.assertGreater((folder / "comparison" / filename).stat().st_size, 100)

    def test_shifted_aac_is_not_a_ten_second_replacement(self):
        with tempfile.TemporaryDirectory() as tmp:
            vqa("diff", CASES / "base.mp4", CASES / "av_offset.mp4", "--out", tmp)
            sound = json.loads((Path(tmp) / "diff.json").read_text(encoding="utf-8"))["audio"]
            self.assertEqual(sound["state"], "shifted")
            self.assertEqual(sound["offset_ms"], 80)
            self.assertEqual(sound["duration_s"], [10.0, 10.0])
            self.assertAlmostEqual(sound["overlap_s"], 9.92)
            self.assertEqual(sound["changes"], [])
            self.assertIn("晚 80 毫秒", (Path(tmp) / "report.md").read_text(encoding="utf-8"))
