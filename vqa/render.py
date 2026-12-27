"""Offline, script-free report. Keep spoken text useful without the images."""
from html import escape
from math import ceil
from pathlib import Path
import re
from urllib.parse import quote

from . import english, narration, speech
from .budget import NAMES
from .probe import LABELS, luma
from .records import ranges

TYPES = {**LABELS, "timestamp_gap": "时间间隔异常", "timestamp_order": "时间戳顺序异常",
         "planned_frames": "计划中尚未看过整幅的帧", "focus_pass": "第二轮细查",
         "unexpected_insert": "无关画面或占位素材"}
STATUS = {"present": "已确认", "unconfirmed": "证据不足", "pending": "待复核"}
PRIORITY = {"high": "优先看", "normal": "建议看", "low": "可后看"}


def ordered(data):
    def rank(item):
        if item.get("action") == "fix":
            return 0
        return {"high": 1, "low": 3}.get(item.get("priority"), 2)
    return sorted(data["findings"], key=rank)


def clean(value):
    return " ".join(str(value).split())


def sentence(value, en):
    """Finish a spoken note without altering the original evidence record."""
    note = clean(value).rstrip(",，;；:：")
    if not note or note.rstrip('”’」』"\')）]').endswith((".", "!", "?", "。", "！", "？", "…")):
        return note
    return note + ("." if en else "。")


def md(value):
    # No report text is trusted Markdown, including source filenames.
    return re.sub(r"([\\\x60*_\[\]{}()!#+|~])", r"\\\1", escape(clean(value), quote=False))


def h(value):
    return escape(clean(value))


def fmt(t):
    return f"{t:.4f}".rstrip("0").rstrip(".")


def spans(pairs, en=False):
    join, sep = (", ", "–") if en else ("、", " 至 ")
    return join.join(str(a) if a == b else f"{a}{sep}{b}" for a, b in pairs)


def caption(data, key):
    info = data["assets"][key]
    en = data.get("lang") == "en"
    if key.endswith(".wav"):
        return "Listen to excerpt" if en else "试听选段"
    if key.endswith(".mp4"):
        return "Watch clip" if en else "查看片段"
    crop = info.get("crop")
    partial = crop and crop != [0, 0, data["video"]["width"], data["video"]["height"]]
    if en:
        return ("Crop, " if partial else "") + "frame " + spans(ranges(info["frames"]), True)
    return ("局部" if partial else "画面") + "，第 " + spans(ranges(info["frames"])) + " 帧"


def filmstrip(data):
    # Show evenly spaced frames from the *actual* overview without another decode.
    frames = [(key, i) for key in data["overview"]
              for i in range(len(data["assets"][key]["frames"]))]
    if not frames:
        return ""
    count = min(6, len(frames))
    html = ['<div class="film" aria-hidden="true">']
    for j in range(count):
        key, i = frames[round(j*(len(frames)-1)/max(1, count-1))]
        info = data["assets"][key]
        cols = info["columns"]
        rows = ceil(len(info["frames"])/cols)
        w, height = info["size"]
        html.append(f'<div style="aspect-ratio:{w*rows}/{height*cols}">'
                    f'<img alt="" src="{quote(key)}" style="width:{cols*100}%;'
                    f'left:-{i%cols*100}%;top:-{i//cols*100}%"></div>')
    return "".join(html) + "</div>"


