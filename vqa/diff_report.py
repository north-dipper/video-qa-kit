"""Text equivalents for every evidence pair in a version comparison."""
import html
import re
from urllib.parse import quote
from collections import Counter

from . import speech
from .english import LABELS
from .probe import LABELS as ZH, luma
from .render import sentence

VERDICTS = {
    "未审画面，保留旧问题。": "Picture not reviewed. Prior issue kept open.",
    "同一条字幕仍超过检测阈值。": "The same cue still exceeds the measured limit.",
    "原声与字幕文字一致，同一条字幕已回到检测阈值内。": "The same cue is now within limits with unchanged narration and caption text.",
    "请核对字幕、原稿或人声证据，未自动判定修复。": "Check the subtitles, script or speech. Repair not verified automatically.",
    "新版没有覆盖原区间。": "The new edit does not cover this interval.",
    "需按原问题复看，画面差值不能证明内容是否修好。": "Recheck the content. A change alone does not establish a fix.",
    "缺少可对照的音轨。": "A soundtrack is missing.",
    "音轨没有覆盖原区间。": "The soundtrack does not cover this interval.",
    "原片在这段没有复现该项检测。": "The original detection could not be reproduced.",
    "新版同一时间段仍触发相同检测。": "The same check still triggers in this interval.",
    "新版在原缺口的各个预期时间点均有画面。": "All previously missing presentation slots now have a frame.",
    "两版时间线不同，需确认动作位置。": "Timelines differ. Verify the position of the action.",
    "原片触发此检测，新版同一时间段已不再触发。": "The old cut triggered this check. The new cut no longer does.",
}


