"""Caption and narration checks. Every text source is independently supplied."""
from difflib import SequenceMatcher
from hashlib import sha256
from importlib.util import find_spec
import re

import numpy as np

from . import alignment
from .alignment import RATE, tokens
from .media import fingerprint

LABELS = {
    "subtitle_speed": ("字幕阅读速度", "subtitle reading speed"),
    "subtitle_bounds": ("字幕时间范围", "subtitle bounds"),
    "subtitle_script": ("原稿与字幕", "script vs subtitles"),
    "subtitle_sync": ("字幕与人声时间", "subtitle timing vs speech"),
    "speech_text": ("人声与文字", "speech vs text"),
    "voice_masking": ("分轨人声与背景电平", "voice and background stem levels"),
}
SOUND = {"subtitle_sync", "speech_text", "voice_masking"}
MISSING = "speech_dependency"
CLOCK = r"(\d{2,}):([0-5]\d):([0-5]\d)[,.](\d{3})"
INTERVAL = re.compile(CLOCK + r"\s*-->\s*" + CLOCK)


def timestamp(h, m, s, ms):
    return int(h)*3600 + int(m)*60 + int(s) + int(ms)/1000


def subtitles(path):
    raw = path.read_text(encoding="utf-8-sig").strip()
    result = []
    for n, block in enumerate(re.split(r"\n[ \t]*\n+", raw), 1):
        parts = block.splitlines()
        if parts and parts[0].strip().isdigit():
            parts.pop(0)
        match = INTERVAL.fullmatch(parts[0].strip()) if parts else None
        if not match or len(parts) < 2:
            raise ValueError(f"Invalid SRT at cue {n}. Use UTF-8 and HH:MM:SS,mmm --> HH:MM:SS,mmm")
        start, end = timestamp(*match.groups()[:4]), timestamp(*match.groups()[4:])
        text = re.sub(r"<[^>]*>", "", " ".join(parts[1:])).strip()
        if start >= end or not text or (result and start < result[-1]["start"]):
            raise ValueError(f"Invalid or unsorted subtitle at cue {n}")
        result.append(dict(start=start, end=end, text=text))
    return result


def snippet(values):
    return ("".join(values) if any(ord(s[0]) > 127 for s in values) else " ".join(values))[:72] or "∅"


def compare_text(expected, actual):
    """Yield edit spans without shifting all subsequent cues after an omission."""
    last = None
    for kind, i, j, u, v in SequenceMatcher(None, expected, actual, autojunk=False).get_opcodes():
        if kind != "equal":
            # A common character inside a replacement (路灯 -> 灯塔) can
            # otherwise turn one edit into a deletion plus a distant insertion.
            if last and i-last[1] == u-last[3] == 1 and (
                    (last[0] == last[1] and u == v) or (last[2] == last[3] and i == j)):
                i, u = last[0], last[2]
            elif last:
                yield last
            last = i, j, u, v
    if last:
        yield last


def cue_range(rows, i, j):
    if i == j and 0 < i < len(rows):
        if rows[i-1]["end"] < rows[i]["start"]:
            return rows[i-1]["end"], rows[i]["start"]
        return rows[i-1]["start"], rows[i]["end"]
    return rows[min(i, len(rows)-1)]["start"], rows[max(0, j-1)]["end"]


def level_alerts(voice, bed):
    """RMS comparison of aligned, post-fader stems over active 400 ms windows."""
    length = min(len(voice), len(bed))
    if abs(len(voice)-len(bed)) > RATE*.1:
        raise ValueError("Supply stems of the same duration and start time")
    # Gate 10 ms bins on the isolated narration, not the mix. A window
    # straddling a breath should not compare music against mostly silence.
    levels = [alignment.energy(x[:length]) for x in (voice, bed)]
    if not len(levels[0]):
        return []
    gate = max(.005, float(np.percentile(levels[0], 95)) * .08)
    alerts = []
    for i in range(0, len(levels[0]), 20):
        active = np.flatnonzero(levels[0][i:i+40] >= gate) + i
        if len(active) < 12:
            continue
        a, b = int(active[0])/100, (int(active[-1])+1)/100
        rms = [float(np.sqrt(np.mean(x[active]**2))) for x in levels]
        if rms[1] < rms[0]:
            continue
        db = round(float(20*np.log10(rms[1]/rms[0])), 1)
        if alerts and alerts[-1][1] >= a:
            alerts[-1][1:] = b, max(db, alerts[-1][2])
        else:
            alerts.append([a, b, db])
    return alerts