def coverage_lead(data):
    if data.get("usage", {}).get("mode") == "speech":
        return "Picture not reviewed" if data.get("lang") == "en" else "画面没审"
    c = data["coverage"]
    if "focused" not in c:
        return ""
    en = data.get("lang") == "en"
    full, total = c["full_frames"], data["video"]["frame_count"]
    seen, planned = c["planned_full"], c["planned"]
    if not full:
        return (f"No full frames logged out of {total}" if en else
                f"全片 {total} 帧，还没有整幅画面的观看记录")
    if not c["focused"]:
        return (f"Detail pass pending. Viewed {full} of {total} frames in full" if en else
                f"还没做第二轮细查，全片 {total} 帧，已看整幅 {full} 帧")
    if c["complete"]:
        if planned == total:
            return ""
        return (f"Sample review. All {planned} planned frames viewed out of {total} source frames" if en else
                f"本次是抽查，全片 {total} 帧，计划的 {planned} 帧已看完")
    if planned == total:
        return (f"Only {full} of {total} frames viewed in full" if en else
                f"只看了 {total} 帧里的 {full} 帧，另有 {total-full} 帧未看全")
    return (f"Sample incomplete. Viewed {seen} of {planned} planned frames in full out of {total} source frames"
            if en else f"抽查未完，全片 {total} 帧，计划 {planned} 帧，其中 {seen} 帧看过整幅")


def summary(data):
    title, lead = decision_summary(data)
    if any(i.get("measurement_group") for i in data["findings"]):
        lead = ("See the measurements and reviewer decisions below." if data.get("lang") == "en"
                else "各项测量与复核意见见下方时间线。")
    prefix = coverage_lead(data)
    if prefix:
        title = prefix + (". " if data.get("lang") == "en" else "。") + title
    return title, lead


def decision_summary(data):
    if any(i.get("measurement_group") for i in data["findings"]):
        # One explicit change can address many detector spans. Diff still
        # receives all of them, including the exact timing of each cue.
        decisions = {}
        for i, row in enumerate(data["findings"]):
            decisions.setdefault(row.get("measurement_group", i), row)
        data = dict(data, findings=list(decisions.values()))
    if not data["findings"] and "timing_conflict" in data.get("approval_blockers", []):
        if data.get("lang") == "en":
            return "Timing needs verification", "The voice and mix estimates disagree."
        return "时间来源待核", "人声分轨和成片的定位有出入。"
    if not data["findings"] and data.get("usage", {}).get("mode") == "speech":
        if data.get("lang") == "en":
            return "Audio and caption scan complete", "No open alerts in the checks performed."
        return "字幕与声音检查结束", "已查项目没有待处理的提示。"
    if data.get("lang") == "en":
        return english.summary(data)
    n = len(data["findings"])
    def first(item):
        return f"{fmt(item['segment'][0])} 秒起，{item['reason']}"
    if data["decision"] == "fix":
        issues = [f for f in data["findings"] if f.get("action") == "fix"]
        extra = f"，另有 {n-len(issues)} 条待判断" if n > len(issues) else ""
        return f"要改 {len(issues)} 处{extra}", first(issues[0])
    if data["decision"] == "ready":
        return "复核通过", "审片人已同意交付。"
    if n:
        return f"还有 {n} 条待判断", first(ordered(data)[0])
    open_items = [s for s in data["suspects"] if s["outcome"] == "pending"]
    if open_items:
        return f"有 {len(open_items)} 处需要回看", open_items[0]["observation"]
    if "reviewer" not in data:
        return "体检完成，内容待审", "程序没有筛出异常候选。画面内容与动作仍需检查。"
    if not data["approval_blockers"]:
        return "未发现需改项", "记录范围内的复核已完成，交付只差您点头。"
    return "还需复核", "请核对未查的部分和疑点去向。审片人还没有确认交付。"


def loudness_note(info, en):
    target, actual = info.get("target_lufs"), info.get("loudness_lufs")
    if target is None:
        return []
    if actual is None or actual <= -70 or info.get("true_peak_dbtp") is None:
        return ["Loudness target not evaluated." if en else "未能对照目标响度。"]
    delta = round(target - actual, 1)
    peak = round(info["true_peak_dbtp"] + delta, 1)
    if en:
        note = f"Target {target:g} LUFS. Estimated gain {delta:+g} dB, projected true peak {peak:g} dBTP."
        return [note + (" A gain-only change risks clipping." if peak >= 0 else "")]
    note = f"按指定的 {target:g} LUFS 目标，增益差为 {delta:+g} 分贝，直接调整后预计真峰值 {peak:g} dBTP。"
    return [note + ("直接加音量有削波风险。" if peak >= 0 else "")]


