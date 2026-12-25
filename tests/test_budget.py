"""Review schedules should limit work without converting offers into viewing receipts."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from vqa import budget
from vqa.media import FFmpeg, write_json
from vqa.records import Packet


def get(path):
    return json.loads(path.read_bytes())


def cli(*args, code=0):
    cmd = [sys.executable, "-B", "-m", "vqa", *map(str, args)]
    r = subprocess.run(cmd, text=True, capture_output=True, timeout=90)
    if r.returncode != code or "Traceback" in r.stderr:
        raise AssertionError(f"{cmd} returned {r.returncode}: {r.stderr}")
    return r.stdout if code == 0 else r.stderr


def queue(path, *args):
    return json.loads(cli("queue", path, *args))


def receipts(w, seen=()):
    return dict(get(w/"review.template.json"), source="human", checked=["visual_semantics"], seen=list(seen))


class BudgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        ff = FFmpeg(os.environ.get("FFMPEG", "ffmpeg"))
        cls.video = cls.root/"moving.mp4"
        cls.still = cls.root/"static.mp4"
        for name, pattern in [(cls.video, "nullsrc=s=320x180:d=4:r=24,geq=lum='50+N':cb=128:cr=128"),
                              (cls.still, "color=c=gray:s=180x320:d=4:r=24")]:
            ff.run("-f", "lavfi", "-i", pattern, "-c:v", "libx264", "-threads", 1, name)
        for mode in ("local", "quick", "standard", "deep", "pro"):
            w = cls.root/mode
            cmd = ["review", cls.video, "--mode", mode, "--out", w]
            cli(*cmd)
            if mode != "local":
                cli("focus", cls.video, "--work", w)

    def setUp(self):
        self.loc = self.root/self._testMethodName
        self.loc.mkdir()

    def take(self, mode):
        return Path(shutil.copytree(self.root/mode, self.loc/"work"))

    def test_defaults_and_custom_limits(self):
        for mode, cap in [("local",0), ("quick",8), ("standard",20), ("deep",40), ("pro",48)]:
            w = self.root/mode
            q = queue(w)
            self.assertEqual(q["usage"]["limit"], cap)
            self.assertEqual(q["usage"]["images"], 0)
            self.assertLessEqual(len(q["next"]), q["usage"]["primary"]["limit"])
            self.assertEqual(get(w/"report.json")["usage"], q["usage"])
            for n in range(1, cap+1):
                if n == 1 and mode == "pro":
                    with self.assertRaises(ValueError):
                        budget.policy(mode, n)
                    continue
                cfg = budget.policy(mode, n)
                self.assertEqual(cfg, budget.check_config(cfg))
                self.assertEqual(cfg["total"], n)
        for n in (0, 9):
            cli("review", self.video, "--mode", "quick", "--max-images", n,
                "--out", self.loc/str(n), code=2 if not n else 1)
        self.assertLess(queue(self.root/"quick")["next_pixels"], queue(self.root/"standard")["next_pixels"])

    def test_long_sparse_selection_returns_intended_frames(self):
        from vqa.frames import select_filter
        frames = [n for n in range(2000) if n % 4 in (0, 2)]
        cp = subprocess.run([os.environ.get("FFMPEG", "ffmpeg"), "-v", "error", "-f", "lavfi",
                             "-i", "nullsrc=s=4x4:r=100:d=20,format=gray,geq=lum='mod(N,251)'",
                             "-vf", select_filter(frames), "-fps_mode", "passthrough", "-f", "rawvideo", "-"],
                            capture_output=True, timeout=30)
        self.assertEqual(cp.returncode, 0, cp.stderr[-240:])
        self.assertEqual(cp.stdout[::16], bytes(n % 251 for n in frames))

    def test_local_writes_technical_report_only(self):
        w = self.take("local")
        self.assertEqual(queue(w)["next"], [])
        self.assertFalse(any((w/k).exists() for k in ("first","plan.json","review.template.json","probe/times.f64")))
        self.assertIn("纯程序", (w/"brief.txt").read_text(encoding="utf-8"))
        cli("report", w, "--require-ready", code=3)
        self.assertEqual(get(w/"final/report.json")["decision"], "review")
        cli("focus", self.video, "--work", w, code=1)
        cli("review", self.video, "--mode", "local", "--budget", 4, "--out", self.loc/"bad", code=1)

    def test_staged_queue_and_actual_overage(self):
        w = self.loc/"short"
        cli("review", self.video, "--mode", "quick", "--max-images", 2, "--out", w)
        q = queue(w)
        self.assertEqual(q["stage"], "overview")
        first = q["next"][0]["path"]
        seen = receipts(w,[first,first])
        write_json(w/"review.json", seen)
        self.assertEqual(queue(w)["next"], [])
        cli("focus", self.video, "--work", w)
        q = queue(w)
        self.assertEqual(len(q["next"]), 1)
        self.assertTrue(q["deferred"])
        self.assertNotEqual(q["next"][0]["path"],first)
        self.assertEqual(q["usage"]["images"],1)
        dest = self.loc/"batch"
        cli("queue", w, "--out", dest)
        self.assertEqual(get(dest/"queue.json"),q)
        self.assertEqual(len(list(dest.rglob("*.png"))),1)
        self.assertFalse(list(dest.rglob("*.wav")))
        cli("queue", w, "--out", dest, code=1)
        seen["seen"] += ["second/sheet-001.png", "second/sheet-002.png"]
        write_json(w/"review.json",seen)
        self.assertEqual(queue(w)["next"],[])
        cli("report",w)
        data = get(w/"final/report.json")
        self.assertEqual(data["usage"]["images"],3)
        self.assertEqual(data["usage"]["over"],1)
        self.assertEqual(data["usage"]["left"],0)
        self.assertIn("超出", (w/"final/brief.txt").read_text(encoding="utf-8"))
        self.assertEqual(data["coverage"]["images"],3)

    def test_wrong_source_missing_asset_and_partial_receipt(self):
        w = self.take("standard")
        q = queue(w,"--limit",2)
        self.assertEqual(len(q["next"]), 2)
        seen = receipts(w,[q["next"][0]["path"]])
        file = self.loc/"partial.json"
        write_json(file,dict(seen,source=""))
        self.assertEqual(queue(w,"--review",file)["usage"]["left"],19)
        for patch in (dict(sha256="0"*64), dict(seen=["../x.png"]), dict(peer={})):
            write_json(file,dict(seen,**patch))
            cli("queue", w,"--review",file,code=1)
        cli("peer", w, "--out", self.loc/"invalid", code=1)

    def test_shared_cap_after_manual_overrun(self):
        p = Packet(self.root/"pro")
        config = budget.policy("pro", 4)
        rec = dict(seen=p.detail[:4])
        spent = budget.usage(p, config, rec)
        self.assertEqual(spent["peer"]["left"], 0)
        self.assertEqual(spent["over"], 1)
        rec = dict(peer=dict(seen=p.detail[:4]))
        self.assertEqual(budget.shortlist(p,config,rec)["next"],[])

    def test_cache_validation_and_legacy_rescan(self):
        w = self.take("standard")
        shutil.rmtree(w/"second")
        for path in (w/"probe/times.f64", w/"probe/findings.json"):
            old = path.read_bytes()
            path.write_bytes(old+b" ")
            self.assertIn("changed",cli("focus",self.video,"--work",w,code=1))
            self.assertFalse(list((w/"second").iterdir()))
            path.write_bytes(old)
        for path in (w/"plan.json", w/"probe/findings.json"):
            obj = get(path)
            obj.pop("scan",None)
            obj.pop("viewing")
            write_json(path,obj)
        cli("focus",self.video,"--work",w)
        ref = get(self.root/"standard/second/plan.json")
        self.assertEqual(get(w/"second/plan.json")["frames"],ref["frames"])
        cli("report",w)

    def test_static_content_saved_without_claiming_all_frames(self):
        w = self.loc/"vertical"
        cli("review",self.still,"--mode","quick","--out",w)
        cli("focus",self.still,"--work",w)
        q = queue(w)
        self.assertGreater(q["identical_pages"],0)
        self.assertTrue(any(r["reason"]=="overview" for r in q["next"]))
        cli("report",w)
        self.assertEqual(get(w/"final/report.json")["coverage"]["viewed"],0)
        self.assertEqual(get(w/"final/report.json")["decision"], "review")

    def test_standard_closes_only_after_full_plan_with_or_without_approval(self):
        w = self.take("standard")
        p = Packet(w)
        partial = receipts(w, p.overview + p.detail[:3])
        write_json(w/"review.json", partial)
        before = (w/"review.json").read_bytes()
        q = queue(w)
        self.assertEqual(q["coverage"]["planned_full"], 31)
        self.assertFalse(q["coverage"]["complete"])
        self.assertEqual(len(q["next"]), 8)
        self.assertIn("31/96", cli("record", w, "--approve", code=1))
        self.assertEqual(before, (w/"review.json").read_bytes())
        for lang, expected in (("zh", "只看了 96 帧里的 31 帧"), ("en", "Only 31 of 96 frames")):
            cli("report", w, "--out", w/lang, "--lang", lang, "--require-ready", code=3)
            brief = (w/lang/"brief.txt").read_text(encoding="utf-8")
            self.assertTrue(brief.startswith(expected))
            self.assertNotIn("只差您点头", brief)
            self.assertNotIn("Only your approval", brief)
        cli("record", w, "--seen", *(x["path"] for x in q["next"]))
        self.assertTrue(queue(w)["coverage"]["complete"])
        cli("report", w, "--require-ready", code=3)
        self.assertIn("只差您点头", (w/"final/brief.txt").read_text(encoding="utf-8"))
        cli("record", w, "--approve")
        cli("report", w, "--require-ready")
        self.assertEqual(get(w/"final-2/report.json")["decision"], "ready")

    def test_scarce_slots_and_identical_pages_do_not_shrink_the_plan(self):
        w = self.loc/"narrow"
        cli("review", self.video, "--out", w, "--max-images", 7)
        cli("focus", self.video, "--work", w)
        self.assertTrue(get(w/"second/index.json")["compact"])
        q = queue(w)
        self.assertEqual(len(q["next"]), 7)
        self.assertEqual(q["coverage"]["planned"], 96)
        write_json(w/"review.json", receipts(w, [r["path"] for r in q["next"]]))
        self.assertTrue(queue(w)["coverage"]["complete"])
        static = self.loc/"static"
        cli("review", self.still, "--out", static)
        cli("focus", self.still, "--work", static)
        q = queue(static)
        self.assertEqual(q["identical_pages"], 0)
        write_json(static/"review.json", receipts(static, [r["path"] for r in q["next"]]))
        self.assertTrue(queue(static)["coverage"]["complete"])

    def test_specific_missing_positions_cannot_be_offset_by_extra_frames(self):
        from types import SimpleNamespace
        packet = SimpleNamespace(plan=dict(frames=[dict(frame=n) for n in (0,8,9,12)]),
                                 selections={"first": {0}, "second": {8,9,12}})
        progress = budget.progress(packet, {0, 1, 2, 12, 13, 14})
        self.assertEqual(progress["missing_full_ranges"], [[8,9]])
        self.assertEqual(progress["planned_full"],2)
        self.assertFalse(progress["complete"])
        del packet.selections["second"]
        self.assertFalse(budget.progress(packet, {0,8,9,12})["complete"])

    def test_duplicate_warning_uses_content_and_only_named_workspaces(self):
        w = self.take("standard")
        write_json(w/"review.json",receipts(w,Packet(w).overview))
        copy = self.loc/"renamed.mp4"
        shutil.copyfile(self.video, copy)
        self.assertIn("Identical video",cli("review", copy, "--out", w,code=1))
        self.assertIn("Identical video",cli("review", copy, "--out",self.loc/"again",
                                           "--previous",w,code=1))
        self.assertFalse((self.loc/"again").exists())
        cli("review", self.still, "--out",self.loc/"again","--previous",w)
        self.assertNotEqual(get(w/"report.json")["sha256"], get(self.loc/"again/report.json")["sha256"])
        self.assertFalse((self.loc/"again/review.json").exists())
        new = get(self.loc/"again/report.json")
        self.assertNotIn("reviewer",new)
        self.assertEqual(new["usage"]["images"],0)
        self.assertEqual(new["coverage"]["viewed"],0)

    def test_comparison_offers_a_fixed_point_among_open_rows(self):
        rows = [dict(status="fixed",evidence=["repaired.png"]),
                dict(status="unconfirmed",evidence=["a.png","b.png","c.png"])]
        changes = [dict(outside_issues=[[2,3]],evidence=["new.png"])]
        q = budget.comparison(budget.policy("standard",3),rows,changes)
        self.assertEqual([r["path"] for r in q["next"]],["a.png","new.png","repaired.png"])

    def test_peer_review_does_not_count_toward_primary_coverage(self):
        w = self.take("pro")
        first = queue(w)["next"][0]["path"]
        data = receipts(w,[first])
        write_json(w/"review.json", dict(data, approve=True))
        self.assertIn("independent",cli("report",w,code=1))
        dest = self.loc/"packet"
        cli("peer",w,"--out",dest)
        key = get(dest/"key.json")["mapping"]
        self.assertEqual(len(key), 8)
        self.assertEqual(set(key), {f"{i:02d}.png" for i in range(1,9)})
        self.assertEqual(set(key), {p.name for p in (dest/"images").iterdir()})
        for alias,name in key.items():
            self.assertEqual((dest/"images"/alias).read_bytes(),(w/name).read_bytes())
        peer = dict(source="ai:test", seen=[first,"second/sheet-001.png"], agree=False,
                    note="Check <script>custom</script>.")
        write_json(w/"review.json", dict(data,peer=peer))
        cli("report",w,"--out",w/"partial","--require-ready",code=3)
        obj = get(w/"partial/report.json")
        self.assertEqual(obj["usage"]["images"],3)
        self.assertEqual(obj["coverage"]["images"],1)
        self.assertEqual(obj["coverage"]["viewed"],4)
        self.assertEqual(obj["usage"]["peer"]["left"],6)
        self.assertNotIn("<script>",(w/"partial/report.html").read_text(encoding="utf-8"))
        self.assertTrue((w/"partial/second/sheet-001.png").is_file())
        complete = dict(data,approve=True,peer=dict(peer,agree=True))
        write_json(w/"review.json",complete)
        self.assertIn("full frames", cli("report",w,code=1))
        complete["seen"] += Packet(w).detail
        write_json(w/"review.json",complete)
        cli("report",w,"--require-ready")
        self.assertEqual(get(w/"final/report.json")["decision"],"ready")

    def test_custom_cap_keeps_distant_overview_on_portrait_video(self):
        from vqa import plan
        from types import SimpleNamespace
        import numpy as np
        timeline = SimpleNamespace(width=720,height=1280,count=4800,times=np.arange(4800)/24,end=200)
        limit = budget.overview_limit(timeline,budget.policy("quick",3))
        base, frames = plan.sample(timeline,144,[],[],[],overview_limit=limit)
        self.assertEqual(len(base),10)
        self.assertLess(base[0], 300)
        self.assertGreater(base[-1], 4400)
        self.assertEqual(len(frames), 144)

    def test_coverage_beats_another_image_of_an_earlier_event(self):
        packet = Packet(self.root/"quick")
        packet.detail = []
        packet.candidates = {}
        for n in [0,1,41]:
            packet.assets[f"probe/{n}.png"] = dict(size=[64,64],frames=[n])
        packet.candidates["probe:1"] = dict(frames=[0,1],evidence=["probe/0.png","probe/1.png"])
        packet.candidates["probe:2"] = dict(frames=[41],evidence=["probe/41.png"])
        result = budget.shortlist(packet,budget.policy("quick",2),{})
        self.assertEqual(result["next"][-1]["reason"],"probe:2")

    def test_diff_prioritises_uncertain_and_new_changes_without_duplicate_files(self):
        issues = [dict(status="fixed",evidence=["a.png"]),
                  dict(status="unconfirmed",evidence=["b.png","c.png"])]
        changes = [dict(outside_issues=[[2,3]],evidence=["a.png","x.wav","b.png","d.png"])]
        q = budget.comparison(budget.policy("quick",2),issues,changes)
        self.assertEqual([r["path"] for r in q["next"]],["b.png","a.png"])
        self.assertEqual(q["deferred"],2)
        self.assertEqual(q["skipped_repeats"],2)
        self.assertEqual(budget.comparison(budget.policy("local"),issues,changes)["next"],[])
        spent = budget.comparison(budget.policy("quick", 2), issues, changes, ["a.png", "b.png"])
        self.assertEqual(spent["next"], [])
        self.assertEqual(spent["deferred"], 2)

    def test_supplement_does_not_hide_another_issue_on_the_same_frame(self):
        fixed = dict(status="fixed", evidence=["pair.png"], review_evidence=["sheet.png"])
        other = dict(status="unconfirmed", evidence=["pair.png"])
        q = budget.comparison(budget.policy("quick", 2), [fixed, other], [], ["sheet.png"])
        self.assertEqual(q["next"], [dict(path="pair.png", reason="issue")])