def english_markdown(data):
    """Localize program-owned text, preserving external observations verbatim."""
    def time(r):
        return f"{r[0]:.4f}–{r[1]:.4f} s"

    shown = set()

    def pairs(row):
        lines.extend(images(row, data["grid"], shown, en=True))

    common = data["common_segment"]
    lines = ["# Revision check"]
    if speech_only(data):
        lines.append("Picture not reviewed. Audio and caption comparison only.")
    else:
        lines.append(f"Nearest playback times over {time(common)}. "
                     "Retiming and reordered shots are not tracked. Review movement and sync separately.")
    for label in ("old","new"):
        cut = data[label]
        lines.append(f"{label.capitalize()} cut {plain(cut['file'])} · {cut['sha256'][:8]} · {cut['frame_count']} frames · "
                     f"{time([cut['start_s'], cut['end_s']])}. Sections outside the overlap are not compared.")
    for note in data.get("reviewer", {}).get("unchecked", []):
        lines.append("Not checked — " + plain(note))
    if data["findings"]:
        lines.append("## Previous issues")
    for row in data["findings"] + data["new_findings"]:
        if row["id"] == "new:1":
            lines.append("## New detector candidates")
        interval = f"{len(row['frames'])} sampled frames" if "intervals" in row else time(row["segment"])
        label = "Original observation" if row["id"].startswith("issue:") else "New detection"
        lines.extend([f"### {row['id']} · {row['status'].capitalize()} · {interval}",
                      label + " — " + plain(row["reason"] or row["type"]), *decision(row, True)])
        pairs(row)
    lines.extend(plain(s) for s in speech.describe_changes(data, True))
    lines.append("## Sound")
    sound, masters = data["audio"], data["mixes"]
    if masters:
        lines.append(f"Lossless mixes at {masters['sample_rate']} Hz. Sample counts "
                     f"{masters['samples'][0]} and {masters['samples'][1]}. {masters['state'].capitalize()}.")
        for row in masters["changes"]:
            row["reason"] = f"{row['changed_samples']} changed sample positions."
            a,b = row["evidence"]
            lines.append(f"{time(row['segment'])} · {row['reason']} [Old mix]({a}) · [New mix]({b})")
    elif sound["state"] != "absent":
        lines.append("No paired lossless mixes supplied.")
    lines.append({"added": "Soundtrack added.", "removed": "Soundtrack removed.",
                  "absent": "Neither cut has audio.", "channel_change": "Channel count changed. Comparison skipped.",
                  "unchanged": "Decoded 48 kHz 16-bit samples match.", "below_threshold": "Below review threshold.",
                  "review": "Listen to the differences. Their cause is unclear.",
                  "shifted": "No clear local changes after alignment.", "changed": "Soundtrack changed."}[sound["state"]])
    offset = sound.get("offset_ms")
    if offset:
        lines.append(f"New audio is {abs(offset):g} ms {'late' if offset > 0 else 'early'}. "
                     f"Compared {sound['overlap_s']:.3f} s after alignment.")
    elif "offset_ms" in sound and offset is None:
        lines.append("Offset unknown. Compared original timestamps.")
    if sound.get("length_change"):
        lines.append(f"Duration changed from {sound['duration_s'][0]:.3f} to {sound['duration_s'][1]:.3f} s.")
    if limits := sound.get("limits"):
        lines.append(f"100 ms windows. Strong differences require −40 dBFS and a level change of at least "
                     f"1 dB or a relative difference within {abs(limits['strong_relative_db']):g} dB. "
                     "Quiet or short changes may be missed. Check lossless mixes for subtle edits.")
        if limits["high_residual"]:
            lines.append("Widespread residuals may result from encoding. Listen to the original mixes.")
    events = sound["changes"] + sound.get("candidates", [])
    for row in sorted(events, key=lambda r:r["segment"][0]):
        a,b = row["evidence"]
        row["reason"] = ("Listen to confirm." if row["type"] == "audio_candidate" else
                         f"Peak 100 ms difference {row['peak_rms_dbfs']:g} dBFS.")
        when = time(row["segment"])
        if offset:
            when += " → " + time(row["new_segment"])
        outside = " Outside prior audio issues." if data["findings"] and row["outside_issues"] else ""
        lines.append(f"{when} · {row['reason']}{outside} [Old audio]({a}) · [New audio]({b})")
    if speech_only(data):
        return "\n\n".join(lines)+"\n"
    lines.append("## Picture changes")
    if not data["changes"]:
        lines.append("No further changes reached the threshold in the shared interval.")
    for i,row in enumerate(data["changes"], 1):
        start,end = row["frames"]
        a,b = row["new_frames"]
        row["reason"] = f"{end-start+1} old and {b-a+1} new frames."
        lines.append(f"### Change {i} · {time(row['segment'])} · {row['reason']}")
        if data["findings"] and row["outside_issues"]:
            lines.append("Outside prior visual issues (may be intentional) — " +
                         ", ".join(map(time, row["outside_issues"])))
        pairs(row)
    return "\n\n".join(lines)+"\n"

STATUS = {"fixed": "已修复", "present": "存在", "unconfirmed": "待核实",
          "pending": "待复核", "dismissed": "已排除"}
NAMES = {**ZH, "visual": "画面", "audio": "声音", "motion_jump": "动作跳变",
         "mirrored_segment": "画面翻转", "anatomy": "身体结构", "text_cut": "文字截断",
         "continuity": "连续性", "sync": "音画同步", "pop": "爆音", "dropped_frame": "掉帧",
         "timestamp_gap": "时间间隔异常", "timestamp_order": "时间戳顺序异常",
         "audio_change": "声音变化", "audio_candidate": "疑似声音变化",
         "mix_change": "终混变化", "visual_change": "画面变化",
         "unexpected_insert": "无关画面或占位素材"}
SOUND = {"added": "新版增加了音轨。", "removed": "新版移除了音轨。",
         "absent": "两版都没有音轨。", "channel_change": "声道数改变，未逐点比较。",
         "unchanged": "两版解码到 48 kHz、16 位后的音频采样逐点一致。",
         "below_threshold": "解码采样有差异，未达提示阈值。",
         "review": "成片中有差异待试听，仅凭成片无法判断原因。",
         "shifted": "校正整体偏移后，重叠部分没有明显的局部改动。",
         "changed": "音轨有变化。"}
POSITION = (("左上方", "上方", "右上方"), ("左侧", "中央", "右侧"), ("左下方", "下方", "右下方"))