def coverage(data):
    if data.get("lang") == "en":
        return english.coverage(data) + loudness_note(data.get("audio", {}), True)
    c, v = data["coverage"], data["video"]
    lines = []
    if "usage" in data:
        usage = data["usage"]
        if usage["mode"] == "local":
            lines.append("纯程序体检，没有安排 AI 看图。")
        elif usage["mode"] != "speech":
            lines.append(f"{NAMES[usage['mode']]}审片。初审看图上限 {usage['primary']['limit']} 张，"
                         f"已记 {usage['primary']['images']} 张，剩余 {usage['primary']['left']} 张。")
            if usage["peer"]["limit"]:
                lines.append(f"独立复核另有 {usage['peer']['limit']} 张，已记 {usage['peer']['images']} 张。")
            if usage["over"]:
                lines.append(f"看图记录超出分配名额 {usage['over']} 张。已保留全部记录。")
        if "peer" in data:
            peer = data["peer"]
            verdict = "同意交付" if peer["agree"] else "保留意见"
            lines.append(f"独立复核{verdict}。{peer['note']}")
    if c["budget"] is not None:
        lines.append(f"两轮合计上限 {c['budget']} 帧，计划 {c['planned']} 帧，已导出 {c['exported']} 帧。")
    if "reviewer" in data:
        actor = data["reviewer"]
        listened = ("记录了全片试听" if "source" in actor["heard"] else
                    f"试听 {len(actor['heard'])} 个选段" if actor["heard"] else "没有试听记录")
        if data.get("usage", {}).get("mode") != "speech":
            lines.append(f"初审看过 {c['images']} 张图，涉及 {c['viewed']} 个不同帧号。"
                         f"其中 {c['full_frames']} 帧看过整幅，{c['crop_only']} 帧只看过局部。"
                         f"两轮采样之外补看了 {c['additional_viewed']} 帧。")
        if c["clips"]:
            lines.append(f"另看了 {c['clips']} 段视频，未将慢放折算为逐帧观看。")
        if v["has_audio"]:
            lines.append(listened + "。")
        lines.extend(actor["scope_notes"])
    else:
        lines.append("尚无审片人的观看或试听记录。")
    if not v["has_audio"]:
        lines.append("片源没有音轨。")
    elif "audio" in data:
        info = data["audio"]
        if info.get("loudness_lufs") is not None:
            lines.append(f"综合响度 {info['loudness_lufs']} LUFS，真峰值 {info['true_peak_dbtp']} dBTP。")
        if info.get("offset_ms") is not None:
            lines.append(f"相对参考音轨偏移 {info['offset_ms']:g} 毫秒，正值表示声音较晚。")
        lines.extend(loudness_note(info, False))
    return lines


def target_name(ident):
    for prefix, title in (("probe:", "程序候选 "), ("spot:", "局部变化 "),
                          ("suspect:", "初审疑点 "), ("review:", "复核记录 ")):
        if ident.startswith(prefix):
            return title + ident[len(prefix):]
    return ident


def check_name(k, en):
    name = english.LABELS if en else TYPES
    match = re.match(r"^([a-z_]+)\s*[:：]\s*(.*)", k)
    if match and match[1] in name:
        return name[match[1]] + (" — " if en else "，") + match[2]
    return name.get(k, k if en else target_name(k))


def checks(data, key):
    names = data[key]
    if not data["video"]["has_audio"]:
        names = [n for n in names if n not in (
            "audio_visual_events", "av_offset", "loudness", "true_peak", "silence", "clipping")]
    if data.get("lang") == "en":
        return ", ".join(check_name(k, True) for k in names) or "None"
    items = [check_name(k, False) for k in names]
    sep = "。" if any(s.endswith(("。", "！", "？")) for s in items) else "、"
    return sep.join(s.rstrip("。") for s in items) or "无记录"


