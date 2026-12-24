"""Offline, script-free report. Keep spoken text useful without the images."""
from html import escape
from math import ceil
from pathlib import Path
import re
from urllib.parse import quote

from .budget import NAMES
from .probe import LABELS
from .records import ranges

TYPES = {**LABELS, "timestamp_gap": "时间间隔异常", "timestamp_order": "时间戳顺序异常"}
STATUS = {"present": "已确认", "unconfirmed": "证据不足", "pending": "待复核"}


def clean(value):
    return " ".join(str(value).split())


def md(value):
    # No report text is trusted Markdown, including source filenames.
    return re.sub(r"([\\\x60*_\[\]{}()!#+|~])", r"\\\1", escape(clean(value), quote=False))


def h(value):
    return escape(clean(value))


def fmt(t):
    return f"{t:.4f}".rstrip("0").rstrip(".")


def spans(pairs):
    return "、".join(str(a) if a == b else f"{a} 至 {b}" for a, b in pairs)


def caption(data, key):
    info = data["assets"][key]
    if key.endswith(".wav"):
        return "试听选段"
    if key.endswith(".mp4"):
        return "查看片段"
    crop = info.get("crop")
    partial = crop and crop != [0, 0, data["video"]["width"], data["video"]["height"]]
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


def summary(data):
    n = len(data["findings"])
    def first(item):
        return f"{fmt(item['segment'][0])} 秒起，{item['reason']}"
    if data["decision"] == "fix":
        issues = [f for f in data["findings"] if f.get("action") == "fix"]
        extra = f"，另有 {n-len(issues)} 条待判断" if n > len(issues) else ""
        return f"要改 {len(issues)} 处{extra}", first(issues[0])
    if data["decision"] == "ready":
        return "复核通过", "审片人已同意交付。检查范围和未查项目见下方记录。"
    if n:
        return f"还有 {n} 条待判断", first(data["findings"][0])
    open_items = [s for s in data["suspects"] if s["outcome"] == "pending"]
    if open_items:
        return f"有 {len(open_items)} 处需要回看", open_items[0]["observation"]
    if "reviewer" not in data:
        return "体检完成，内容待审", "程序没有筛出异常候选。画面内容与动作仍需检查。"
    return "还需复核", "请核对未查的部分和疑点去向。审片人还没有确认交付。"


def coverage(data):
    c, v = data["coverage"], data["video"]
    lines = []
    if "usage" in data:
        usage = data["usage"]
        if usage["mode"] == "local":
            lines.append("纯程序体检，没有安排 AI 看图。")
        else:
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
    return lines


def target_name(ident):
    for prefix, title in (("probe:", "程序候选 "), ("spot:", "局部变化 "),
                          ("suspect:", "初审疑点 "), ("review:", "复核记录 ")):
        if ident.startswith(prefix):
            return title + ident[len(prefix):]
    return ident


def checks(data, key):
    names = data[key]
    if not data["video"]["has_audio"]:
        names = [n for n in names if n not in (
            "audio_visual_events", "av_offset", "loudness", "true_peak", "silence", "clipping")]
    items = [TYPES.get(k, target_name(k)) for k in names]
    sep = "。" if any(s.endswith(("。", "！", "？")) for s in items) else "、"
    return sep.join(s.rstrip("。") for s in items) or "无记录"


def brief(data):
    """Plain text for screen readers. No URLs, syntax or file hashes."""
    title, lead = summary(data)
    lines = [f"{clean(data['file'])}。{title}。"]
    if not data["findings"] and not any(s["outcome"] == "pending" for s in data["suspects"]):
        lines.append(clean(lead))
    for fix in (True, False):
        for item in data["findings"]:
            if (item.get("action") == "fix") != fix:
                continue
            start, end = item["segment"]
            status = "需要修改" if fix else "已确认，需定夺" if item["status"] == "present" else STATUS[item["status"]]
            lines.append(f"{fmt(start)} 至 {fmt(end)} 秒，{status}。{clean(item['reason'])}")
    for item in data["suspects"]:
        if item["outcome"] == "pending":
            lines.append(f"还要查。{clean(item['observation'])}")
        if item.get("unviewed_ranges"):
            lines.append("该区间缺少观看记录的帧为 "+spans(item["unviewed_ranges"])+"。")
    absent = checks(data, "unchecked")
    if absent != "无记录":
        lines.append("尚未查完的项目包括" + absent + "。")
    lines.extend(coverage(data))
    if data["dismissed"]:
        lines.append(f"另有 {len(data['dismissed'])} 条已排除，依据见完整报告。")
    return "\n\n".join(lines)+"\n"