def plain(text):
    return re.sub(r"([\\\x60*_{}\[\]()#!|])", r"\\\1", html.escape(" ".join(text.split())))


def span(segment):
    return f"{segment[0]:.4f}–{segment[1]:.4f} 秒"


def chinese_descriptions(data):
    """Recreate generated descriptions when re-exporting an English comparison."""
    verdicts = {en: zh for zh, en in VERDICTS.items()}
    for row in data["findings"]:
        measured = row.get("automatic", row)
        measured["verdict"] = verdicts[measured["verdict"]]
    for row in data["new_findings"]:
        row["reason"] = row.get("reason_zh", NAMES[row["type"]])
    for row in data["changes"]:
        a, b = row["frames"]
        c, d = row["new_frames"]
        row["reason"] = f"旧版 {b-a+1} 帧，新版 {d-c+1} 帧。"
    for row in data["audio"]["changes"]:
        row["reason"] = f"声音差值最响的 100 毫秒为 {row['peak_rms_dbfs']:g} dBFS。"
    for row in data["audio"].get("candidates", []):
        row["reason"] = "请对照试听。"
    for row in (data["mixes"] or {}).get("changes", []):
        row["reason"] = f"无损终混有 {row['changed_samples']} 个采样位置不同。"


def level_note(row, en, *, short=False):
    """Decoded sample levels on the reported interval, not a listening verdict."""
    levels = row.get("levels")
    if not levels:
        return ""
    def side(values):
        if values["all_zero"]:
            return "all samples zero" if en else "采样全为零"
        rms = values["rms_dbfs"]
        parts = [f"RMS {rms:g} dBFS" if en else f"有效电平 {rms:g} dBFS"]
        if not short or row["type"] == "clipping":
            peak = values["peak_dbfs"]
            hits = values["near_full_scale_samples"]
            parts.append(f"sample peak {peak:g} dBFS" if en else f"采样峰值 {peak:g} dBFS")
            if row["type"] == "clipping":
                parts.append(f"{hits} near-full-scale sample positions" if en else f"{hits} 个采样位置接近满幅")
        return (", " if en else "，").join(parts)
    old, new = side(levels["old"]), side(levels["new"])
    return (f"At the same playback times, old cut {old}, new cut {new}." if en else
            f"同一时段，旧版{old}，新版{new}。")


def speech_only(data):
    return data.get("viewing", {}).get("mode") == "speech"


def decision(row, en):
    lines = []
    if levels := level_note(row, en):
        lines.append(levels)
    if luma(row, en):
        lines.append(luma(row, en))
    if "automatic" in row:
        auto = row["automatic"]["status"]
        who = plain(row["source"])
        if row.get("basis") == "declaration":
            lines.append(f"Editor explanation, no viewing logged. {plain(row['verdict'])}" if en else
                         f"未看画面，按使用者说明排除。{plain(row['verdict'])}")
        elif row.get("basis") == "measurement":
            group = row["measurement_group"]
            note = plain(row["verdict"]) if row["id"] == group else (
                f"See {group}." if en else f"理由见 {group}。")
            lines.append(f"Measurement only, recorded by {who}. {note}" if en else
                         f"{who} 依据测量登记。{note}")
        else:
            lines.append(f"Reviewed by {who}. {plain(row['verdict'])}" if en else
                         f"复核人 {who}。{plain(row['verdict'])}")
        lines.append("Initial detector result — " + auto if en else "程序初判为" + STATUS[auto] + "。")
        for name in row["review_evidence"]:
            if name.startswith("extra/"):
                label = "Reviewed frames" if en else "复核补图"
                lines.append(f"![{label}]({quote(name)})")
    elif "verdict" in row:
        lines.append(plain(row["verdict"]))
    if row["evidence"] and row["evidence"][0].endswith(".wav"):
        a, b = row["evidence"]
        lines.append(f"[Old excerpt]({a}) · [New excerpt]({b})" if en else
                     f"[试听旧版]({a}) · [试听新版]({b})")
    return lines


