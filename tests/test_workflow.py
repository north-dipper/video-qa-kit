"""End-to-end guided review with generated fixtures, without a model, network or font."""
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from vqa.media import FFmpeg
from vqa.records import gaps, ranges


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = set()
        self.headings = []
        self.images = []

    def handle_starttag(self, tag, pairs):
        attrs = dict(pairs)
        if tag == "script" or any(k.startswith("on") for k in attrs):
            raise AssertionError("Unexpected script in an offline report")
        if tag in ("h1", "h2"):
            self.headings.append(attrs.get("id"))
        if tag == "img":
            self.images.append(attrs["alt"])
        for key in ("src", "href"):
            if key in attrs and not attrs[key].startswith(("#", "data:,")):
                self.urls.add(attrs[key])


class Workflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        ff = FFmpeg(os.getenv("FFMPEG", "ffmpeg"))
        cls.flash = cls.root / "a cut #1.mp4"
        cls.clean = cls.root / "clean.mp4"
        cls.tall = cls.root / "portrait.mp4"
        cls.sound = cls.root / "audio.mkv"
        # Keep the sound test visually unambiguous. testsrc2's timer jumps
        # create independent visual review leads in some FFmpeg builds.
        ff.run("-f", "lavfi", "-i", "nullsrc=s=192x128:r=24:d=2,geq=lum='80+2*N':cb=128:cr=128",
               "-f", "lavfi", "-i", "anullsrc=d=2:r=48000",
               "-c:a", "pcm_s16le", "-c:v", "libx264", "-threads", 1, cls.sound)
        for video, size, extra in [(cls.flash, "320x180", ",drawbox=color=white:t=fill:enable='eq(n,30)'"),
                                   (cls.clean, "320x180", ""), (cls.tall, "180x320", "")]:
            ff.run("-f", "lavfi", "-i", f"testsrc2=size={size}:rate=24:duration=4{extra}",
                   "-threads", 2, "-c:v", "libx264", "-crf", 12, video)
        cls.cli("review", cls.flash, "--visual-only", "--budget", 13, "--out", cls.root/"packet")
        cls.cli("review", cls.clean, "--out", cls.root/"good")
        cls.cli("review", cls.tall, "--out", cls.root/"vertical")

    @staticmethod
    def cli(*args, code=0):
        job = subprocess.run([sys.executable, "-B", "-m", "vqa", *map(str, args)],
                             capture_output=True, text=True, timeout=90)
        if job.returncode != code or "Traceback" in job.stderr:
            raise AssertionError(f"{args}: {job.returncode}\n{job.stderr}")
        return job

    def setUp(self):
        self.work = self.root / self._testMethodName
        shutil.copytree(self.root/"packet", self.work)
        self.report = read(self.work/"report.json")
        self.template = read(self.work/"review.template.json")
        self.proof = self.report["findings"][0]["evidence"]

    def submit(self, data, dest="final", code=0, flags=()):
        write(self.work/"review.json", data)
        out = self.work/dest
        run = self.cli("report", self.work, "--out", out, *flags, code=code)
        if code == 1:
            self.assertEqual(list(out.iterdir()), [])
            self.assertIn("vqa: ", run.stderr)
        return out

    def review_item(self):
        return dict(self.template, source="ai:test", checked=["visual_semantics"], seen=self.proof,
                    findings=[dict(type="flash_frame", subject="画面", frames=[30],
                                   segment=[1.25, 1.30], status="present", action="fix",
                                   reason="第 30 帧突然变白。", evidence=self.proof, addresses=["probe:1"])])

    def assert_portable(self, directory):
        parser = Links()
        html = (directory / "report.html").read_text()
        parser.feed(html)
        self.assertEqual(parser.headings, [None, "scope", "evidence", "decisions", "overview"])
        self.assertTrue(all((directory/name).is_file() for name in parser.urls))
        self.assertNotIn(str(self.root), html)
        self.assertIn("default-src 'none'", html)
        data = read(directory / "report.json")
        self.assertTrue(all((directory/key).is_file() for key in data["assets"]))
        spoken = (directory/"brief.txt").read_text(encoding="utf-8")
        self.assertNotIn(data["sha256"], spoken)
        self.assertNotIn(".png", spoken)

    def test_program_never_certifies_a_movie(self):
        html = (self.work / "report.html").read_text(encoding="utf-8")
        self.assertIn('Video QA Kit<span>审片单</span>', html)
        self.assertEqual(self.report["decision"], "review")
        self.assertEqual(self.report["coverage"]["viewed"], 0)
        self.assertEqual(self.report["coverage"]["exported"], 4)
        self.assertEqual(self.report["findings"][0]["frames"], [30])
        self.assertIn("visual_semantics", self.report["unchecked"])
        self.assertEqual(read(self.root/"good/report.json")["decision"], "review")
        self.assert_portable(self.work)
        final = self.work/"final"
        self.cli("report", self.work, "--require-ready", code=3)
        self.assert_portable(final)
        self.assertFalse((final/"review.json").exists())

    def test_confirm_and_recheck_revision(self):
        data = self.review_item()
        final = self.submit(data, code=3, flags=["--require-ready"])
        result = read(final/"report.json")
        self.assertEqual(result["decision"], "fix")
        self.assertEqual(result["coverage"]["viewed"], 3)
        self.assertEqual(len(result["findings"]), 1)
        self.assertEqual(result["findings"][0]["source"], "ai:test")
        self.assertEqual(result["detector"]["candidates"][0]["status"], "pending")
        self.assertNotIn("visual_semantics", result["unchecked"])
        self.assertIn("visual_semantics", result["detector"]["unchecked"])
        self.assert_portable(final)
        self.cli("diff", self.flash, self.clean, "--issues", final/"report.json", "--out", self.work/"comp")
        fixed = read(self.work/"comp/diff.json")["findings"]
        self.assertEqual([s["status"] for s in fixed], ["fixed"])
        self.cli("diff", self.clean, self.flash, "--issues", final/"report.json",
                 "--out", self.work/"wrong", code=1)

    def test_hold_for_editor_and_avoid_script_injection(self):
        data = self.review_item()
        f = data["findings"][0]
        f["action"] = "decide"
        f["reason"] = 'This is a <script>alert(1)</script> ![x](https://example.org/x)\n# Title'
        final = self.submit(data)
        self.assert_portable(final)
        self.assertNotIn("![x](", (final/"report.md").read_text())
        self.assertEqual(read(final/"report.json")["decision"], "review")

    def test_segment_accepts_display_rounding_and_rejects_unrelated_frame(self):
        w = self.work
        self.cli("frames", self.flash, "--frames", "25", "--out", w/"extra/still")
        name = "extra/still/" + read(w/"extra/still/index.json")["frames"][0]["file"]
        args = ("record", w, "--source", "human", "--type", "unexpected_insert",
                "--subject", "Placeholder", "--frames", 25, "--action", "fix",
                "--reason", "Test chart", "--evidence", name)
        self.assertIn(name, self.cli(*args, "--segment", "1.0417", "2", code=1).stderr)
        err = self.cli(*args, "--seen", name, "--segment", "1.042", "2", code=1).stderr
        self.assertIn("Frame 25", err)
        self.assertIn("0.000333", err)
        self.cli(*args, "--seen", name, "--segment", "1.0417", "2")
        self.assertAlmostEqual(read(w/"review.json")["findings"][0]["segment"][0], 25/24)

    def test_explicit_approval_with_counterevidence(self):
        first = self.report["overview"]
        decision = dict(self.template, source="human", checked=["visual_semantics"],
                        seen=first + self.proof, approve=True,
                        dismissed=[dict(target="probe:1", reason="A planned white transition.", evidence=self.proof)])
        self.submit(decision, "overview-only", code=1)
        self.cli("focus", self.flash, "--work", self.work)
        decision["seen"] += ["second/" + x["file"] for x in read(self.work/"second/index.json")["sheets"]]
        out = self.submit(decision, flags=["--require-ready"])
        report = read(out/"report.json")
        self.assertEqual(report["decision"], "ready")
        self.assertIn("本次是抽查", (out/"brief.txt").read_text(encoding="utf-8").splitlines()[0])
        self.assertNotIn("未查项目见", (out/"brief.txt").read_text(encoding="utf-8"))
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["dismissed"][0]["target"], "probe:1")
        self.assert_portable(out)
        for i, patch in enumerate([dict(seen=self.proof), dict(checked=[]), dict(dismissed=[]),
                                   dict(unchecked=["detail"]), dict(approve="true")]):
            self.submit(dict(decision, **patch), f"bad{i}", code=1)

    def test_one_neighbor_does_not_dismiss_a_flash(self):
        before, _, after = self.proof
        decision = dict(self.template, source="human", checked=["visual_semantics"],
                        seen=self.report["overview"] + [before, after], approve=True,
                        dismissed=[dict(target="probe:1", reason="The sky is blue.", evidence=[before, after])])
        self.submit(decision, code=1)

    def test_no_forged_receipts_or_contradictory_verdict(self):
        data = self.review_item()
        first = self.report["overview"]
        for i, patch in enumerate([dict(sha256="0"*64), dict(source=""), dict(seen=[]),
                                   dict(checked=["audio_visual_events"]), dict(heard=["source"]),
                                   dict(seen=["../stolen.png"]), dict(seen=["https://remote/image.png"]),
                                   dict(seen=["probe/../first/sheet-001.png"]),
                                   dict(approve=True, seen=self.proof+first),
                                   dict(dismissed=[dict(target="probe:1", evidence=self.proof, reason="OK")])]):
            self.submit(dict(data, **patch), f"bad{i}", code=1)
        for i, patch in enumerate([dict(frames=[0]), dict(frames=[True]), dict(segment=[1.4, 1.5]),
                                   dict(segment=[0, 7]), dict(segment=[0, float("nan")]),
                                   dict(evidence=[]), dict(status="fixed"), dict(addresses=["unknown"]),
                                   dict(status="unconfirmed", action="fix")]):
            bad = dict(data, findings=[dict(data["findings"][0], **patch)])
            self.submit(bad, f"item{i}", code=1)

    def test_context_reuses_overview_and_records_gaps(self):
        q = dict(id="sign", frames=[24,48], search=[24,48],
                 crop=[24,8,64,80], observation="A change here.")
        write(self.work/"suspects-1.json", [q])
        self.cli("focus", self.flash, "--work", self.work)
        first = set(read(self.work/"plan.json")["overview"])
        more = read(self.work/"second/index.json")
        detail = {r["frame"] for r in more["frames"]}
        self.assertFalse(first & detail)
        self.assertEqual(len(detail | first), 13)
        group, = more["contexts"]
        self.assertEqual(group["crop"], q["crop"])
        self.assertTrue({23,24,25,47,48,49} <= set(group["frames"]) <= first|detail)
        self.assertEqual([n for page in group["sheets"] for n in page["frames"]], group["frames"])
        self.cli("report", self.work)
        result = read(self.work/"final/report.json")
        item = result["suspects"][0]
        self.assertEqual(item["outcome"], "pending")
        self.assertIn("suspect:sign", result["unchecked"])
        self.assertEqual(item["unviewed_ranges"], [[24,48]])
        self.assertEqual(item["unexported_ranges"], item["unplanned_ranges"])
        self.assertTrue(item["unplanned_ranges"])
        self.assert_portable(self.work/"final")
        self.cli("focus", self.flash, "--work", self.work, code=1)
        data = self.review_item()
        data["seen"] = item["context"] + self.proof
        data["findings"][0].update(addresses=["probe:1","suspect:sign"], evidence=data["seen"])
        out = self.submit(data, "merged")
        merged = read(out/"report.json")
        self.assertEqual(merged["suspects"][0]["outcome"], "review:1")
        self.assertEqual(merged["suspects"][0]["unviewed_ranges"], item["unplanned_ranges"])
        self.assertEqual(merged["coverage"]["viewed"], len(set(group["frames"])|{29,30,31}))

    def test_focus_wrong_video_and_bad_crop_leave_no_artifacts(self):
        self.cli("focus", self.clean, "--work", self.work, code=1)
        write(self.work/"suspects-1.json", [dict(id="../x", frames=[24], crop=[0,0,400,200])])
        self.cli("focus", self.flash, "--work", self.work, code=1)
        self.assertEqual(list((self.work/"second").iterdir()), [])

    def test_tall_crop_and_extra_frames(self):
        vertical = self.root/"vertical"
        self.assert_portable(vertical)
        self.assertEqual(read(vertical/"report.json")["video"]["width"], 180)
        self.cli("frames", self.flash, "--frames", "79-81", "--crop", "1,2,40,120",
                 "--out", self.work/"extra/detail")
        data = self.review_item()
        data["seen"].append("extra/detail/frame-00000080.png")
        out = self.submit(data)
        self.assertEqual(read(out/"report.json")["coverage"]["viewed"], 4)
        self.assert_portable(out)

    def test_tamper_and_cross_source_protection(self):
        original = self.work/self.proof[0]
        buf = original.read_bytes()
        original.write_bytes(buf[:-1])
        self.cli("report", self.work, code=1)
        original.write_bytes(buf)
        index = self.work/"first/index.json"
        write(index, dict(read(index), sha256="0"*64))
        self.cli("report", self.work, code=1)

    def test_no_following_symlinks(self):
        image = self.work/self.proof[0]
        image.unlink()
        image.symlink_to(self.root/"packet"/self.proof[0])
        self.cli("report", self.work, code=1)
        self.assertEqual(list((self.work/"final").iterdir()), [])

    def test_probe_directory_and_tiny_budget(self):
        small = self.work/"small"
        self.cli("review", self.flash, "--budget", 1, "--out", small)
        self.cli("focus", self.flash, "--work", small)
        self.assertEqual(read(small/"second/index.json")["frames"], [])
        self.cli("report", self.work/"probe")
        self.assert_portable(self.work/"probe/final")
        self.assertEqual(read(self.work/"probe/final/report.json")["decision"], "review")

    def test_inclusive_missing_runs(self):
        self.assertEqual(ranges([6,2,3,9,6]), [[2,3],[6,6],[9,9]])
        self.assertEqual(gaps(2, 9, [0, 2, 3, 6, 7, 9, 10]), [[4,5],[8,8]])
        self.assertEqual(gaps(0, 10**9, {0, 10**9}), [[1, 10**9-1]])

    def test_sound_candidate_and_listening_receipt(self):
        self.work = self.work/"with-sound"
        self.cli("review", self.sound, "--visual-only", "--out", self.work)
        report = read(self.work/"report.json")
        self.assert_portable(self.work)
        item, = report["findings"]
        self.assertEqual(item["type"], "silence")
        wav, = item["evidence"]
        self.assertTrue(wav.endswith(".wav"))
        self.cli("focus", self.sound, "--work", self.work)
        detail = ["second/" + x["file"] for x in read(self.work/"second/index.json")["sheets"]]
        data = dict(read(self.work/"review.template.json"), source="human",
                    checked=["visual_semantics", "audio_visual_events"], seen=report["overview"]+detail,
                    heard=[wav], approve=True, dismissed=[dict(target=item["id"], evidence=[wav],
                                                             reason="Silent test pattern.")])
        self.submit(data, "only-an-excerpt", code=1)
        data["heard"] = ["source"]
        final = self.submit(data, flags=["--require-ready"])
        self.assertEqual(read(final/"report.json")["decision"], "ready")
        self.assert_portable(final)
        self.assertEqual((self.work/wav).read_bytes(), (final/wav).read_bytes())
        self.cli("frames", self.sound, "--from", "0", "--to", "0.5", "--no-stills",
                 "--clip", "--audio", "--out", self.work/"extra/snippet")
        data["seen"].append("extra/snippet/clip.mp4")
        data["heard"].append("extra/snippet/audio.wav")
        more = self.submit(data, "with-video")
        self.assertEqual(read(more/"report.json")["coverage"]["clips"], 1)
        self.assert_portable(more)
        other = dict(data, approve=False, findings=[dict(type="pop", subject="late sound",
                     segment=[1.3, 1.6], status="present", action="fix", reason="click",
                     evidence=["extra/snippet/audio.wav"])])
        self.submit(other, "unrelated-audio", code=1)
        for name in ("clip.mp4", "audio.wav"):
            asset = self.work/"extra/snippet"/name
            original = asset.read_bytes()
            asset.write_bytes(original + b"changed")
            self.submit(data, f"altered-{name}", code=1)
            asset.write_bytes(original)

    def test_record_uses_event_frames_and_cannot_invent_views(self):
        folder = self.work/"limited"
        self.cli("review", self.flash, "--mode", "quick", "--max-images", 2, "--out", folder)
        self.cli("focus", self.flash, "--work", folder)
        first, event = json.loads(self.cli("queue", folder).stdout)["next"]
        self.assertEqual(event["reason"], "probe:1")
        self.assertEqual(read(folder/"second/index.json")["events"][0]["sheets"][0]["frames"], [29,30,31])
        self.cli("record", folder, "--source", "human", "--seen", first["path"])
        receipt = folder/"review.json"
        old = receipt.read_bytes()
        decision = ["--probe", "probe:1", "--action", "fix", "--reason", "Interrupted motion",
                    "--evidence", event["path"]]
        for invalid in (decision, ["--seen", "../x.png"], ["--source", "ai:test"]):
            self.cli("record", folder, *invalid, code=1)
            self.assertEqual(receipt.read_bytes(), old)
        self.cli("record", folder, "--seen", event["path"], *decision)
        self.assertFalse(json.loads(self.cli("queue", folder).stdout)["next"])
        self.cli("record", folder, *decision, code=1)
        self.cli("report", folder, "--require-ready", code=3)
        result = read(folder/"final/report.json")
        self.assertEqual(result["decision"], "fix")
        self.assertEqual(result["findings"][0]["frames"], [30])
        self.assertEqual(result["coverage"]["images"], 2)
        self.assertEqual(result["findings"][0]["priority"], "high")
        self.assertIn("visual_semantics", result["unchecked"])

    def test_record_audio_and_intentional_transition(self):
        folder = self.work/"sound"
        self.cli("review", self.sound, "--out", folder, "--lang", "en")
        audio = read(folder/"report.json")["findings"][0]["evidence"][0]
        self.cli("record", folder, "--source", "human", "--heard", audio,
                 "--probe", "probe:1", "--reason", "Unexpected gap", "--action", "fix", "--evidence", audio)
        self.cli("report", folder)
        out = read(folder/"final/report.json")
        self.assertEqual(out["lang"], "en")
        self.assertEqual(out["findings"][0]["frames"], [])
        self.assertNotIn("source", out["reviewer"]["heard"])
        self.cli("record", self.work, "--source", "human", "--seen", *self.proof,
                 "--probe", "probe:1", "--reason", "Matches storyboard", "--action", "dismiss",
                 "--evidence", *self.proof)
        self.cli("report", self.work, "--require-ready", code=3)
        out = read(self.work/"final/report.json")
        self.assertEqual(out["findings"], [])
        self.assertEqual(out["decision"], "review")

    def test_cli_content_finding_and_missing_frame_hint(self):
        w = self.work
        first = self.report["overview"][0]
        self.cli("record", w, "--source", "ai:test", "--seen", first)
        original = (w/"review.json").read_bytes()
        args = ("--type", "mirrored_segment", "--subject", "Logo", "--reason", "Reversed",
                "--action", "fix", "--evidence", first)
        error = self.cli("record", w, *args, "--frames", 30, code=1)
        self.assertIn("frame 30", error.stderr)
        self.assertIn("probe/frame-00000030.png", error.stderr)
        self.cli("record", w, *args, "--frames", 24, "--status", "unconfirmed", code=1)
        self.assertEqual((w/"review.json").read_bytes(), original)
        self.cli("record", w, *args, "--frames", 24, 48, "--confidence", "high")
        self.cli("report", w)
        item = read(w/"final/report.json")["findings"][0]
        self.assertEqual(item["type"], "mirrored_segment")
        self.assertEqual(item["frames"], [24, 48])
        self.assertEqual(item["segment"], [1, 49/24])
        self.assertEqual(item["addresses"], [])
        self.assertEqual(item["confidence"], "high")

    def test_receipt_totals_and_guidance(self):
        w = self.work
        page = self.report["overview"][0]
        args = ("--source", "human", "--seen", page)
        wrong = self.cli("record", w, *args, "--target", "probe:1", "--action", "fix",
                         "--evidence", page, "--reason", "test", code=1)
        self.assertIn("--probe probe:1", wrong.stderr)
        self.assertFalse((w/"review.json").exists())
        self.assertIn("Added this time: views 1", self.cli("record", w, *args).stdout)
        again = self.cli("record", w, *args, "--type", "unexpected_insert", "--subject", "Color bars",
                         "--frames", 24, "--reason", "Test pattern", "--action", "fix", "--evidence", page)
        self.assertIn("Added this time: views 0", again.stdout)
        self.assertIn("Total: views 1", again.stdout)
        self.cli("diff", self.flash, self.clean, "--issues", w, "--out", w/"live")
        self.assertIn("unexpected_insert", [i["type"] for i in read(w/"live/diff.json")["findings"]])

    def test_spoken_groups_preserve_different_reasons_and_detailed_records(self):
        from vqa.render import brief
        data = self.report
        sample = data["findings"][0]
        rows = [dict(sample, frames=[n], segment=[n/24,(n+1)/24], reason=f"第{n}帧近白，切镜处。")
                for n in (24, 48, 72)]
        data["findings"] = rows + [dict(sample, reason="另外一处伴随断音。")]
        spoken = brief(data)
        self.assertIn("闪白共 3 处", spoken)
        self.assertIn("3 处闪白合并成一条朗读", spoken.splitlines()[0])
        self.assertIn("1、2、3 秒", spoken)
        self.assertEqual(spoken.count("切镜处"), 1)
        self.assertIn("另外一处伴随断音", spoken)
        self.assertEqual(len(data["findings"]), 4)
        self.assertIn("第48帧", rows[1]["reason"])

    def test_cli_suspect_resolution_and_explicit_approval(self):
        w = self.work
        write(w/"suspects-1.json", [dict(id="one", frames=[24]), dict(id="two", frames=[24])])
        self.cli("focus", self.flash, "--work", w)
        page = "second/context-001-001.png"
        self.cli("record", w, "--source", "human", "--seen", page, *self.report["overview"],
                 "--target", "suspect:one", "suspect:two", "--action", "dismiss",
                 "--reason", "Same object", "--evidence", page, "--checked", "visual_semantics")
        self.cli("record", w, "--approve", code=1)
        self.cli("record", w, "--probe", "probe:1", "--action", "dismiss",
                 "--reason", "Scripted flash", "--seen", *self.proof, "--evidence", *self.proof)
        self.cli("record", w, "--approve", code=1)
        self.cli("report", w, "--out", w/"partial", "--require-ready", code=3)
        partial = (w/"partial/brief.txt").read_text(encoding="utf-8")
        self.assertIn("抽查未完", partial.splitlines()[0])
        self.assertNotIn("只差您点头", partial)
        self.cli("record", w, "--seen", *["second/"+x["file"] for x in read(w/"second/index.json")["sheets"]])
        self.cli("report", w, "--require-ready", code=3)
        spoken = (w/"final/brief.txt").read_text(encoding="utf-8")
        self.assertIn("未发现需改项", spoken)
        self.assertIn("只差您点头", spoken)
        self.assertIn("1.25 秒的闪白", spoken)
        self.assertIn("Scripted flash", spoken)
        self.assertIn("Same object", spoken)
        self.assertIn("逐帧平均亮度", (w/"final/report.html").read_text(encoding="utf-8"))
        self.cli("record", w, "--approve")
        self.cli("report", w, "--out", w/"approved", "--require-ready")
        self.assertTrue(read(w/"approved/report.json")["reviewer"]["approve"])
        self.cli("record", w, "--checked", "visual_semantics", code=1)

    def test_regular_flashes_keep_distinct_evidence_and_end_sentences(self):
        from vqa.render import brief, sentence
        data = self.report
        sample = data["findings"][0]
        data["findings"] = [
            dict(sample,frames=[n],segment=[n/24,(n+1)/24],reason=f"第{n}帧{note}。请确认转场")
            for n,note in [(24,"从左到右"),(48,"从右到左"),(72,"从左到右")]]
        result = brief(data)
        self.assertIn("闪白共 3 处", result)
        self.assertIn("2 秒，从右到左。", result)
        self.assertIn("1、3 秒，从左到右。", result)
        self.assertEqual(result.count("请确认转场。"),1)
        self.assertEqual(sentence("Approved!",True),"Approved!")
        self.assertEqual(sentence("Check it",True),"Check it.")
        self.assertEqual(sentence("已核过。",False),"已核过。")
        self.assertFalse(data["findings"][0]["reason"].endswith("。"))
        data["findings"][1]["action"]="fix"
        self.assertNotIn("合并成一条", brief(data))
        data["findings"][1].pop("action")
        data["findings"][1]["segment"]=[1.7,1.74]
        self.assertNotIn("合并成一条", brief(data))

    def test_comparison_records_unchecked_without_counting_a_listen(self):
        demo = self.work/"limited"
        self.cli("demo","--out",demo)
        w = demo/"comparison"
        self.cli("record",w,"--source","human","--unchecked","无法试听 [link](example)")
        self.cli("report",w)
        report = read(w/"final/diff.json")
        self.assertEqual(report["reviewer"]["heard"],[])
        self.assertEqual(report["reviewer"]["unchecked"],["无法试听 [link](example)"])
        brief = (w/"final/brief.txt").read_text(encoding="utf-8")
        self.assertIn("无法试听 [link](example)。",brief)
        self.assertIn("没有试听记录",brief)
        self.assertNotIn("[link](", (w/"final/report.md").read_text(encoding="utf-8"))
        row = report["findings"][1]
        self.assertEqual(row["levels"]["samples_per_channel"],38400)
        self.assertTrue(row["levels"]["old"]["all_zero"])
        self.assertFalse(row["levels"]["new"]["all_zero"])
        self.assertIn("采样全为零",brief)
        self.cli("record",w,"--issue","issue:2","--verdict","fixed","--reason","No proof",
                 "--evidence",*row["evidence"],code=1)
        self.cli("report",w,"--lang","en")
        en = (w/"final-2/brief.txt").read_text(encoding="utf-8")
        self.assertIn("No listening was logged",en)
        self.assertIn("all samples zero",en)

    def test_audio_comparison_needs_both_actual_listens(self):
        demo = self.work/"sound-demo"
        self.cli("demo", "--out", demo, "--lang", "en")
        w = demo/"comparison"
        item = read(w/"diff.json")["findings"][1]
        spoken = (w/"brief.txt").read_text(encoding="utf-8")
        self.assertIn("1 audio difference at", spoken)
        self.assertIn("No listening was logged", spoken)
        self.assertIn("White flash.", spoken)
        self.assertNotIn("1 audio differences", spoken)
        old, new = item["evidence"]
        args = ("--source", "human", "--issue", "issue:2", "--verdict", "fixed",
                "--reason", "Waves continue", "--evidence", old, new)
        self.cli("record", w, *args, "--heard", old, code=1)
        self.assertFalse((w/"review.json").exists())
        self.cli("record", w, *args, "--heard", old, new)
        self.cli("report", w)
        self.assertEqual(read(w/"final/issues.json")["issues"], [])
        self.assertIn("Waves continue", (w/"final/brief.txt").read_text(encoding="utf-8"))
        self.assertNotIn("No listening was logged", (w/"final/brief.txt").read_text(encoding="utf-8"))
        self.assertTrue((w/"final"/old).is_file())
        self.assertNotRegex((w/"final/diff.json").read_text(encoding="utf-8"), r"[\u4e00-\u9fff]")
        self.cli("report", w, "--lang", "zh", "--out", w/"translated")
        spoken = (w/"translated/brief.txt").read_text(encoding="utf-8")
        self.assertIn("审片人复核，已修复。Waves continue", spoken)

    def test_english_and_silent_demo(self):
        out = self.work/"english"
        self.cli("demo", "--out", out, "--lang", "en", "--silent")
        self.assertFalse(read(out/"report.json")["video"]["has_audio"])
        self.assertEqual(read(out/"comparison/diff.json")["audio"]["state"], "absent")
        html = (out / "report.html").read_text(encoding="utf-8")
        self.assertIn('lang="en"', html)
        self.assertIn('Video QA Kit<span>Review</span>', html)
        for name in ["report.md", "report.html", "brief.txt", "probe/report.md", "comparison/report.md",
                     "comparison/brief.txt", "comparison/issues.json"]:
            self.assertNotRegex((out/name).read_text(encoding="utf-8"), r"[\u4e00-\u9fff]")
        self.assert_portable(out)

    def test_group_hold_and_jump_and_distinguish_audio_identity_from_listening(self):
        ff = FFmpeg(os.getenv("FFMPEG","ffmpeg"))
        demo, w = self.work/"footage", self.work/"held"
        self.cli("demo", "--out", demo)
        clean, held = demo/"after.mp4", demo/"hold.mp4"
        ff.run("-i", clean, "-filter_complex",
               "[0:v]split[a][b];[a][b]freezeframes=first=61:last=72:replace=60[v]",
               "-map","[v]","-map","0:a","-c:a","copy","-c:v","libx264","-g",1,"-threads",1,"-crf",15,held)
        self.cli("review",held,"--out",w,"--max-images",10)
        self.cli("focus",held,"--work",w)
        q = json.loads(self.cli("queue",w).stdout)
        views = [row["path"] for row in q["next"]]
        self.assertLessEqual(len(views),10)
        self.cli("record",w,"--source","human","--seen",*views,
                 "--probe","probe:1","--target","spot:1","--action","fix",
                 "--reason","Hold and jump","--evidence",*views)
        self.cli("report",w)
        report = read(w/"final/report.json")
        self.assertEqual(report["coverage"]["planned_full"],96)
        finding, = report["findings"]
        self.assertEqual(finding["addresses"], ["probe:1","spot:1"])
        self.assertIn(73, finding["frames"])
        self.assertTrue(finding["linked_visual"])
        self.assertEqual(finding["linked_frames"], [72,73,74])
        diff = self.work/"repaired"
        self.cli("diff",held,clean,"--issues",w,"--out",diff)
        data = read(diff/"diff.json")
        self.assertEqual(data["findings"][0]["status"], "unconfirmed")
        points = {point["old_frame"] for point in data["findings"][0]["points"]}
        self.assertTrue({72,73,74} <= points)
        self.assertEqual(data["audio"]["state"], "unchanged")
        self.assertIn("没有试听记录", (diff/"brief.txt").read_text(encoding="utf-8"))

    def test_bundle_and_demo(self):
        out = self.work/"demo"
        self.cli("demo", "--out", out)
        self.assert_portable(out)
        flash, silence = read(out/"report.json")["findings"]
        self.assertEqual((flash["type"], flash["frames"]), ("flash_frame", [48]))
        self.assertEqual(silence["type"], "silence")
        for got, expected in zip(silence["segment"], [2.6, 3.4]):
            self.assertAlmostEqual(got, expected, delta=.01)
        diff = read(out/"comparison/diff.json")
        self.assertEqual([x["status"] for x in diff["findings"]], ["fixed","fixed"])
        self.assertEqual(diff["audio"]["state"], "changed")
        self.assertEqual([x["segment"] for x in diff["audio"]["changes"]], [[2.6, 3.4]])
        self.assertFalse(diff["findings"][1]["points"])
        skill = self.work/"video-review"
        self.cli("skill", "--out", skill)
        self.assertTrue((skill/"SKILL.md").is_file())
        self.assertTrue((skill/"report-format.md").is_file())
        self.assertTrue((skill/"field-guide.md").is_file())
        self.assertTrue((skill/"questions/occlusion.md").is_file())
        self.cli("skill", "--out", skill, code=1)
