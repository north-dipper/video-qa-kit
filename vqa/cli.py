"""Command-line interface. Each successful job owns a fresh output directory."""
import argparse
from importlib import metadata
import math
import os
import re
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from . import __version__, alignment, budget, demo, diff, frames, issues, probe, report, workspace
from .media import FFmpeg
from .records import load_object


def default_ffmpeg():
    """Allow a project-local binary in the venv even without shell activation."""
    if os.environ.get("FFMPEG"):
        return os.environ["FFMPEG"]
    adjacent = Path(sys.executable).with_name("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if sys.prefix != sys.base_prefix and adjacent.is_file():
        return str(adjacent)
    # An explicitly provisioned wheel (e.g. uvx --with imageio-ffmpeg)
    # supplies a binary without editing PATH or starting an installer.
    try:
        dist = metadata.distribution("imageio-ffmpeg")
    except metadata.PackageNotFoundError:
        return "ffmpeg"
    for entry in dist.files or ():
        if entry.parent.as_posix() == "imageio_ffmpeg/binaries" and entry.name.startswith("ffmpeg-"):
            executable = Path(dist.locate_file(entry))
            if executable.is_file() and os.access(executable, os.X_OK):
                return str(executable)
    return "ffmpeg"


def number(value):
    value = float(value)
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError("expected a finite non-negative number")
    return value


def positive_int(value):
    if int(value) < 1:
        raise argparse.ArgumentTypeError("expected an integer >= 1")
    return int(value)


def loudness(value):
    value = float(value)
    if not -70 < value <= 0:
        raise argparse.ArgumentTypeError("expected a target above -70 and at most 0 LUFS")
    return value


class Decision(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        namespace.events = [*namespace.events, (option_string[2:], *values)]


def parser():
    app = argparse.ArgumentParser(allow_abbrev=False, prog="vqa", description="Review a local video without uploading it.")
    app.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = app.add_subparsers(required=True)
    for name, fn, description in [
        ("review", workspace.review, "Start here: scan a cut, label overview frames and write an offline report"),
        ("record", report.record, "Log evidence, a new finding, or a decision in a review or diff workspace"),
        ("report", report.run, "Merge measured and reviewed findings into HTML, Markdown and JSON"),
        ("demo", demo.run, "Compare a one-frame flash and a sound dropout with a clean cut"),
        ("skill", workspace.skill, "Copy the bundled video-review skill into a new directory"),
        ("align", alignment.run, "Align one sentence per line to local narration"),
        ("probe", probe.run, "Decode and inspect video and audio"),
        ("frames", frames.run, "Extract source frames, a contact sheet, a clip or audio"),
        ("diff", diff.run, "Compare two cuts and revisit timestamped issues"),
    ]:
        cmd = sub.add_parser(name, allow_abbrev=False, help=description, description=description)
        cmd.set_defaults(run=fn)
        if name == "record":
            cmd.add_argument("work", type=Path)
            cmd.add_argument("--source", help="Required initially: human, engineering or ai:NAME")
            for field in ("seen", "heard", "checked", "unchecked"):
                cmd.add_argument("--"+field, nargs="+", default=[], help="Sheet numbers e.g. 1-3 or actual paths" if field == "seen" else "Append actual "+field+" entries")
            cmd.set_defaults(events=[])
            for action in ("fix", "decide", "dismiss"):
                cmd.add_argument("--"+action, dest="events", nargs=2, action=Decision,
                                 metavar=("ID", "REASON"), help="Numbered review event, repeat as needed")
            cmd.add_argument("--issue", nargs="+", help="Comparison row e.g. issue:1 or new:1")
            cmd.add_argument("--verdict", choices=("fixed", "present", "unconfirmed", "dismissed"),
                             help="Reviewer verdict for --issue in a diff workspace")
            cmd.add_argument("--type", choices=issues.TYPES, help="Type of a new finding")
            cmd.add_argument("--subject", help="What is affected, e.g. opening title")
            cmd.add_argument("--frames", nargs="+", type=int, help="Observed frame numbers starting at zero")
            cmd.add_argument("--segment", nargs=2, type=number, metavar=("START", "END"),
                             help="Seconds, end exclusive. Defaults to the cited frames' playback interval")
            cmd.add_argument("--status", choices=("present", "unconfirmed"), help="New finding status")
            cmd.add_argument("--confidence", choices=("low", "medium", "high"))
            cmd.add_argument("--approve", action="store_true", help="Explicitly approve a completed single-cut review")
            cmd.add_argument("--action", choices=("fix", "decide"), help="For a new observation")
            cmd.add_argument("--reason", help="Reviewer observation or counterevidence")
            cmd.add_argument("--evidence", nargs="+", help="Registered files already seen or heard")
            cmd.add_argument("--measured", action="store_true",
                             help="Cite measured speech or caption events or comparison IDs without claiming playback")
            continue
        if name in ("demo", "probe", "review", "report", "diff"):
            cmd.add_argument("--lang", choices=("zh", "en"), default=None if name == "report" else "zh",
                             help="Report language (default: zh). Reviewer notes stay as written.")
        if name in ("review", "diff"):
            cmd.add_argument("--mode", choices=list(budget.MODES),
                             default="visual", help="visual: labelled sheets, local: detector only, speech: audio and external captions")
        if name in ("review", "probe", "diff"):
            pair = name == "diff"
            for flag, doc in [("subtitles", "UTF-8 SRT"), ("script", "Approved UTF-8 text")]:
                cmd.add_argument("--"+flag, type=Path, nargs=2 if pair else None,
                                 help=doc + (" files, old then new" if pair else " file"))
            cmd.add_argument("--speech-language", choices=("zh", "en"), default="zh",
                             help="Spoken language, independent of --lang")
            cmd.add_argument("--speech-model", type=Path, help="Local faster-whisper directory for offline ASR")
            cmd.add_argument("--stems", type=Path, nargs=4 if pair else 2, metavar="WAV",
                             help="Aligned voice and background at mix levels" +
                                  (" for the old cut, then the new cut" if pair else ""))
            cmd.add_argument("--max-cps", type=number, help="Reading speed limit (zh 8, en 17)")
        if name in ("demo", "skill"):
            cmd.add_argument("--out", type=Path, required=name != "demo", default=Path("demo"),
                             help="New or empty directory (demo defaults to ./demo)")
            if name == "demo":
                cmd.add_argument("--ffmpeg", default=default_ffmpeg())
                cmd.add_argument("--silent", action="store_true", help="Use the visual-only test clip")
            continue
        if name == "report":
            cmd.add_argument("work", type=Path, help="Review, probe or diff workspace")
            cmd.add_argument("--review", type=Path, help="Export a separate receipt without changing the live brief")
            cmd.add_argument("--out", type=Path, help="New or empty directory (default: WORK/final, then final-2, final-3, ...)")
            cmd.add_argument("--require-ready", action="store_true",
                             help="Save the report, then exit 3 unless explicitly approved")
            continue
        cmd.add_argument("video", type=Path, metavar="old" if name == "diff" else "video")
        cmd.add_argument("--ffmpeg", default=default_ffmpeg())
        if name == "align":
            cmd.add_argument("--speech-model", type=Path, required=True, help="Local faster-whisper directory")
            cmd.add_argument("--speech-language", choices=("zh", "en"), required=True)
            cmd.add_argument("--script", type=Path, required=True, help="UTF-8, one sentence per line")
            cmd.add_argument("--out", type=Path, required=True)
            continue
        cmd.add_argument("--out", required=name not in ("review", "diff"), type=Path,
                         help="New or empty directory. Review and diff default to VIDEO.vqa beside the cut.")
        if name in ("probe", "review"):
            cmd.add_argument("--reference", "--reference-audio", type=Path,
                             help="Aligned reference mix for measuring audio delay")
            if name == "review":
                cmd.add_argument("--target-lufs", type=loudness,
                                 help="Compare integrated loudness with a supplied delivery target, e.g. -16")
        elif name == "diff":
            cmd.add_argument("new", type=Path)
            cmd.add_argument("--issues", type=Path,
                             help='Previous workspace directory (latest review), saved report.json or issues.json, or a JSON list like '
                                  '[{"type":"black_frames","segment":[1,1.25]}]. Use frame (zero-based), '
                                  'frames, time or segment (seconds, end exclusive). Types: ' + ", ".join(issues.TYPES))
            cmd.add_argument("--mixes", nargs=2, type=Path, metavar=("OLD", "NEW"),
                             help="Also compare the two time-aligned lossless mixes at native precision")
        else:
            cmd.add_argument("--from", dest="start", type=number, default=0, help="Start seconds, inclusive")
            cmd.add_argument("--to", dest="end", type=number, help="Stop seconds, exclusive")
            pick = cmd.add_mutually_exclusive_group()
            pick.add_argument("--fps", type=number, help="Sample by presentation time without duplicating frames")
            pick.add_argument("--every", type=positive_int, default=1, help="Take every Kth frame in the window")
            pick.add_argument("--frames", help="Zero-based absolute indices, e.g. 4,8-11")
            cmd.add_argument("--crop", metavar="X,Y,W,H", help="Source pixels before scaling")
            cmd.add_argument("--scale", type=number, default=1)
            cmd.add_argument("--sheet", metavar="COLUMNS", type=positive_int)
            cmd.add_argument("--plain-sheet", action="store_true", help="Omit frame numbers and times on sheets")
            cmd.add_argument("--no-stills", action="store_true",
                             help="Keep only the sheet, clip or WAV and its index")
            cmd.add_argument("--clip", action="store_true", help="Also render the continuous window, silent")
            cmd.add_argument("--slow", type=positive_int, help="Integer slowdown for --clip")
            cmd.add_argument("--stack", type=Path, help="Aligned second video below the first in --clip")
            cmd.add_argument("--audio", action="store_true", help="Also extract the window as a normal speed WAV")
    return app


def beside(video):
    return video.with_name(video.name + ".vqa")


def project(args):
    """Only follow a named predecessor. Never pick a file by modification time."""
    if args.run is workspace.review:
        if args.out is not None:
            return
        args.out = beside(args.video)
        match = re.fullmatch(r"((?:.*[._ -])?[vV])([0-9]{1,9})", args.video.stem)
        if not match or int(match[2]) < 2:
            return
        prefix, n = match.groups()
        number = str(int(n)-1)
        # At v10, both v9 and v09 are plausible. Do not choose between them.
        labels = {number.zfill(len(n))}
        if not n.startswith("0"):
            labels.add(number)
        earlier = [args.video.with_name(prefix + label + args.video.suffix) for label in labels]
        matches = [p for p in earlier if beside(p).exists() or beside(p).is_symlink()]
        if not matches:
            return
        if len(matches) > 1:
            raise ValueError("Two earlier reports match. Use diff OLD NEW or review --out DIR.")
        old, = matches
        if old.is_symlink() or not old.is_file() or beside(old).is_symlink():
            raise ValueError("Previous cut missing or linked. Use --out DIR for a separate review.")
        if any((args.subtitles, args.script, args.stems, args.speech_model, args.reference,
                args.target_lufs is not None, args.max_cps is not None)):
            print("Reviewing new inputs separately. Use diff with both sets of files to compare them.")
            return
        args.run = diff.run
        args.new, args.video = args.video, old
        args.mixes = args.issues = None
        print(f"Comparing {old.name} and {args.new.name}. Use review --out DIR for a separate review.")
    if args.out is None:
        args.out = beside(args.new)
    if args.issues is None:
        previous = beside(args.video)
        if previous.is_symlink():
            raise ValueError("Refusing to follow a linked report. Specify --issues DIR.")
        if previous.exists():
            if not previous.is_dir():
                raise ValueError("Expected a previous review directory")
            args.issues = previous
            print(f"Rechecking {previous}")


def main():
    args = parser().parse_args()
    try:
        if args.run is report.record:
            return report.record(args)
        if args.run is report.run:
            if not args.work.is_dir():
                raise ValueError("Expected a review directory")
            if args.out is None:
                args.out = args.work / "final"
                edition = 1
                while args.out.is_symlink() or (args.out.exists() and
                                                (not args.out.is_dir() or any(args.out.iterdir()))):
                    edition += 1
                    args.out = args.work / f"final-{edition}"
        if args.run in (workspace.review, diff.run):
            project(args)
        if args.out.is_symlink():
            raise ValueError("Choose a regular --out path, not a symbolic link")
        out = args.out.resolve()
        out.mkdir(parents=True, exist_ok=True)
        if any(out.iterdir()):
            raise ValueError("Choose a new or empty --out directory to avoid mixing evidence")
        with TemporaryDirectory(dir=out) as stage:
            ff = FFmpeg(args.ffmpeg) if hasattr(args, "ffmpeg") else None
            status = args.run(ff, args, Path(stage))
            files = sorted(Path(stage).iterdir(), key=lambda p: p.suffix == ".json")
            size = sum(p.stat().st_size for p in Path(stage).rglob("*") if p.is_file())
            if any(other != Path(stage) for other in out.iterdir()):
                raise ValueError("Output directory changed while preparing evidence")
            for p in files:
                p.rename(out / p.name)
        print(f"{out} ({size / 1048576:.2f} MiB)")
        if args.run in (workspace.review, diff.run, report.run):
            summary = out/"brief.txt"
            if args.run is report.run and args.review is None:
                report.update_latest(args.work, args.original_receipt, summary.read_bytes())
                summary = args.work/"brief.txt"
            paragraphs = summary.read_text(encoding="utf-8").strip().split("\n\n")
            if args.run is workspace.review and args.mode != "local":
                from .render import clean, fmt, ordered
                print(paragraphs[0])
                rows = ordered(load_object(out/"report.json"))
                for row in rows[:6]:
                    a, b = map(fmt, row["segment"])
                    print(f"{row['id']}  {a}–{b} s  {clean(row['reason'])}")
                if len(rows) > 6:
                    print(f"+{len(rows)-6}  {out/'report.md'}")
            else:
                print("\n".join(paragraphs[:3]))
            if (out/"report.html").exists():
                print(out/"report.html")
            print(summary)
            if args.run is workspace.review and args.mode == "visual":
                pages = sorted((out/"first").glob("sheet-*.png"))
                for i, path in enumerate(pages, 1):
                    print(f"{i}  first/{path.name}")
            elif args.run is diff.run:
                images = load_object(out/"queue.json")["next"]
                if images:
                    comparison = load_object(out/"diff.json")
                    labels = {}
                    for row in comparison["findings"] + comparison["new_findings"]:
                        for path in row["evidence"]:
                            labels.setdefault(path, []).append(row["id"])
                    for item in images:
                        print(item["path"], *labels.get(item["path"], ()))
        return status or 0
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError) as exc:
        print(f"vqa: malformed data or missing field: {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        print(f"vqa: {exc}", file=sys.stderr)
        return 1