def history_summary(steps, en):
    """Keep earlier outcomes out of the current unresolved issue count."""
    def describe(types):
        names = LABELS if en else NAMES
        labels = []
        for kind, count in Counter(types).items():
            name = names.get(kind, kind.replace("_", " "))
            labels.append(name if count == 1 else f"{name} × {count}")
        return (", " if en else "、").join(labels)

    lines = []
    for step in steps:
        before, after = (" ".join(step[k].split()) for k in ("before", "after"))
        actions = []
        if step["fixed"]:
            actions.append(("fixed " if en else "已修复") + describe(step["fixed"]))
        if step["added"]:
            actions.append(("new alerts for " if en else "新增提示为") + describe(step["added"]))
        if not actions:
            actions.append("no fixes or new alerts" if en else "无修复或新增提示")
        lines.append(f"{before} to {after}, {', '.join(actions)}." if en else
                     f"{before} 到 {after}，{'，'.join(actions)}。")
    return " ".join(lines)


def brief(data, handoff):
    """Spoken conclusions. Keep detector results distinct from reviewer decisions."""
    en = data["lang"] == "en"
    old, fresh = data["findings"], data["new_findings"]
    fixed = sum(r["status"] == "fixed" for r in old)
    left = len(handoff["issues"]) + len(handoff["unmapped"])
    before, after = (" ".join(data[k]["file"].split()) for k in ("old", "new"))
    lines = [f"Revision check. From {before} to {after}. Fixed {fixed} of {len(old)} prior issues. "
             f"{counted(len(fresh), 'new alert')}. {counted(left, 'open item')} on the list." if en else
             f"两版对照。从 {before} 到 {after}。旧问题共 {len(old)} 条，已修复 {fixed} 条。"
             f"新增 {len(fresh)} 条检测提示。问题单上还有 {left} 条待处理。"]
    if data.get("history"):
        count = len(data["history"]) + 2
        recap = history_summary(handoff["history"], en)
        lines[0] = (f"Across {count} cuts. {recap} {counted(left, 'open item')} remaining." if en else
                    f"共对照 {count} 版。{recap}当前还有 {left} 条待处理。")
    if data["old"]["sha256"] == data["new"]["sha256"] and not data.get("speech"):
        lines.insert(0, "The two files are identical. Check the selected cuts." if en else
                     "两份文件内容完全相同，请核对是否选对版本。")
    if speech_only(data):
        lines[0] = ("Picture not reviewed. " if en else "画面没审。") + lines[0]
    else:
        lines[0] = ("Changes only, not a full review. " if en else "仅复查改动，未审全片。") + lines[0]
    spoken = set()
    for row in sorted(old + fresh, key=lambda r: r["status"] in ("fixed", "dismissed")):
        group = row.get("measurement_group")
        if group:
            if group in spoken:
                continue
            spoken.add(group)
        start, end = (f"{s:.4f}".rstrip("0").rstrip(".") for s in row["segment"])
        kind = row["type"]
        reviewed = "automatic" in row
        status = row["status"]
        note = row["verdict"] if reviewed or (kind in speech.LABELS and "verdict" in row) else row.get("reason", "")
        if not reviewed and status == "fixed":
            note = ""
        note = " ".join(note.split())
        if en:
            source = "Reviewer" if reviewed else ("Previously reported by a reviewer, automatic check"
                                                  if row.get("reported_by") else "Detector")
            if group:
                source = "Measurement only"
            if row.get("basis") == "declaration":
                source = "Editor explanation, no viewing logged"
            name = LABELS.get(kind, kind.replace("_", " "))
            when = f"Samples starting at {start}" if "intervals" in row else f"{start} to {end}"
            line = f"{when} seconds. {name.capitalize()}. {source} — {status}. {note}"
        else:
            source = "审片人复核" if reviewed else ("审片人此前登记，本轮程序初判"
                                                 if row.get("reported_by") else "程序检测")
            if group:
                source = "依据测量复核"
            if row.get("basis") == "declaration":
                source = "未看画面，按使用者说明"
            name = NAMES.get(kind, kind)
            when = f"从 {start} 秒起的离散取样" if "intervals" in row else f"{start} 至 {end} 秒"
            line = f"{when}，{name}。{source}，{STATUS[status]}。{note}"
        lines.append((sentence(line, en) + (" " if en else "") + level_note(row, en, short=True)).strip())
    extra = [s for r in data["changes"] for s in r["outside_issues"]
             if not any(f["points"] and f["segment"][0] <= s[0]+1e-6 and f["segment"][1] >= s[1]-1e-6
                        for f in fresh)]
    if extra:
        times = ", ".join(f"{a:g}" for a, b in extra[:5])
        lines.append(f"{counted(len(extra), 'other picture change')} to check. Start times in seconds include {times}."
                     if en else f"另有 {len(extra)} 段画面变化，需判断是否有意。起点包括 {times} 秒。")
    sound = data["audio"]
    states = {"absent": "Neither cut has sound.", "added": "Soundtrack added.",
              "removed": "Soundtrack removed.", "unchanged": "Decoded audio matches.",
              "changed": "Audio changes detected.", "channel_change": "Channel count changed.",
              "below_threshold": "Audio differences below threshold.", "review": "Check audio excerpts.",
              "shifted": "Audio shifted."}
    sound_note = (states if en else SOUND)[sound["state"]]
    if sound["state"] != "absent" and not data.get("reviewer", {}).get("heard"):
        sound_note += " No listening was logged for this comparison." if en else "本次对照没有试听记录。"
    lines.append(sound_note)
    lines.extend(speech.describe_changes(data, en, short=True))
    if sound.get("offset_ms"):
        offset = sound["offset_ms"]
        lines.append(f"New audio is {abs(offset):g} ms {'late' if offset > 0 else 'early'}." if en else
                     f"新版声音整体{'晚' if offset > 0 else '早'} {abs(offset):g} 毫秒。")
    if sound.get("length_change"):
        a, b = sound["duration_s"]
        lines.append(f"Audio length changed from {a:.3f} to {b:.3f} seconds." if en else
                     f"声音长度由 {a:.3f} 秒变为 {b:.3f} 秒。")
    events = sound["changes"] + sound.get("candidates", [])
    if events:
        times = ", ".join(f"{e.get('new_segment', e['segment'])[0]:.3f}"
                          for e in sorted(events, key=lambda e: e["segment"][0])[:5])
        if en:
            lines.append(f"1 audio difference at {times} seconds in {after}." if len(events) == 1 else
                         f"{len(events)} audio differences. Start times in {after} include {times} seconds.")
        else:
            lines.append(f"共 {len(events)} 处声音差异，{after} 中的起点包括 {times} 秒。")
    if handoff["unmapped"]:
        n = len(handoff["unmapped"])
        lines.append(f"Re-anchor {counted(n, 'issue')} before comparing again." if en else
                     f"有 {n} 条无法定位到新版，请先核对时间。")
    if not data["same_timeline"]:
        lines.append("Timelines differ. Check the shot positions." if en else "时间线不同，请核对镜头位置。")
    if "reviewer" in data:
        for note in data["reviewer"].get("unchecked", []):
            lines.append(("Not checked — " if en else "未核对的部分。") + note)
        n = len(data["reviewer"]["seen"])
        m = len(data["reviewer"]["heard"])
        lines.append(f"Reviewed {counted(n, 'image')} and {counted(m, 'audio excerpt')}." if en else
                     f"复核记录包括 {n} 张图和 {m} 段声音。")
    lines.append("This comparison does not approve delivery." if en else "本次对照只核对修改情况，未作整片交付判断。")
    return "\n\n".join(sentence(line, en) for line in lines)+"\n"


