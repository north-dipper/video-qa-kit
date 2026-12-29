"""Offline regressions for sidecars, partial reviews and measurement receipts."""
from fractions import Fraction
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from vqa import alignment, local, narration, speech
from vqa.media import FFmpeg, Timeline


def token(text, a, b):
    return dict(text=text, start=a, end=b)


def read(path):
    return json.loads(path.read_bytes())


class MeasurementTests(unittest.TestCase):
    def setUp(self):
        self.t = Timeline(np.arange(72)/24, 3., 320, 180, Fraction(24), 0., True)
        self.cues = [token("a b c", 0., 3.)]
        self.v = np.full(3*alignment.RATE, .1, dtype="f")
        self.b = self.v / 4
        self.words = [token(v, i, i+1) for i,v in enumerate("abc")]

    def test_levels_compare_only_active_bins_and_gate_quiet_beds(self):
        self.v[alignment.RATE:2*alignment.RATE] /= 4
        self.v[:alignment.RATE//2] = 0
        self.b[:alignment.RATE//2] = .95
        levels = narration.levels_for_lines(self.words, self.v, self.b)
        self.assertAlmostEqual(levels[0]["active_s"], .5)
        self.assertAlmostEqual(levels[0]["margin_db"], 12.04)
        self.assertGreater(levels[1]["below_median_db"], 12)
        alerts = speech.inspect(self.t, self.cues, [], None, None, [self.v,self.b], 8, levels=levels)
        self.assertEqual([i["line"] for i in alerts if i["type"]=="voice_low"], [2])

    def test_inconsistent_sum_cannot_be_used_as_mix_evidence(self):
        export = self.v+self.b
        self.assertTrue(narration.sum_check(export, self.v, self.b)["consistent"])
        export[alignment.RATE:alignment.RATE+300] = 0
        check = narration.sum_check(export, self.v, self.b)
        self.assertFalse(check["consistent"])
        self.assertEqual(check["first_mismatch"], [1.,1.5])
        with self.assertRaises(ValueError):
            speech.validate_decision([dict(type="voice_masking")], "fix",
                                     dict(checked=["voice_masking"],stem_check=check))

    def test_quiet_line_still_compared_with_a_quiet_background(self):
        self.v[alignment.RATE:2*alignment.RATE] = .002
        self.b[:] = .0005
        levels = narration.levels_for_lines(self.words, self.v, self.b)
        self.assertGreater(levels[1]["below_median_db"], 30)
        self.assertEqual(speech.level_alerts(self.v, self.b), [])
        self.v[alignment.RATE:2*alignment.RATE] = 0
        levels = narration.levels_for_lines(self.words, self.v, self.b)
        self.assertIsNone(levels[1]["voice_dbfs"])

    def test_confirmed_gap_needs_silence_and_both_transcripts(self):
        short = self.words[::2]
        def gap(dry):
            rows = speech.inspect(self.t, self.cues, ["a b c"], short, self.v,
                                  [self.v,self.b], 8, voice_words=dry)
            return next(i for i in rows if i["type"]=="speech_text")
        info = dict(checked=["speech_text"])
        self.assertFalse(speech.can_request_fix(gap(short),info))
        self.v[alignment.RATE:2*alignment.RATE] = 0
        self.assertFalse(speech.can_request_fix(gap(None),info))
        self.assertTrue(gap(self.words)["stem_match"])
        self.assertFalse(speech.can_request_fix(gap(self.words),info))
        row = gap(short)
        self.assertEqual(row["quiet_gap"],[1.,2.])
        self.assertTrue(speech.can_request_fix(row,info))

    def test_same_sound_is_not_a_spelling_verdict(self):
        self.assertEqual(narration.pronunciation("事","式"),"same")
        self.assertIsNone(narration.pronunciation("事","市"))  # Competing dictionary entries
        self.assertEqual(narration.pronunciation("妈","马"),"tone")
        self.assertIsNone(narration.pronunciation("行","形"))
        self.assertIsNone(narration.pronunciation("女","努"))
        self.assertIsNone(narration.pronunciation("ask","as"))
        self.assertIsNone(narration.pronunciation("∅","是"))
        rows = speech.inspect(self.t,[token("式",0,1)],["式"],[token("事",0,1)],self.v,
                              [self.v,self.b],8, voice_words=[token("式",0,1)])
        row = next(r for r in rows if r["type"]=="speech_text")
        self.assertTrue(row["stem_match"])
        self.assertIn("可忽略",row["reason"])
        self.assertFalse(speech.can_request_fix(row, dict(checked=["speech_text"])))

    def test_only_paired_caption_shaped_edges_are_set_aside(self):
        def run(extra=False, blink=False):
            detector = local.Changes()
            for n in range(72):
                f = np.zeros((90,160), dtype="f")
                if 12 <= n < 36:
                    f[75:81,55:104:2] = 180
                if extra and n >= 12:
                    f[25:35,70:80] = 190
                if blink and n == 48:
                    f[75:81,55:104:2] = 200
                detector.add(f)
            return detector
        cues = [token("example",.5,1.5), token("next",2,2.1)]
        detector = run(blink=True)
        skipped = detector.caption_steps(self.t,cues)
        self.assertEqual(set(skipped),{12,36})
        self.assertFalse(detector.caption_steps(self.t,[token("other",.55,1.5)]))
        self.assertEqual([v["frame"] for v in detector.select(self.t,exclude=skipped)], [48])
        self.assertFalse(run(extra=True).caption_steps(self.t,cues))

    def test_unrelated_measures_stay_separate(self):
        with self.assertRaisesRegex(ValueError,"separately"):
            speech.validate_decision([dict(type="subtitle_script"),dict(type="voice_low")],"decide",{})
        with self.assertRaisesRegex(ValueError,"same cue"):
            speech.validate_decision([dict(type="subtitle_speed",cue=1),dict(type="subtitle_sync",cue=2)],"fix",{})

    def test_recovered_line_can_only_support_a_measured_mix_problem(self):
        missing = dict(type="speech_text",actual="∅",stem_match=True,segment=[0.,2.])
        masking = dict(type="voice_masking", segment=[1.2,1.6])
        evidence = dict(checked=["speech_text","voice_masking"],stem_check={"consistent":True})
        speech.validate_decision([missing, masking], "fix", evidence)
        for rows in ([missing], [missing, dict(masking,segment=[2.1,2.3])],
                     [dict(missing,actual="another"),masking]):
            with self.assertRaises(ValueError):
                speech.validate_decision(rows, "fix", evidence)

    def test_one_change_keeps_separate_spans_for_diff(self):
        from types import SimpleNamespace
        from vqa import report, render, diff, probe
        from vqa.media import write_json
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sha = "1"*64
            rows = [probe.finding("subtitle_sync", i, i+1, [], "offset",
                                  cue=i+1, offsets=[.4,.4], reason_zh="偏移",reason_en="offset")
                    for i in (0,1)]
            write_json(root/"findings.json", dict(sha256=sha,video=self.t.info(),file="clip.mp4",
                       checked=["subtitle_sync"],unchecked=["visual_semantics"],findings=rows,
                       speech=dict(checked=["subtitle_sync"],inputs={"subtitles":"srt"})))
            packet = report.Packet(root)
            receipt = dict(report.template(sha),source="engineering",
                           measurements=[dict(targets=["probe:1","probe:2"],reason="Adjust once",
                                              action="fix",probe_sha256=packet.probe_hash)])
            result = report.compose(packet,receipt)
            note = render.brief(result)
            self.assertEqual(note.count("Adjust once"),1)
            self.assertIn("要改 1 处",note)
            self.assertIn("Needs changes (1 of 1)",render.brief(dict(result,lang="en")))
            write_json(root/"report.json",result)
            events,_ = diff.read_issues(root/"report.json",SimpleNamespace(sha=sha,t=self.t))
            self.assertEqual([r["segment"] for r in events], [[0,1],[1,2]])
            self.assertTrue(all(r["measurement"] and r["reported_by"] == "engineering" for r in events))

    def test_partial_caption_has_a_playable_anchor(self):
        item, = speech.inspect(self.t,[token("tiny",.02,.025)],[],None,None,None,8)
        self.assertEqual(item["frames"],[0])
        self.assertEqual(item["cue_time"],[.02,.025])
        self.assertEqual(item["segment"][0],0)

    def test_missing_line_rechecks_isolated_voice_only_on_matching_stems(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            srt = root/"copy.srt"
            srt.write_text(alignment.srt(self.cues), encoding="utf-8")
            args = SimpleNamespace(subtitles=srt, stems=[srt,srt], speech_model=root,speech_language="en")
            for good in (True,False):
                mix = self.v+self.b if good else self.b
                with patch.object(speech,"find_spec",return_value=True), \
                     patch.object(alignment,"samples",side_effect=[mix,self.v,self.b]), \
                     patch.object(alignment,"recognize",side_effect=[self.words[::2],self.words]) as rec:
                    rows, result = speech.scan(None,None,self.t,args,model=object())
                self.assertEqual(rec.call_count, 2 if good else 1)
                self.assertEqual(result["stem_check"]["consistent"],good)
                self.assertEqual(any(r["type"]=="stem_mismatch" for r in rows),not good)
                self.assertEqual(bool(result["voice_words"]),good)


class SpeechCLI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = root = Path(temp.name)
        self.film = root/"film.mp4"
        self.script = root/"script.txt"
        self.subs = root/"captions.srt"
        self.w = root/"result"
        FFmpeg(os.getenv("FFMPEG","ffmpeg")).run("-f","lavfi","-i","testsrc2=s=256x144:r=24:d=3",
                                                  "-threads",1,"-c:v","libx264",self.film)
        self.subs.write_text(alignment.srt([token("now",.62,2.)]),encoding="utf-8")
        self.script.write_text("tomorrow",encoding="utf-8")

    def cli(self,*args,code=0):
        result = subprocess.run([sys.executable,"-B","-m","vqa",*map(str,args)],capture_output=True,
                                timeout=60,text=True)
        self.assertNotIn("Traceback",result.stderr)
        self.assertEqual(result.returncode,code,result.stderr)
        return result

    def start(self,mode="speech"):
        self.cli("review",self.film,"--mode",mode,"--subtitles",self.subs,
                 "--script",self.script,"--out",self.w)

    def test_first_frame_and_unrelated_extra_folder(self):
        self.start("visual")
        w = self.w
        (w/"extra"/"notes").mkdir(parents=True)
        (w/"extra"/"notes"/"draft.txt").write_text("personal notes")
        event = read(w/"report.json")["findings"][0]
        self.assertEqual(event["frames"][0],15)
        self.assertEqual(event["frames"][-1],47)
        names = event["evidence"][:2]
        self.cli("record",w,"--source","engineering","--seen",*names,"--fix","1","typo")
        self.cli("report",w)
        row, = read(w/"final/report.json")["findings"]
        self.assertEqual(row["frames"],[15])
        self.assertEqual(row["segment"],[.62,2.])

    def test_measurement_never_becomes_a_listen_or_an_approval(self):
        self.start()
        w = self.w
        self.assertFalse(list(w.rglob("*.png")))
        args = ["record",w,"--source","engineering","--measured"]
        for invalid in (["--dismiss","1","no"], ["--fix","1","typo","--heard","source"],
                        ["--fix","1","typo","--frames",15],["--fix","1","typo","--approve"]):
            self.cli(*args,*invalid,code=1)
            self.assertFalse((w/"review.json").exists())
        self.cli(*args,"--fix","1","script mismatch")
        self.cli(*args,"--fix","1","script mismatch",code=1)
        self.cli("record",w,"--approve",code=1)
        self.cli("report",w,"--require-ready",code=3)
        final = read(w/"final/report.json")
        self.assertEqual(final["decision"],"fix")
        self.assertFalse(final["reviewer"]["heard"] or final["reviewer"]["seen"])
        self.assertEqual(final["findings"][0]["basis"],"measurement")
        spoken = (w/"final/brief.txt").read_text(encoding="utf-8")
        self.assertTrue(spoken.startswith("画面没审"))
        self.assertIn("测量确认，未试听",spoken)
        self.cli("report",w,"--lang","en")
        en = (w/"final-2/brief.txt").read_text(encoding="utf-8")
        self.assertTrue(en.startswith("Picture not reviewed"))
        self.assertIn("Measured, not listened to",en)
        path = w/"probe/findings.json"
        path.write_bytes(path.read_bytes()+b" ")
        self.cli("report",w,code=1)

    def test_multiple_actions_commit_together_or_not_at_all(self):
        self.subs.write_text("1\n00:00:00,100 --> 00:00:00,500\nLong example caption\n",encoding="utf-8")
        self.start()
        w = self.w
        rows = read(w/"report.json")["findings"]
        self.assertGreaterEqual(len(rows),2)
        args = ["record",w,"--source","engineering","--measured","--fix","1","First correction"]
        self.cli(*args,"--decide","9999","Unsupported",code=1)
        self.assertFalse((w/"review.json").exists())
        self.cli(*args,"--decide","2","Verify first")
        live = (w/"brief.txt").read_bytes()
        self.assertIn(b"First correction",live)
        before = (w/"review.json").read_bytes()
        self.cli(*args,code=1)
        self.assertEqual((w/"review.json").read_bytes(),before)
        self.cli("report",w)
        result = read(w/"final/report.json")
        self.assertEqual(len(result["resolutions"]),2)
        self.assertEqual(live,(w/"final/brief.txt").read_bytes())
        self.assertEqual(result["reviewer"]["heard"],[])
        self.assertEqual(result["reviewer"]["seen"],[])

    def test_local_stays_detector_only(self):
        self.start("local")
        self.cli("record",self.w,"--source","human","--measured","--fix","1","mismatch",code=1)
        self.cli("review",self.film,"--mode","speech","--visual-only","--out",self.root/"conflict",code=2)
