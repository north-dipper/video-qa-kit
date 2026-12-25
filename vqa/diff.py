"""Compare two local edits. A changed image alone never closes a visual issue."""
import json
import math
from tempfile import TemporaryDirectory
from pathlib import Path

import numpy as np

from . import audio, budget, compare, frames, mixes, probe
from .diff_report import markdown, english_markdown
from .media import decode, fingerprint, write_json


class Cut:
    def __init__(self, ff, path):
        self.path = path
        self.sha = fingerprint(path)
        self.pictures = probe.Pictures()
        self.t = decode(ff, path, self.pictures.add)
        self.findings, self.cuts = self.pictures.analyse(self.t)
        self.audio_end = 0

    def info(self):
        return dict(file=self.path.name, sha256=self.sha, **self.t.info())


def read_issues(path, old):
    if path is None:
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        if data.get("sha256", old.sha) != old.sha:
            raise ValueError("Issue report belongs to a different old video")
        data = data.get("findings", data.get("issues"))
    if not isinstance(data, list):
        raise ValueError("Expected an issue list or a report containing findings")
    result = []
    t = old.t
    for i, obj in enumerate(data, 1):
        if not isinstance(obj, dict):
            raise ValueError(f"Invalid issue {i}")
        ns = obj.get("frames", [])
        if "frame" in obj:
            ns = [obj["frame"]]
        if obj.get("frame_kind") == "missing_slot":
            ns = obj.get("neighbors", [])
        if not isinstance(ns, list) or not all(type(n) is int and 0 <= n < t.count for n in ns):
            raise ValueError(f"Invalid source frame in issue {i}")
        ns = sorted(set(ns))
        if "segment" in obj:
            segment = obj["segment"]
        elif "time" in obj:
            segment = [obj["time"], obj["time"]]
        elif ns:
            segment = [float(t.times[ns[0]]), t.stop(ns[-1])]
        else:
            raise ValueError(f"Issue {i} needs a segment, time or frame number")
        if (not isinstance(segment, list) or len(segment) != 2 or
                not all(type(x) in (int, float) and math.isfinite(x) for x in segment)):
            raise ValueError(f"Invalid segment in issue {i}")
        a, b = segment
        if a < 0 or a > b or a >= t.end or b > t.end + 1e-5:
            raise ValueError(f"Issue {i} outside the old video")
        if a == b:
            b = t.stop(max(0, int(t.times.searchsorted(a + 1e-7, side="right")) - 1))
        item = probe.finding(str(obj.get("type", "visual")), a, b, ns,
                             str(obj.get("reason", "")), issue_id=obj.get("id", i))
        if obj.get("source") == "program" and obj.get("status") == "pending":
            item["measurement"] = True
        # A list of isolated frames does not claim the entire intervening scene.
        if "segment" not in obj and "time" not in obj and len(ns) < ns[-1] - ns[0] + 1:
            item["intervals"] = [[float(t.times[n]), t.stop(n)] for n in ns]
        result.append(item)
    return result


# Only checks repeatable from the two files can have a measured verdict.
REPEATABLE = {"black_frames", "flash_frame", "duplicate_frame", "freeze",
              "dropped_frame", "silence", "clipping"}
SOUND = {*probe.AUDIO, "av_offset", "audio_change", "audio_candidate", "mix_change"}


def overlap(left, right):
    return min(left[1], right[1]) > max(left[0], right[0]) + 1e-7


def verdict(issue, old, new):
    a, b = issue["segment"]
    if a < new.t.times[0] - 1e-6 or b > new.t.end + 1e-6:
        return "unconfirmed", "新版没有覆盖原区间。"
    kind = issue["type"]
    if kind not in REPEATABLE:
        return "unconfirmed", "需按原问题复看，画面差值不能证明内容是否修好。"
    if kind in SOUND and not (old.t.has_audio and new.t.has_audio):
        return "unconfirmed", "缺少可对照的音轨。"
    if kind in SOUND and (b > old.audio_end + 1e-5 or b > new.audio_end + 1e-5):
        return "unconfirmed", "音轨没有覆盖原区间。"

    def detected(cut):
        return any(f["type"] == kind and overlap(interval, f["segment"])
                   for interval in issue.get("intervals", [issue["segment"]])
                   for f in cut.findings)

    if not detected(old):
        return "unconfirmed", "原片在这段没有复现该项检测。"
    if detected(new):
        return "present", "新版同一时间段仍触发相同检测。"
    if kind == "dropped_frame" and old.t.rate == new.t.rate and abs(old.t.end - new.t.end) < 1e-5:
        step = 1 / float(old.t.rate)
        times = new.t.times
        positions = times[(times >= a - 1e-6) & (times < b - 1e-6)]
        if (len(positions) and abs(len(positions) * step - (b-a)) < 1e-5 and
                np.allclose(positions, a + step * np.arange(len(positions)), rtol=0,
                            atol=min(step / 4, max(new.t.tick, 1e-6)))):
            return "fixed", "新版在原缺口的各个预期时间点均有画面。"
    if old.t.count != new.t.count or not np.allclose(
            old.t.times, new.t.times, rtol=0, atol=1e-5):
        return "unconfirmed", "两版时间线不同，需确认动作位置。"
    return "fixed", "原片触发此检测，新版同一时间段已不再触发。"