def short_reason(item):
    reason = clean(item["reason"])
    frames = item.get("frames", [])
    if len(frames) == 1:
        n = frames[0]
        reason = re.sub(rf"^(?:第\s*{n}\s*帧|Frame\s+{n}\b)[，,:：\s]*",
                        "", reason, flags=re.I) or reason
    return reason


def flash_runs(items):
    """Require three equally spaced events. Leave an intervening outlier separate."""
    items = sorted(items, key=lambda i: i["segment"][0])
    starts = [i["segment"][0] for i in items]
    used = set()
    for i, start in enumerate(starts):
        if i in used:
            continue
        best = [i]
        for second in range(i+1, min(i+3, len(items))):
            step = starts[second]-start
            if second in used or step <= 0:
                continue
            run = [i, second]
            for j in range(second+1, len(items)):
                gap = starts[j]-starts[run[-1]]
                if gap > step + .001001 or j > run[-1]+2:
                    break
                if j not in used and abs(gap-step) <= .001001:
                    run.append(j)
            if len(run) >= 3 and len(run) > len(best):
                best = run
        used.update(best)
        yield [items[j] for j in best]


def distinct_reasons(reasons, en):
    """Keep a shared closing sentence once, with the distinct evidence timed."""
    notes = [sentence(note, en) for note in reasons]
    tails = [re.split(r"(?<=[。！？])|(?<=[.!?])\s+", note.rstrip()) for note in notes]
    parts = [[s.strip() for s in row if s.strip()] for row in tails]
    common = ""
    if all(len(row) > 1 for row in parts) and len({row[-1] for row in parts}) == 1:
        common = parts[0][-1]
        notes = [note[:-len(common)].rstrip() for note in notes]
    lines = [(f"At {', '.join(times)} s, " if en else f"{'、'.join(times)} 秒，") + note
             for note, times in zip(notes, reasons.values())]
    if common:
        lines.append(common)
    return (" " if en else "").join(lines)


def spoken_groups(data):
    """Keep different decisions separate, even within a periodic series."""
    groups = {}
    for item in ordered(data):
        key = tuple(item.get(k) for k in ("type", "status", "action", "priority", "confidence", "source"))
        periodic = item["type"] == "flash_frame" and len(item.get("frames", [])) == 1
        detail = None if periodic else (item.get("subject"), short_reason(item))
        if item.get("measurement_group"):
            key, detail = ("measurement",), ("decision", item["measurement_group"])
        elif item.get("offsets") and item["type"] == "subtitle_sync" and item["source"] == "program":
            a, b = item["offsets"]
            if a*b > 0 and min(abs(a), abs(b)) > .3:
                detail = ("sync", a > 0)
        groups.setdefault((key, detail), []).append(item)
    en = data.get("lang") == "en"
    for (_, detail), rows in groups.items():
        for items in (flash_runs(rows) if detail is None else [rows]):
            if len(items) == 1 or items[0].get("measurement_group"):
                yield items, clean(items[0]["reason"])
                continue
            if detail and detail[0] == "sync" and items[0].get("offsets") and items[0]["type"] == "subtitle_sync":
                offsets = [abs(v) for i in items for v in i["offsets"]]
                side = ("late" if detail[1] else "early") if en else ("晚" if detail[1] else "早")
                yield items, (f"Subtitles appear {min(offsets):g} to {max(offsets):g} seconds {side}. Check the track offset."
                              if en else f"字幕比人声{side} {min(offsets):g} 至 {max(offsets):g} 秒，请核对整轨偏移。")
                continue
            reasons = {}
            for item in items:
                reasons.setdefault(short_reason(item), []).append(fmt(item["segment"][0]))
            if len(reasons) == 1:
                yield items, next(iter(reasons))
            else:
                yield items, distinct_reasons(reasons, en)


