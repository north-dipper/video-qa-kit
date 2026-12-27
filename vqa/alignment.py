"""Offline word timing. The recognizer never receives the script or captions."""
from difflib import SequenceMatcher
from pathlib import Path
import re
import unicodedata

import numpy as np

from .audio import source_trim
from .media import fingerprint, source, write_json

RATE = 16000
WORD_PATTERN = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]|[^\W_\u3400-\u9fff\uf900-\ufaff]+", re.UNICODE)


def tokens(text):
    return WORD_PATTERN.findall(unicodedata.normalize("NFKC", text).casefold())


def read_script(path):
    raw = path.read_text(encoding="utf-8-sig")
    lines = [s.strip() for s in re.split(r"\n+|(?<=[。！？])|(?<=[.!?])\s+", raw) if s.strip()]
    if not lines or any(not tokens(s) for s in lines):
        raise ValueError("Provide one spoken sentence per line in a UTF-8 script")
    return lines


def samples(ff, path):
    """Decode on the playback clock, independently of PyAV's file API."""
    graph = source_trim(ff, path) + f"aresample={RATE}:async=1:first_pts=0"
    with ff.pipe(*source(path), "-map", "0:a:0", "-af", graph, "-ac", "1",
                 "-ar", RATE, "-f", "f32le", "-") as (p, _):
        raw = p.stdout.read()
    x = np.frombuffer(raw, dtype="<f4")
    if not x.size or not np.isfinite(x).all():
        raise ValueError("Expected a nonempty, finite audio track")
    return x


def load_model(path):
    # Require a complete local directory. A path typo must never trigger a download.
    folder = Path(path).resolve(strict=True)
    for name in ("model.bin", "tokenizer.json", "config.json"):
        if not (folder / name).is_file():
            raise ValueError(f"Missing {name} in local CTranslate2 model directory")
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise ValueError('Install "video-qa-kit[speech]" to use --speech-model') from exc
    try:
        return WhisperModel(str(folder), device="cpu", compute_type="int8", cpu_threads=4,
                            local_files_only=True)
    except (RuntimeError, OSError) as exc:
        raise ValueError(f"Could not load the local speech model: {exc}") from exc


def recognize(model, x, language):
    """Split multi-character words proportionally. Do not imply measured phoneme times."""
    options = dict(language=language, word_timestamps=True, condition_on_previous_text=False,
                   beam_size=5, temperature=0)
    if language == "zh":
        options["initial_prompt"] = "以下是普通话简体中文字幕。"
    result = []
    try:
        segments, _ = model.transcribe(x, **options)
        for seg in segments:
            for w in seg.words or []:
                units = tokens(w.word)
                a = max(0., float(w.start))
                b = min(len(x)/RATE, float(w.end))
                if b <= a or not units:
                    continue
                edges = np.linspace(a, b, len(units)+1).round(4).tolist()
                for unit, start, end in zip(units, edges, edges[1:]):
                    result.append(dict(text=unit, start=start, end=end, estimated=len(units)>1))
    except RuntimeError as exc:
        raise ValueError(f"Speech recognition failed: {exc}") from exc
    return result


