"""Compare two local edits. A changed image alone never closes a visual issue."""
import json
import math
from tempfile import TemporaryDirectory
from pathlib import Path

import numpy as np

from . import audio, budget, compare, frames, mixes, probe, revision, sheets, speech
from .media import decode, fingerprint
from .issues import REPEATABLE, SOUND, issue_type
from .records import unique_object


class Cut:
    def __init__(self, ff, path, speech_only=False):
        self.path = path
        self.sha = fingerprint(path)
        self.pictures = probe.Pictures()
        self.t = decode(ff, path, None if speech_only else self.pictures.add)
        self.findings, self.cuts = ([], []) if speech_only else self.pictures.analyse(self.t)
        self.intentional_holds = []
        self.audio_end = 0

    def info(self):
        return dict(file=self.path.name, sha256=self.sha, **self.t.info())


def read_issues(path, old):
    history = []
    if path is None:
        return [], history
    if path.is_dir():
        data = revision.current_issues(path)
    else:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    if isinstance(data, dict):
        if "old" in data and "new" in data:
            raise ValueError("Use issues.json from the comparison, not diff.json with old frame numbers")
        if data.get("unmapped"):
            raise ValueError("Some issues have no corresponding interval. Re-anchor unmapped issues before comparing")
        if data.get("sha256", old.sha) != old.sha:
            raise ValueError("Issue report belongs to a different old video")
        old.prior_inputs = (data.get("speech") or {}).get("inputs", {})
        old.intentional_holds = revision.intentional_holds(data)
        history = revision.read_history(data, old.sha)
        data = data.get("findings", data.get("issues"))
    if not isinstance(data, list):
        raise ValueError("Expected an issue list or a report containing findings")
    result = []
    t = old.t
    for i, obj in enumerate(data, 1):
        if not isinstance(obj, dict):
            raise ValueError(f"Invalid issue {i}")
        kind = issue_type(obj.get("type", "visual"), f"Issue {i}")
        if ("frame" in obj and "frames" in obj) or ("time" in obj and "segment" in obj):
            raise ValueError(f"Issue {i} uses conflicting coordinates")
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
        if (kind not in SOUND and kind not in ("dropped_frame", "timestamp_gap", "timestamp_order")
                and any(t.stop(n) <= a + 1e-7 or t.times[n] >= b - 1e-7 for n in ns)):
            raise ValueError(f"Frame outside the segment in issue {i}")
        item = probe.finding(kind, a, b, ns,
                             str(obj.get("reason", "")), issue_id=obj.get("id", i))
        if obj.get("basis") == "measurement" and kind in speech.LABELS:
            item.update(measurement=True, reported_by=obj["source"])
        elif obj.get("source", "program") == "program" and obj.get("status") == "pending":
            item["measurement"] = True
        elif obj.get("source") and obj["source"] != "program":
            item["reported_by"] = obj["source"]
        if obj.get("linked_visual"):
            item["linked_visual"] = True
            anchors = obj.get("linked_frames", [])
            if not isinstance(anchors, list) or not all(type(n) is int and n in ns for n in anchors):
                raise ValueError(f"Linked frame outside issue {i}")
            item["linked_frames"] = sorted(set(anchors))
        # A list of isolated frames does not claim the entire intervening scene.
        if "segment" not in obj and "time" not in obj and len(ns) < ns[-1] - ns[0] + 1:
            item["intervals"] = [[float(t.times[n]), t.stop(n)] for n in ns]
        result.append(item)
    return result, history


def overlap(left, right):
    return min(left[1], right[1]) > max(left[0], right[0]) + 1e-7


def verdict(issue, old, new):
    a, b = issue["segment"]
    if a < new.t.times[0] - 1e-6 or b > new.t.end + 1e-6:
        return "unconfirmed", "新版没有覆盖原区间。"
    kind = issue["type"]
    if kind in speech.LABELS:
        measured = speech.timing_verdict(issue, old, new)
        if measured:
            return measured
        return "unconfirmed", "请核对字幕、原稿或人声证据，未自动判定修复。"
    if kind not in REPEATABLE or issue.get("linked_visual"):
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
        issue["points"] = []
        if comp is None and issue["type"] not in SOUND and issue["type"] not in speech.LABELS:
            issue.update(status="unconfirmed", verdict="未审画面，保留旧问题。")
            continue
        issue["status"], issue["verdict"] = verdict(issue, old, new)
        if comp is None:
            continue
        windows = [comp.window(*r) for r in issue.get("intervals", [issue["segment"]])]
        windows = [w for w in windows if w is not None]
        if not windows or issue["type"] in SOUND:
            continue
        peak = max((comp.peak(*w) for w in windows), key=lambda i: comp.scores[i])
        ns = issue["frames"]
        if ns and len(ns) <= 6:
            indices = {int(comp.old.searchsorted(n)) for n in ns}
            indices = sorted(i for i in indices if i < len(comp.old) and comp.old[i] in ns)
        else:
            indices = sorted({windows[0][0], peak, windows[-1][1]})
            # A motion jump can be just before the last frame of a hold's
            # wider context. Keep the actual transition on the evidence list.
            for n in issue.get("linked_frames", []):
                j = int(comp.old.searchsorted(n))
                if j < len(comp.old) and comp.old[j] == n:
                    indices.append(j)
            indices = sorted(set(indices))
        if not indices:
            indices = [peak]
        issue["points"] = [describe_point(comp, i, old, new) for i in indices]
        issue["max_block_delta"] = round(float(comp.scores[peak]), 3)


