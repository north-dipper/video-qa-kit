"""Guided review: measure once, show an overview, then collect requested context."""
from collections import defaultdict
from fractions import Fraction
import json
from pathlib import Path
from shutil import copyfile

import numpy as np

from . import budget, plan, probe, sheets
from .media import Timeline, decode, fingerprint, write_json
from .records import load_object, local, require_hash


def check_previous(video, previous, out):
    """No shared cache or directory scan. Inspect only the named workspaces."""
    def existing(root):
        path = local(root, "probe/findings.json")
        if path.exists():
            return load_object(path)
        if root == previous:
            raise ValueError("Expected an earlier review workspace for --previous")
        return None

    for root in (out, previous):
        if root is None or (root != previous and not root.is_dir()):
            continue
        packet = existing(root)
        if packet and packet.get("sha256") == fingerprint(video):
            raise ValueError(f"Identical video already scanned in {root}. Resume that workspace, "
                             "or use a fresh --out without --previous for an independent review")


def export_pages(ff, video, t, data, out, *, detail=False, suspects=(), detections=()):
    overview = set(data["overview"])
    indices = [r["frame"] for r in data["frames"] if (r["frame"] not in overview) == detail]
    whole = [0, 0, t.width, t.height]
    index = dict(video=video.name, sha256=data["sha256"], size=[t.width, t.height],
                 segment=[float(t.times[0]), float(t.end)], sheets=[], contexts=[], spots=[],
                 frames=[dict(frame=n, time=round(float(t.times[n]), 9), crop=whole, file=None)
                         for n in indices])
    groups = defaultdict(list)
    groups[tuple(whole)].append(("sheet", indices, index["sheets"]))
    planned = overview.union(indices)
    for i, item in enumerate(suspects):
        req = data["followups"][item["id"]]
        crop = item.get("crop", whole)
        if (not isinstance(crop, list) or len(crop) != 4 or any(type(v) != int for v in crop)
                or min(crop[:2]) < 0 or min(crop[2:]) < 1
                or crop[0]+crop[2] > t.width or crop[1]+crop[3] > t.height):
            raise ValueError(f"Invalid crop for {item['id']}. Use [x, y, width, height] in source pixels")
        wanted = set(req["anchors"] + req["neighbors"])
        if "search" in req:
            a, b = req["search"]
            wanted.update(n for n in planned if a <= n <= b)
        ns = sorted(planned & wanted)
        group = dict(id=item["id"], frames=ns, crop=crop, sheets=[])
        index["contexts"].append(group)
        groups[tuple(crop)].append((f"context-{i+1:03d}", ns, group["sheets"]))
    if detail:
        # Reuse only budgeted frames. Keep the detector's own IDs even when
        # audio was omitted from the sampling plan or an event was skipped.
        index["events"] = []
        for i, item in enumerate(detections, 1):
            ns = [int(key[6:-4]) for key in item["evidence"] if key.startswith("frame-")]
            if len(ns) < 2 or not planned.issuperset(ns):
                continue
            event = dict(id=f"probe:{i}", sheets=[])
            index["events"].append(event)
            groups[tuple(whole)].append((f"event-{i:03d}", ns, event["sheets"]))
        for i, signal in enumerate(data.get("signals", []), 1):
            if signal["selected"]:
                group = dict(signal, sheets=[])
                index["spots"].append(group)
                groups[tuple(signal["crop"])].append((f"spot-{i:03d}", signal["frames"], group["sheets"]))
    config = data.get("viewing", {})
    compact = config.get("mode") == "quick"
    if detail and config:
        wide = t.width >= t.height
        capacity = 16 if wide else 10
        remaining = config["primary"] - (len(overview) + capacity - 1) // capacity
        # Reuse the compact layout before sacrificing any planned positions.
        compact |= len(indices) > remaining * (9 if wide else 8)
    sheets.export(ff, video, t, groups, out, detail=detail, compact=compact)
    if detail:
        index["compact"] = compact
    index["hashes"] = {p.name: fingerprint(p) for p in out.glob("*.png")}
    write_json(out / "index.json", index)
    return index