def inspect(t, cues, script, words, x, stems, cps):
    from .probe import finding
    items = []

    def add(kind, a, b, zh, en, **info):
        lo = max(float(t.times[0]), 0.)
        a, b = max(lo, a), min(t.end, b)
        if a >= b:
            # Keep out-of-range captions visible at the nearest playable edge.
            a, b = (float(t.times[-1]), t.end) if a >= t.end else (lo, t.stop(0))
        ns = t.overlapping(a, b)
        if ns:
            items.append(finding(kind, a, b, ns, zh, reason_zh=zh, reason_en=en, **info))

    caption_tokens, owners = [], []
    for idx, cue in enumerate(cues, 1):
        a, b, line = cue["start"], cue["end"], cue["text"]
        values = tokens(line)
        caption_tokens.extend(values)
        owners.extend([cue]*len(values))
        rate = sum(c.isalnum() for c in line)/(b-a)
        if rate > cps:
            add("subtitle_speed", a, b, f"第 {idx} 条字幕每秒 {rate:.1f} 字，超过 {cps:g} 字。",
                f"Cue {idx} has {rate:.1f} characters per second, above {cps:g}.", cue=idx, cps=round(rate, 3))
        if b > t.end+.001 or a < float(t.times[0])-.001:
            add("subtitle_bounds", a, b, f"第 {idx} 条字幕超出视频范围。", f"Cue {idx} extends outside the video.",
                cue=idx, cue_time=[a,b])
    expected = tokens(" ".join(script)) if script else caption_tokens
    if script and cues:
        for i, j, u, v in compare_text(expected, caption_tokens):
            a, b = cue_range(owners, u, v) if owners else (0., t.end)
            left, right = snippet(expected[i:j]), snippet(caption_tokens[u:v])
            add("subtitle_script", a, b, f"原稿「{left if i<j else '无对应文字'}」，字幕「{right if u<v else '缺少对应文字'}」。",
                f"Script “{left if i<j else 'no match'}”, subtitles “{right if u<v else 'missing'}”.",
                expected=left, actual=right)
    if words is not None and expected:
        heard = [w["text"] for w in words]
        for i, j, u, v in compare_text(expected, heard):
            if u == v and owners and expected == caption_tokens:
                a, b = cue_range(owners, i, j)
            else:
                a, b = cue_range(words, u, v) if words else (0., t.end)
            left, right = snippet(expected[i:j]), snippet(heard[u:v])
            origin = ("原稿", "Script") if script else ("字幕", "Subtitles")
            add("speech_text", a, b, f"{origin[0]}「{left if i<j else '无对应文字'}」，识别「{right if u<v else '未识别到'}」。请试听，识别也可能出错。",
                f"{origin[1]} “{left if i<j else 'no match'}”, recognized “{right if u<v else 'no match'}”. Listen to verify the transcript.",
                expected=left, actual=right)
        if cues:
            aligned = alignment.align([c["text"] for c in cues], words, x)
            for idx, (line, cue) in enumerate(zip(aligned, cues), 1):
                a, b = cue["start"], cue["end"]
                if line["start"] is None:
                    add("subtitle_sync", a, b, f"第 {idx} 条字幕没有可靠的人声定位，请试听。",
                        f"No reliable speech match for cue {idx}. Listen to verify.", cue=idx)
                    continue
                d1, d2 = [round(cue[k]-line[k], 3) for k in ("start","end")]
                if max(abs(d1), abs(d2)) > .3:
                    add("subtitle_sync", min(a,line["start"]), max(b,line["end"]),
                        f"第 {idx} 条字幕起止相对人声偏移 {d1:+g}、{d2:+g} 秒，正数为晚。",
                        f"Cue {idx} start/end offsets from speech {d1:+g}, {d2:+g} s. Positive means late.",
                        cue=idx, offsets=[d1,d2], speech_time=[line["start"],line["end"]])
    if stems:
        for a, b, delta in level_alerts(*stems):
            add("voice_masking", a, b, f"背景分轨最高比人声高 {delta:g} 分贝，可能盖住说话声，请试听。",
                f"Background reaches {delta:g} dB above voice. Check intelligibility.", excess_db=delta)
    return items