def added_hold_spans(row, windows, timeline):
    """Subtract old holds from this one. Windows are ordered latest first."""
    start, end = row["segment"]
    def part(a, b):
        # Timestamps are rounded to seven decimals in the detector report.
        lo = max(row["frames"][0], int(timeline.times.searchsorted(a + 1e-7, side="right")) - 1)
        hi = min(row["frames"][-1] + 1, int(timeline.times.searchsorted(b - 1e-7)))
        return dict(row, segment=[a, b], frames=list(range(lo, hi)),
                    reason=f"静止画面在这段新增了 {hi-lo} 帧。", reason_en=f"Hold extended by {hi-lo} frame(s) here.")

    for a, b in reversed(windows):
        if a >= end - 1e-7:
            break
        if a > start + 1e-7:
            yield part(start, a)
        start = max(start, b)
        if start >= end - 1e-7:
            return
    yield part(start, end)


def added_events(old, new):
    """Only carry detector events, never infer a new defect from a pixel delta."""
    prior = {}
    for row in sorted(old.findings, key=lambda f: f["segment"][0], reverse=True):
        prior.setdefault(row["type"], []).append(row["segment"])
    # Only follow explicitly dismissed holds. Removing a flash between still
    # pictures must not introduce an unrelated freeze alert.
    declared = {}
    for hold in sorted(old.intentional_holds, key=lambda h: h["segment"][0], reverse=True):
        declared.setdefault(hold["type"], []).append(hold["segment"])
    for row in sorted(new.findings, key=lambda f: f["segment"][0]):
        windows = prior.get(row["type"], [])
        while windows and windows[-1][1] <= row["segment"][0] + 1e-7:
            windows.pop()
        if windows and overlap(windows[-1], row["segment"]):
            holds = declared.get(row["type"], [])
            start, end = row["segment"]
            while holds and holds[-1][1] <= start + 1e-7:
                holds.pop()
            if holds and overlap(holds[-1], row["segment"]):
                for a, b in reversed(holds):
                    if a >= end - 1e-7:
                        break
                    if b > start + 1e-7:
                        new.intentional_holds.append(dict(type=row["type"], segment=[max(a, start), min(b, end)]))
                yield from added_hold_spans(row, windows, new.t)
            continue
        yield row


def new_detections(old, new, comp):
    result = []
    for row in sorted(added_events(old, new), key=lambda f: f["segment"][0]):
        item = dict(row, points=[], evidence=[])
        if comp is not None and row["type"] not in SOUND:
            ns = row.get("neighbors", row["frames"])
            chosen = set(ns) if len(ns) <= 6 else {ns[0],ns[-1]}
            if len(ns) > 6 and (window := comp.window(*row["segment"])):
                chosen.add(int(comp.new[comp.peak(*window)]))
            for n in sorted(chosen):
                i = int(comp.new.searchsorted(n))
                if i < len(comp.new) and comp.new[i] == n:
                    item["points"].append(describe_point(comp, i, old, new))
        result.append(item)
    return result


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


def context_pairs(comp, keys):
    """One adjacent comparison on either side, without widening the issue."""
    def position(a, b):
        return max(int(comp.old.searchsorted(a)), int(comp.new.searchsorted(b)))
    start, end = position(*keys[0]), position(*keys[-1])
    window = list(keys)
    if start:
        window.insert(0, (int(comp.old[start-1]), int(comp.new[start-1])))
    if end+1 < len(comp.times):
        window.append((int(comp.old[end+1]), int(comp.new[end+1])))
    return window


def render_pairs(ff, old, new, comp, items, out):
    """Keep the individual evidence points but open just one image per short event."""
    pages, indexed = {}, {}
    # Give multi-frame rows first choice. A change at the same peak reuses their sheet.
    for item in sorted(items, key=lambda row: -len(row["points"])):
        points = item["points"]
        for i in range(0, len(points), 6):
            group = points[i:i+6]
            keys = [(p["old_frame"],p["new_frame"]) for p in group]
            name = indexed.get(keys[0])
            if not name or not all(k in pages[name] for k in keys):
                a, b = keys[0]
                if len(keys) == 1:
                    name = f"pair-{a:08d}-{b:08d}.png"
                    pages[name] = keys
                else:
                    name = f"pairs-{len(pages)+1:04d}.png"
                    pages[name] = context_pairs(comp, keys)
                for key in keys:
                    indexed[key] = name
            for pt in group:
                pt["file"] = name
            if name not in item["evidence"]:
                item["evidence"].append(name)
    if not pages:
        return
    with TemporaryDirectory(dir=out) as folder:
        paths = []
        for side, cut in enumerate((old, new)):
            directory = Path(folder) / str(side)
            directory.mkdir()
            ns = sorted({k[side] for group in pages.values() for k in group})
            filters = "scale=960:540:force_original_aspect_ratio=decrease,setsar=1"
            images, _ = frames.stills(ff, cut.path, ns, filters, directory)
            paths.append({n: directory / img for n, img in images.items()})
        for name, group in pages.items():
            if len(group) > 1:
                rows = [[(paths[0][a], a, old.t.times[a]), (paths[1][b], b, new.t.times[b])]
                        for a,b in group]
                sheets.pairs(ff, out/name, rows, old.t.height > old.t.width or new.t.height > new.t.width)
                continue
            a, b = group[0]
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


