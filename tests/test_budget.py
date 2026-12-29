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


def get(path):
    return json.loads(path.read_bytes())


def cli(*args, code=0):
    cmd = [sys.executable, "-B", "-m", "vqa", *map(str, args)]
    r = subprocess.run(cmd, text=True, capture_output=True, timeout=90)
    if r.returncode != code or "Traceback" in r.stderr:
        raise AssertionError(f"{cmd} returned {r.returncode}: {r.stderr}")
    return r.stdout if code == 0 else r.stderr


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
        for mode in budget.MODES:
            cli("review",cls.video,"--mode",mode,"--out",cls.root/mode)

    def setUp(self):
        self.loc = self.root/self._testMethodName
        self.loc.mkdir()

    def take(self, mode):
        return Path(shutil.copytree(self.root/mode, self.loc/"work"))

    def test_three_modes_only(self):
        self.assertEqual(set(budget.MODES), {"local","visual","speech"})
        for mode in budget.MODES:
            r = get(self.root/mode/"report.json")
            self.assertEqual(r["usage"]["mode"],mode)
            self.assertEqual(len(r["overview"]),6 if mode=="visual" else 0)
            self.assertFalse(r["coverage"]["viewed"])
        for cmd in ["plan","focus","peer","queue"]:
            cli(cmd,code=2)
        for flag in ["--timeline","--budget","--suspects","--allocation","--visual-only","--max-images"]:
            cli("review",self.video,flag,code=2)
        for old in ["standard","pro","quick","deep"]:
            cli("review",self.video,"--mode",old,code=2)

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
        self.assertFalse(any((w/k).exists() for k in ("first","plan.json","review.template.json","probe/times.f64")))
        self.assertIn("程序体检", (w/"brief.txt").read_text(encoding="utf-8"))
        cli("report",w,"--require-ready",code=3)
        self.assertEqual(get(w/"final/report.json")["decision"],"review")
        cli("record",w,"--source","human","--approve",code=1)

    def test_no_approval_after_only_viewing_a_sample(self):
        movie, work = self.loc/"long.mp4", self.loc/"out"
        ff = FFmpeg(os.environ.get("FFMPEG","ffmpeg"))
        ff.run("-f","lavfi","-i","nullsrc=s=180x320:d=7:r=24,geq=lum='50+N':cb=128:cr=128",
               "-c:v","libx264","-threads",1,movie)
        cli("review",movie,"--out",work)
        self.assertEqual(get(work/"report.json")["findings"],[])
        pages = get(work/"report.json")["overview"]
        cli("record",work,"--source","human","--seen",f"1-{len(pages)}","--checked","visual_semantics")
        cli("record",work,"--approve",code=1)
        cli("report",work,"--require-ready",code=3)
        self.assertIn("抽查",(work/"final/brief.txt").read_text().splitlines()[0])
        self.assertEqual(get(work/"final/report.json")["coverage"]["full_frames"],90)
        cli("frames",movie,"--sheet",4,"--no-stills","--out",work/"extra/all")
        more = get(work/"extra/all/index.json")
        cli("record",work,"--seen",*["extra/all/"+r["file"] for r in more["sheets"]],"--approve")
        cli("report",work,"--require-ready")
        self.assertEqual(get(work/"final-2/report.json")["coverage"]["full_frames"],168)

    def test_receipts_bind_the_selection_and_the_source(self):
        w = self.take("visual")
        idx = w/"first/index.json"
        original = idx.read_bytes()
        idx.write_bytes(original+b" ")
        cli("record",w,"--source","human","--seen","1",code=1)
        idx.write_bytes(original)
        cli("record",w,"--source","human","--seen","1")
        receipt = get(w/"review.json")
        write_json(w/"review.json",dict(receipt,sha256="0"*64))
        cli("report",w,code=1)

    def test_comparison_offers_a_fixed_point_among_open_rows(self):
        rows = [dict(status="fixed",evidence=["repaired.png"]),
                dict(status="unconfirmed",evidence=["a.png","b.png","c.png"])]
        changes = [dict(outside_issues=[[2,3]],evidence=["new.png"])]
        q = budget.comparison(budget.policy("visual"),rows,changes,limit=3)
        self.assertEqual([r["path"] for r in q["next"]],["a.png","new.png","repaired.png"])

    def test_diff_prioritises_uncertain_and_new_changes_without_duplicate_files(self):
        issues = [dict(status="fixed",evidence=["a.png"]),
                  dict(status="unconfirmed",evidence=["b.png","c.png"])]
        changes = [dict(outside_issues=[[2,3]],evidence=["a.png","x.wav","b.png","d.png"])]
        q = budget.comparison(dict(budget.policy("visual"), primary=2),issues,changes)
        self.assertEqual([r["path"] for r in q["next"]],["b.png","a.png"])
        self.assertEqual(q["deferred"],2)
        self.assertEqual(q["skipped_repeats"],2)
        self.assertEqual(budget.comparison(budget.policy("local"),issues,changes)["next"],[])
        spent = budget.comparison(dict(budget.policy("visual"), primary=2), issues, changes, ["a.png", "b.png"])
        self.assertEqual(spent["next"], [])
        self.assertEqual(spent["deferred"], 2)

    def test_supplement_does_not_hide_another_issue_on_the_same_frame(self):
        fixed = dict(status="fixed", evidence=["pair.png"], review_evidence=["sheet.png"])
        other = dict(status="unconfirmed", evidence=["pair.png"])
        q = budget.comparison(dict(budget.policy("visual"), primary=2), [fixed, other], [], ["sheet.png"])
        self.assertEqual(q["next"], [dict(path="pair.png", reason="issue")])
