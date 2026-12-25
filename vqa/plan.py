"""Build an ordered, budgeted inspection plan without consulting issue labels."""
from collections import deque
from itertools import islice, zip_longest
import json
import math

import numpy as np

from . import audio, local, probe
from .media import decode, fingerprint


def read_events(path, timeline):
    if path is None:
        return []
    actions = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(actions, list):
        raise ValueError("Timeline must be a JSON array of actions")

    def valid(t):
        return type(t) in (int, float) and math.isfinite(t) and 0 <= t <= timeline.end + 1e-7

    result = []
    for i, action in enumerate(actions):
        if not isinstance(action, dict) or not isinstance(action.get("name"), str):
            raise ValueError(f"Missing action name at index {i}")
        name = action["name"].strip()
        a, b = action.get("start"), action.get("end")
        events = action.get("events", [])
        if not name or not valid(a) or not valid(b) or a > b or not isinstance(events, list):
            raise ValueError(f"Invalid action interval or events at index {i}")
        result.extend([(a, "start", name), (b, "end", name)])
        for e in events:
            if not isinstance(e, dict) or e.get("kind") not in ("switch", "contact", "start", "end"):
                raise ValueError(f"Invalid event kind in action {i}")
            if not valid(e.get("t")) or not a <= e["t"] <= b or not isinstance(e.get("note", ""), str):
                raise ValueError(f"Invalid event time or note in action {i}")
            result.append((e["t"], e["kind"], (name + " " + e.get("note", "")).strip()))
    return result


def spread(numbers):
    """Visit the middle, then the middles of the two halves, and so on."""
    ordered = sorted(numbers)
    spans = deque([(0, len(ordered))])
    while spans:
        first, stop = spans.popleft()
        if first < stop:
            mid = (first + stop) // 2
            yield ordered[mid]
            spans.extend(((first, mid), (mid + 1, stop)))


def balanced_rounds(groups):
    """One timestamp per active kind per round. Coincident cues share frames."""
    reasons = {}
    for group in groups.values():
        for n, labels in group.items():
            reasons.setdefault(n, set()).update(labels)
    queues = [spread(group) for group in groups.values()]
    for group in zip_longest(*queues):
        centers = set(group) - {None}
        yield [(n, "、".join(sorted(reasons[n]))) for n in spread(centers)]


def read_suspects(path, digest):
    if path is None:
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        if data.get("sha256", digest) != digest:
            raise ValueError("Suspects belong to a different source")
        data = data.get("suspects")
    if not isinstance(data, list):
        raise ValueError("Expected a list of suspects")
    return data


def followups(suspects, overview, count):
    """Keep context and search points separate; both use only first-pass evidence."""
    allowed = set(overview)
    result = {}
    for item in suspects:
        if not isinstance(item, dict):
            raise ValueError("Expected a suspect object")
        key = item.get("id")
        if not isinstance(key, str) or not key.strip() or key in result:
            raise ValueError("Missing or duplicate suspect id")
        anchors = item.get("frames")
        if (not isinstance(anchors, list) or not anchors or
                any(type(n) is not int or n not in allowed for n in anchors)):
            raise ValueError(f"{key}: cite only frames in this overview")
        anchors = sorted(set(anchors))
        points = []
        if "search" in item:
            span = item["search"]
            if (not isinstance(span, list) or len(span) != 2 or
                    any(type(n) is not int or n not in anchors for n in span) or span[0] >= span[1]):
                raise ValueError(f"{key}: search must be two increasing cited frame numbers. "
                                 "Use [first, last] from frames, or omit search for a single event.")
            a, b = span
            # Middle first, then quarters. Only probe the interior, including for tiny gaps.
            for num in (2, 1, 3):
                n = a + ((b - a) * num + 2) // 4
                if a < n < b and n not in points:
                    points.append(n)
        result[key] = dict(anchors=anchors,
                           neighbors=sorted({n+d for n in anchors for d in (-1, 1) if 0 <= n+d < count}),
                           probes=points)
        if "search" in item:
            result[key]["search"] = list(item["search"])
    return result


def interval_gaps(span, planned):
    """Unplanned inclusive runs between two cited frames, without enumerating a long clip."""
    a, b = span
    left = a
    for right in sorted(n for n in planned if a < n <= b):
        if right > left + 1:
            yield [left + 1, right - 1]
        left = right


