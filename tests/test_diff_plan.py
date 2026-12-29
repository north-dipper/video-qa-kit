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
        return p

    def test_intentional_tail_only_exempts_the_original_span(self):
        ff = FFmpeg(os.getenv("FFMPEG", "ffmpeg"))
        project = self.root / "closing card"
        project.mkdir()
        cuts = [project/f"v{i}.mp4" for i in range(1, 4)]
        for dest, start in zip(cuts, (72, 60, 72)):
            # Frame 20 repeats by mistake. The planned card is [3, 4).
            lum = f"if(gte(N,{start}),175,if(eq(N,20),69,50+N))"
            ff.run("-f","lavfi","-i",f"nullsrc=s=160x90:d=4:r=24,geq=lum='{lum}':cb=128:cr=128",
                   "-c:v","libx264","-threads",1,"-qp",0,dest)
        first, second, last = [p.with_suffix(".mp4.vqa") for p in cuts]
        self.cli("review", cuts[0], "--mode", "local")
        original = (first/"brief.txt").read_bytes()
        self.cli("record", first, "--source", "human", "--dismiss", "2", "Closing card")
        self.assertEqual((first/"history/brief-0001.txt").read_bytes(), original)
        summary = (first/"brief.txt").read_text(encoding="utf-8")
        self.assertIn("未看画面，按使用者说明", summary)
        self.assertIn("3 至 4 秒", summary)
        self.assertIn("0.8333", summary)
        self.cli("report", first, "--lang", "en")
        data = json.loads((first/"final/report.json").read_bytes())
        self.assertEqual([r["frames"] for r in data["findings"]], [[20]])
        self.assertEqual(data["dismissed"][0]["basis"], "declaration")
        self.assertEqual(data["coverage"]["viewed"], 0)
        self.assertIn("No viewing logged", (first/"brief.txt").read_text(encoding="utf-8"))
        self.cli("review", cuts[1], "--mode", "local")
        data = json.loads((second/"diff.json").read_bytes())
        self.assertEqual(data["intentional_holds"], [dict(type="freeze",segment=[3,4])])
        old, = data["findings"]
        self.assertEqual((old["frames"], old["status"]), ([20], "present"))
        extra, = data["new_findings"]
        self.assertEqual(extra["segment"], [2.5, 3])
        self.assertEqual(extra["frames"], list(range(60,72)))
        self.assertTrue(extra["points"])
        self.assertTrue(all(60 <= p["new_frame"] < 72 for p in extra["points"]))
        self.cli("review", cuts[2], "--mode", "local")
        data = json.loads((last/"diff.json").read_bytes())
        self.assertEqual([r["status"] for r in data["findings"]], ["present", "fixed"])
        self.assertFalse(data["new_findings"])

        # A different editorial choice in cut two, recorded directly on the diff.
        note = ["--issue","new:1","--verdict","dismissed","--reason","Longer credits"]
        self.cli("record", second, "--source", "ai:test", *note, ok=False)
        self.cli("record", second, "--source", "human", *note, "--heard", "source", ok=False)
        self.cli("record", second, "--source", "human", *note)
        self.assertIn("按使用者说明", (second/"brief.txt").read_text(encoding="utf-8"))
        self.cli("report", second, "--lang", "en")
        self.assertIn("no viewing logged", (second/"brief.txt").read_text(encoding="utf-8"))
        kept, = json.loads((second/"final/issues.json").read_bytes())["issues"]
        self.assertEqual(kept["frames"], [20])
        self.cli("record", second, "--issue", "issue:1", "--verdict", "dismissed",
                 "--reason", "Intentional step", ok=True)
        self.cli("diff", cuts[1], cuts[2], "--issues", second, "--out", project/"again")
        self.assertFalse(json.loads((project/"again/issues.json").read_bytes())["issues"])

    def test_appended_hold_can_be_explained_without_an_old_frame(self):
        ff = FFmpeg(os.getenv("FFMPEG", "ffmpeg"))
        project = self.root/"extra credits"
        project.mkdir()
        for version, duration in [(1,4),(2,4.5)]:
            path = project/f"v{version}.mp4"
            ff.run("-f","lavfi","-i",f"nullsrc=s=160x90:r=24:d={duration},"
                   "geq=lum='if(gte(N,72),175,50+N)':cb=128:cr=128",
                   "-c:v","libx264","-threads",1,"-qp",0,path)
            self.cli("review", path, "--mode", "local")
            if version == 1:
                self.cli("record", project/"v1.mp4.vqa", "--source","human",
                         "--dismiss","1","End card")
        w = project/"v2.mp4.vqa"
        extra, = json.loads((w/"diff.json").read_bytes())["new_findings"]
        self.assertEqual(extra["segment"], [4,4.5])
        self.assertEqual(extra["frames"], list(range(96,108)))
        flags = ["--source","human","--issue","new:1","--reason","Longer credits"]
        self.cli("record", w, *flags, "--verdict","fixed",ok=False)
        self.cli("record", w, *flags, "--verdict","dismissed")
        self.cli("report", w)
        self.assertFalse(json.loads((w/"final/issues.json").read_bytes())["issues"])
        self.assertIn("未看画面", (w/"brief.txt").read_text(encoding="utf-8"))

    def test_local_explanation_cannot_claim_a_review_or_hide_other_alerts(self):
        w = self.root/"local-hold"
        self.cli("review", self.flash, "--mode", "local", "--out", w)
        items = json.loads((w/"report.json").read_bytes())["findings"]
        ids = {r["type"]:r["id"].split(":")[1] for r in items}
        hold, flash = ids["freeze"], ids["flash_frame"]
        before = (w/"brief.txt").read_bytes()
        dismiss = ["--dismiss", hold, "Intentional"]
        for bad in (["--source","engineering",*dismiss], ["--source","ai:test",*dismiss],
                    [*dismiss,"--approve"], [*dismiss,"--checked","visual_semantics"],
                    [*dismiss,"--seen","probe/frame-00000014.png"], ["--dismiss",hold," "],
                    [*dismiss,"--dismiss",flash,"Other"], [*dismiss,*dismiss],
                    ["--fix",hold,"Wrong mode"], [*dismiss,"--measured"]):
            self.cli("record", w, "--source", "human", *bad, ok=False)
            self.assertFalse((w/"review.json").exists())
            self.assertEqual((w/"brief.txt").read_bytes(), before)
        self.cli("record", w, "--source", "human", *dismiss)
        self.cli("record", w, *dismiss, ok=False)
        receipt = json.loads((w/"review.json").read_bytes())
        receipt["approve"] = True
        forged = self.root/"bad-approval.json"
        forged.write_text(json.dumps(receipt),encoding="utf-8")
        self.cli("report", w, "--review", forged, ok=False)
        scan = w/"probe/findings.json"
        scan.write_bytes(scan.read_bytes()+b" ")
        self.cli("report", w, ok=False)

    def test_split_holds_preserve_only_uncovered_frames(self):
        from types import SimpleNamespace
        import numpy as np
        from vqa.diff import added_events
        def event(start, end):
            return dict(type="freeze", segment=[start/24, end/24], frames=list(range(start,end)))
        def cut(*pairs):
            return SimpleNamespace(t=SimpleNamespace(times=np.arange(120)/24), intentional_holds=[],
                                   findings=[event(a,b) for a,b in pairs])
        old = cut((1,30),(50,90))
        self.assertEqual(list(added_events(old,cut((0,91)))), [])
        old.intentional_holds = old.findings
        merged = cut((0,91))
        added = list(added_events(old, merged))
        self.assertEqual([r["frames"] for r in added], [[0],list(range(30,50)),[90]])
        self.assertEqual([h["segment"] for h in merged.intentional_holds],
                         [h["segment"] for h in old.intentional_holds])
        shorter = cut((2,28))
        self.assertEqual(list(added_events(old,shorter)), [])
        self.assertEqual(shorter.intentional_holds, [dict(type="freeze",segment=[2/24,28/24])])
        self.assertEqual([r["frames"] for r in added_events(shorter,cut((1,30)))], [[1],[28,29]])
        self.assertEqual(list(added_events(old,cut((2,28),(50,90)))), [])
        self.assertEqual(list(added_events(old,cut((90,120)))), [event(90,120)])

    def test_numbered_cuts_use_live_records_and_keep_history(self):
        project = self.root / "numbered"
        project.mkdir()
        old, new, last = [project / f"two words-v{n:02d}.mp4" for n in [8,9,10]]
        for src, dest in [(self.flash, old), (self.base, new), (self.detail, last)]:
            dest.write_bytes(src.read_bytes())
        run = self.cli("review",old)
        original = project / (old.name+".vqa")
        findings = json.loads((original/"report.json").read_bytes())["findings"]
        key = next(r["id"] for r in findings if r["type"]=="flash_frame")
        self.assertIn(key,run.stdout)
        self.cli("record",original,"--source","engineering","--seen","1-2",
                 "--fix",key.split(":")[1],"Review the brief white exposure")
        self.cli("review",new)
        second = project / (new.name+".vqa")
        data = json.loads((second/"diff.json").read_bytes())
        flash = next(r for r in data["findings"] if r["type"]=="flash_frame")
        self.assertEqual(flash["reported_by"],"engineering")
        self.assertEqual(flash["reason"],"Review the brief white exposure")
        self.cli("review",last,"--lang","en")
        third = project / (last.name+".vqa")
        self.assertEqual(len(json.loads((third/"issues.json").read_bytes())["history"]),2)
        self.assertIn("Across 3 cuts",(third/"brief.txt").read_text(encoding="utf-8"))
        self.cli("review",new,"--out",project/"independent")
        self.assertTrue((project/"independent/report.html").is_file())
        self.cli("review",new,ok=False)
        self.assertEqual(json.loads((second/"diff.json").read_bytes()),data)

    def test_no_guessing_across_projects_or_changed_files(self):
        project = self.root / "unrelated"
        project.mkdir()
        old, new, other = [project / name for name in ("v1.mp4","v2.mp4","else-v2.mp4")]
        old.write_bytes(self.flash.read_bytes())
        new.write_bytes(self.detail.read_bytes())
        other.write_bytes(self.base.read_bytes())
        self.cli("review",old,"--mode","local")
        self.cli("review",other,"--mode","local")
        self.assertTrue((project/"else-v2.mp4.vqa/report.html").is_file())
        self.cli("diff",old,other,"--out",project/"paired")
        data = json.loads((project/"paired/diff.json").read_bytes())
        self.assertIn("flash_frame",[r["type"] for r in data["findings"]])
        old.write_bytes(self.base.read_bytes())
        self.assertIn("different old video", self.cli("review",new,ok=False).stderr)
        self.assertFalse(list((project/"v2.mp4.vqa").iterdir()))
        old.unlink()
        self.assertIn("missing", self.cli("review",new,ok=False).stderr)
        for label in ["v9", "v09"]:
            (project/(label+".mp4.vqa")).mkdir()
        self.assertIn("Two earlier reports",self.cli("review",project/"v10.mp4",ok=False).stderr)

    def test_reject_type_typo_before_comparison(self):
        path = self.root / "typo.json"
        path.write_text('[{"type":"black_frame","frame":11}]')
        out = self.root/"typo"
        err = self.cli("diff", self.flash, self.base, "--issues", path, "--out", out, ok=False)
        self.assertIn("Issue 1", err.stderr)
        self.assertIn("Did you mean black_frames?", err.stderr)
        self.assertIn("flash_frame", err.stderr)
        self.assertFalse(list(out.iterdir()))
        path.write_text('[{"type":"visual","segment":[1,2],"frame":0}]')
        err = self.cli("diff", self.flash, self.base, "--issues", path, "--out", out, ok=False)
        self.assertIn("Frame outside", err.stderr)

    def test_revision_receipts_cannot_close_unrelated_or_unseen_rows(self):
        folder = self.root/"decisions"
        data = self.compare(self.flash, self.detail, [
            {"type": "text_cut", "frame": 30}, {"type": "flash_frame", "frame": 14}], "decisions")
        row, flash = data["findings"]
        file, other = row["evidence"][0], flash["evidence"][0]
        self.assertEqual(row["status"], "unconfirmed")
        args = ("--source", "ai:test", "--issue", "issue:1", "--verdict", "fixed",
                "--reason", "Restored lettering. [link](https://example.org/)")
        self.assertIn(file, self.cli("record", folder, *args, "--evidence", file, ok=False).stderr)
        self.cli("record", folder, *args, "--seen", other, "--evidence", other, ok=False)
        self.cli("record", folder, *args, "--seen", "../x.png", "--evidence", "../x.png", ok=False)
        self.assertFalse((folder/"review.json").exists())
        self.cli("record", folder, *args, "--seen", file)
        original = (folder/"review.json").read_bytes()
        self.cli("record", folder, *args, "--evidence", file, ok=False)
        self.assertEqual(original, (folder/"review.json").read_bytes())
        self.cli("report", folder)
        out = folder/"final"
        final = json.loads((out/"diff.json").read_bytes())["findings"][0]
        self.assertEqual((final["status"], final["source"]), ("fixed", "ai:test"))
        self.assertEqual(final["automatic"]["status"], "unconfirmed")
        self.assertEqual(json.loads((folder/"diff.json").read_bytes()), data)
        self.assertIn("Restored lettering", (out/"brief.txt").read_text(encoding="utf-8"))
        self.assertNotIn("[link](", (out/"report.md").read_text(encoding="utf-8"))
        self.assertEqual((out/file).read_bytes(), (folder/file).read_bytes())
        self.cli("report", folder, "--lang", "en", "--out", folder/"translated")
        self.assertNotRegex((folder/"translated/diff.json").read_text(encoding="utf-8"), r"[\u4e00-\u9fff]")
        self.assertEqual(json.loads((out/"issues.json").read_bytes())["issues"], [])
        self.cli("report", folder, "--out", folder/"gate", "--require-ready", ok=False)
        (folder/file).write_bytes(b"replaced")
        self.cli("report", folder, "--out", folder/"changed", ok=False)
        self.assertFalse(list((folder/"changed").iterdir()))

    def test_three_edits_remove_fixed_and_carry_new_black_run(self):
        ff = FFmpeg(os.getenv("FFMPEG", "ffmpeg"))
        movies = []
        for i, effect in enumerate([",drawbox=color=white:t=fill:enable='eq(n,24)'",
                                    ",drawbox=color=black:t=fill:enable='between(n,43,48)'", ""]):
            dest = self.root / f"edit{i}.mp4"
            ff.run("-f", "lavfi", "-i", f"nullsrc=s=160x90:d=3:r=24,geq=lum='60+N':cb=128:cr=128{effect}",
                   "-c:v", "libx264", "-threads", 1, "-g", 1, "-crf", 10, dest)
            movies.append(dest)
        v1, v2, v3 = movies
        a, b = self.root/"first-diff", self.root/"next-diff"
        self.cli("review", v1, "--out", self.root/"source")
        self.cli("diff", v1, v2, "--issues", self.root/"source/report.json", "--out", a)
        comparison = json.loads((a/"diff.json").read_bytes())
        self.assertEqual(comparison["findings"][0]["status"], "fixed")
        fresh, = comparison["new_findings"]
        self.assertEqual(fresh["status"], "pending")
        self.assertEqual([pt["new_frame"] for pt in fresh["points"]],list(range(43,49)))
        sheet, = fresh["evidence"]
        self.assertTrue(sheet.startswith("pairs-"))
        self.assertEqual({p["file"] for p in fresh["points"]},{sheet})
        self.assertEqual((a/"report.md").read_text(encoding="utf-8").count("]("+sheet+")"),1)
        self.assertEqual(len(list(a.glob("*.png"))),2)
        # Each old/new pair has two 360px panels. Inspect their centres,
        # including one unaffected presentation on either side of the event.
        def black_panels(path, side):
            raw = subprocess.check_output([os.getenv("FFMPEG","ffmpeg"),"-v","error","-i",str(path),
                                           "-frames:v","1","-pix_fmt","gray","-f","rawvideo","-"])
            self.assertEqual(len(raw),1462*976)
            return [i for i in range(8)
                    if raw[(i//2*248+102)*1462+i%2*739+side*363+180]<16]
        self.assertEqual(black_panels(a/sheet,0),[])
        self.assertEqual(black_panels(a/sheet,1),[1,2,3,4,5,6])
        self.assertLessEqual(fresh["mean_luma_range"][1], 16)
        next_list = json.loads((a/"issues.json").read_bytes())
        self.assertEqual(next_list["sha256"], comparison["new"]["sha256"])
        event, = next_list["issues"]
        self.assertEqual((event["type"], event["frames"]), ("black_frames", list(range(43, 49))))
        self.cli("diff", v1, v3, "--issues", a/"issues.json", "--out", self.root/"stale", ok=False)
        self.cli("diff", v2, v3, "--issues", a/"diff.json", "--out", self.root/"wrong-file", ok=False)
        self.cli("diff", v2, v3, "--issues", a/"issues.json", "--out", b)
        self.assertEqual(json.loads((b/"issues.json").read_bytes())["issues"], [])
        self.assertEqual(json.loads((b/"diff.json").read_bytes())["findings"][0]["status"], "fixed")
        summary = (b/"brief.txt").read_text(encoding="utf-8")
        self.assertIn("黑场", summary)
        self.assertIn("已修复闪白", summary)
        self.assertIn("共对照 3 版", summary)
        self.assertEqual(summary.count("闪白"), 1)
        self.assertEqual(json.loads((b/"issues.json").read_bytes())["history"][0]["added"], ["black_frames"])
        self.assertNotIn("淡入淡出", summary)
        # Verify all six points of the same
        # measurement from a single indexed sheet of the corrected cut.
        self.assertEqual(len(json.loads((b/"diff.json").read_bytes())["findings"][0]["points"]), 6)
        only, = (p.name for p in b.glob("*.png"))
        self.assertEqual(black_panels(b/only,0),[1,2,3,4,5,6])
        self.assertEqual(black_panels(b/only,1),[])
        self.assertEqual(json.loads((b/"queue.json").read_bytes())["next"][0]["path"],only)
        self.assertEqual((b/"report.md").read_text(encoding="utf-8").count("]("+only+")"),1)
        self.cli("report",b,"--out",b/"en","--lang","en")
        self.assertEqual((b/"en/report.md").read_text(encoding="utf-8").count("]("+only+")"),1)
        extra = "extra/recheck/sheet-001.png"
        self.cli("frames", v3, "--frames", "42-49", "--sheet", 4, "--no-stills", "--out", b/"extra/recheck")
        self.cli("record", b, "--source", "ai:test", "--seen", extra, "--issue", "issue:1",
                 "--verdict", "fixed", "--evidence", extra, "--reason", "All six frames have returned.")
        self.cli("report", b)
        reviewed = json.loads((b/"final/diff.json").read_bytes())
        self.assertEqual(reviewed["findings"][0]["review_evidence"], [extra])
        self.assertEqual(reviewed["reviewer"]["seen"], [extra])
        self.assertIn(extra, (b/"final/report.md").read_text(encoding="utf-8"))
        self.assertEqual((b/"final"/extra).read_bytes(), (b/extra).read_bytes())
        self.assertIn("All six frames", (b/"final/brief.txt").read_text(encoding="utf-8"))
        index = b/"extra/recheck/index.json"
        prior = index.read_bytes()
        index.write_bytes(prior+b" ")
        self.cli("report", b, "--out", b/"changed-index", ok=False)
        index.write_bytes(prior)
        (b/extra).write_bytes(b"wrong")
        self.cli("report", b, "--out", b/"changed-sheet", ok=False)
        self.cli("report", a)
        stale = (a/"final/issues.json").read_bytes()
        proof = fresh["evidence"]
        args = ("--source", "human", "--issue", "new:1", "--reason", "Intentional blackout")
        self.cli("record", a, *args, "--verdict", "fixed", "--seen", *proof, "--evidence", *proof, ok=False)
        self.cli("record", a, *args, "--verdict", "dismissed", "--seen", *proof)
        latest = (a/"brief.txt").read_bytes()
        self.assertIn(b"Intentional blackout",latest)
        self.assertNotEqual(latest,(a/"final/brief.txt").read_bytes())
        run = self.cli("report", a)
        self.assertEqual(latest,(a/"final-2/brief.txt").read_bytes())
        self.assertIn("final-2", run.stdout)
        self.assertEqual((a/"final/issues.json").read_bytes(), stale)
        self.assertEqual(json.loads((a/"final-2/issues.json").read_bytes())["issues"], [])
        self.cli("report", a, "--out", a/"final", ok=False)
        # Directory input consults the receipts, even with competing snapshots.
        self.cli("diff", v2, v3, "--issues", a, "--out", self.root/"live")
        self.assertFalse(json.loads((self.root/"live/diff.json").read_bytes())["findings"])

    def test_extra_sheets_bind_cut_region_time_and_seen_receipts(self):
        w = self.root/"supplement"
        self.compare(self.flash, self.detail, [{"type":"visual", "frame":30}], w.name)
        args = ["--source", "human", "--issue", "issue:1", "--verdict", "present",
                "--reason", "Check the new cut against the old cut"]
        def sheet(name, video, ns, *options):
            self.cli("frames", video, "--frames", ns, "--sheet", 3, "--no-stills",
                     "--out", w/"extra"/name, *options)
            return "extra/"+name+"/sheet-001.png"
        old = sheet("old", self.flash, "29-31")
        new = sheet("new", self.detail, "29-31")
        for invalid in (sheet("wrong", self.base, "29-31"), sheet("short", self.detail, "27-29"),
                        sheet("crop", self.detail, "29-31", "--crop", "0,0,60,60")):
            self.cli("record", w, *args, "--seen", old, invalid, "--evidence", old, invalid, ok=False)
        self.cli("record", w, *args, "--seen", new, "--evidence", new, ok=False)
        self.cli("record", w, *args, "--seen", old, "--evidence", old, new, ok=False)
        self.assertFalse((w/"review.json").exists())
        self.cli("record", w, *args, "--seen", old, new, "--evidence", old, new)
        self.cli("report", w)
        reviewed = json.loads((w/"final/diff.json").read_bytes())
        self.assertEqual(reviewed["findings"][0]["status"], "present")
        self.assertEqual(reviewed["findings"][0]["automatic"]["status"], "unconfirmed")
        handoff = json.loads((w/"final/issues.json").read_bytes())
        self.assertIn("detail.mp4", handoff["issues"][0]["reason"])
        self.assertIn("flash.mp4", handoff["issues"][0]["reason"])
        self.assertEqual(reviewed["findings"][0]["verdict"], args[-1])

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
        self.assertIn("内容完全相同", (self.root/"unchanged/brief.txt").read_text(encoding="utf-8"))

    def test_linked_content_needs_review_and_keeps_original_source(self):
        items = [dict(type="flash_frame", frame=14, source="human", linked_visual=True,
                      reason="Also check the cut after this flash")]
        d = self.compare(self.flash,self.base,items,"linked")
        self.assertEqual(d["findings"][0]["status"], "unconfirmed")
        self.assertEqual(d["findings"][0]["reported_by"], "human")
        folder = self.root/"linked"
        self.assertIn("审片人此前登记", (folder/"brief.txt").read_text(encoding="utf-8"))
        handoff = json.loads((folder/"issues.json").read_bytes())
        self.assertEqual(handoff["issues"][0]["source"], "human")
        self.assertTrue(handoff["issues"][0]["linked_visual"])
        handoff["history"][0]["sha256"] = "0"*64
        invalid = self.root/"broken-chain.json"
        invalid.write_text(json.dumps(handoff))
        self.assertIn("history",self.cli("diff", self.base,self.detail,"--issues",invalid,
                                        "--out",self.root/"broken",ok=False).stderr)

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
        handoff = json.loads((self.root/"retimed/issues.json").read_bytes())
        self.assertEqual(len(handoff["unmapped"]), 1)
        self.assertNotIn("frames", handoff["issues"][0])

    def test_reject_stale_issue_report(self):
        request = self.root / "bad.json"
        request.write_text(json.dumps({"sha256": "oldfile", "findings": [{"frame": 1}]}))
        self.cli("diff", self.base, self.detail, "--issues", request, "--out", self.root/"bad", ok=False)
