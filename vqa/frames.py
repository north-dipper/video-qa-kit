"""Extract original presentations. Sampling only affects the stills."""
import json
import math
import re

import numpy as np

from . import audio
from .media import decode, fingerprint, source, write_json


def from_plan(path, digest, window, part):
    plan = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(plan, dict) or plan.get("sha256") != digest:
        raise ValueError("Plan belongs to a different video")
    try:
        ns = [r["frame"] for r in plan["frames"]]
        overview = set(plan["overview"])
        budget = plan["budget"]
    except (KeyError, TypeError) as exc:
        raise ValueError("Malformed frame plan") from exc
    if (type(budget) is not int or not ns or len(ns) > budget or
            any(type(n) is not int for n in ns) or ns != sorted(set(ns)) or
            not overview.issubset(ns) or ns[0] < window[0] or ns[-1] > window[-1]):
        raise ValueError("Plan has invalid frame numbers, interval or budget")
    if part == "overview":
        return sorted(overview)
    if part == "detail":
        return [n for n in ns if n not in overview]
    return ns


def choose(t, window, args):
    if args.frames is not None:
        wanted = set()
        for part in args.frames.split(","):
            if not re.fullmatch(r"\d+(-\d+)?", part):
                raise ValueError("Use frame numbers like 4,8-11")
            edges = list(map(int, part.split("-")))
            first, last = edges[0], edges[-1]
            if first > last or first < window[0] or last > window[-1]:
                raise ValueError(f"Frame range {part} outside the selected video window or reversed")
            wanted.update(range(first, last + 1))
        return sorted(wanted)
    if args.fps is not None:
        if not 0 < args.fps <= 10000:
            raise ValueError("--fps must be positive and <= 10000")
        # First available frame per sample interval; never fill a missing slot.
        bins = np.floor((t.times[window] - args.start) * args.fps + 1e-7)
        return window[np.r_[True, np.diff(bins) > 0]].tolist()
    return window[::args.every].tolist()


def transform(t, crop, scale):
    if crop is None:
        x, y, w, h = 0, 0, t.width, t.height
    else:
        x, y, w, h = map(int, crop.split(","))
    if min(x, y) < 0 or min(w, h) < 1 or x + w > t.width or y + h > t.height:
        raise ValueError(f"--crop must be inside {t.width}x{t.height}")
    if not 0 < scale <= 16384 / max(w, h):
        raise ValueError("--scale must be positive, with at most 16384 pixels per edge")
    width, height = max(1, round(w * scale)), max(1, round(h * scale))
    filters = f"crop={w}:{h}:{x}:{y}:exact=1,scale={width}:{height}:flags=lanczos"
    return filters, [x, y, w, h], [width, height]


def select_filter(indices):
    """Merge adjacent runs to keep ffmpeg's expression short."""
    clauses = []
    start = last = indices[0]
    for n in [*indices[1:], None]:
        if n != last + 1:
            clauses.append(f"eq(n,{start})" if start == last else f"between(n,{start},{last})")
            start = n
        last = n
    # FFmpeg can reject a long left-deep sum as ENOMEM, even on tiny frames.
    # Keep each level shallow for sheets, probe stills and revision pairs alike.
    while len(clauses) > 8:
        clauses = ["(" + "+".join(clauses[n:n+8]) + ")" for n in range(0, len(clauses), 8)]
    return "select='" + "+".join(clauses) + "'"


def stills(ff, video, indices, filters, out, sheet=None, keep=True):
    """PNG names use decoded frame numbers, never image2's output sequence."""
    if not indices:
        return {}, []
    if sheet and sheet > 12:
        raise ValueError("Use 1 to 12 columns per contact sheet")
    thumbnail = "scale=320:240:force_original_aspect_ratio=decrease"
    if not keep:
        filters += "," + thumbnail
    # Separate temporary sequence permits tile to read sparse, arbitrary selections.
    for start in range(0, len(indices), 1024):
        numbers = indices[start:start + 1024]
        ff.run(*source(video), "-map", "0:V:0", "-vf", select_filter(numbers) + "," + filters,
               "-fps_mode", "passthrough", "-frames:v", len(numbers), "-threads", 2,
               "-start_number", start, out / "tmp-%08d.png")
    pages = []
    if sheet:
        per_page = sheet * 6
        for start in range(0, len(indices), per_page):
            group = indices[start:start + per_page]
            rows = math.ceil(len(group) / sheet)
            file = f"sheet-{len(pages) + 1:03d}.png"
            ff.run("-start_number", start, "-i", out / "tmp-%08d.png",
                   "-vf", thumbnail + "," +
                   f"tile={sheet}x{rows}:nb_frames={len(group)}:padding=3",
                   "-frames:v", 1, "-threads", 2, "-update", 1, out / file)
            pages.append(dict(file=file, columns=sheet, frames=group))
    files = {}
    for i, n in enumerate(indices):
        tmp = out / f"tmp-{i:08d}.png"
        if keep:
            files[n] = f"frame-{n:08d}.png"
            tmp.rename(out / files[n])
        else:
            tmp.unlink()
    return files, pages