def spoken_dismissals(data, en):
    candidates = {row["id"]: row for row in data["detector"]["candidates"]}
    leads = {row["id"]: row for row in data["suspects"]}
    for item in data["dismissed"]:
        key, why = item["target"], clean(item["reason"])
        if key in candidates:
            row = candidates[key]
            at = fmt(row["segment"][0])
            if en:
                what = f"{english.LABELS.get(row['type'], row['type'])} at {at} seconds"
            else:
                what = f"{at} 秒的{TYPES.get(row['type'], row['type'])}"
        elif key.startswith("spot:"):
            n = leads[key]["anchors"][0]
            what = f"local change at frame {n}" if en else f"第 {n} 帧的局部变化"
        else:
            what = clean(leads[key]["observation"]).rstrip("。.")
        yield f"Dismissed — {what}. {why}" if en else f"已排除 {what}。{why}"


def measurement_label(data, item, en):
    if item.get("basis") != "measurement":
        return ""
    heard = data.get("reviewer", {}).get("heard", [])
    if "source" in heard or set(heard).intersection(item["evidence"]):
        return "Measured. " if en else "测量确认。"
    return "Measured, not listened to. " if en else "测量确认，未试听。"


def speech_scope(data, en):
    s = data.get("speech")
    if not s:
        return
    yield from narration.timing_notes(s, en)
    checks = set(s["checked"])
    kinds = {r["type"] for r in data["detector"]["candidates"]}
    names_zh = {"subtitle_bounds":"时间范围", "subtitle_speed":"阅读速度", "subtitle_script":"与定稿是否相符",
                "subtitle_sync":"与人声是否同步", "speech_text":"听写与文字是否相符",
                "stem_mismatch":"分轨之和与成片的差异", "voice_masking":"人声与背景的音量差",
                "voice_low":"各句人声音量"}
    for names, zh, label in (
            (["subtitle_bounds", "subtitle_speed", "subtitle_script", "subtitle_sync"], "字幕", "Captions"),
            (["speech_text"], "旁白", "Narration"),
            (["stem_mismatch", "voice_masking", "voice_low"], "混音", "Mix")):
        done = [k for k in names if k in checks]
        if not done:
            if not en:
                yield {"字幕":"未核对外挂字幕。", "旁白":"未将成片听写与文字核对。", "混音":"未核对混音分轨。"}[zh]
            else:
                yield f"{label} comparison not checked."
            continue
        flagged = [k for k in done if k in kinds]
        conflict = "subtitle_sync" in done and "timing_conflict" in s.get("gaps", [])
        if en:
            what = ", ".join(english.LABELS[k] for k in done)
            outcome = ("Flagged — " + ", ".join(english.LABELS[k] for k in flagged) + "." if flagged
                       else "Timing needs verification." if conflict else "No alerts.")
            yield f"{label} checked — {what}. " + outcome
        else:
            what = "、".join(names_zh[k] for k in done)
            outcome = ("初查提示涉及" + "、".join(TYPES[k] for k in flagged) + "。" if flagged
                       else "时间来源待核。" if conflict else "没有异常提示。")
            yield f"{zh}已查{what}，" + outcome
        incomplete = [k for k in names if k not in checks]
        if incomplete:
            yield ("Not checked — " + ", ".join(english.LABELS[k] for k in incomplete) + "." if en
                   else "未核对" + "、".join(names_zh[k] for k in incomplete) + "。")


