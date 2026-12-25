"""Sound comparison, including native precision and mixed timing/content changes."""
import json
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import wave

import numpy as np

from vqa import audio, compare, diff_report, mixes
from vqa.media import FFmpeg


class SoundTests(unittest.TestCase):
    def test_interval_levels_use_sample_boundaries_and_count_stereo_hits_once(self):
        quiet = dict(type="silence", segment=[1/48000, 5/48000])
        hot = dict(type="clipping", segment=[3/48000, 6/48000])
        too_long = dict(type="silence", segment=[0, 1])
        meter = compare.SegmentLevels([quiet,hot,too_long])
        x = np.full((6,2), .5, dtype=np.float32)
        y = np.zeros_like(x)
        y[0] = y[5] = 1
        meter.add(x[:4],y[:4])
        meter.add(x[4:],y[4:])
        meter.add(x[:0],y[:0])
        self.assertNotIn("levels", too_long)
        self.assertEqual(quiet["levels"]["old"]["rms_dbfs"], -6.02)
        self.assertTrue(quiet["levels"]["new"]["all_zero"])
        self.assertIsNone(quiet["levels"]["new"]["rms_dbfs"])
        self.assertEqual(hot["levels"]["new"]["near_full_scale_samples"],1)
        self.assertEqual(hot["levels"]["new"]["peak_dbfs"],0)
        self.assertIn("接近满幅", diff_report.level_note(hot, False, short=True))
        self.assertIn("sample peak", diff_report.level_note(hot, True))
        json.dumps([quiet,hot], allow_nan=False)

    def test_levels_follow_playback_time_even_with_a_shift_and_a_short_tail(self):
        rng = np.random.default_rng(12)
        x = rng.integers(-10000,10000,self.rate*5+1200)
        y = np.roll(x, 3840)
        y[-1200:] = 1
        end = len(x)/self.rate
        row = dict(type="silence", segment=[5,end])
        result = compare.sound(self.ff,self.wav("x",x),self.wav("y",y),findings=[row])
        self.assertAlmostEqual(result["offset_ms"],80,places=1)
        self.assertEqual(row["levels"]["samples_per_channel"],1200)
        self.assertFalse(row["levels"]["new"]["all_zero"])
        self.assertEqual(row["levels"]["new"]["rms_dbfs"],-90.31)
        self.assertAlmostEqual(row["levels"]["old"]["rms_dbfs"],
                               10*np.log10(np.mean((x[-1200:]/32768)**2)),places=2)

    def test_wav_pipe_consumes_metadata_sequentially(self):
        class Pipe(io.BytesIO):
            def tell(self):
                return 0

            def seek(self, *args):
                raise AssertionError("Cannot seek in a subprocess pipe")

        # Odd-sized metadata with RIFF padding before the data chunk.
        stream = io.BytesIO()
        with wave.open(stream, "wb") as dest:
            dest.setparams((1, 2, 48000, 0, "NONE", "uncompressed"))
            dest.writeframes(bytes(240))
        content = stream.getvalue()
        extra = b"JUNK\x03\x00\x00\x00abc\x00"
        size = len(content) + len(extra) - 8
        raw = content[:4] + size.to_bytes(4, "little") + content[8:36] + extra + content[36:]
        with wave.open(audio._WavPipe(Pipe(raw)), "rb") as reader:
            self.assertEqual(reader.getnframes(), 120)
            self.assertEqual(len(reader.readframes(120)), 240)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.ff = FFmpeg(os.environ.get("FFMPEG", "ffmpeg"))
        self.rate = audio.SR

    def wav(self, name, samples, bits=16, rate=None):
        path = self.folder / (name + ".wav")
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setframerate(rate or self.rate)
            wav.setsampwidth(bits // 8)
            raw = samples.astype("<i4").view("u1").reshape(-1, 4)
            wav.writeframes(raw[:, :bits // 8].tobytes())
        return path

    def test_aac_tail_requires_sample_timing_and_a_short_last_packet(self):
        header = [b"#codec_id 0: aac", b"#tb 0: 1/48000", b"#sample_rate 0: 48000"]
        first = b"0, 478208, 478208, 1024, 519, 0x84bb0e07"
        last = b"0, 479232, 479232, 768, 507, 0xa45af222"
        self.assertEqual(audio.aac_tail(header + [first, last]), 480000)
        for lines in (header + [last], header + [first, last.replace(b"768", b"1024")],
                      header + [first, last.replace(b"479232", b"479234")],
                      header + [first, last.replace(b"768", b"0")],
                      [b"#codec_id 0: alac", *header[1:], first, last],
                      [header[0], b"#tb 0: 1/1000", header[2], first, last]):
            with self.subTest(lines=lines):
                self.assertIsNone(audio.aac_tail(lines))

    def test_aac_padding_is_excluded_from_measurements_and_excerpts(self):
        # Both rates end in a partial packet. Video length must not set the audio cutoff.
        for rate, duration in ((44100, 1.5), (48000, 0.5)):
            with self.subTest(rate=rate, duration=duration):
                cut = self.folder / f"{rate}.mp4"
                self.ff.run("-f", "lavfi", "-i", f"color=black:r=10:s=96x64:d={duration}",
                            "-f", "lavfi", "-i", f"anullsrc=r={rate}:cl=mono:d=1",
                            "-c:v", "libx264", "-c:a", "aac", cut)
                stats = audio.inspect(self.ff, cut, None)
                self.assertAlmostEqual(stats["duration_s"], 1.0, places=5)
                excerpt = self.folder / f"{rate}.wav"
                audio.extract(self.ff, cut, 0.98, 1.1, excerpt)
                with wave.open(str(excerpt)) as wav:
                    self.assertEqual(wav.getnframes(), 960)

    def test_master_low_bit_and_length(self):
        # Both inputs would decode to silence at 16 bits.
        samples = np.zeros(44100 * 2, dtype=int)
        first = self.wav("zero", samples, 24, 44100)
        samples[44099:44102] = 1
        second = self.wav("one", samples[:-1], 24, 44100)
        r = mixes.compare(self.ff, first, second)
        self.assertEqual(r["samples"], [88200, 88199])
        self.assertEqual(r["changes"][0]["sample_range"], [44099, 44102])
        self.assertEqual(r["changes"][0]["changed_samples"], 3)
        self.assertEqual(mixes.compare(self.ff, first, first)["state"], "unchanged")
        with self.assertRaises(ValueError):
            mixes.compare(self.ff, first, self.wav("different-rate", samples))

    def test_only_sustained_quiet_edits_get_listening_pairs(self):
        sr = self.rate
        x = np.random.default_rng(234).normal(0, 3300, 4*sr)
        y = x.copy()
        wavelet = 240 * np.sin(2 * np.pi * 600 * np.arange(sr) / sr)
        y[sr:2*sr] += wavelet
        y[3*sr:3*sr+sr//5] += wavelet[:sr//5]
        old = self.wav("before", x)
        new = self.wav("after", y)
        movies = []
        for path in (old, new):
            movie = path.with_suffix(".mkv")
            self.ff.run("-f", "lavfi", "-i", "color=blue:r=10:s=120x80:d=4",
                        "-i", path, "-c:v", "libx264", "-c:a", "pcm_s16le", movie)
            movies.append(movie)
        out = self.folder / "diff"
        subprocess.run([sys.executable, "-m", "vqa", "diff", *movies, "--mixes", old, new,
                        "--out", out], check=True, capture_output=True)
        result = json.loads((out / "diff.json").read_text())
        self.assertEqual(result["audio"]["changes"], [])
        item, = result["audio"]["candidates"]
        self.assertEqual(item["segment"], [1, 2])
        self.assertEqual((item["confidence"], item["status"]), ("low", "unconfirmed"))
        self.assertEqual(len(result["mixes"]["changes"]), 2)
        report = (out / "report.md").read_text()
        self.assertIn("0.5 秒", report)
        for event in [item, *result["mixes"]["changes"]]:
            self.assertEqual(len(event["evidence"]), 2)
            for path in event["evidence"]:
                self.assertIn(path, report)
                self.assertGreater((out/path).stat().st_size, 100)

    def test_shift_keeps_real_edit_in_both_timebases(self):
        sr = self.rate
        x = np.random.default_rng(7).normal(0, 2400, 10*sr)
        shift = sr * 80 // 1000
        y = np.r_[np.zeros(shift), x[:-shift]]
        y[sr*5+shift:sr*6+shift] = 0
        a, b = self.wav("first", x), self.wav("second", y)
        for old, new, sign in [(a, b, 1), (b, a, -1)]:
            result = compare.sound(self.ff, old, new)
            self.assertEqual(result["offset_ms"], sign * 80)
            item, = result["changes"]
            self.assertEqual(item["segment"], [5, 6] if sign == 1 else [5.08, 6.08])
            self.assertEqual(item["new_segment"], [5.08, 6.08] if sign == 1 else [5, 6])

    def test_inconsistent_offsets_do_not_shift_the_full_track(self):
        sr = self.rate
        x = np.random.default_rng(9).normal(0, 3000, 10*sr)
        y = x.copy()
        y[5*sr:] = np.roll(y[5*sr:], sr//10)
        r = compare.sound(self.ff, self.wav("x", x), self.wav("y", y))
        self.assertIsNone(r["offset_ms"])
        self.assertTrue(r["changes"])

    def test_diffuse_residue_does_not_hide_a_sustained_tone_or_extend_a_click(self):
        # A different frequency and a non-bin-centered tone from the real case.
        sr = self.rate
        rng = np.random.default_rng(31)
        x = rng.normal(0, 3000, 6*sr)
        y = x + rng.normal(0, 145, len(x))
        old = self.wav("original", x)
        control = compare.sound(self.ff, old, self.wav("residual", y))
        self.assertTrue(control["limits"]["high_residual"])
        self.assertEqual(control["changes"], [])
        self.assertEqual(control["candidates"], [])
        self.assertEqual(control["state"], "below_threshold")
        decoded = json.loads(json.dumps(control, allow_nan=False))
        report = "\n".join(diff_report.sound_lines(decoded, None, []))
        gate = abs(decoded["limits"]["review_relative_db"])
        self.assertLess(gate, 30)
        self.assertIn(f"{gate:g} dB", report)
        self.assertIn("--mixes", report)
        y[2*sr:4*sr] += 200 * np.sin(2*np.pi*1273*np.arange(2*sr)/sr)
        y[5*sr:5*sr+sr//10] = 0
        result = compare.sound(self.ff, old, self.wav("edited", y))
        tone, = result["candidates"]
        self.assertEqual(tone["segment"], [2, 4])
        self.assertTrue(tone["tonal"])
        self.assertEqual([e["segment"] for e in result["changes"]], [[5, 5.1]])

    def test_low_level_change_remains_a_review_candidate(self):
        x = np.zeros(3*self.rate)
        old = self.wav("silence", x)
        x[self.rate:2*self.rate] = 210 * np.sin(2*np.pi*850*np.arange(self.rate)/self.rate)
        result = compare.sound(self.ff, old, self.wav("fade", x))
        self.assertEqual(result["changes"], [])
        self.assertEqual([e["segment"] for e in result["candidates"]], [[1, 2]])
        self.assertEqual(result["state"], "review")

    def test_one_local_broadband_edit_does_not_raise_the_global_threshold(self):
        sr = self.rate
        rng = np.random.default_rng(910)
        x = rng.normal(0, 3000, 4*sr)
        y = x.copy()
        y[sr:2*sr] += rng.normal(0, 180, sr)
        result = compare.sound(self.ff, self.wav("old", x), self.wav("new", y))
        self.assertFalse(result["limits"]["high_residual"])
        self.assertEqual([e["segment"] for e in result["candidates"]], [[1, 2]])

    def test_quiet_residual_beside_mute_is_reviewed_separately(self):
        sr = self.rate
        rng = np.random.default_rng(183)
        source = rng.normal(0, 3000, 10 * sr)
        before = self.wav("source", source)
        for side, start, end in [("left", 3, 5), ("right", 6, 8)]:
            with self.subTest(side=side):
                edited = source.copy()
                edited[5 * sr:6 * sr] = 0
                edited[start * sr:end * sr] += rng.normal(0, 145, (end - start) * sr)
                result = compare.sound(self.ff, before, self.wav(side, edited))
                self.assertEqual([e["segment"] for e in result["changes"]], [[5, 6]])
                self.assertEqual([e["segment"] for e in result["candidates"]], [[start, end]])

    def test_decay_keeps_a_gradual_tail_and_contiguous_strong_windows(self):
        db = np.array([-38., -19., -26., -34., -44., -48.])
        ratio = np.array([-24., -2., -10., -19., -27., -32.])
        strong = np.array([True, True, True, False, False, False])
        grow = np.ones(len(db), dtype=bool)
        self.assertEqual(list(compare.change_spans(strong, grow, db, ratio)), [(0, 5)])
        # A level jump on its own cannot establish a new event.
        db[3:] -= 12
        self.assertEqual(list(compare.change_spans(strong, grow, db, ratio)), [(0, 5)])

    def test_local_residue_does_not_extend_a_level_edit_across_a_music_passage(self):
        sr = self.rate
        rng = np.random.default_rng(316)
        x = rng.normal(0, 3600, 16*sr)
        residue = rng.normal(0, 180, len(x))
        residue[5*sr:11*sr] *= 5
        y = x + residue
        old = self.wav("source", x)
        control = compare.sound(self.ff, old, self.wav("recompressed", y))
        self.assertEqual(control["state"], "below_threshold")
        limits = control["limits"]
        low, high = limits["review_relative_db_range"]
        self.assertLess(low, high)
        self.assertEqual(limits["review_relative_db"], high)
        self.assertEqual(limits["strong_relative_db"], -6)
        y[7*sr:8*sr] *= 0.5
        edited = compare.sound(self.ff, old, self.wav("quieter", y))
        self.assertEqual([e["segment"] for e in edited["changes"]], [[7, 8]])
        self.assertEqual(edited["candidates"], [])

    def test_sustained_peak_survives_masking_but_does_not_bridge_a_gap(self):
        sr = self.rate
        rng = np.random.default_rng(931)
        x = rng.normal(0, 4000, 8*sr)
        y = x + rng.normal(0, 850, len(x))
        tone = 800 * np.sin(2*np.pi*730*np.arange(2*sr)/sr)
        tone[sr//2:3*sr//2] *= 0.45
        y[2*sr:4*sr] += tone
        old = self.wav("source", x)
        result = compare.sound(self.ff, old, self.wav("sustained", y))
        item, = result["candidates"]
        self.assertEqual(item["segment"], [2, 4])
        self.assertTrue(item["tonal"])
        # A second, less dominant tone briefly takes the lead.
        section = slice(3*sr, 3*sr+sr//10)
        y[section] += 440 * np.sin(2*np.pi*960*np.arange(sr//10)/sr)
        swapped = compare.sound(self.ff, old, self.wav("two-notes", y))
        self.assertEqual([e["segment"] for e in swapped["candidates"]], [[2, 4]])
        y[3*sr:3*sr+sr//10] = x[3*sr:3*sr+sr//10]
        split = compare.sound(self.ff, old, self.wav("interrupted", y))
        self.assertEqual([e["segment"] for e in split["candidates"]], [[2, 3], [3.1, 4]])

    def test_reference_excludes_nearest_second_and_handles_short_clips(self):
        # Only the 0.5 s edit rises above the surrounding -26 dB background.
        ratio = np.full(30, -26.0)
        ratio[12:17] = -15
        gain, tones = np.zeros(30), np.zeros(30, dtype=bool)
        strong, _, weak, _, _, limits = compare.classify_windows(ratio-20, ratio, gain, tones)
        self.assertTrue(limits["high_residual"])
        self.assertFalse(strong.any())
        self.assertEqual(np.flatnonzero(weak).tolist(), list(range(12, 17)))
        # No local reference in a clip shorter than a second.
        ratio = np.full(7, -11.0)
        _, _, weak, _, _, limits = compare.classify_windows(ratio-32, ratio, gain[:7], tones[:7])
        self.assertEqual(limits["review_relative_db_range"], [-6, -6])
        self.assertFalse(weak.any())

    def test_quiet_gain_change_and_loud_equal_level_replacement(self):
        ratio = np.full(80, -11.0)
        db = ratio - 25
        gain = np.zeros(80)
        gain[20:25] = 1.2
        db[20:25] = -43
        ratio[42:47] = -5
        strong, _, weak, _, _, _ = compare.classify_windows(db, ratio, gain, np.zeros(80, dtype=bool))
        self.assertEqual(np.flatnonzero(strong).tolist(), list(range(42, 47)))
        self.assertEqual(np.flatnonzero(weak & ~strong).tolist(), list(range(20, 25)))

    def test_quiet_music_informs_the_local_floor_but_silence_does_not(self):
        # Same level of compression across the track, varying music level.
        ratio = np.full(160, -20.0)
        db = ratio - 24
        db[40:120] = -54
        db[75:80] = -44
        ratio[75:80] = -18
        gain, tones = np.zeros(160), np.zeros(160, dtype=bool)
        _, _, weak, _, _, limits = compare.classify_windows(db, ratio, gain, tones)
        self.assertTrue(limits["high_residual"])
        self.assertFalse(weak.any())
        # A true gap must not artificially lower or raise the reference.
        db[40:70] = -80
        ratio[40:70] = -8
        _, _, _, _, _, limits = compare.classify_windows(db, ratio, gain, tones)
        self.assertEqual(limits["review_relative_db_range"], [-14, -14])

    def test_short_spikes_require_local_support_and_both_thresholds(self):
        ratio = np.full(100, -26.0)
        db = np.full(100, -46.0)
        ratio[40:43] = [-11, -11.01, -11]
        db[40:43] = [-40, -40, -40.01]
        gain, tones = np.zeros(100), np.zeros(100, dtype=bool)
        _, _, _, _, rise, limits = compare.classify_windows(db, ratio, gain, tones)
        self.assertEqual(limits["transient_min_rise_db"], 15)
        self.assertEqual(np.flatnonzero(rise).tolist(), [40])
        self.assertEqual(rise[40], 15)
        # A whole-file fallback cannot support a local transient.
        _, _, _, _, rise, limits = compare.classify_windows(db[36:45], ratio[36:45],
                                                          gain[:9], tones[:9])
        self.assertTrue(limits["high_residual"])
        self.assertFalse(rise.any())
        # Low-residual pairs still require a sustained candidate.
        db[:] = -55
        db[40] = -35
        _, _, _, _, rise, limits = compare.classify_windows(db, ratio, gain, tones)
        self.assertFalse(limits["high_residual"])
        self.assertFalse(rise.any())

    def test_transient_keeps_both_timebases_and_does_not_duplicate_other_events(self):
        sr = self.rate
        rng = np.random.default_rng(115)
        x = rng.normal(0, 3200, 8*sr)
        y = x + rng.normal(0, 150, len(x))
        # One isolated spike, a sustained change, two adjacent spikes, a mute.
        for start, n in [(1, sr//10), (3, sr), (5, sr//5)]:
            y[start*sr:start*sr+n] += rng.normal(0, 1150, n)
        y[6*sr:7*sr] = 0
        # Do not promote a partial trailing window.
        x = np.r_[x, x[sr:sr+sr//20]]
        y = np.r_[y, y[sr:sr+sr//20]]
        shifted = np.r_[np.zeros(sr*80//1000), y]
        result = compare.sound(self.ff, self.wav("old", x), self.wav("later", shifted))
        self.assertEqual(result["offset_ms"], 80)
        self.assertEqual([e["segment"] for e in result["changes"]], [[6, 7]])
        items = result["candidates"]
        self.assertEqual([e["segment"] for e in items], [[1, 1.1], [3, 4], [5, 5.2]])
        self.assertEqual(items[0]["new_segment"], [1.08, 1.18])
        self.assertGreaterEqual(items[0]["transient_rise_db"], 15)
        self.assertNotIn("transient_rise_db", items[1])
        self.assertGreaterEqual(items[2]["transient_rise_db"], 15)

    def test_listening_report_separates_candidates_in_playback_order(self):
        change = dict(type="audio_change", segment=[20, 22], reason="音量变化。",
                      evidence=["before.wav", "after.wav"])
        spike = dict(type="audio_candidate", segment=[11.5, 11.6], reason="短促差异。",
                     evidence=["old.wav", "new.wav"])
        sound = dict(state="changed", changes=[change], candidates=[spike])
        report = "\n".join(diff_report.sound_lines(sound, None, []))
        self.assertLess(report.index("11.5000–11.6000 秒，待试听"), report.index("20.0000–22.0000 秒，明显差异"))
        self.assertEqual(report.count("短促差异"), 1)
