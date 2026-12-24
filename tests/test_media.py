"""Small, self-contained checks; no private footage or network needed."""
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave

import numpy as np

from vqa.media import FFmpeg, decode


class OutputTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ff = FFmpeg(os.getenv("FFMPEG", "ffmpeg"))

    def movie(self, name, vf, sound=None):
        path = self.root / name
        inputs = ["-f", "lavfi", "-i", vf]
        if sound:
            inputs += ["-f", "lavfi", "-i", sound]
            # The default Matroska audio encoder can delay video PTS by 3 ms
            # on FFmpeg 6. Use PCM for fixtures that need a common origin.
            if path.suffix == ".mkv":
                inputs += ["-c:a", "pcm_s16le"]
        self.ff.run(*inputs, "-c:v", "libx264", "-crf", 12, path)
        return path

    def run_cli(self, *args, dest="out", ok=True):
        out = self.root / dest
        p = subprocess.run([sys.executable, "-m", "vqa", *map(str, args), "--out", str(out)],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0 if ok else 1, p.stderr)
        return out

    def test_no_audio_and_black_through_eof(self):
        video = self.movie("夜景.mkv", "color=black:s=128x72:r=25:d=1.2")
        out = self.run_cli("probe", video)
        data = json.loads((out / "findings.json").read_text())
        self.assertEqual(len(data["findings"]), 1)
        self.assertEqual(data["findings"][0]["frames"], list(range(30)))
        self.assertEqual(data["findings"][0]["type"], "black_frames")
        self.assertIn("true_peak", data["unchecked"])
        self.assertIn("av_offset", data["unchecked"])
        self.assertNotIn("audio", data)

    def test_stills_clip_and_audio_use_the_same_window(self):
        video = self.movie("red.mkv", "color=red:s=128x72:r=24:d=2", "sine=duration=2:r=48000")
        bottom = self.movie("blue.mkv", "color=blue:s=128x72:r=24:d=2")
        self.assertEqual(decode(self.ff, video).times[0], 0)
        self.assertEqual(decode(self.ff, bottom).times[0], 0)
        out = self.run_cli("frames", video, "--from", ".5", "--to", "1", "--fps", 4,
                           "--crop", "2,4,80,60", "--scale", ".5", "--sheet", 2,
                           "--clip", "--slow", 4, "--stack", bottom, "--audio")
        data = json.loads((out / "index.json").read_text())
        self.assertEqual([x["frame"] for x in data["frames"]], [12, 18])
        self.assertTrue((out / data["sheets"][0]["file"]).is_file())
        for record in data["frames"]:
            png = (out / record["file"]).read_bytes()
            self.assertEqual(struct.unpack(">II", png[16:24]), (40, 30))
        clip = out / "clip.mp4"
        t = decode(self.ff, clip)
        self.assertEqual((t.width, t.height, t.count), (40, 60, 48))
        self.assertAlmostEqual(t.end, 2.0, places=3)
        data = subprocess.check_output([self.ff.cmd[0], "-v", "error", "-i", str(clip),
                                        "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"])
        frame = np.frombuffer(data, np.uint8).reshape(60, 40, 3)
        self.assertGreater(frame[:30, :, 0].mean(), 230)
        self.assertGreater(frame[30:, :, 2].mean(), 230)
        with wave.open(str(out / "audio.wav")) as audio:
            self.assertEqual(audio.getnframes(), 24000)

    def test_stack_rejects_shift_even_with_equal_frame_counts(self):
        video = self.movie("aligned.mkv", "color=red:s=128x72:r=24:d=1",
                           "anullsrc=r=48000:cl=mono:d=1")
        shifted = self.root / "shifted.mkv"
        self.ff.run("-itsoffset", "0.003", "-i", video, "-i", video, "-map", "0:v:0",
                    "-map", "1:a:0", "-c", "copy", shifted)
        first, second = decode(self.ff, video), decode(self.ff, shifted)
        self.assertEqual(first.count, second.count)
        self.assertAlmostEqual(second.times[0] - first.times[0], 0.003)
        result = subprocess.run([sys.executable, "-m", "vqa", "frames", video, "--stack", shifted,
                                 "--clip", "--no-stills", "--out", self.root / "out"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("matching geometry and presentation times", result.stderr)
        self.assertFalse((self.root / "out" / "clip.mp4").exists())

    def test_bad_inputs_never_publish_partial_reports(self):
        video = self.movie("sample.mp4", "testsrc2=s=160x90:r=30:d=1")
        for args in [("--crop", "150,0,15,30"), ("--audio",), ("--frames", "30"),
                     ("--to", "0.4", "--from", "0.6"), ("--scale", "0")]:
            with self.subTest(args=args):
                out = self.run_cli("frames", video, *args, ok=False)
                self.assertEqual(list(out.iterdir()), [])
        video.write_bytes(b"not a video")
        self.assertEqual(list(self.run_cli("probe", video, ok=False).iterdir()), [])

    def test_sheet_only_with_stride_spans_pages(self):
        video = self.movie("stride.mp4", "testsrc2=s=160x90:r=60:d=1")
        out = self.run_cli("frames", video, "--from", "0.1", "--every", 3,
                           "--sheet", 2, "--no-stills")
        data = json.loads((out / "index.json").read_text())
        self.assertEqual([f for page in data["sheets"] for f in page["frames"]], list(range(6, 60, 3)))
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["index.json", "sheet-001.png", "sheet-002.png"])
        self.assertTrue(all(x["file"] is None for x in data["frames"]))
        self.run_cli("frames", video, "--frames", "0", ok=False)
        self.assertTrue((out / "index.json").exists())

    def test_ambiguous_reference_not_reported_in_sync(self):
        video = self.movie("empty.mp4", "testsrc2=s=160x90:r=30:d=1",
                           "anullsrc=r=48000:cl=mono:d=1")
        out = self.run_cli("probe", video, "--reference", video)
        data = json.loads((out / "findings.json").read_text())
        self.assertIn("av_offset", data["unchecked"])
        self.assertIsNone(data["audio"]["offset_ms"])
        self.assertTrue(any(f["type"] == "silence" for f in data["findings"]))
