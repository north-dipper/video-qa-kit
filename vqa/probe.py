"""Local measurements and review candidates. Findings are not editorial verdicts."""
import numpy as np

from . import audio, local, narration, speech
from .frames import stills
from .media import decode, fingerprint, write_json


def runs(mask):
    """Contiguous true runs as inclusive endpoint pairs."""
    edges = np.flatnonzero(np.diff(np.r_[False, mask, False])).tolist()
    return zip(edges[::2], (stop - 1 for stop in edges[1::2]))


def priority(item):
    """Viewing order only. A detector never decides whether to change the edit."""
    kind = item["type"]
    if item.get("pronunciation") and item.get("action") != "fix":
        return "low"
    if item.get("action") == "decide":
        return "normal"
    if item.get("action") == "fix" or kind in {
            "clipping", "dropped_frame", "timestamp_order", "timestamp_gap", "av_offset", "flash_frame"}:
        return "high"
    if kind == "duplicate_frame" and len(item["frames"]) == 1:
        return "low"
    return "normal"


def finding(kind, start, end, frames, reason, **extra):
    return dict(segment=[round(float(start), 7), round(float(end), 7)], type=kind,
                frames=frames, reason=reason, source="program", status="pending",
                evidence=[], confidence=extra.pop("confidence", "medium"), **extra)


def timestamps(t):
    """Classify gaps as missing slots only for an otherwise regular cadence."""
    delta = np.diff(t.times)
    positive = delta[delta > 0]
    if not positive.size and t.count > 1:
        raise ValueError("No increasing video timestamps")
    step = float(np.median(positive)) if positive.size else 1 / float(t.rate)
    nominal = 1 / float(t.rate)
    tolerance = max(1.1 * t.tick, step * 0.04)
    if abs(nominal - step) <= tolerance:
        step = nominal
    regular = not len(positive) or (np.abs(positive - step) <= tolerance).mean() >= 0.9
    for i in np.flatnonzero((delta <= 0) | (delta > step * 1.5)).tolist():
        a, b = t.times[i:i + 2]
        if b <= a:
            yield finding("timestamp_order", b, a + step, [i, i + 1],
                          "相邻画面的播放时间没有递增。", confidence="high")
            continue
        slots = round((b - a) / step)
        if regular and 2 <= slots <= 10000 and abs(b - a - slots * step) <= tolerance:
            first = round((a - t.times[0]) / step) + 1
            yield finding("dropped_frame", a + step, b, list(range(first, first + slots - 1)),
                          f"解码帧 {i} 和 {i+1} 之间缺 {slots-1} 个预期画面时间点。请核对是否有意延长停留。",
                          frame_kind="missing_slot", neighbors=[i, i + 1])
        elif regular:
            yield finding("timestamp_gap", a + step, b, [i, i + 1],
                          f"两个画面的播放时间相隔 {b-a:.4f} 秒，间隔不规则。")


class Pictures:
    def __init__(self, *, signals=False):
        self.prev = None
        self.stats = []
        self.changes = local.Changes() if signals else None

    def add(self, pixels):
        gray = pixels.astype(np.float32)
        if self.changes is not None:
            self.changes.add(gray)
        diff = np.abs(gray - self.prev).mean() if self.prev is not None else 0.0
        self.stats.append((gray.mean(), (gray <= 16).mean(), (gray >= 235).mean(), diff))
        self.prev = gray

    def analyse(self, t):
        if t.count != len(self.stats):
            raise ValueError("Presentation timestamp count differs from decoded frame count")
        light, dark, white, diff = np.array(self.stats).T
        items = list(timestamps(t))

        def add(kind, a, b, description):
            row = finding(kind, t.times[a], t.stop(b), list(range(a, b + 1)), description)
            if kind in ("flash_frame", "black_frames"):
                levels = light[a:b+1]
                row["mean_luma_range"] = [round(float(x), 2) for x in (levels.min(), levels.max())]
            items.append(row)

        black = dark >= 0.98
        for a, b in runs(black):
            add("black_frames", a, b, f"{b-a+1} 帧接近全黑，请核对淡入淡出。")
        flashes = np.zeros(t.count, dtype=bool)
        # Letterbox bars may occupy a quarter of the frame, and a flash can
        # ramp in/out over several frames rather than spike in one step.
        for a, b in runs(white >= 0.65):
            if t.stop(b) - t.times[a] > 0.35:
                continue
            context = max(1, round(float(t.rate) * 0.25))
            nearby = light[max(0, a-context):b+1+context]
            if light[a:b+1].max() - nearby.min() > 45:
                flashes[a:b+1] = True
                add("flash_frame", a, b, f"画面突然接近全白，持续 {b-a+1} 帧。")

        # A still run includes its first image. Short repeats only cite the copies.
        marked = black | flashes
        repeated = (diff < 0.05) & ~marked & ~np.roll(marked, 1)
        repeated[0] = False
        for a, b in runs(repeated):
            if t.stop(b) - t.times[a-1] >= 1 - 1e-6:
                add("freeze", a-1, b, f"连续 {b-a+2} 帧画面几乎不动。")
            else:
                add("duplicate_frame", a, b, f"{b-a+1} 帧与前一帧几乎相同。")

        # Cuts can be intentional. Keep them as navigation hints, outside findings.
        cuts = [dict(frame=i, time=round(float(t.times[i]), 7), mean_delta=round(float(diff[i]), 3))
                for i in np.flatnonzero(diff >= 32).tolist()
                if not (marked[i] or marked[i-1]) and diff[i] == max(diff[i-1:i+2])]
        return items, cuts


