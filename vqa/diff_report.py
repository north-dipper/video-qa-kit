"""Text equivalents for every evidence pair in a version comparison."""
import html
import re

STATUS = {"fixed": "已修复", "present": "仍存在", "unconfirmed": "无法确认"}
SOUND = {"added": "新版增加了音轨。", "removed": "新版移除了音轨。",
         "absent": "两版都没有音轨。", "channel_change": "声道数改变，未逐点比较。",
         "unchanged": "无变化。两版解码到 48 kHz、16 位后的音频采样逐点一致。",
         "below_threshold": "解码采样有差异，未达提示阈值。",
         "review": "成片中有差异待试听，仅凭成片无法判断原因。",
         "shifted": "校正整体偏移后，重叠部分没有明显的局部改动。",
         "changed": "音轨有变化。"}
POSITION = (("左上方", "上方", "右上方"), ("左侧", "中央", "右侧"), ("左下方", "下方", "右下方"))


def plain(text):
    return re.sub(r"([\\\x60*_{}\[\]()#!|])", r"\\\1", html.escape(" ".join(text.split())))


def span(segment):
    return f"{segment[0]:.4f}–{segment[1]:.4f} 秒"


def images(item, grid):
    lines = []
    for pt in item["points"]:
        x, y, w, h = pt["block"]
        col = int(3 * (x + w/2) / grid[0])
        row = int(3 * (y + h/2) / grid[1])
        change = (f"最大变化在画面{POSITION[row][col]}，块内平均差 {pt['block_delta']:.2f}"
                  if pt["block_delta"] else "缩略画面相同")
        alt = (f"左为旧版第 {pt['old_frame']} 帧，{pt['old_time']:.4f} 秒，平均亮度 {pt['old_luma']:.2f}。"
               f"右为新版第 {pt['new_frame']} 帧，{pt['new_time']:.4f} 秒，平均亮度 {pt['new_luma']:.2f}。"
               f"{change}。")
        lines.extend([f"![{alt}]({pt['file']})", ""])
    return lines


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
    else:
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
    old, new = data["old"], data["new"]
    issues, changes, sound = data["findings"], data["changes"], data["audio"]
    lines = [
        "# 逐版对照", "",
        f"旧版 {old['sha256'][:8]}，{old['frame_count']} 帧。新版 {new['sha256'][:8]}，{new['frame_count']} 帧。", "",
        f"按播放时间就近比较 {span(data['common_segment'])}内的画面。未自动追踪重剪、变速或换序。"
        "亮度和局部差值以 0 到 255 为尺度。动作是否自然、声音是否合拍还需审片。", "",
    ]
    for label, cut in (("旧版", old), ("新版", new)):
        start, end = data["common_segment"]
        if cut["start_s"] < start - 1e-6:
            lines.extend([f"{label}开头 {start-cut['start_s']:.4f} 秒没有对应画面。", ""])
        if cut["end_s"] > end + 1e-6:
            lines.extend([f"{label}末尾 {cut['end_s']-end:.4f} 秒没有对应画面。", ""])

    if issues:
        lines.extend(["## 逐条复核", ""])
        for i, item in enumerate(issues, 1):
            interval = span(item["segment"])
            if "intervals" in item:
                interval = f"原片离散取样 {len(item['frames'])} 帧"
            lines.extend([f"### {i}. {STATUS[item['status']]} · {interval}", "",
                          plain(item["reason"] or item["type"]), "", item["verdict"], ""])
            lines.extend(images(item, data["grid"]))

    lines.extend(sound_lines(sound, data["mixes"], issues))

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
        lines.extend(images(item, data["grid"]))
    return "\n".join(lines) + "\n"