def interval_picks(requests, chosen, *, short):
    """Yield one new frame at a time. The caller adds each pick before resuming."""
    # One turn per distinct span. A second annotation on the same evidence
    # must not buy another turn. Read fresh gaps after every overlapping pick.
    spans = {}
    for key, row in requests.items():
        if "search" not in row:
            continue
        a, b = row["search"]
        if (b - a <= 5) == short:
            spans.setdefault((a, b), []).append(key)
    active = list(spans)
    while active:
        again = []
        for span in active:
            keys = spans[span]
            # Keep the original mid/quarter probes before splitting open gaps.
            n = next((p for p in requests[keys[0]]["probes"] if p not in chosen), None)
            if n is None:
                gap = max(interval_gaps(span, chosen), key=lambda g: g[1] - g[0], default=None)
                if gap is None:
                    continue
                n = (gap[0] + gap[1]) // 2
            yield n, "疑点 " + "、".join(keys) + " 区间补帧"
            again.append(span)
        active = again


def sample(t, budget, events, items, cuts, allocation="balanced", suspects=(), *,
           signals=(), overview_limit=None, avoid_blanks=True):
    """Reserve an overview, then allocate detail frames across cues."""
    if allocation not in ("balanced", "legacy"):
        raise ValueError("Unknown frame allocation")
    if np.any(np.diff(t.times) <= 0):
        raise ValueError("Cannot plan across non-increasing timestamps")
    limit = min(budget, t.count)
    chosen = {}
    groups = {}
    labels = dict(switch="切换", contact="接触", start="开始", end="结束")

    def at(sec):
        return min(t.count - 1, int(t.times.searchsorted(sec - 1e-8)))

    def add(n, reason):
        if 0 <= n < t.count and (n in chosen or len(chosen) < limit):
            chosen.setdefault(n, [])
            if reason not in chosen[n]:
                chosen[n].append(reason)

    # Keep a common first pass for the three review conditions.
    duration = t.end - t.times[0]
    seconds = max(1, math.ceil(duration - 1e-8))
    # If a one-per-second pass alone would exhaust the budget on a long
    # video, retain space to investigate events throughout that video.
    slots = min(seconds, (limit + 1) // 2)
    if overview_limit is not None:
        slots = min(slots, overview_limit)
    anchors = []
    for i in range(slots):
        offset = i if slots == seconds else (i + 0.5) * duration / slots
        anchors.append(at(t.times[0] + offset))
    # Keep the original sample if its neighbourhood is entirely blank. Never
    # replace a time slot with a far-away shot or use a second slot's picture.
    blanks = {n for row in items if row["type"] in ("flash_frame", "black_frames")
              for n in row["frames"]} if avoid_blanks else set()
    for i, n in enumerate(anchors):
        if n in blanks:
            lo = (anchors[i-1]+n)//2+1 if i else 0
            hi = (anchors[i+1]+n)//2 if i+1 < slots else t.count-1
            lo = max(lo, int(t.times.searchsorted(t.times[n]-.5)))
            hi = min(hi, int(t.times.searchsorted(t.times[n]+.5, side="right"))-1)
            n = min((k for k in range(lo, hi+1) if k not in blanks),
                    key=lambda k: (abs(k-n), -k), default=n)
        add(n, "全片概览")
    overview = sorted(chosen)

    # Give each suspect a turn before taking a second window for another one.
    requests = followups(suspects, overview, t.count)
    for field in (("anchors",) if allocation == "balanced" else ("anchors", "probes")):
        queues = [(key, deque(row[field])) for key, row in requests.items() if row[field]]
        while queues:
            active = []
            for key, queue in queues:
                n = queue.popleft()
                if field == "anchors":
                    add(n - 1, f"疑点 {key} 第 {n} 帧之前")
                    add(n + 1, f"疑点 {key} 第 {n} 帧之后")
                else:
                    add(n, f"疑点 {key} 区间抽查")
                if queue:
                    active.append((key, queue))
            queues = active

    def cue(kind, n, reason):
        if allocation == "legacy":
            kind = {"switch": 0, "contact": 0, "issue": 1, "cut": 2, "start": 3, "end": 3}[kind]
        groups.setdefault(kind, {}).setdefault(n, []).append(reason)

    for sec, kind, description in events:
        cue(kind, at(sec), f"{description}（{labels[kind]}，{sec:g} 秒）")
    for item in items:
        ns = item.get("neighbors", item["frames"])
        if ns:
            for n in {ns[0], ns[-1]}:
                cue("issue", n, probe.LABELS.get(item["type"], "时间戳异常"))
    for cut in cuts:
        cue("cut", cut["frame"], "切镜候选")

    if allocation == "balanced":
        # Finish short transitions first. Long searches share one initial
        # allowance, leaving the odd slot to cues outside the first pass.
        for n, reason in islice(interval_picks(requests, chosen, short=True), limit - len(chosen)):
            add(n, reason)
        long_picks = interval_picks(requests, chosen, short=False)
        for n, reason in islice(long_picks, (limit - len(chosen)) // 2):
            add(n, reason)
        local.prioritize(signals, chosen, limit, add)
        for batch in balanced_rounds(groups):
            # In a partial round, cover centers before spending on context.
            for n, reason in batch:
                add(n, reason)
            for n, reason in batch:
                add(n - 1, reason + "前一帧")
                add(n + 1, reason + "后一帧")
            if len(chosen) >= limit:
                break
        # Resume the same round, counting any overlaps filled by events.
        for n, reason in islice(long_picks, limit - len(chosen)):
            add(n, reason)
    else:
        # Reproduce the original pretest priorities, including tie order.
        for group in (0, 1, 2, 3):
            cues = groups.get(group, {})
            centers = sorted(cues)
            capacity = max(1, (limit - len(chosen)) // 3)
            if len(centers) > capacity:
                first = [centers[int((i + .5) * len(centers) / capacity)] for i in range(capacity)]
                picked = set(first)
                centers = first + [n for n in centers if n not in picked]
            for n in centers:
                reason = "、".join(dict.fromkeys(cues[n]))
                for delta, suffix in ((0, ""), (-1, "前一帧"), (1, "后一帧")):
                    add(n + delta, reason + suffix)

    # Spend any spare budget across the remaining frames, not just at the beginning.
    if len(chosen) < limit:
        free = np.ones(t.count, dtype=bool)
        free[list(chosen)] = False
        indices = np.flatnonzero(free)
        need = limit - len(chosen)
        for i in range(need):
            add(int(indices[int((i + .5) * len(indices) / need)]), "补充抽查")
    frames = [dict(frame=n, time=round(float(t.times[n]), 9), reasons=chosen[n])
              for n in sorted(chosen)]
    return overview, frames


def build(video, digest, t, budget, events, items, cuts, *, allocation="balanced",
          visual_only=False, suspects=None, signals=(), overview_limit=None, avoid_blanks=True):
    overview, frames = sample(t, budget, events, items, cuts, allocation, suspects or (),
                              signals=signals, overview_limit=overview_limit, avoid_blanks=avoid_blanks)
    data = dict(video=video.name, sha256=digest, budget=budget,
                allocation=allocation, avoid_blanks=avoid_blanks,
                count=len(frames), overview=overview, frames=frames,
                frames_arg=",".join(str(f["frame"]) for f in frames))
    if visual_only:
        data["visual_only"] = True
    if signals:
        selected = {r["frame"] for r in frames}
        data["signals"] = [dict(s, selected=set(s["frames"]) <= selected) for s in signals]
    if suspects is not None:
        planned = {f["frame"] for f in frames}
        data["followups"] = followups(suspects, overview, t.count)
        for request in data["followups"].values():
            request["missing"] = sorted(set(request["neighbors"] + request["probes"]) - planned)
            if "search" in request:
                gaps = list(interval_gaps(request["search"], planned))
                request["unplanned_ranges"] = gaps
                request["longest_unplanned"] = max((b - a + 1 for a, b in gaps), default=0)
    return data


def run(ff, args, out):
    pictures = probe.Pictures()
    t = decode(ff, args.video, pictures.add)
    events = read_events(args.timeline, t)
    digest = fingerprint(args.video)
    suspects = read_suspects(args.suspects, digest) if args.suspects is not None else None
    items, cuts = pictures.analyse(t)
    if t.has_audio and not args.visual_only:
        items.extend(probe.sound_findings(t, audio.inspect(ff, args.video, None)))
    data = build(args.video, digest, t, args.budget, events, items, cuts,
                 allocation=args.allocation, visual_only=args.visual_only, suspects=suspects)
    # A plan is a single file, not a directory like probe and frames.
    payload = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("x", encoding="utf-8") as f:
        f.write(payload)
    print(f"{out}: {data['count']}/{args.budget} frames, including {len(data['overview'])} overview frames")