def describe_point(comp, i, old, new):
    pt = comp.point(i)
    a, b = pt["old_frame"], pt["new_frame"]
    pt.update(old_time=round(float(old.t.times[a]), 7), new_time=round(float(new.t.times[b]), 7),
              old_luma=round(float(old.pictures.stats[a][0]), 2),
              new_luma=round(float(new.pictures.stats[b][0]), 2))
    return pt


def review(issues, comp, old, new):
    for issue in issues:
        issue["status"], issue["verdict"] = verdict(issue, old, new)
        windows = [comp.window(*r) for r in issue.get("intervals", [issue["segment"]])]
        windows = [w for w in windows if w is not None]
        issue["points"] = []
        if not windows or issue["type"] in SOUND:
            continue
        peak = max((comp.peak(*w) for w in windows), key=lambda i: comp.scores[i])
        ns = issue["frames"]
        if ns and len(ns) <= 6:
            indices = {int(comp.old.searchsorted(n)) for n in ns}
            indices = sorted(i for i in indices if i < len(comp.old) and comp.old[i] in ns)
        else:
            indices = sorted({windows[0][0], peak, windows[-1][1]})
        if not indices:
            indices = [peak]
        issue["points"] = [describe_point(comp, i, old, new) for i in indices]
        issue["max_block_delta"] = round(float(comp.scores[peak]), 3)


def video_changes(comp, old, new, issues):
    changes = []
    covered = np.zeros(len(comp.times), dtype=bool)
    for issue in issues:
        for segment in issue.get("intervals", [issue["segment"]]):
            interval = comp.window(*segment)
            if interval and issue["type"] not in SOUND:
                covered[interval[0]:interval[1]+1] = True
    cuts = [c["time"] for c in old.cuts + new.cuts]
    for lo, hi in comp.spans(cuts):
        a, b = int(comp.old[lo]), int(comp.old[hi])
        c, d = int(comp.new[lo]), int(comp.new[hi])
        end = comp.times[hi+1] if hi+1 < len(comp.times) else comp.end
        peak = describe_point(comp, comp.peak(lo, hi), old, new)
        item = probe.finding("visual_change", comp.times[lo], end, [a, b],
                             f"旧版 {b-a+1} 帧，新版 {d-c+1} 帧，局部平均绝对差最高 {peak['block_delta']:.2f}。",
                             new_frames=[c, d], points=[peak])
        outside = (~covered[lo:hi+1]) & (comp.scores[lo:hi+1] >= compare.BLOCK_THRESHOLD)
        item["outside_issues"] = []
        for start, stop in probe.runs(outside):
            j = stop + lo + 1
            item["outside_issues"].append([round(float(comp.times[start+lo]), 7),
                                           round(float(comp.times[j] if j < len(comp.times) else comp.end), 7)])
        changes.append(item)
    return changes


def render_pairs(ff, old, new, items, out):
    """Decode each original once for all its evidence frames."""
    pairs = {}
    for item in items:
        for pt in item["points"]:
            key = pt["old_frame"], pt["new_frame"]
            pt["file"] = pairs.setdefault(key, f"pair-{key[0]:08d}-{key[1]:08d}.png")
            item["evidence"].append(pt["file"])
    if not pairs:
        return
    with TemporaryDirectory(dir=out) as folder:
        paths = []
        for side, cut in enumerate((old, new)):
            directory = Path(folder) / str(side)
            directory.mkdir()
            ns = sorted({k[side] for k in pairs})
            filters = "scale=960:540:force_original_aspect_ratio=decrease,setsar=1"
            images, _ = frames.stills(ff, cut.path, ns, filters, directory)
            paths.append({n: directory / img for n, img in images.items()})
        for (a, b), name in pairs.items():
            ff.run("-i", paths[0][a], "-i", paths[1][b], "-filter_complex",
                   "[0:v]pad=960:540:(ow-iw)/2:(oh-ih)/2[left];"
                   "[1:v]pad=960:540:(ow-iw)/2:(oh-ih)/2[right];[left][right]hstack",
                   "-threads", 2, "-update", 1, out / name)