def brief(data):
    """Plain text for screen readers. No URLs, syntax or file hashes."""
    en = data.get("lang") == "en"
    title, lead = summary(data)
    groups = list(spoken_groups(data))
    grouped = [(items, why) for items, why in groups if len(items) > 1 and not items[0].get("measurement_group")]
    if grouped:
        occurrences = len(data["findings"])
        if en:
            title += f". {occurrences} occurrences grouped into {len(groups)} spoken " + (
                "entry" if len(groups) == 1 else "entries")
        else:
            title += "。" + "，".join(
                f"{len(items)} 处{TYPES.get(items[0]['type'], items[0].get('subject', '同类问题'))}合并成一条朗读"
                for items, _ in grouped)
    filename = clean(data["file"])
    if coverage_lead(data):
        lines = [f"{title}. File: {filename}." if en else f"{title}。文件为 {filename}。"]
    else:
        lines = [f"{filename}. {title}." if en else f"{filename}。{title}。"]
    if not data["findings"] and not any(s["outcome"] == "pending" for s in data["suspects"]):
        lines.append(clean(lead))
    measured = [r for r in data["findings"] if r.get("basis") == "measurement"]
    common_label = bool(measured and not data.get("reviewer", {}).get("heard"))
    if common_label:
        lines.append("Measured, not listened to. Decisions use detector evidence." if en else
                     "以下是测量确认，未试听。")
    for items, reason in groups:
        item = items[0]
        fix = item.get("action") == "fix"
        start, end = map(fmt, item["segment"])
        if len(items) > 1 and item.get("measurement_group"):
            when = (f"From {start} seconds, {len(items)} related measurements" if en else
                    f"{start} 秒起，关联 {len(items)} 条测量")
        elif len(items) > 1:
            times = (", " if en else "、").join(fmt(i["segment"][0]) for i in items)
            name = (english.LABELS if en else TYPES).get(item["type"], item.get("subject") or item["type"])
            when = (f"{len(items)} occurrences of {name} starting at {times} seconds" if en else
                    f"{name}共 {len(items)} 处，起点为 {times} 秒")
        else:
            when = f"{start} to {end} seconds" if en else f"{start} 至 {end} 秒"
        if not common_label:
            reason = measurement_label(data, item, en) + reason
        if common_label and item.get("basis") == "measurement":
            if en:
                lines.append(f"{when}. " + ("Change requested. " if fix else "Decision needed. ") + reason)
            else:
                lines.append(f"{when}，" + ("建议修改。" if fix else "待定夺。") + reason)
            continue
        if en:
            status = "Needs changes" if fix else english.STATUS[item["status"]]
            lines.append(f"{english.PRIORITY[item['priority']]}. {when}. {status}. {reason}")
        else:
            status = "需要修改" if fix else "已确认，需定夺" if item["status"] == "present" else STATUS[item["status"]]
            lines.append(f"{PRIORITY[item['priority']]}。{when}，{status}。{reason}")
    lines.extend(spoken_dismissals(data, en))
    for item in data["suspects"]:
        if item["outcome"] == "pending":
            lines.append(("Check again. " if en else "还要查。") + clean(item["observation"]))
        if item.get("unviewed_ranges"):
            lines.append(("Unseen frames " if en else "该区间缺少观看记录的帧为 ")+spans(item["unviewed_ranges"], en))
    lines.extend(speech_scope(data, en))
    missing = [k for k in data["unchecked"] if not k.startswith(("spot:", "suspect:")) and k not in speech.LABELS]
    if not data.get("speech") and any(k in speech.LABELS for k in data["unchecked"]):
        lines.append("No caption, narration or stem comparison." if en else "未核对外挂字幕、旁白和混音分轨。")
    if data.get("usage", {}).get("mode") == "speech":
        missing = [k for k in missing if k != "visual_semantics"]
    for k in missing:
        if k in data.get("reviewer", {}).get("unchecked", []):
            lines.append(clean(check_name(k, en)))
            continue
        absent = checks(dict(data, unchecked=[k]), "unchecked")
        if absent not in ("无记录", "None"):
            lines.append("Not verified — " + absent if en else "未核对" + absent)
    lines.extend(coverage(data))
    return "\n\n".join(sentence(line, en) for line in lines)+"\n"