def review(ff, args, out):
    from . import report
    video = args.video
    config = budget.for_args(args)
    guided = bool(config["primary"])
    if not guided and (args.budget is not None or args.timeline or args.visual_only):
        raise ValueError(f"{config['mode'].capitalize()} mode has no frame plan. Omit --budget, --timeline and --visual-only")
    digest = fingerprint(video)
    t, findings = probe.scan(ff, video, args.reference, signals=guided, options=args)
    if findings["sha256"] != digest:
        raise ValueError("The video changed during the scan")
    (out / "probe").mkdir()
    findings["viewing"] = config
    lang = getattr(args, "lang", "zh")
    probe.export(ff, video, t, findings, out / "probe", lang)
    if not guided:
        if fingerprint(video) != digest:
            raise ValueError("The video changed during export")
        report.export(out, out, None, lang)
        if config["mode"] == "speech":
            write_json(out / "review.template.json", report.template(digest))
            print("Picture not reviewed. Read brief.txt and report.md. Use record --measured for detector evidence.")
            return
        print("Local measurements only. Read brief.txt. No viewing queue or external model calls.")
        return
    items = [f for f in findings["findings"] if f["type"] != "av_offset"
             and not (args.visual_only and (f["type"] in probe.AUDIO or f["type"] in probe.speech.SOUND))]
    timeline = plan.read_events(args.timeline, t)
    count = args.budget or budget.MODES[config["mode"]][0]
    data = plan.build(video, digest, t, count, timeline, items,
                      findings["cuts"], visual_only=args.visual_only, signals=findings["signals"],
                      overview_limit=budget.overview_limit(t, config))
    data["viewing"] = config
    # Keep exact presentation times, not decoded pictures or audio, between passes.
    ticks = out / "probe/times.f64"
    np.append(t.times, t.end).astype("<f8").tofile(ticks)
    data["scan"] = dict(times=fingerprint(ticks), probe=fingerprint(out / "probe/findings.json"))
    write_json(out / "plan.json", data)
    if args.timeline:
        write_json(out / "actions.json", load_actions(args.timeline))
    (out / "first").mkdir()
    index = export_pages(ff, video, t, data, out / "first")
    if fingerprint(video) != digest:
        raise ValueError("The video changed during export")
    write_json(out / "review.template.json", report.template(digest))
    report.export(out, out, None, lang)
    print(f"{len(index['sheets'])} overview sheets, {len(index['frames'])} frames, "
          f"{len(items)} planning cues. {config['mode']}: {config['total']} images maximum. "
          "Use vqa queue to plan viewing. No external model was called.")


def cached_scan(work, initial):
    scan = initial["scan"]
    times = local(work, "probe/times.f64")
    source = local(work, "probe/findings.json")
    if (not times.is_file() or not source.is_file() or fingerprint(times) != scan["times"]
            or fingerprint(source) != scan["probe"]):
        raise ValueError("First-pass measurements changed. Start a fresh review")
    measured = load_object(source)
    require_hash(measured, initial["sha256"], "First scan")
    if measured["viewing"] != initial["viewing"]:
        raise ValueError("Viewing allowance changed between passes")
    v = measured["video"]
    if (type(v["frame_count"]) is not int or v["frame_count"] < 1 or
            times.stat().st_size != 8*(v["frame_count"]+1)):
        raise ValueError("Invalid time index size")
    pts = np.fromfile(times, dtype="<f8")
    if (not np.isfinite(pts).all() or np.any(np.diff(pts) <= 0)
            or abs(pts[0]-v["start_s"]) > 1e-8 or abs(pts[-1]-v["end_s"]) > 1e-8):
        raise ValueError("Invalid first-pass timestamps")
    t = Timeline(pts[:-1], float(pts[-1]), v["width"], v["height"],
                 Fraction(v["nominal_fps"]), 0., v["has_audio"])
    items = [i for i in measured["findings"] if i["type"] != "av_offset"
             and not (initial.get("visual_only") and (i["type"] in probe.AUDIO or i["type"] in probe.speech.SOUND))]
    return t, items, measured["cuts"], measured["signals"]