def energy(x):
    size = RATE // 100
    blocks = x[:len(x)//size*size].reshape(-1, size)
    return np.sqrt(np.mean(blocks**2, axis=1))


def refine(power, start, end):
    """Snap rough ASR boundaries to nearby sustained activity on a 10 ms grid."""
    lo, hi = max(0, round(start*100)-22), min(len(power), round(end*100)+24)
    window = power[lo:hi]
    if len(window) < 5 or window.max() < 1e-6:
        return start, end
    floor = np.percentile(window, 10)
    level = max(window.max()*.047, min(floor*2.8, window.max()*.18))
    hot = window > level
    active = np.flatnonzero(hot & (np.convolve(hot.astype(int), np.ones(5), "same") >= 3))
    if not active.size:
        return start, end
    spans = np.split(active, np.flatnonzero(np.diff(active) > 13)+1)
    spans = [s for s in spans if (lo+s[-1]+1)/100 > start and (lo+s[0])/100 < end]
    if not spans:
        return start, end
    # Keep one frame of low-energy onset/decay next to sustained speech.
    return max(0, lo+int(spans[0][0])-1)/100, min(len(power), lo+int(spans[-1][-1])+2)/100


def mapping(expected, actual):
    """Return positions in the independent transcript, leaving real gaps unmapped."""
    result = {}
    for a, b, count in SequenceMatcher(None, expected, actual, autojunk=False).get_matching_blocks():
        result.update((a+i, b+i) for i in range(count))
    return result


def align(lines, words, x):
    units = [tokens(line) for line in lines]
    positions = mapping([u for row in units for u in row], [w["text"] for w in words])
    power = energy(x)
    output, offset = [], 0
    for line, group in zip(lines, units):
        marks = []
        for i, token in enumerate(group, offset):
            marks.append(dict(words[positions[i]]) if i in positions else
                         dict(text=token, start=None, end=None, estimated=True))
        offset += len(group)
        found = [m for m in marks if m["start"] is not None]
        row = dict(text=line, start=None, end=None, units=marks, matched=len(found))
        if found and len(found)*2 >= len(group):
            a, b = refine(power, found[0]["start"], found[-1]["end"])
            if len(found) > 1:
                a, b = min(a, found[0]["end"]-.001), max(b, found[-1]["start"]+.001)
            row.update(start=round(max(a, 0), 4), end=round(b, 4))
            found[0]["start"], found[-1]["end"] = row["start"], row["end"]
        output.append(row)
    return output


def stamp(t):
    sec, ms = divmod(round(t*1000), 1000)
    h, rest = divmod(sec, 3600)
    m, s = divmod(rest, 60)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def srt(rows):
    return "\n\n".join(f"{i}\n{stamp(r['start'])} --> {stamp(r['end'])}\n{r['text']}"
                       for i, r in enumerate(rows, 1)) + "\n"


def layout(text):
    """Two lines at most, each 16 full-width or 32 narrow characters."""
    def width(s):
        return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)
    if width(text) <= 32:
        return text
    breaks = []
    for i in range(1, len(text)):
        a, b = text[:i].strip(), text[i:].strip()
        if not a or not b or b[0] in "，。！？；：、.,;:!?":
            continue
        if text[i-1].isascii() and text[i-1].isalnum() and text[i].isascii() and text[i].isalnum():
            continue
        left, right = width(a), width(b)
        if max(left, right) <= 32:
            breaks.append((a[-1] not in "，。！？；：、.,;:!?", abs(left-right), a+"\n"+b))
    if not breaks:
        raise ValueError("Split a long sentence in the script and align again")
    return min(breaks)[2]


def schedule(rows, duration):
    """Pad into pauses, stop rather than overwrite a neighboring subtitle."""
    cues, actions = [], []
    for i, row in enumerate(rows):
        lo = (rows[i-1]["end"] + row["start"])/2 if i else 0.
        hi = (row["end"] + rows[i+1]["start"])/2 if i+1 < len(rows) else duration
        a, b = max(lo, row["start"]-.06), min(hi, row["end"]+.10)
        if b-a < 1:
            b = min(hi, a+1)
            a = max(lo, b-1)
        a, b = round(a, 3), round(b, 3)
        if b-a < 1-1e-6:
            raise ValueError(f"Line {i+1} has less than one second. Combine short lines or add a pause")
        cues.append(dict(text=layout(row["text"]), start=a, end=b))
        actions.append(dict(name=row["text"], start=round(lo, 6), end=round(hi, 6),
                            speech=[row["start"], row["end"]], subtitle=[a, b],
                            events=[dict(kind="switch", t=round(lo, 6))] if i else []))
    return cues, actions


def run(ff, args, out):
    audio_sha, script_sha = fingerprint(args.video), fingerprint(args.script)
    lines = read_script(args.script)
    x = samples(ff, args.video)
    words = recognize(load_model(args.speech_model), x, args.speech_language)
    rows = align(lines, words, x)
    if audio_sha != fingerprint(args.video) or script_sha != fingerprint(args.script):
        raise ValueError("Audio or script changed during alignment")
    complete = all(r["start"] is not None and r["matched"] == len(r["units"]) for r in rows)
    complete = complete and all(a["end"] <= b["start"] for a, b in zip(rows, rows[1:]))
    complete = complete and len(words) == sum(r["matched"] for r in rows)
    write_json(out / "alignment.json", dict(sha256=audio_sha, script_sha256=script_sha,
               language=args.speech_language, complete=complete, lines=rows, recognized=words))
    if complete:
        try:
            cues, actions = schedule(rows, len(x)/RATE)
        except ValueError as exc:
            print(f"Timing saved. No SRT exported. {exc}")
            return 3
        (out / "draft.srt").write_text(srt(cues), encoding="utf-8")
        write_json(out / "timeline.json", actions)
    print(f"{len(rows)} lines. " + ("Draft SRT ready." if complete else
          "Check mismatches or overlapping lines in alignment.json. No SRT exported."))
    return 0 if complete else 3