def render(data):
    title, lead = summary(data)
    v = data["video"]
    spec = (f"{fmt(v['end_s']-v['start_s'])} 秒，{v['frame_count']} 帧，"
            f"{v['width']} × {v['height']}。帧号从 0 开始。")
    css = Path(__file__).with_name("report.css").read_text(encoding="utf-8")
    html = [
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><link rel="icon" href="data:,">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        'img-src \'self\' data:; media-src \'self\' data:; style-src \'unsafe-inline\'; base-uri \'none\'">',
        f'<title>{h(title)} · {h(data["file"])}</title><style>{css}</style>',
        f'<body class="{data["decision"]}"><main id="top"><header>',
        '<div class="brand">Video QA Kit<span>审片单</span></div>',
        f'<div class="file">{h(data["file"])}</div><h1>{h(title)}</h1><p class="lead">{h(lead)}</p>',
        f'<p class="spec">{h(spec)}</p>', filmstrip(data), '</header>',
        '<nav aria-label="报告目录"><a href="#scope">检查范围</a><a href="#evidence">时间线</a>',
        '<a href="#decisions">疑点去向</a><a href="#overview">全片概览</a></nav>']
    markdown = [f"# {md(title)}", md(lead), md(data["file"])+" · "+md(spec)]

    def heading(anchor, label):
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

    heading("scope", "检查范围")
    for label, key in (("已查", "checked"), ("未查或没看全", "unchecked")):
        text = checks(data, key)
        html.append(f'<div class="scope"><strong>{label}</strong><span>{h(text)}</span></div>')
        markdown.append(f"**{label}**　{md(text)}")
    for line in coverage(data):
        para(line)
    heading("evidence", "时间线")
    if not data["findings"]:
        para("没有待处理的发现。")
    for i, item in enumerate(data["findings"], 1):
        a, b = item["segment"]
        time = f"{fmt(a)} 至 {fmt(b)} 秒"
        status = "要改" if item.get("action") == "fix" else STATUS[item["status"]]
        name = item.get("subject") or TYPES.get(item["type"], item["type"])
        label = f"{name} · {status}"
        source = "程序检测" if item["source"] == "program" else item["source"]
        trace = target_name(item["id"])
        if source != "程序检测":
            trace += f"　{source}"
        if item.get("frames"):
            missing = item.get("frame_kind") == "missing_slot"
            trace += (" · 缺失时间格 " if missing else " · 第 ") + spans(ranges(item["frames"]))
            if not missing:
                trace += " 帧"
        html.append(f'<article id="issue-{i}"><h3><span>{time}</span>{h(label)}</h3>')
        markdown.append(f"### {time}　{md(label)}")
        para(item["reason"])
        html.append(f'<p class="trace">{h(trace)}</p>')
        markdown.append(md(trace))
        start = item.get("audio_start_s")
        gallery(item["evidence"], f"从 {fmt(start)} 秒开始的" if start is not None else "")
        html.append("</article>")
    heading("decisions", "疑点去向")
    if "peer" in data:
        para("独立复核材料 · " + data["peer"]["source"])
        gallery(data["peer"]["seen"])
    if not data.get("peer") and not data["suspects"] and not data["dismissed"] and not data["resolutions"]:
        para("没有另行登记的疑点或排除记录。")
    for item in data["suspects"]:
        outcome = {"pending": "尚未处理", "dismissed": "已排除"}.get(item["outcome"], target_name(item["outcome"]))
        para(f"{target_name(item['id'])}　{item['observation']}　{outcome}")
        if item.get("unviewed_ranges"):
            para(f"区间内缺少观看记录的帧为 {spans(item['unviewed_ranges'])}。")
        if item["unviewed_neighbors"]:
            para(f"引用帧和紧邻帧中，尚未看过 {spans(ranges(item['unviewed_neighbors']))}。")
        gallery(item["context"])
    for target, result in data["resolutions"].items():
        if target.startswith("probe:") and result != "dismissed":
            para(f"{target_name(target)} 见{target_name(result)}。")
    for dismissal in data["dismissed"]:
        para(f"已排除{target_name(dismissal['target'])}。{dismissal['reason']}")
        gallery(dismissal["evidence"])
    heading("overview", "全片概览")
    if data["overview"]:
        para("从左到右，逐行查看。点开可看大图。")
        for key in data["overview"]:
            gallery([key])
    else:
        para("本次没有全片拼图。")
    html.append(f'<footer><a href="#top">回到开头</a><span>SHA-256 {h(data["sha256"])}</span></footer>'
                '</main></body></html>')
    markdown.append(f"原片 SHA-256　{data['sha256']}")
    return "\n\n".join(markdown)+"\n", "\n".join(html)+"\n"