def counted(n, noun):
    return f"{n} {noun}" + ("" if n == 1 else "s")


def images(item, grid, shown, en=False):
    """Describe each comparison point. Embed a shared sheet only once per report."""
    descriptions = {}
    for pt in item["points"]:
        x, y, w, h = pt["block"]
        col = int(3 * (x + w/2) / grid[0])
        row = int(3 * (y + h/2) / grid[1])
        delta = pt["block_delta"]
        if en:
            position = ("top", "middle", "bottom")[row]+" "+("left", "center", "right")[col]
            alt = (f"Left, old frame {pt['old_frame']} at {pt['old_time']:.4f} s, luma {pt['old_luma']:.2f}. "
                   f"Right, new frame {pt['new_frame']} at {pt['new_time']:.4f} s, luma {pt['new_luma']:.2f}. ")
            alt += f"Peak block difference {delta:.2f} at {position}." if delta else "Thumbnails match."
        else:
            change = f"最大变化在画面{POSITION[row][col]}，块内平均差 {delta:.2f}" if delta else "缩略画面相同"
            alt = (f"左为旧版第 {pt['old_frame']} 帧，{pt['old_time']:.4f} 秒，平均亮度 {pt['old_luma']:.2f}。"
                   f"右为新版第 {pt['new_frame']} 帧，{pt['new_time']:.4f} 秒，平均亮度 {pt['new_luma']:.2f}。"
                   f"{change}。")
        descriptions.setdefault(pt["file"], []).append(alt)
    for name, parts in descriptions.items():
        if name in shown:
            continue
        shown.add(name)
        if len(parts) > 1:
            parts.insert(0, "Read across each row in pairs, old left and new right." if en else
                         "逐行从左往右看，每对左旧右新。")
        yield f"![{' '.join(parts)}]({name})"
        if not en:
            yield ""