def load_actions(path):
    return json.loads(path.read_text(encoding="utf-8"))


def optional(work, supplied, name):
    if supplied is not None:
        return supplied
    path = work / name
    if path.is_symlink():
        raise ValueError(f"Expected a regular file at {name}")
    return path if path.exists() else None


def focus(ff, args, out):
    work, video = args.work, args.video
    if not (work/"plan.json").exists() and (work/"probe/findings.json").is_file():
        raise ValueError("No frame plan. Local and speech modes do not use focus")
    initial = load_object(local(work, "plan.json"))
    digest = fingerprint(video)
    require_hash(initial, digest, "First plan")
    first = load_object(local(work, "first/index.json"))
    require_hash(first, digest, "Overview")
    count = initial.get("budget")
    if type(count) != int or count < 1:
        raise ValueError("Invalid first-pass budget")
    source = optional(work, args.suspects, "suspects-1.json")
    timeline = optional(work, args.timeline, "actions.json")
    suspects = plan.read_suspects(source, digest)
    visual = initial.get("visual_only", False)
    config = None
    if "viewing" in initial or "scan" in initial:
        config = budget.check_config(initial["viewing"])
        t, items, cuts, signals = cached_scan(work, initial)
    else:
        # A pre-0.2 workspace did not retain the timeline.
        pictures = probe.Pictures(signals=True)
        t = decode(ff, video, pictures.add)
        items, cuts = pictures.analyse(t)
        if t.has_audio and not visual:
            from .audio import inspect
            items.extend(probe.sound_findings(t, inspect(ff, video, None)))
        signals = pictures.changes.select(t)
    events = plan.read_events(timeline, t)
    data = plan.build(video, digest, t, count, events, items, cuts,
                      visual_only=visual, suspects=suspects, signals=signals,
                      avoid_blanks=initial.get("avoid_blanks", False),
                      overview_limit=budget.overview_limit(t, config) if config else None)
    if config:
        data["viewing"] = config
    if (data["overview"] != initial.get("overview")
            or data["overview"] != [row.get("frame") for row in first["frames"]]):
        raise ValueError("The first-pass overview has changed")
    index = export_pages(ff, video, t, data, out, detail=True, suspects=suspects,
                         detections=load_object(local(work, "probe/findings.json"))["findings"])
    if fingerprint(video) != digest:
        raise ValueError("The video changed during export")
    write_json(out / "plan.json", data)
    write_json(out / "suspects.json", dict(sha256=digest, suspects=suspects))
    pages = sum(len(c["sheets"]) for c in index["contexts"])
    if index["compact"]:
        print("Compact full-frame sheets. The frame plan is unchanged.")
    print(f"{len(index['sheets'])} detail sheets, {pages} context sheets, {len(index['spots'])} local changes. "
          f"Both passes use {data['count']}/{count} unique frames. Use vqa queue before opening images.")


def skill(ff, args, out):
    """Export only the bundled instructions. Do not change any agent's settings."""
    here = Path(__file__).resolve().parent
    src = here / "skill"
    if not src.is_dir():
        src = here.parent / "skill"
    questions = sorted((src / "questions").glob("*.md"))
    entries = [src / "SKILL.md", src / "field-guide.md", src / "report-format.md", *questions]
    if not questions:
        raise ValueError("No bundled review skill. Reinstall Video QA Kit from a complete distribution")
    for entry in entries:
        target = out / entry.relative_to(src)
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile(entry, target)
    print(f"Exported video-review and {len(questions)} question guides.")