def render_clip(ff, args, t, window, filters, out):
    slow = args.slow or 1
    if slow > 32:
        raise ValueError("--slow must be <= 32")
    first, stop = int(window[0]), int(window[-1]) + 1
    trim = f"trim=start_frame={first}:end_frame={stop},setpts=PTS-STARTPTS,{filters}"
    inputs = source(args.video)
    graph = f"[0:V:0]{trim}"
    if args.stack:
        other = decode(ff, args.stack, until=args.end)
        tolerance = max(t.tick, other.tick, 1e-6)
        if (t.width, t.height) != (other.width, other.height) or other.count < stop or not np.allclose(
            t.times[first:stop], other.times[first:stop], atol=tolerance, rtol=0
        ):
            raise ValueError("--stack requires matching geometry and presentation times in this window")
        inputs += source(args.stack)
        graph += f"[top];[1:V:0]{trim}[bottom];[top][bottom]vstack=inputs=2:shortest=1"
    if slow != 1:
        # Clone a terminal frame before stretching so the last frame also holds
        # for the requested time. fps only repeats frames, never interpolates.
        length = t.stop(stop - 1) - float(t.times[first])
        total = max(1, round(length * float(t.rate) * slow))
        graph += (f",tpad=stop_mode=clone:stop=1,setpts={slow}*PTS,"
                  f"fps={t.rate},trim=end_frame={total}")
    graph += ",pad=ceil(iw/2)*2:ceil(ih/2)*2[out]"
    file = "clip.mp4"
    ff.run(*inputs, "-filter_complex", graph, "-map", "[out]", "-fps_mode", "passthrough",
           "-an", "-c:v", "libx264", "-crf", 16, "-threads", 3, "-pix_fmt", "yuv420p",
           "-movflags", "+faststart", out / file)
    return dict(file=file, frames=[first, stop - 1], slow=slow,
                bottom=args.stack.name if args.stack else None,
                bottom_sha256=fingerprint(args.stack) if args.stack else None)


def run(ff, args, out):
    if args.part and not args.plan:
        raise ValueError("--part requires --plan")
    if args.plan and args.no_stills and not args.sheet:
        raise ValueError("Use --plan with stills or --sheet")
    if args.no_stills and not (args.sheet or args.clip or args.audio):
        raise ValueError("--no-stills requires --sheet, --clip or --audio")
    if (args.stack or args.slow) and not args.clip:
        raise ValueError("--stack and --slow require --clip")
    if args.end is not None and args.end <= args.start:
        raise ValueError("--to must be greater than --from")
    t = decode(ff, args.video, until=args.end)
    if np.any(np.diff(t.times) <= 0):
        raise ValueError("Non-increasing video timestamps; inspect this file with probe")
    end = args.end if args.end and args.end <= t.end + t.tick else t.end
    window = t.window(args.start, end)
    if not window.size:
        raise ValueError("No source frames in this interval")
    if args.audio and not t.has_audio:
        raise ValueError("No audio track in this video")
    digest = fingerprint(args.video)
    if args.plan:
        indices = from_plan(args.plan, digest, window, args.part)
    else:
        indices = choose(t, window, args) if args.sheet or not args.no_stills else []
    filters, crop, size = transform(t, args.crop, args.scale)
    if args.plain_sheet and not args.sheet:
        raise ValueError("--plain-sheet requires --sheet")
    if args.sheet and not args.plain_sheet:
        from . import sheets
        if args.sheet > 12:
            raise ValueError("Use 1 to 12 columns per contact sheet")
        images, pages = {}, []
        if not args.no_stills:
            images, _ = stills(ff, args.video, indices, filters, out)
        sheets.export(ff, args.video, t, {tuple(crop): [("sheet", indices, pages)]},
                      out, columns=args.sheet)
    else:
        images, pages = stills(ff, args.video, indices, filters, out, args.sheet, not args.no_stills)
    data = dict(video=args.video.name, sha256=digest,
                segment=[args.start, round(end, 9)], size=size, sheets=pages,
                frames=[dict(frame=n, time=round(float(t.times[n]), 9), crop=crop, file=images.get(n))
                        for n in indices])
    if args.clip:
        data["clip"] = render_clip(ff, args, t, window, filters, out)
    if args.audio:
        audio.extract(ff, args.video, args.start, end, out / "audio.wav")
        data["audio"] = "audio.wav"
    data["hashes"] = {p.name: fingerprint(p) for p in sorted(out.iterdir()) if p.is_file()}
    write_json(out / "index.json", data)