def scan(ff, video, t, args, *, side=None, model=None):
    """Keep sidecars local. Return the inputs used for comparing revisions separately."""
    def arg(name):
        value = getattr(args, name, None)
        return value if side is None or not value else value[side]

    sub, script = arg("subtitles"), arg("script")
    tracks = getattr(args, "stems", None)
    if side is not None and tracks:
        tracks = tracks[2*side:2*side+2]
    model_dir = getattr(args, "speech_model", None)
    if getattr(args, "max_cps", None) is not None and not sub:
        raise ValueError("--max-cps requires --subtitles")
    if script and not sub and not model_dir:
        raise ValueError("--script requires --subtitles or --speech-model")
    if not any((sub, script, tracks, model_dir)):
        return [], None
    paths = dict(subtitles=sub, script=script)
    if tracks:
        paths.update(voice=tracks[0], background=tracks[1])
    hashes = {name: fingerprint(path) for name,path in paths.items() if path}
    cues = subtitles(sub) if sub else []
    lines = alignment.read_script(script) if script else []
    checked, gaps = [], []
    cps = getattr(args, "max_cps", None)
    language = args.speech_language
    if cps is None:
        cps = 8 if language == "zh" else 17
    if cps <= 0:
        raise ValueError("--max-cps must be positive")
    if cues:
        checked.extend(["subtitle_speed", "subtitle_bounds"])
        if lines:
            checked.append("subtitle_script")
    words = x = None
    if model_dir and find_spec("faster_whisper") is None:
        gaps.append(MISSING)
    elif model_dir and t.has_audio:
        if model is None:
            model = alignment.load_model(model_dir)
        x = alignment.samples(ff, video)
        words = alignment.recognize(model, x, language)
        if words:
            if lines or cues:
                checked.append("speech_text")
            if cues:
                checked.append("subtitle_sync")
        else:
            gaps.append("speech_text")
    elif model_dir:
        gaps.append("speech_text")
    stems = None
    if tracks:
        stems = [alignment.samples(ff, p) for p in tracks]
        if not t.has_audio or any(abs(len(s)/RATE-t.end) > .1 for s in stems):
            raise ValueError("Provide aligned voice and background stems matching the video duration")
        checked.append("voice_masking")
    items = inspect(t, cues, lines, words, x, stems, cps)
    for name, digest in hashes.items():
        if fingerprint(paths[name]) != digest:
            raise ValueError(f"{name} changed during the scan")
    info = dict(inputs=hashes, language=language, max_cps=cps, checked=checked,
                unchecked=[k for k in LABELS if k not in checked] + ([MISSING] if MISSING in gaps else []),
                gaps=gaps, cues=cues,
                pcm_sha256=sha256(x).hexdigest() if x is not None else None,
                words=words, model=model_dir.name if model_dir else None)
    return items, info


def delta(before, after, tolerance):
    """Match the text first so an inserted cue does not shift all subsequent rows."""
    old, new = [r["text"] for r in before], [r["text"] for r in after]
    result = []
    for kind, i, j, u, v in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if kind != "equal":
            result.append(dict(kind=kind, old=before[i:j], new=after[u:v]))
            continue
        for a, b in zip(before[i:j], after[u:v]):
            if max(abs(a[k]-b[k]) for k in ("start", "end")) > tolerance + 1e-6:
                result.append(dict(kind="timing", old=[a], new=[b]))
    return result


