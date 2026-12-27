"""No account, speech weights or private clips required."""
from fractions import Fraction
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from vqa import alignment as al, speech as sp
from vqa.media import FFmpeg, Timeline


def cue(text, a=0., b=1.):
    return dict(text=text, start=a, end=b)


class SpeechChecks(unittest.TestCase):
    def setUp(self):
        self.t = Timeline(np.arange(72)/24, 3., 320, 180, Fraction(24), 0., True)
        self.x = np.zeros(3*al.RATE)
        self.x[al.RATE:al.RATE*2] = .15
        self.words = [cue("分", 1., 1.5), cue("开", 1.5, 2.)]
        self.cues = [cue("分开", 1., 2.)]

    def items(self, text="分开", **kwargs):
        args = dict(cues=self.cues, script=[text], words=self.words, x=self.x,
                    stems=None, cps=8)
        return sp.inspect(self.t, **{**args, **kwargs})

    def test_clean_and_script_disagrees_with_both(self):
        self.assertEqual(self.items(), [])
        items = self.items("分明")
        self.assertEqual([r["type"] for r in items], ["subtitle_script", "speech_text"])
        self.assertTrue(all(r["expected"]=="明" and r["actual"]=="开" for r in items))

    def test_timing_compares_both_edges(self):
        with patch.object(al, "refine", return_value=(1., 2.)):
            self.assertFalse(self.items(cues=[cue("分开", .7, 2.3)]))
            for a,b in [(.69,2), (1,2.31), (1.5,2.5)]:
                self.assertEqual(self.items(cues=[cue("分开",a,b)])[0]["type"], "subtitle_sync")

    def test_too_fast_and_outside(self):
        self.assertIn("subtitle_speed",[i["type"] for i in self.items(cues=[cue("分开",1,1.2)])])
        item, = self.items(cues=[cue("分开",5,6)],words=None)
        self.assertEqual(item["type"], "subtitle_bounds")
        self.assertEqual(item["frames"], [71])

    def test_missing_sentence_and_removed_word(self):
        c = [cue("分", .1,.6),cue("开",2,2.6)]
        item, = self.items("分两次开", cues=c, words=None)
        self.assertEqual(item["segment"],[.6,2])
        self.assertEqual(item["expected"],"两次")
        self.assertEqual(self.items(words=self.words[1:])[0]["type"],"speech_text")

    def test_shared_character_does_not_anchor_at_zero(self):
        self.assertEqual(list(sp.compare_text(list("有路灯了"),list("有灯塔了"))),[(1,3,1,3)])
        self.assertEqual(sp.cue_range(self.words,1,1),(1.,2.))

    def test_speech_alone_does_not_invent_an_expected_transcript(self):
        self.assertEqual(self.items(cues=[],script=[]),[])

    def test_masking_only_measures_active_bins(self):
        bed = np.zeros_like(self.x)
        bed[:al.RATE] = .5
        self.assertEqual(sp.level_alerts(self.x, bed), [])
        bed[al.RATE:2*al.RATE] = .3
        self.assertEqual(sp.level_alerts(self.x, bed), [[1., 2., 6.0]])
        with self.assertRaises(ValueError):
            sp.level_alerts(self.x, bed[:-al.RATE])

    def test_deltas(self):
        older = [cue("a",0,1),cue("b",2,3)]
        newer = [cue("a",0,1),cue("z",1,2),cue("b",2,3)]
        self.assertEqual([e["kind"] for e in sp.delta(older,newer,0)], ["insert"])
        self.assertFalse(sp.delta(older,[cue("a",.1,1.1),older[1]],.3))
        self.assertEqual(sp.delta(older,[cue("a",.1,1.1),older[1]],0)[0]["kind"],"timing")

    def test_srt_utf8_bom_and_invalid_intervals(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/"test.srt"
            path.write_bytes(b"\xef\xbb\xbf1\r\n00:00:00,100 --> 00:00:02,300\r\n<i>Go</i>\r\nhome")
            self.assertEqual(sp.subtitles(path),[cue("Go home",.1,2.3)])
            for bad in ["", "00:01:00,100 --> 00:00:01,000", "00:00:00,000 --> 00:61:00,000"]:
                path.write_text(bad+"\nGo")
                with self.assertRaises(ValueError):
                    sp.subtitles(path)

    def test_alignment_marks_missing_and_estimated_units(self):
        seg = SimpleNamespace(words=[SimpleNamespace(start=1.,end=2.,word="分开")])
        model = SimpleNamespace(transcribe=lambda x, **kwargs: ([seg],None))
        tokens = al.recognize(model,self.x,"zh")
        self.assertTrue(all(t["estimated"] for t in tokens))
        self.assertEqual(tokens[0]["end"],1.5)
        result, = al.align(["分两次开"],tokens,self.x)
        self.assertIsNone(result["units"][1]["start"])
        self.assertEqual(result["matched"],2)

    def test_english_and_chinese_script(self):
        self.assertEqual(al.tokens("A small boat!"),["a","small","boat"])
        self.assertEqual(al.tokens("你好，２０２６。"),["你","好","2026"])
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"script.txt"
            path.write_text("One. Two!\n第一句。第二句！",encoding="utf-8")
            self.assertEqual(al.read_script(path),["One.","Two!","第一句。","第二句！"])

    def test_padding_and_wrapping(self):
        lines=[cue("山"*9+"，"+"林"*10,.3,.8),cue("Hi",1.4,2.8)]
        caps,actions=al.schedule(lines,3.)
        self.assertEqual(caps[0]["text"],"山"*9+"，\n"+"林"*10)
        self.assertGreaterEqual(caps[0]["end"]-caps[0]["start"],1-1e-6)
        self.assertEqual(actions[0]["end"],actions[1]["start"])
        self.assertIn("00:00:01,340",al.srt(caps))
        with self.assertRaises(ValueError):
            al.schedule([cue("a",0,.1),cue("b",.2,.3)],.5)
        with self.assertRaises(ValueError):
            al.layout("江"*33)

    def test_local_directory_only(self):
        with tempfile.TemporaryDirectory() as root, self.assertRaisesRegex(ValueError,"model.bin"):
            al.load_model(Path(root))

    def test_uninstalled_speech_dependency_is_a_gap(self):
        args=SimpleNamespace(speech_model=Path("offline"),speech_language="zh")
        with patch.object(sp, "find_spec", return_value=None):
            rows, scope=sp.scan(None,None,self.t,args)
        self.assertFalse(rows)
        self.assertIn(sp.MISSING,scope["gaps"])
        self.assertIn("speech_text",scope["unchecked"])
        self.assertNotIn("speech_text",scope["checked"])

    def test_old_subtitle_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"subtitle.srt"
            path.write_text(al.srt(self.cues), encoding="utf-8")
            args=SimpleNamespace(speech_language="zh",subtitles=(path,path))
            old=SimpleNamespace(t=self.t,path=None,findings=[],prior_inputs={"subtitles":"unrelated"})
            new=SimpleNamespace(t=self.t,path=None,findings=[])
            with self.assertRaisesRegex(ValueError,"Old subtitles"):
                sp.compare_cuts(None,args,old,new)

    def test_only_reproduced_offsets_can_close(self):
        item, = self.items(cues=[cue("分开",1.5,2.5)])
        issue = dict(item, measurement=True)
        detail = dict(pcm_sha256="pcm", words=self.words, max_cps=8, inputs={}, cues=self.cues)
        old = SimpleNamespace(t=self.t, prior_inputs={"subtitles":"old"}, findings=[item], speech=detail)
        new = SimpleNamespace(t=self.t, findings=[], speech=dict(detail))
        self.assertEqual(sp.timing_verdict(issue,old,new)[0],"fixed")
        new.findings.append(item)
        self.assertEqual(sp.timing_verdict(issue,old,new)[0],"present")
        new.findings.clear()
        for change in (dict(pcm_sha256="other"),dict(words=[]),dict(cues=[]),dict(max_cps=9)):
            new.speech=dict(detail, **change)
            self.assertIsNone(sp.timing_verdict(issue,old,new))
        new.speech=detail
        self.assertIsNone(sp.timing_verdict(dict(issue,measurement=False),old,new))

    def test_spoken_summary_keeps_full_detail_in_report(self):
        from vqa.render import spoken_groups
        rows=[]
        for i in range(2):
            rows.extend(self.items(cues=[cue("分开",1.5,2.5)]))
        groups=list(spoken_groups(dict(findings=rows,lang="zh")))
        self.assertEqual(len(groups),1)
        self.assertIn("整轨偏移",groups[0][1])
        self.assertEqual(len(groups[0][0]),2)


class Sidecars(unittest.TestCase):
    def test_without_recognizer_and_same_video_new_srt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            ff=FFmpeg(os.environ.get("FFMPEG","ffmpeg"))
            film=root/"sample.mp4"
            ff.run("-f","lavfi","-i","testsrc2=s=192x128:r=24:d=3","-c:v","libx264",film)
            c,d,s=root/"a.srt",root/"b.srt",root/"read.txt"
            c.write_text(al.srt([cue("Wait",0,1)]))
            d.write_text(al.srt([cue("Later",.5,.7)]))
            s.write_text("Wait")
            def cli(*args):
                return subprocess.run([sys.executable,"-B","-m","vqa",*map(str,args)],
                                      check=True,capture_output=True,timeout=60)
            w=root/"report"
            cli("review",film,"--subtitles",d,"--script",s,"--mode","local","--out",w)
            data=json.loads((w/"report.json").read_bytes())
            self.assertIn("subtitle_sync",data["unchecked"])
            self.assertIn("subtitle_script",data["checked"])
            self.assertEqual({r["type"] for r in data["findings"]},{"subtitle_script","subtitle_speed"})
            diff=root/"diff"
            cli("diff",film,film,"--subtitles",c,d,"--script",s,s,"--out",diff,"--lang","en")
            self.assertIn("Subtitle changes", (diff/"brief.txt").read_text(encoding="utf-8"))
            self.assertEqual(json.loads((diff/"diff.json").read_bytes())["speech"]["subtitles"][0]["kind"],"replace")
            cli("report",diff,"--lang","zh")
            self.assertIn("字幕有", (diff/"final/brief.txt").read_text(encoding="utf-8"))