def sound_evidence(ff, paths, old, new, issues, out, events, kind):
    for i, event in enumerate(events):
        a, b = event["segment"]
        c, d = event.get("new_segment", (a, b))
        if kind == "mix_change":
            reason = f"无损终混有 {event['changed_samples']} 个采样位置不同。"
            confidence = "high"
        elif kind == "audio_candidate":
            if "transient_rise_db" in event:
                reason = (f"短促差异。按 100 毫秒计算，最大差值为 {event['peak_rms_dbfs']:g} dBFS，"
                          f"相对差值最多比附近中位数高 {event['transient_rise_db']:g} dB。"
                          "可能来自改音或编码，请对照试听。")
            elif event.get("tonal"):
                reason = "这段差异中有声音集中在少数频率，可能是轻声改动，请对照试听。"
            else:
                reason = "持续微小差异，可能是重压缩残差，也可能是轻声改动，需试听。"
            confidence = "low"
        else:
            reason = f"声音差值最响的 100 毫秒为 {event['peak_rms_dbfs']:g} dBFS。"
            confidence = "medium"
        event.update(probe.finding(kind, a, b, old.t.overlapping(a, b), reason,
                                   new_frames=new.t.overlapping(c, d), confidence=confidence))
        if kind == "audio_candidate":
            event["status"] = "unconfirmed"
        event["outside_issues"] = not any(
            item["type"] in SOUND and overlap(item["segment"], event["segment"]) for item in issues
        )
        # Give both excerpts the same amount of lead-in after offset correction.
        lead = min(0.5, a, c)
        event["audio_start_s"] = a - lead
        event["new_audio_start_s"] = c - lead
        for label, path, start, end in (("old", paths[0], a-lead, b), ("new", paths[1], c-lead, d)):
            name = f"{label}-{kind}-{i:04d}.wav"
            audio.extract(ff, path, start, min(end + 0.5, start + 6), out / name)
            event["evidence"].append(name)


def soundtrack(ff, old, new, issues, out):
    if not old.t.has_audio or not new.t.has_audio:
        state = "added" if new.t.has_audio else "removed" if old.t.has_audio else "absent"
        return dict(state=state, changes=[])
    if any(item["type"] in ("clipping", "silence") for item in issues):
        for cut in (old, new):
            stats = audio.inspect(ff, cut.path, None)
            cut.audio_end = stats["duration_s"]
            cut.findings.extend(probe.sound_findings(cut.t, stats))
    paths = old.path, new.path
    result = compare.sound(ff, *paths)
    sound_evidence(ff, paths, old, new, issues, out, result["changes"], "audio_change")
    sound_evidence(ff, paths, old, new, issues, out, result.get("candidates", []), "audio_candidate")
    return result


def run(ff, args, out):
    config = budget.for_args(args)
    masters = mixes.compare(ff, *args.mixes) if args.mixes else None
    old = Cut(ff, args.video)
    issues = read_issues(args.issues, old)
    new = Cut(ff, args.new)
    comp = compare.differences(ff, args, old.t, new.t)
    sound = soundtrack(ff, old, new, issues, out)
    review(issues, comp, old, new)
    changes = video_changes(comp, old, new, issues)
    render_pairs(ff, old, new, issues + changes, out)
    checked = ["visual_change"]
    unchecked = ["semantic_repair", "audio_visual_events", "edit_retiming"]
    if sound["state"] in ("unchanged", "changed", "below_threshold", "review", "shifted"):
        checked.append("audio_change")
    else:
        unchecked.append("audio_change")
    if sound.get("offset_ms") is None:
        unchecked.append("audio_offset")
    else:
        checked.append("audio_offset")
    if masters:
        sound_evidence(ff, args.mixes, old, new, issues, out, masters["changes"], "mix_change")
        checked.append("mix_change")
    else:
        unchecked.append("mix_change")
    data = dict(old=old.info(), new=new.info(), checked=checked, unchecked=unchecked,
                alignment="nearest_pts", common_segment=[float(comp.times[0]), float(comp.end)],
                block_threshold=compare.BLOCK_THRESHOLD, grid=[compare.WIDTH, compare.HEIGHT],
                findings=issues, changes=changes, audio=sound, mixes=masters)
    data["lang"] = getattr(args, "lang", "zh")
    body = english_markdown(data) if data["lang"] == "en" else markdown(data)
    write_json(out / "diff.json", data)
    write_json(out / "queue.json", budget.comparison(config, issues, changes))
    (out / "report.md").write_text(body, encoding="utf-8")
    print(f"{len(issues)} previous issues, {len(changes)} visual spans, audio: {sound['state']}")