def sound_findings(t, stats):
    for a, b, count in stats["clipping"]:
        yield finding("clipping", a, b, t.overlapping(a, b),
                      f"有 {count} 个采样点接近满幅，疑似削顶。", samples=count)
    for a, b in stats["silence"]:
        yield finding("silence", a, b, t.overlapping(a, b),
                      f"连续 {b-a:.3f} 秒低于 −60 dB，可能是有意留白。")
    lag = stats.get("offset_ms")
    if lag is not None and abs(lag) > 5:
        direction = "晚" if lag > 0 else "早"
        yield finding("av_offset", t.times[0], t.end, [0, t.count-1],
                      f"声音比参考音轨{direction} {abs(lag):g} 毫秒。",
                      offset_ms=lag, reference=stats["reference"])


def luma(row, en=False):
    if "mean_luma_range" not in row:
        return ""
    lo, hi = row["mean_luma_range"]
    value = f"{lo:g}" if lo == hi else f"{lo:g}–{hi:g}"
    return (f"Mean frame luma {value} (160 × 90, scale 0–255)." if en else
            f"逐帧平均亮度 {value}（160 × 90 缩略图，范围 0 至 255）。")


AUDIO = ["loudness", "true_peak", "clipping", "silence"]
LABELS = {
    "decode": "完整解码", "frame_count": "帧数", "timestamps": "时间戳",
    "duplicate_frame": "重复帧", "freeze": "定格", "black_frames": "黑场",
    "flash_frame": "闪白", "cuts": "切镜候选", "loudness": "响度",
    "true_peak": "真峰值", "clipping": "削顶", "silence": "静音",
    "av_offset": "相对参考音轨的偏移", "visual_semantics": "画面内容和动作",
    "audio_visual_events": "声音与画面事件是否吻合",
}


LABELS.update({k: v[0] for k, v in speech.LABELS.items()})
LABELS[speech.MISSING] = "听写（未装语音识别依赖）"


def evidence(ff, video, t, items, out, *, speech_only=False):
    # Keep filenames tied to actual decoded frames, even across timestamp gaps.
    groups = []
    for item in items:
        if item["type"] in AUDIO or item["type"] == "av_offset" or item["type"] in speech.SOUND:
            groups.append([])
        elif "neighbors" in item:
            groups.append(item["neighbors"])
        else:
            a, b = item["frames"][0], item["frames"][-1]
            groups.append(sorted({max(0, a-1), a, b, min(t.count-1, b+1)}))
    frames = sorted({n for group in groups for n in group})
    images, _ = stills(ff, video, [] if speech_only else frames, "scale=w='min(iw,640)':h=-1", out)
    for i, (item, group) in enumerate(zip(items, groups)):
        if group:
            if speech_only:
                continue
            item["evidence"] = [images[n] for n in group]
        else:
            a, b = item["segment"]
            start = max(0, a - 0.5)
            end = min(start + 6, b + 0.5)
            name = f"audio-{i:04d}.wav"
            audio.extract(ff, video, start, end, out / name)
            item["evidence"] = [name]
            item["audio_start_s"] = start