def sound_lines(sound, masters, issues):
    lines = ["## 声音", ""]
    if masters:
        n, m = masters["samples"]
        lines.extend([f"### 无损终混 · 每秒 {masters['sample_rate']} 个采样", ""])
        if masters["state"] == "unchanged":
            lines.extend([f"两版 {n} 个采样位置逐点一致。", ""])
        if n != m:
            lines.extend([f"终混长度不同。旧版 {n} 个采样位置，新版 {m} 个。", ""])
        for event in masters["changes"]:
            a, b = event["evidence"]
            first, last = event["sample_range"]
            lines.extend([f"{span(event['segment'])}，从第 {first} 到第 {last-1} 个采样位置，"
                          f"{event['reason']}[听旧版终混]({a}) · [听新版终混]({b})", ""])
    elif sound["state"] != "absent":
        lines.extend(["未提供成对的无损终混。", ""])
    lines.extend(["### 成片音轨", ""])
    offset = sound.get("offset_ms")
    if offset:
        direction = "晚" if offset > 0 else "早"
        lines.extend([f"新版声音整体比旧版{direction} {abs(offset):g} 毫秒。"
                      f"对齐后比较共同的 {sound['overlap_s']:.3f} 秒，首尾未重叠处不在局部比较范围内。", ""])
    elif "offset_ms" in sound and offset is None:
        lines.extend(["未能确定整体偏移，按原时间比较。", ""])
    lines.extend([SOUND[sound["state"]], ""])
    if sound.get("length_change"):
        a, b = sound["duration_s"]
        lines.extend([f"音轨长度从 {a:.3f} 秒变为 {b:.3f} 秒。", ""])
    if limits := sound.get("limits"):
        gate = abs(limits["review_relative_db"])
        if limits["high_residual"]:
            advice = "请以无损终混复核轻声。" if masters else "有无损终混时请加 --mixes 复核。"
            lines.extend(["两版音轨多处有较大的细碎差异，可能来自重复压缩。"
                          "试听门槛参考前后各 5 秒的声音，跳过最近 1 秒，邻近样本不足时参考全片。"
                          f"在门槛最严的地方，差值比同段较响一版低超过 {gate:g} dB 就容易漏检。"
                          f"若电平相差至少 1 dB 或差异集中在少数频率，仍按 30 dB 筛选。{advice}", ""])
        strong = abs(limits["strong_relative_db"])
        lines.extend(["按 100 毫秒分段。差值达到 −40 dBFS 后，只有两版电平相差至少 1 dB，"
                      f"或差值比同段较响一版低不超过 {strong:g} dB，才判为明显差异。"
                      "微小差异通常需连续至少 0.5 秒、达到 −50 dBFS 才列入试听。"
                      + ("" if limits["high_residual"] else "差值最多可比同段较响一版低 30 dB。")
                      + "更轻或更短的差异可能漏掉。", ""])
        if "transient_min_rise_db" in limits:
            lines.extend(["另查短促差异。单个完整的 100 毫秒内，差值达到 −40 dBFS，"
                          f"相对差值比附近中位数高至少 {limits['transient_min_rise_db']:g} dB，"
                          "也会列入试听。", ""])
    events = sound["changes"] + sound.get("candidates", [])
    for event in sorted(events, key=lambda e: e["segment"][0]):
        a, b = event["evidence"]
        label = "待试听" if event["type"] == "audio_candidate" else "明显差异"
        source = "，原声音问题单外" if issues and event["outside_issues"] else ""
        timing = span(event["segment"])
        if offset:
            timing = f"旧版 {timing}，新版 {span(event['new_segment'])}"
        lines.extend([f"{timing}，{label}{source}。{event['reason']}"
                      f"[听旧版]({a}) · [听新版]({b})", ""])
    return lines