def compare_cuts(ff, args, old, new):
    path = getattr(args, "speech_model", None)
    model = None
    if path and (old.t.has_audio or new.t.has_audio) and find_spec("faster_whisper") is not None:
        model = alignment.load_model(path)
    details = []
    for i, cut in enumerate([old, new]):
        items, info = scan(ff, cut.path, cut.t, args, side=i, model=model)
        if not info:
            return None
        cut.findings.extend(items)
        cut.speech = info
        details.append(info)
    a, b = details
    for name, digest in getattr(old, "prior_inputs", {}).items():
        if name in a["inputs"] and a["inputs"][name] != digest:
            raise ValueError(f"Old {name} differs from the supplied issue report")
    return dict(old=a, new=b,
                subtitles=delta(a["cues"], b["cues"], 0) if a["cues"] and b["cues"] else None,
                narration=delta(a["words"], b["words"], .3) if a["words"] and b["words"] else None)


def timing_verdict(issue, old, new):
    """Only clear a reproduced timing measurement on an otherwise identical read."""
    if issue["type"] not in ("subtitle_sync", "subtitle_speed") or not issue.get("measurement"):
        return None
    a, b = getattr(old, "speech", None), getattr(new, "speech", None)
    if not a or not b or not getattr(old, "prior_inputs", {}).get("subtitles"):
        return None
    if (not a["pcm_sha256"] or a["pcm_sha256"] != b["pcm_sha256"] or not a["words"]
            or a["words"] != b["words"] or a["max_cps"] != b["max_cps"]
            or a["inputs"].get("script") != b["inputs"].get("script")
            or [r["text"] for r in a["cues"]] != [r["text"] for r in b["cues"]]
            or old.t.count != new.t.count or abs(old.t.end-new.t.end) > 1e-5
            or not np.allclose(old.t.times, new.t.times, rtol=0, atol=1e-5)):
        return None
    matches = [r for r in old.findings if r["type"] == issue["type"] and r["segment"] == issue["segment"]]
    if len(matches) != 1 or (issue["type"] == "subtitle_sync" and "offsets" not in matches[0]):
        return None
    index = matches[0]["cue"]
    if any(r.get("cue") == index and r["type"] == "subtitle_bounds" for r in new.findings):
        return None
    if any(r.get("cue") == index and r["type"] == issue["type"] for r in new.findings):
        return "present", "同一条字幕仍超过检测阈值。"
    return "fixed", "原声与字幕文字一致，同一条字幕已回到检测阈值内。"


def describe_changes(data, en, short=False):
    comparison = data.get("speech") or {}
    if not comparison:
        return ["Subtitle and narration changes not checked." if en else "未查字幕与旁白变化。"]
    lines = []
    if MISSING in comparison["new"]["gaps"]:
        lines.append("Speech dependency missing. Install video-qa-kit[speech]." if en else
                     "未装语音识别依赖，未做听写。")
    for key, label in (("subtitles", "Subtitle" if en else "字幕"),
                       ("narration", "Recognized narration" if en else "旁白识别结果")):
        changes = comparison[key]
        if changes is None:
            lines.append(f"{label} changes not checked." if en else f"未核对{label}。")
            continue
        lines.append(f"{label} changes found: {len(changes)}." if en else f"{label}有 {len(changes)} 处变化。")
        for change in changes[:3] if short else changes:
            descriptions = []
            for rows in (change["old"], change["new"]):
                if not rows:
                    descriptions.append("none" if en else "无")
                    continue
                text = " ".join(r["text"] for r in rows)
                a, b = rows[0]["start"], rows[-1]["end"]
                descriptions.append(f"{a:g}–{b:g} s “{text[:80]}”" if en else
                                    f"{a:g} 至 {b:g} 秒「{text[:80]}」")
            left, right = descriptions
            lines.append(f"From {left} to {right}." if en else f"从{left}变为{right}。")
    return lines
