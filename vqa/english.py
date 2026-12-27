"""English copy for built-in measurements. Never translate reviewer-supplied prose."""
from . import narration, speech

LABELS = dict(decode="full decode", frame_count="frame count", timestamps="timestamps",
              planned_frames="planned frames not yet viewed in full", focus_pass="detail pass",
              unexpected_insert="unexpected footage",
              timestamp_order="out-of-order timestamp", timestamp_gap="timestamp gap",
              duplicate_frame="duplicate frames", dropped_frame="missing frames",
              freeze="freeze", black_frames="black frames", flash_frame="white flash",
              cuts="possible cuts", loudness="loudness", true_peak="true peak",
              clipping="clipping", silence="silence", av_offset="offset from reference",
              visual_semantics="visual content and movement", audio_visual_events="sound and picture sync")
LABELS.update({k: v[1] for k, v in speech.LABELS.items()})
LABELS[speech.MISSING] = "speech recognition (install video-qa-kit[speech])"
PRIORITY = {"high": "Check first", "normal": "Review", "low": "Lower priority"}
STATUS = {"present": "Confirmed, decision needed", "unconfirmed": "Unconfirmed", "pending": "Pending"}


def describe(row):
    if "reason_en" in row:
        return row["reason_en"]
    kind = row["type"]
    start, end = row["segment"]
    n = len(row["frames"])
    if kind == "av_offset" and "offset_ms" in row:
        lag = row["offset_ms"]
        return f"Sound is {abs(lag):g} ms {'late' if lag > 0 else 'early'} relative to the reference."
    if kind == "clipping" and "samples" in row:
        return f"{row['samples']} near-full-scale samples. Check for clipping."
    return {
        "flash_frame": f"Near-white flash lasting {n} {'frame' if n == 1 else 'frames'}.",
        "black_frames": f"{n} near-black frame(s). Check for an intentional fade.",
        "duplicate_frame": f"{n} frame(s) repeat the previous picture.",
        "dropped_frame": f"{n} expected frame slot(s) missing. Check for an intentional hold.",
        "freeze": f"Almost no movement for {n} frames.",
        "silence": f"Below −60 dB for {end-start:.3f} s. Check for an intentional pause.",
        "timestamp_gap": f"Gap of {end-start:.4f} s between presentations.",
        "timestamp_order": "Timestamps are not strictly increasing.",
    }.get(kind, LABELS.get(kind, kind))


def summary(data):
    rows = data["findings"]
    fixes = [r for r in rows if r.get("action") == "fix"]
    if data["decision"] == "ready":
        return "Approved", "The reviewer approved delivery. See the scope below."
    if fixes:
        return f"Needs changes ({len(fixes)} of {len(rows)})", fixes[0]["reason"]
    if rows:
        first = next((r for r in rows if r.get("priority") == "high"), rows[0])
        return f"To review ({len(rows)})", f"At {first['segment'][0]:g} s. {first['reason']}"
    for row in data["suspects"]:
        if row["outcome"] == "pending":
            return "Open questions", row["observation"]
    if "reviewer" not in data:
        return "Technical scan complete", "No alerts. Visual content still needs review."
    if not data["approval_blockers"]:
        return "No fixes requested", "Only your approval is pending."
    return "Review incomplete", "Check outstanding items and reviewer approval."


def levels(data):
    if not data["video"]["has_audio"]:
        return ["No audio track."]
    a = data.get("audio", {})
    lines = []
    if a.get("loudness_lufs") is not None:
        lines.append(f"Integrated loudness {a['loudness_lufs']} LUFS. True peak {a['true_peak_dbtp']} dBTP.")
    if a.get("offset_ms") is not None:
        lines.append(f"Offset from reference {a['offset_ms']:g} ms. Positive means later.")
    elif "reference" in a:
        lines.append("Could not align with the reference.")
    else:
        lines.append("No reference supplied. Offset not measured.")
    return lines


def coverage(data):
    lines = []
    u, c = data.get("usage"), data["coverage"]
    if u and u["mode"] == "local":
        lines.append("Technical scan only. No images queued for an assistant.")
    elif u and u["mode"] != "speech":
        p = u["primary"]
        lines.append(f"{u['mode'].capitalize()} review. {p['images']} of {p['limit']} images logged, {p['left']} left.")
        if u["peer"]["limit"]:
            lines.append(f"Peer images {u['peer']['images']} of {u['peer']['limit']}.")
        if u["over"]:
            lines.append(f"Over budget by {u['over']} images.")
    if "peer" in data:
        peer = data["peer"]
        lines.append(("Peer agreed. " if peer["agree"] else "Peer disagreed. ") + peer["note"])
    if c["budget"] is not None:
        lines.append(f"Frame budget {c['budget']}, planned {c['planned']}, exported {c['exported']}.")
    if "reviewer" in data:
        actor = data["reviewer"]
        if not u or u["mode"] != "speech":
            lines.append(f"Viewed {c['images']} images covering {c['viewed']} distinct frames "
                         f"({c['full_frames']} full, {c['crop_only']} crop only, {c['additional_viewed']} outside plan).")
        if c["clips"]:
            lines.append(f"Viewed {c['clips']} clips, excluded from frame counts.")
        if data["video"]["has_audio"]:
            lines.append("Full audio reviewed." if "source" in actor["heard"] else
                         f"Audio excerpts reviewed: {len(actor['heard'])}.")
        lines.extend(actor["scope_notes"])
    else:
        lines.append("No viewing or listening receipts.")
    return lines + levels(data)


def probe_markdown(data):
    from .render import md
    from .probe import luma
    v = data["video"]
    lines = ["# Technical scan", f"{v['frame_count']} frames, {v['width']} × {v['height']}, "
             f"{v['end_s']-v['start_s']:.3f} s. Frame numbers start at zero."]
    for key, label in (("checked","Checked"), ("unchecked","Not verified")):
        lines.append(label+" — "+", ".join(LABELS.get(k,k) for k in data[key]))
    lines.extend(levels(data))
    lines.extend(md(line) for line in narration.details(data.get("speech"), True))
    lines.append("## Review candidates")
    if not data["findings"]:
        lines.append("No alerts from this scan.")
    for row in data["findings"]:
        a,b = row["segment"]
        ns = row["frames"]
        label = "Missing slots" if "neighbors" in row else "Frames"
        lines.append(f"### {a:.4f}–{b:.4f} s · {PRIORITY[row['priority']]} · {LABELS[row['type']]}")
        if ns:
            lines.append(f"{label} {ns[0]}–{ns[-1]}")
        lines.append(md(row["reason"]) if row["type"] in speech.LABELS else row["reason"])
        if luma(row, True):
            lines.append(luma(row, True))
        for key in row["evidence"]:
            if key.endswith(".wav"):
                lines.append(f"[Listen from {row['audio_start_s']:.3f} s]({key})")
            else:
                lines.append(f"![Frame {int(key[6:-4])}]({key})")
    lines.append("## Possible cuts")
    for cut in data["cuts"]:
        lines.append(f"Frame {cut['frame']} at {cut['time']:.4f} s, mean luma difference {cut['mean_delta']}.")
    return "\n\n".join(lines)+"\n"