def render(data):
    en = data.get("lang") == "en"
    title, lead = summary(data)
    v = data["video"]
    spec = (f"{fmt(v['end_s']-v['start_s'])} 秒，{v['frame_count']} 帧，"
            f"{v['width']} × {v['height']}。帧号从 0 开始。")
    if en:
        spec = (f"{fmt(v['end_s']-v['start_s'])} s, {v['frame_count']} frames, "
                f"{v['width']} × {v['height']}. Frames start at zero.")
    sections = dict(zip(("scope", "evidence", "decisions", "overview"),
                        ("Scope", "Timeline", "Review notes", "Overview") if en else
                        ("检查范围", "时间线", "疑点去向", "全片概览")))
    language = "en" if en else "zh-CN"
    brand, contents, back = ("Review", "Contents", "Back to top") if en else ("审片单", "报告目录", "回到开头")
    css = Path(__file__).with_name("report.css").read_text(encoding="utf-8")
    html = [
        f'<!doctype html><html lang="{language}"><meta charset="utf-8"><link rel="icon" href="data:,">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        'img-src \'self\' data:; media-src \'self\' data:; style-src \'unsafe-inline\'; base-uri \'none\'">',
        f'<title>{h(title)} · {h(data["file"])}</title><style>{css}</style>',
        f'<body class="{data["decision"]}"><main id="top"><header>',
        f'<div class="brand">Video QA Kit<span>{brand}</span></div>',
        f'<div class="file">{h(data["file"])}</div><h1>{h(title)}</h1><p class="lead">{h(lead)}</p>',
        f'<p class="spec">{h(spec)}</p>', filmstrip(data), '</header>',
        f'<nav aria-label="{contents}">',
        *(f'<a href="#{key}">{label}</a>' for key, label in sections.items()), '</nav>']
    markdown = [f"# {md(title)}", md(lead), md(data["file"])+" · "+md(spec)]

    def heading(anchor):
        label = sections[anchor]
        html.append(f'<h2 id="{anchor}">{h(label)}</h2>')
        markdown.append(f"## {md(label)}")

    def para(value):
        html.append(f"<p>{h(value)}</p>")
        markdown.append(md(value))

    def gallery(keys, prefix=""):
        if not keys:
            return
        html.append('<div class="proof">')
        for key in keys:
            url = quote(key)
            label = prefix + caption(data, key)
            if key.endswith(".png"):
                html.append(f'<a href="{url}"><img loading="lazy" src="{url}" alt="{h(label)}">'
                            f'<span aria-hidden="true">{h(label)}</span></a>')
                markdown.append(f"![{md(label)}]({url})")
            else:
                tag = "audio" if key.endswith(".wav") else "video"
                html.append(f'<div><{tag} aria-label="{h(label)}" controls preload="metadata" src="{url}"></{tag}>'
                            f'<a href="{url}">{h(label)}</a></div>')
                markdown.append(f"[{md(label)}]({url})")
        html.append("</div>")

    heading("scope")
    for label, key in (("Checked" if en else "已查", "checked"), ("Not verified" if en else "未查或没看全", "unchecked")):
        text = checks(data, key)
        html.append(f'<div class="scope"><strong>{label}</strong><span>{h(text)}</span></div>')
        markdown.append(f"**{label}**　{md(text)}")
    for line in coverage(data):
        para(line)
    for line in narration.details(data.get("speech"), en):
        para(line)
    if data.get("detector", {}).get("caption_steps"):
        count = len(data["detector"]["caption_steps"])
        para(f"{count} likely caption transitions set aside. No text recognition." if en else
             f"另有 {count} 次局部变化符合字幕进出场特征，已单列，未识别画面文字。")
    heading("evidence")
    levels = {f["id"]: luma(f, en) for f in data["detector"]["candidates"] if "mean_luma_range" in f}
    if not data["findings"]:
        para("No open findings." if en else "没有待处理的发现。")
    comments = {}
    for i, item in enumerate(data["findings"], 1):
        a, b = item["segment"]
        time = f"{fmt(a)} 至 {fmt(b)} 秒"
        status = "要改" if item.get("action") == "fix" else STATUS[item["status"]]
        name = item.get("subject") or TYPES.get(item["type"], item["type"])
        if en:
            time = f"{fmt(a)}–{fmt(b)} s"
            status = "Needs changes" if item.get("action") == "fix" else english.STATUS[item["status"]]
            name = item.get("subject") or english.LABELS.get(item["type"], item["type"])
        priority = (english.PRIORITY if en else PRIORITY)[item["priority"]]
        label = f"{name} · {status} · {priority}"
        source = "程序检测" if item["source"] == "program" else item["source"]
        trace = item["id"] if en else target_name(item["id"])
        if source != "程序检测":
            trace += f"　{source}"
        if item.get("frames"):
            missing = item.get("frame_kind") == "missing_slot"
            unit = ("missing slots " if missing else "frames ") if en else ("缺失时间格 " if missing else "第 ")
            trace += " · " + unit + spans(ranges(item["frames"]), en)
            if not missing and not en:
                trace += " 帧"
        html.append(f'<article id="issue-{i}"><h3><span>{time}</span>{h(label)}</h3>')
        markdown.append(f"### {time}　{md(label)}")
        if item.get("basis") == "measurement":
            para(measurement_label(data, item, en) + (item["reason_en"] if en else item["reason_zh"]))
            trace += " · " + item["addresses"][0]
        elif item["source"] == "program" and not en:
            trace += " · " + item["id"]
        group = item.get("measurement_group")
        if group and group in comments:
            para(f"See decision at {comments[group]}." if en else f"同一项修改意见见 {comments[group]}。")
        else:
            para(item["reason"])
            if group:
                comments[group] = item["addresses"][0]
        for target in item.get("addresses") or [item["id"]]:
            if target in levels:
                para(levels[target])
        html.append(f'<p class="trace">{h(trace)}</p>')
        markdown.append(md(trace))
        start = item.get("audio_start_s")
        prefix = (f"From {fmt(start)} s · " if en else f"从 {fmt(start)} 秒开始的") if start is not None else ""
        gallery(item["evidence"], prefix)
        html.append("</article>")
    heading("decisions")
    if "peer" in data:
        para(("Peer review · " if en else "独立复核材料 · ") + data["peer"]["source"])
        gallery(data["peer"]["seen"])
    if not data.get("peer") and not data["suspects"] and not data["dismissed"] and not data["resolutions"]:
        para("No additional concerns or dismissals." if en else "没有另行登记的疑点或排除记录。")
    for item in data["suspects"]:
        outcome = {"pending": "尚未处理", "dismissed": "已排除"}.get(item["outcome"], target_name(item["outcome"]))
        para(f"{item['id']} · {item['observation']} · {item['outcome']}" if en else
             f"{target_name(item['id'])}　{item['observation']}　{outcome}")
        if item.get("unviewed_ranges"):
            para("Unseen frames " + spans(item["unviewed_ranges"], True) if en else
                 f"区间内缺少观看记录的帧为 {spans(item['unviewed_ranges'])}。")
        if item["unviewed_neighbors"]:
            para("Unseen anchors or neighbors " + spans(ranges(item["unviewed_neighbors"]), True) if en else
                 f"引用帧和紧邻帧中，尚未看过 {spans(ranges(item['unviewed_neighbors']))}。")
        gallery(item["context"])
    for target, result in data["resolutions"].items():
        if target.startswith("probe:") and result != "dismissed":
            para(f"{target} → {result}" if en else f"{target_name(target)} 见{target_name(result)}。")
    for dismissal in data["dismissed"]:
        para(f"Dismissed {dismissal['target']}. {dismissal['reason']}" if en else
             f"已排除{target_name(dismissal['target'])}。{dismissal['reason']}")
        if dismissal["target"] in levels:
            para(levels[dismissal["target"]])
        gallery(dismissal["evidence"])
    heading("overview")
    if data["overview"]:
        para("Read left to right, row by row. Open a sheet to enlarge." if en else "从左到右，逐行查看。点开可看大图。")
        for key in data["overview"]:
            gallery([key])
    else:
        para("No overview sheets." if en else "本次没有全片拼图。")
    html.append(f'<footer><a href="#top">{back}</a><span>SHA-256 {h(data["sha256"])}</span></footer>'
                '</main></body></html>')
    markdown.append(("Source SHA-256 " if en else "原片 SHA-256　") + data["sha256"])
    return "\n\n".join(markdown)+"\n", "\n".join(html)+"\n"
