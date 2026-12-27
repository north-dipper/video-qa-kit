"""Regression tests for measurements made without picture or listening receipts."""
from contextlib import redirect_stdout, redirect_stderr
from fractions import Fraction
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from vqa import alignment, cli, narration, render, revision, speech
from vqa.media import FFmpeg, Timeline


def word(text, start, end):
    return dict(text=text, start=start, end=end)


def read(path):
    return json.loads(path.read_bytes())


class StemTiming(unittest.TestCase):
    def setUp(self):
        self.t = Timeline(np.arange(72)/24, 3., 320, 180, Fraction(24), 0., True)
        self.x = np.ones(3*alignment.RATE, dtype="f") * .1

    def timed(self, mixed, voice):
        log = []
        with patch.object(alignment, "refine", side_effect=lambda power,a,b: (a,b)):
            items = speech.inspect(self.t, [word("read",1.,2.)], ["read"],
                                   [word("read",*mixed)], self.x, [self.x,self.x*0], 17,
                                   voice_words=[word("read",*voice)],timings=log)
        return items, log[0]

    def test_voice_time_wins_even_when_text_matches_in_both(self):
        items, timing = self.timed((.64,1.6),(.8,1.8))
        self.assertEqual(items,[])
        self.assertEqual(timing["source"],"stem")
        self.assertEqual(timing["offsets"],[.2,.2])
        items, timing = self.timed((.8,1.8),(.65,1.65))
        self.assertEqual(items[0]["timing_source"],"stem")
        self.assertEqual(items[0]["offsets"],[.35,.35])

    def test_conflicting_timestamps_are_not_sync_faults(self):
        items, timing = self.timed((.8,2.5),(.9,2.))
        self.assertEqual(items,[])
        self.assertTrue(timing["conflict"])
        note, = narration.timing_notes({"timings":[timing]},False)
        self.assertIn("时间来源不一致",note)
        items, timing = self.timed((.8,2.3),(.9,2.))
        self.assertFalse(timing["conflict"])

    def test_reuse_only_matching_phrases_not_a_changed_word(self):
        old = [word("one",0,.3),word("two",.3,.6),word("right",2,2.5)]
        new = [word("one",0,.35),word("write",2.01,2.51)]
        changed = self.x.copy()
        changed[7000] = 0
        words, reuse = narration.reuse_phrases(old,new,[(self.x,changed)])
        self.assertEqual(words,[new[0],old[-1]])
        self.assertEqual(reuse[0]["recognized"],[new[-1]])
        # One changed sample of backing audio must prevent reusing the mix.
        bed = self.x.copy()
        bed[34000] = 0
        self.assertEqual(narration.reuse_phrases(old,new,[(self.x,changed),(self.x,bed)]),(new,[]))
        self.assertEqual(narration.reuse_phrases(old,new,[(self.x,self.x[:9500])])[0][-1],new[-1])

    def test_no_reuse_across_missing_audio_or_speech(self):
        old = [word("was",0,.2)]
        self.assertEqual(narration.reuse_phrases(old,[],[(self.x,self.x)]),([],[]))
        self.assertEqual(narration.reuse_phrases([],old,[(self.x,self.x)]),(old,[]))

    def test_target_headroom_and_localized_notes(self):
        note, = render.loudness_note(dict(target_lufs=-16, loudness_lufs=-23.8,true_peak_dbtp=-3.2), False)
        self.assertIn("+7.8",note)
        self.assertIn("削波",note)
        self.assertEqual(render.loudness_note(dict(loudness_lufs=-23.8), True),[])
        self.assertNotIn("audio_visual_events",render.check_name("audio_visual_events：未试听",False))

    def test_all_changes_are_accounted_for(self):
        before = [word(str(i),i,i+.5) for i in range(7)]
        after = [word(str(i),i+.5,i+1.) for i in range(7)]
        data = dict(speech=dict(new={"gaps":[]},narration=[],subtitles=speech.delta(before,after,0)))
        self.assertIn("这 7 处的起止时间都推后了 0.5 秒。",speech.describe_changes(data,False,short=True))
        after[-1]["end"] += .2
        data["speech"]["subtitles"] = speech.delta(before,after,0)
        notes = speech.describe_changes(data,True,short=True)
        self.assertEqual(sum(n.startswith("From ") for n in notes),7)

    def test_weak_or_changed_evidence_cannot_close(self):
        data = dict(speech=dict(new={"checked":["speech_text"]}), common_segment=[0.,3.])
        old = dict(segment=[1.,2.],type="subtitle_sync",status="unconfirmed",measurement=True)
        for key,row in [("issue:1",old),("new:1",dict(old,status="fixed")),
                        ("issue:1",dict(old,status="fixed",measurement=False))]:
            with self.assertRaises(ValueError):
                revision.measured_decision(data,[(key,row)],"fixed","no proof","engineering")
        with self.assertRaises(ValueError):
            revision.measured_decision(data,[("new:1",dict(type="speech_text"))],
                                       "present","only ASR","engineering")


