"""Inspect the decoded first audio stream. No ASR or model calls."""
from contextlib import contextmanager, nullcontext
from functools import lru_cache
from pathlib import Path
import re
import wave

import numpy as np

from .media import source

SR = 48000
BLOCK = 5 * SR


def aac_tail(lines):
    """Read the last two packets of a stream-copy framecrc listing, in sample ticks."""
    codec = rate = tb = previous = last = None
    for row in lines:
        if row.startswith(b"#codec_id 0:"):
            codec = row.split()[-1]
        elif row.startswith(b"#sample_rate 0:"):
            rate = row.split()[-1]
        elif row.startswith(b"#tb 0:"):
            tb = row.split()[-1]
        elif row.startswith(b"0,"):
            fields = row.split(b",", 4)
            if len(fields) < 5:
                raise ValueError("Incomplete audio packet")
            previous, last = last, (int(fields[2]), int(fields[3]))
    if codec != b"aac" or not rate or tb != b"1/" + rate or previous is None:
        return None
    pts, duration = last
    # Only a shortened final access unit on a continuous sample clock.
    if (previous[1] == 1024 and previous[0] + previous[1] == pts and
            pts >= 0 and 0 < duration < previous[1]):
        return pts + duration
    return None


@lru_cache(maxsize=16)
def _aac_filter(ff, path, signature):
    # FFmpeg 6 can decode a full AAC frame even if the MP4 packet ends earlier.
    # Copy the compressed stream once per input. The video is never decoded here.
    with path.open("rb") as f:
        if f.read(8)[4:] != b"ftyp":
            return ""
    try:
        with ff.pipe(*source(path), "-map", "0:a:0", "-c:a", "copy", "-f", "framecrc", "-") as (p, _):
            end = aac_tail(p.stdout)
    except ValueError:
        # A minimal FFmpeg build may omit framecrc. Never guess a cutoff.
        return ""
    return f"atrim=end_pts={end}," if end is not None else ""


def source_trim(ff, path):
    path = Path(path).resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"Expected a regular media file: {path}")
    stat = path.stat()
    return _aac_filter(ff, path, (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))


def extract(ff, video, start, end, path):
    ff.run("-abort_on", "empty_output", *source(video), "-map", "0:a:0", "-af",
           f"{source_trim(ff, video)}aresample={SR}:async=1:first_pts=0,"
           f"atrim=start={start}:end={end},asetpts=PTS-STARTPTS",
           "-c:a", "pcm_s16le", path)


class _WavPipe:
    """Only expose forward reads. Windows pipes may report a bogus tell()
    position, so wave must consume optional RIFF chunks without seeking.
    The FFmpeg context owns the underlying buffered stream.
    """
    def __init__(self, stream):
        self.read = stream.read


@contextmanager
def pcm(ff, path, measure):
    # Measure loudness and true peak before 16-bit conversion. For comparison,
    # preserve the audio's position on the video timeline, including leading gaps.
    graph = "[0:a:0]" + source_trim(ff, path)
    if measure is not None:
        graph += ("asplit[stats][a];[stats]silencedetect=n=-60dB:d=0.4,"
                  "ebur128=peak=true:framelog=verbose,anullsink;[a]")
    graph += f"aresample={SR}:async=1:first_pts=0[pcm]"
    with ff.pipe(*source(path), "-filter_complex", graph, "-map", "[pcm]",
                 "-c:a", "pcm_s16le", "-f", "wav", "-") as (p, log):
        try:
            audio = wave.open(_WavPipe(p.stdout), "rb")
        except (EOFError, wave.Error) as exc:
            p.stdout.close()
            ff.finish(p, log)
            raise ValueError(f"Unreadable PCM stream: {exc}") from exc
        with audio:
            yield audio
            while audio.readframes(BLOCK):
                pass
        ff.finish(p, log)
        log.seek(0)
        if measure is not None:
            measure.update(summary(log.read().decode(errors="replace")))


def summary(log):
    def measurement(field):
        match = re.search(rf"^\s*{field}:\s*(-?[\d.]+|-inf)\s", log, re.M)
        if not match:
            raise ValueError(f"Missing ebur128 measurement: {field}")
        return float(match[1]) if match[1] != "-inf" else None

    starts = re.findall(r"silence_start:\s*([\d.eE+-]+)", log)
    ends = re.findall(r"silence_end:\s*([\d.eE+-]+)", log)
    return dict(loudness_lufs=measurement("I"), true_peak_dbtp=measurement("Peak"),
                silence=[(float(a), float(b)) for a, b in zip(starts, ends, strict=True)])


def read_block(audio):
    raw = audio.readframes(BLOCK)
    return np.frombuffer(raw, "<i2").reshape(-1, audio.getnchannels()).astype(np.float32) / 32768


def delay_ms(x, y):
    """Signed lag in a +/-500 ms search. Reject weak or periodic matches."""
    n = min(len(x), len(y))
    if n < SR // 4:
        return None
    a, b = x[:n].mean(axis=1), y[:n].mean(axis=1)
    a -= a.mean()
    b -= b.mean()
    norm = float(np.linalg.norm(a) * np.linalg.norm(b))
    if norm < n * 1e-7:
        return None
    size = 1 << (2 * n - 1).bit_length()
    cc = np.fft.irfft(np.fft.rfft(a, size) * np.fft.rfft(b, size).conj(), size)
    half = min(n // 2, SR // 2)
    scores = np.r_[cc[-half:], cc[:half + 1]] / norm
    peak = int(scores.argmax())
    value = scores[peak]
    scores[max(0, peak - SR // 200):peak + SR // 200 + 1] = 0
    if value < 0.55 or scores.max() >= 0.97 * value:
        return None
    return (peak - half) * 1000 / SR


def inspect(ff, video, reference):
    stats = dict(sample_rate=SR)
    offset = 0
    clusters, delays = [], []
    other = pcm(ff, reference, None) if reference else nullcontext()
    with pcm(ff, video, stats) as audio, other as ref:
        stats["channels"] = audio.getnchannels()
        while len(block := read_block(audio)):
            # One sample at the rail is insufficient evidence of clipping.
            hit = np.flatnonzero(np.abs(block).max(axis=1) >= 0.999) + offset
            if hit.size:
                for part in np.split(hit, np.flatnonzero(np.diff(hit) > SR // 10) + 1):
                    first, last = int(part[0]), int(part[-1])
                    if clusters and first - clusters[-1][1] <= SR // 10:
                        clusters[-1][1] = last
                        clusters[-1][2] += len(part)
                    else:
                        clusters.append([first, last, len(part)])
            if ref:
                delays.append(delay_ms(block, read_block(ref)))
            offset += len(block)
    if not offset:
        raise ValueError("Audio track contains no decodable samples")
    stats["duration_s"] = offset / SR
    stats["clipping"] = [(a / SR, (b + 1) / SR, count) for a, b, count in clusters if count >= 8]
    if reference:
        stats["reference"] = reference.name
        stats["offset_ms"] = None
        good = [d for d in delays if d is not None]
        stats["matched_windows"] = len(good)
        stats["windows"] = len(delays)
        if good and len(good) * 2 >= len(delays) and max(good) - min(good) <= 5:
            stats["offset_ms"] = round(float(np.median(good)), 3)
    return stats