def markdown(data):
    shown = set()
    old, new = data["old"], data["new"]
    issues, changes, sound = data["findings"], data["changes"], data["audio"]
    lines = [
        "# 逐版对照", "",
        f"{plain(old['file'])} {old['sha256'][:8]}，{old['frame_count']} 帧。"
        f"{plain(new['file'])} {new['sha256'][:8]}，{new['frame_count']} 帧。", "",
        f"按播放时间就近比较 {span(data['common_segment'])}内的画面。未自动追踪重剪、变速或换序。"
        "亮度和局部差值以 0 到 255 为尺度。动作是否自然、声音是否合拍还需审片。", "",
    ]
    if speech_only(data):
        lines[-2] = "画面没审。本次只对照字幕和声音。"
    for label, cut in (("旧版", old), ("新版", new)):
        start, end = data["common_segment"]
        if cut["start_s"] < start - 1e-6:
            lines.extend([f"{label}开头 {start-cut['start_s']:.4f} 秒没有对应画面。", ""])
        if cut["end_s"] > end + 1e-6:
            lines.extend([f"{label}末尾 {cut['end_s']-end:.4f} 秒没有对应画面。", ""])
    for note in data.get("reviewer", {}).get("unchecked", []):
        lines.extend(["未核对的部分。" + plain(note), ""])

    lines.extend(plain(s) for s in speech.describe_changes(data, False))
    if issues:
        lines.extend(["## 逐条复核", ""])
    for item in issues + data["new_findings"]:
        if item["id"] == "new:1":
            lines.extend(["## 新版新增的检测提示", ""])
        interval = span(item["segment"])
        if "intervals" in item:
            interval = f"原片离散取样 {len(item['frames'])} 帧"
        label = "原问题记录" if item["id"].startswith("issue:") else "新增检测提示"
        lines.extend([f"### {item['id']} · {STATUS[item['status']]} · {interval}", "",
                      label + "　" + plain(item["reason"] or item["type"]), "", *decision(item, False), ""])
        lines.extend(images(item, data["grid"], shown))

    lines.extend(sound_lines(sound, data["mixes"], issues))
    if speech_only(data):
        return "\n".join(lines) + "\n"

    if issues:
        lines.extend(["## 原画面问题单以外的变化", "", "仅表示超出已标时间，未判定为新错误。", ""])
        count = 0
        for i, item in enumerate(changes, 1):
            if item["outside_issues"]:
                count += 1
                intervals = "、".join(map(span, item["outside_issues"]))
                lines.append(f"- 变化 {i} 中的 {intervals}。")
        if not count:
            lines.append("没有达到阈值的额外画面变化。")
        lines.append("")

    lines.extend(["## 画面变化", ""])
    if not changes:
        lines.append("共同区间内没有达到阈值的画面变化。")
    for i, item in enumerate(changes, 1):
        lines.extend([f"### 变化 {i} · {span(item['segment'])}", "", item["reason"], ""])
        lines.extend(images(item, data["grid"], shown))
    return "\n".join(lines) + "\n"
