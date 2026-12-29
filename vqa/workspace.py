"""Run the detector once and offer a single set of time-labelled pictures."""
from fractions import Fraction
from pathlib import Path
from shutil import copyfile

import numpy as np

from . import budget, probe, sheets
from .media import Timeline, fingerprint, write_json
from .records import load_object, local, require_hash


def select_frames(t, measured):
    """Include entire short clips. On longer cuts reserve space for both context and overview."""
    limit = budget.MAX_IMAGES * (16 if t.width >= t.height else 10)
    if t.count <= limit:
        return list(range(t.count))
    # Always include both ends, then intact event groups before filling gaps.
    def even(count):
        return np.linspace(0, t.count-1, count, dtype=int).tolist()

    chosen = set(even(limit//3))
    groups = []
    for row in measured["findings"]:
        ns = [int(path[6:-4]) for path in row["evidence"] if path.startswith("frame-")]
        if ns:
            groups.append(ns)
    groups.extend(s["frames"] for s in measured.get("signals", []))
    groups.extend([cut["frame"]-1, cut["frame"]] for cut in measured["cuts"])
    for group in groups:
        if len(chosen) == limit:
            break
        if len(chosen.union(group)) <= limit:
            chosen.update(group)
    # Fill remaining slots by bisecting the largest gaps, with stable ties.
    while len(chosen) < limit:
        ordered = sorted(chosen)
        a,b = max(zip(ordered,ordered[1:]), key=lambda pair: pair[1]-pair[0])
        chosen.add((a+b)//2)
    return sorted(chosen)


def export_pages(ff, video, t, measured, out):
    ns = select_frames(t, measured)
    whole = [0, 0, t.width, t.height]
    pages = sheets.export(ff, video, t, whole, ns, out)
    index = dict(video=video.name, sha256=measured["sha256"], size=[t.width,t.height],
                 segment=[float(t.times[0]),float(t.end)], sheets=pages,
                 frames=[dict(frame=n,time=round(float(t.times[n]),9),crop=whole) for n in ns],
                 hashes={p.name:fingerprint(p) for p in out.glob("*.png")})
    write_json(out/"index.json", index)
    return index


def review(ff, args, out):
    from . import report
    video = args.video
    config = budget.for_args(args)
    visual = config["mode"] == "visual"
    digest = fingerprint(video)
    t, findings = probe.scan(ff, video, args.reference, signals=visual, options=args)
    if findings["sha256"] != digest:
        raise ValueError("The video changed during the scan")
    (out/"probe").mkdir()
    findings["viewing"] = config
    lang = getattr(args, "lang", "zh")
    probe.export(ff, video, t, findings, out/"probe", lang)
    if visual:
        (out/"first").mkdir()
        index = export_pages(ff, video, t, findings, out/"first")
        ticks = out/"probe/times.f64"
        np.append(t.times,t.end).astype("<f8").tofile(ticks)
        scan = dict(times=fingerprint(ticks),probe=fingerprint(out/"probe/findings.json"),
                    index=fingerprint(out/"first/index.json"))
        write_json(out/"plan.json", dict(sha256=digest, viewing=config, scan=scan,
                                        count=len(index["frames"])))
    if fingerprint(video) != digest:
        raise ValueError("The video changed during export")
    report.export(out, out, None, lang)


def cached_scan(work, initial):
    scan = initial["scan"]
    times = local(work, "probe/times.f64")
    source = local(work, "probe/findings.json")
    if (not times.is_file() or not source.is_file() or fingerprint(times) != scan["times"]
            or fingerprint(source) != scan["probe"]):
        raise ValueError("Measurements changed. Start a fresh review")
    measured = load_object(source)
    require_hash(measured, initial["sha256"], "First scan")
    if measured["viewing"] != initial["viewing"]:
        raise ValueError("Viewing mode changed")
    v = measured["video"]
    if (type(v["frame_count"]) is not int or v["frame_count"] < 1 or
            times.stat().st_size != 8*(v["frame_count"]+1)):
        raise ValueError("Invalid time index size")
    pts = np.fromfile(times, dtype="<f8")
    if (not np.isfinite(pts).all() or np.any(np.diff(pts) <= 0)
            or abs(pts[0]-v["start_s"]) > 1e-8 or abs(pts[-1]-v["end_s"]) > 1e-8):
        raise ValueError("Invalid frame timestamps")
    t = Timeline(pts[:-1], float(pts[-1]), v["width"], v["height"],
                 Fraction(v["nominal_fps"]), 0., v["has_audio"])
    return t


def skill(ff, args, out):
    here = Path(__file__).resolve().parent
    src = here/"skill/SKILL.md"
    if not src.is_file():
        src = here.parent/"skill/SKILL.md"
    copyfile(src, out/"SKILL.md")
    print("Exported video-review/SKILL.md.")