class RevisionCLI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.clip = self.root/"cut.mkv"
        ff = FFmpeg(os.getenv("FFMPEG","ffmpeg"))
        ff.run("-f","lavfi","-i","testsrc2=s=160x96:r=24:d=4","-f","lavfi","-i",
               "sine=frequency=420:sample_rate=16000:d=4","-threads",1,"-c:v","libx264","-c:a","pcm_s16le",self.clip)
        self.script = self.root/"words.txt"
        self.script.write_text("first\nsecond",encoding="utf-8")
        self.old, self.new = self.root/"old.srt", self.root/"new.srt"
        self.words = [word("first",.2,1.2),word("second",2.,3.)]
        self.old.write_text(alignment.srt([word("first",.7,1.7),word("second",2.5,3.5)]))
        self.new.write_text(alignment.srt(self.words))
        self.opts = ["--mode","speech","--speech-language","en","--speech-model",self.root]

    def call(self,*args,code=0):
        out,err = StringIO(),StringIO()
        with patch.object(sys,"argv",["vqa",*map(str,args)]),redirect_stdout(out),redirect_stderr(err), \
             patch.object(speech,"find_spec",return_value=True),patch.object(alignment,"load_model",return_value=object()), \
             patch.object(alignment,"recognize",return_value=self.words), \
             patch.object(alignment,"refine",side_effect=lambda power,a,b: (a,b)):
            self.assertEqual(cli.main(),code,err.getvalue())

    def test_record_fixed_and_carry_through_next_revision(self):
        work,changes,again = [self.root/k for k in ("first","second","third")]
        self.call("review",self.clip,*self.opts,"--script",self.script,"--subtitles",self.old,"--out",work)
        self.call("record",work,"--source","engineering","--measured","--probe","probe:1","probe:2",
                  "--action","fix","--reason","One adjustment")
        self.call("report",work)
        for name in ("report.md","report.html","brief.txt"):
            self.assertEqual((work/"final"/name).read_text(encoding="utf-8").count("One adjustment"),1)
        base = ["diff",self.clip,self.clip,*self.opts,"--script",self.script,self.script]
        self.call(*base,"--subtitles",self.old,self.new,"--issues",work,"--out",changes)
        rec = ["record",changes,"--source","engineering","--measured","--issue","issue:1","issue:2",
               "--reason","Both retimed","--verdict"]
        for wrong in (["present"],["dismissed"],["fixed","--heard","not-played.wav"]):
            self.call(*rec,*wrong,code=1)
            self.assertFalse((changes/"review.json").exists())
        self.call(*rec,"fixed")
        self.call(*rec,"fixed",code=1)
        self.call("report",changes,"--lang","en")
        result = read(changes/"final/diff.json")
        self.assertEqual([r["status"] for r in result["findings"]], ["fixed"]*2)
        self.assertTrue(all(r["basis"]=="measurement" for r in result["findings"]))
        self.assertEqual(result["reviewer"]["heard"],[])
        self.assertFalse(list(changes.rglob("*.png")))
        for file in ("brief.txt","report.md"):
            note = (changes/"final"/file).read_text(encoding="utf-8")
            self.assertIn("Picture not reviewed",note)
            self.assertEqual(note.count("Both retimed"),1)
        self.call(*base,"--subtitles",self.new,self.old,"--issues",changes,"--out",again)
        self.assertEqual(read(again/"diff.json")["findings"],[])
        newrec = ["record",again,"--source","engineering","--measured","--issue","new:1","new:2",
                  "--reason","Offsets returned","--verdict"]
        self.call(*newrec,"fixed",code=1)
        self.call(*newrec,"present")
        self.call("report",again)
        carried = read(again/"final/issues.json")
        self.assertEqual(len(carried["issues"]),2)
        self.assertTrue(all(r["basis"]=="measurement" for r in carried["issues"]))
        self.assertIn("依据测量复核",(again/"final/brief.txt").read_text(encoding="utf-8"))

    def test_picture_issue_is_never_silently_closed(self):
        issues = self.root/"issues.json"
        issues.write_text('[{"type":"black_frames","frame":2}]')
        w = self.root/"partial"
        self.call("diff",self.clip,self.clip,"--issues",issues,"--mode","speech","--out",w)
        self.assertEqual(read(w/"diff.json")["findings"][0]["status"],"unconfirmed")
        self.call("record",w,"--source","engineering","--measured","--issue","issue:1",
                  "--reason","not seen","--verdict","fixed",code=1)
        self.call("report",w,"--lang","en")
        self.assertIn("Prior issue kept open",(w/"final/report.md").read_text(encoding="utf-8"))

    def test_status_target_and_no_picture_receipts(self):
        work = self.root/"audio"
        self.call("review",self.clip,*self.opts,"--subtitles",self.old,
                  "--target-lufs","-16","--out",work)
        self.call("record",work,"--source","engineering","--measured","--probe","probe:1",
                  "--action","decide","--status","unconfirmed","--reason","Check timing")
        self.call("record",work,"--unchecked","audio_visual_events：没有试听")
        self.call("report",work)
        note = (work/"final/brief.txt").read_text(encoding="utf-8")
        self.assertIn("-16 LUFS",note)
        self.assertIn("人声时间",note)
        self.assertNotIn("audio_visual_events",note)
        self.assertIn("没有试听",note)