def scan_tracks(ff, old, new):
    for cut in (old, new):
        if cut.t.has_audio:
            stats = audio.inspect(ff, cut.path, None)
            cut.audio_end = stats["duration_s"]
            cut.findings.extend(probe.sound_findings(cut.t, stats))


def soundtrack(ff, old, new, issues, fresh, out):
    if not old.t.has_audio or not new.t.has_audio:
        state = "added" if new.t.has_audio else "removed" if old.t.has_audio else "absent"
        return dict(state=state, changes=[])
    paths = old.path, new.path
    result = compare.sound(ff, *paths, findings=issues + fresh)
    sound_evidence(ff, paths, old, new, issues, out, result["changes"], "audio_change")
    sound_evidence(ff, paths, old, new, issues, out, result.get("candidates", []), "audio_candidate")
    return result


def issue_audio(ff, old, new, items, sound, out):
    for i, row in enumerate(items):
        if row["type"] not in SOUND or row["type"] == "mix_change":
            continue
        a, b = row["segment"]
        if min(old.audio_end, new.audio_end) < b - 1e-5:
            continue
        # Reuse excerpts only when the time bases and the covered range match.
        for event in sound["changes"] + sound.get("candidates", []):
            start = event["audio_start_s"]
            if (not sound.get("offset_ms") and start <= a and
                    b <= min(start+6, event["segment"][1]+.5)):
                row["evidence"] = event["evidence"]
                break
        else:
            start = max(0, a-.5)
            if start+6 < b:
                row["partial_audio"] = True
            for side, cut in (("old", old), ("new", new)):
                name = f"{side}-issue-{i:04d}.wav"
                audio.extract(ff, cut.path, start, min(start+6, b+.5), out / name)
                row["evidence"].append(name)


def run(ff, args, out):
    config = budget.for_args(args)
    masters = mixes.compare(ff, *args.mixes) if args.mixes else None
    speech_only = config["mode"] == "speech"
    old = Cut(ff, args.video, speech_only)
    issues, history = read_issues(args.issues, old)
    new = Cut(ff, args.new, speech_only)
    comp = None if speech_only else compare.differences(ff, args, old.t, new.t)
    start = max(float(old.t.times[0]), float(new.t.times[0]))
    end = min(old.t.end, new.t.end)
    if start >= end:
        raise ValueError("No overlapping presentation times")
    scan_tracks(ff, old, new)
    speech_diff = speech.compare_cuts(ff, args, old, new)
    review(issues, comp, old, new)
    fresh = new_detections(old, new, comp)
    sound = soundtrack(ff, old, new, issues, fresh, out)
    changes = [] if speech_only else video_changes(comp, old, new, issues)
    issue_audio(ff, old, new, issues + fresh, sound, out)
    render_pairs(ff, old, new, comp, issues + fresh + changes, out)
    checked = []
    unchecked = ["semantic_repair", "audio_visual_events", "edit_retiming"]
    (unchecked if speech_only else checked).append("visual_change")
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
    for key in ("subtitles", "narration"):
        (checked if speech_diff and speech_diff[key] is not None else unchecked).append(key + "_change")
    data = dict(speech=speech_diff, old=old.info(), new=new.info(), history=history, checked=checked, unchecked=unchecked,
                alignment="audio_only" if speech_only else "nearest_pts",
                common_segment=[start,end] if speech_only else [float(comp.times[0]), float(comp.end)],
                block_threshold=compare.BLOCK_THRESHOLD, grid=[compare.WIDTH, compare.HEIGHT],
                findings=issues, new_findings=fresh, changes=changes, audio=sound, mixes=masters,
                intentional_holds=new.intentional_holds,
                viewing=config, same_timeline=(old.t.count == new.t.count and
                    abs(old.t.end-new.t.end) < 1e-5 and
                    bool(np.allclose(old.t.times, new.t.times, rtol=0, atol=1e-5))))
    for cut in (old, new):
        if fingerprint(cut.path) != cut.sha:
            raise ValueError("Video changed while preparing the comparison")
    data["lang"] = getattr(args, "lang", "zh")
    data["hashes"] = {p.name: fingerprint(p) for p in sorted(out.iterdir()) if p.is_file()}
    revision.write(data, out)
    print(f"{len(issues)} previous issues, {len(fresh)} new alerts, {len(changes)} visual spans, "
          f"audio: {sound['state']}.")