def report(data):
    from .render import md
    m = data["video"]
    lines = ["# 视频体检", "", f"{m['frame_count']} 帧，{m['width']} × {m['height']}，"
             f"画面时长 {m['end_s'] - m['start_s']:.3f} 秒。",
             "", "已查：" + "、".join(LABELS[k] for k in data["checked"]), "",
             "未查或无法确认：" + "、".join(LABELS[k] for k in data["unchecked"]), ""]
    if "audio" in data:
        a = data["audio"]
        peak = a["true_peak_dbtp"]
        peak_text = f"{peak:g} dBTP" if peak is not None else "负无穷"
        lines.append(f"综合响度 {a['loudness_lufs']} LUFS，真峰值 {peak_text}。")
        if a.get("offset_ms") is not None:
            lines.append(f"与参考音轨的整体偏移 {a['offset_ms']:g} 毫秒，正值表示声音较晚。")
        elif "reference" in a:
            lines.append("参考音轨无法稳定对齐，未判定整体偏移。")
        else:
            lines.append("未提供参考音轨，未测整体偏移。")
        lines.append("")
    else:
        lines.extend(["视频没有音轨。", ""])
    lines.extend(md(line) for line in narration.details(data.get("speech"), False))
    lines.extend(["## 待复核", "", "帧号从 0 开始。以下是程序筛出的线索。", ""])
    if not data["findings"]:
        lines.append("本次检查未发现异常候选。")
    for item in data["findings"]:
        ns = item["frames"]
        label = "缺失时间格" if "neighbors" in item else "帧"
        ids = f"{label} {ns[0]}" if ns else ""
        if len(ns) > 1:
            ids += f"–{ns[-1]}"
        a, b = item["segment"]
        rank = {"high": "优先看", "normal": "建议看", "low": "可后看"}[priority(item)]
        reason = md(item["reason"]) if item["type"] in speech.LABELS else item["reason"]
        lines.extend([f"### {a:.4f}–{b:.4f} 秒 {ids} · {rank}", "", reason, ""])
        if luma(item):
            lines.append(luma(item))
        for path in item["evidence"]:
            if path.endswith(".wav"):
                lines.append(f"[试听从 {item['audio_start_s']:.3f} 秒开始的原声]({path})")
            else:
                n = int(path[6:-4])
                role = "前一帧" if n < ns[0] else "后一帧" if n > ns[-1] else "候选画面"
                if "neighbors" in item:
                    role = "缺口前" if n == item["neighbors"][0] else "缺口后"
                lines.append(f"![{role}，第 {n} 帧]({path})")
        lines.append("")
    lines.extend(["## 切镜候选", "", "画面突变单独列出，不计入异常。", ""])
    for cut in data["cuts"]:
        lines.append(f"- {cut['time']:.4f} 秒，第 {cut['frame']} 帧，平均亮度差 {cut['mean_delta']}。")
    return "\n".join(lines) + "\n"


def scan(ff, video, reference=None, *, signals=False, options=None):
    """Share a single analysis pass with the guided review workflow."""
    speech_only = getattr(options, "mode", None) == "speech"
    pictures = Pictures(signals=signals and not speech_only)
    t = decode(ff, video, None if speech_only else pictures.add)
    items, cuts = ([], []) if speech_only else pictures.analyse(t)
    checked = ["decode", "frame_count"]
    if not speech_only:
        checked.extend(["timestamps", "duplicate_frame", "freeze", "black_frames", "flash_frame", "cuts"])
    unchecked = ["visual_semantics", "audio_visual_events"]
    data = dict(file=video.name, sha256=fingerprint(video),
                video=t.info(), checked=checked, unchecked=unchecked,
                findings=items, cuts=cuts)
    if t.has_audio:
        stats = audio.inspect(ff, video, reference)
        if getattr(options, "target_lufs", None) is not None:
            stats["target_lufs"] = options.target_lufs
        data["audio"] = stats
        checked.extend(AUDIO)
        items.extend(sound_findings(t, stats))
        if stats.get("offset_ms") is not None:
            checked.append("av_offset")
    else:
        unchecked.extend(AUDIO)
    if "av_offset" not in checked:
        unchecked.append("av_offset")
    additional, detail = speech.scan(ff, video, t, options)
    if detail:
        data["speech"] = detail
        items.extend(additional)
        checked.extend(detail["checked"])
        unchecked.extend(detail["unchecked"])
    else:
        unchecked.extend(speech.LABELS)
    if pictures.changes is not None:
        skipped = pictures.changes.caption_steps(t, detail["cues"]) if detail else {}
        data["signals"] = pictures.changes.select(t, exclude=skipped)
        if skipped:
            data["caption_steps"] = list(skipped.values())
    items.sort(key=lambda i: i["segment"][0])
    for item in items:
        item["priority"] = priority(item)
    return t, data


def export(ff, video, t, data, out, lang="zh"):
    from . import english
    data["lang"] = lang
    if lang == "en":
        for row in data["findings"]:
            row["reason"] = english.describe(row)
    evidence(ff, video, t, data["findings"], out,
             speech_only=data.get("viewing", {}).get("mode") == "speech")
    paths = {p for item in data["findings"] for p in item["evidence"]}
    data["hashes"] = {p: fingerprint(out / p) for p in sorted(paths)}
    data["frame_times"] = {p: round(float(t.times[int(p[6:-4])]), 9)
                           for p in sorted(paths) if p.endswith(".png")}
    write_json(out / "findings.json", data)
    body = english.probe_markdown(data) if lang == "en" else report(data)
    (out / "report.md").write_text(body, encoding="utf-8")


def run(ff, args, out):
    t, data = scan(ff, args.video, args.reference, options=args)
    export(ff, args.video, t, data, out, args.lang)
    print(f"{t.count} frames, {len(data['findings'])} review candidates, {len(data['cuts'])} possible cuts")
