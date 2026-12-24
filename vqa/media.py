"""Shared decoder. Keep presentation timestamps upstream of any fps conversion."""
from contextlib import contextmanager
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryFile

import numpy as np


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def fingerprint(path):
    # Different cuts often share a basename. Don't expose local directory names.
    digest = sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def source(path):
    path = Path(path).resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"Expected a regular media file: {path}")
    return ["-protocol_whitelist", "file,pipe", "-threads", "3", "-i", str(path)]


class FFmpeg:
    def __init__(self, binary):
        self.cmd = [binary, "-hide_banner", "-nostdin", "-nostats", "-xerror", "-n",
                    "-filter_threads", "2", "-filter_complex_threads", "2"]

    @contextmanager
    def pipe(self, *args):
        # showinfo logs can fill a pipe before the first decoded frame arrives.
        with TemporaryFile() as log, subprocess.Popen(
            self.cmd + list(map(str, args)), stdout=subprocess.PIPE, stderr=log
        ) as proc:
            try:
                yield proc, log
                self.finish(proc, log)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

    @staticmethod
    def finish(proc, log):
        if proc.wait():
            log.seek(max(0, log.seek(0, 2) - 2000))
            raise ValueError("ffmpeg failed: " + log.read().decode(errors="replace").strip())

    def run(self, *args):
        with self.pipe(*args) as (proc, _):
            while proc.stdout.read(65536):
                pass


@dataclass
class Timeline:
    times: np.ndarray
    end: float
    width: int
    height: int
    rate: Fraction
    tick: float
    has_audio: bool

    @property
    def count(self):
        return len(self.times)

    def stop(self, index):
        return float(self.times[index + 1]) if index + 1 < self.count else self.end

    def window(self, start, end):
        return np.flatnonzero((self.times >= start - 1e-9) & (self.times < end - 1e-9))

    def overlapping(self, start, end):
        """Audio may start between two frame timestamps, inside the first frame."""
        return np.flatnonzero((self.times < end) & (np.r_[self.times[1:], self.end] > start)).tolist()

    def info(self):
        return dict(frame_count=self.count, width=self.width, height=self.height,
                    start_s=round(float(self.times[0]), 9), end_s=round(self.end, 9), nominal_fps=str(self.rate),
                    has_audio=self.has_audio)


def read_timeline(log):
    """Parse integer PTS rather than rounded pts_time (not precise on long clips)."""
    log.seek(0)
    pts = []
    tick = rate = size = None
    has_audio = False
    for line in log:
        if b"showinfo" not in line:
            if b"Stream #" in line and b"Audio:" in line:
                has_audio = True
            continue
        if b"config in time_base" in line:
            m = re.search(rb"time_base:\s*(\d+/\d+), frame_rate:\s*(\d+/\d+)", line)
            if not m:
                raise ValueError("Cannot read video time base")
            tick = Fraction(m[1].decode())
            if not m[2].endswith(b"/0"):
                rate = Fraction(m[2].decode())
        if b"pts_time:" not in line:
            continue
        m = re.search(rb"\bn:\s*(\d+)\s+pts:\s*(-?\d+).*?\bs:(\d+)x(\d+)", line)
        if not tick or not m or int(m[1]) != len(pts):
            raise ValueError("Missing timestamps or a stream change during decoding")
        shape = int(m[3]), int(m[4])
        if size and shape != size:
            raise ValueError("Video changes resolution; inspect each part separately")
        size = shape
        pts.append(int(m[2]))
        duration = re.search(rb"\bduration:\s*(\d+)", line)
    if not pts:
        raise ValueError("No decodable video frames")
    times = np.asarray(pts, dtype=np.float64) * float(tick)
    if not rate:
        deltas = np.diff(times)
        if not np.any(deltas > 0):
            raise ValueError("Cannot determine the source frame rate")
        rate = Fraction(1 / float(np.median(deltas[deltas > 0]))).limit_denominator(100000)
    last_duration = int(duration[1]) * tick if duration else 0
    end = float(times[-1] + (last_duration or 1 / rate))
    # A 24 fps Matroska stream may end at 0.958 + 0.041 = 0.999 s.
    # Correct container rounding only if the entire timeline fits the cadence.
    grid = times[0] + np.arange(len(times) + 1) / float(rate)
    if np.allclose(np.r_[times, end], grid, rtol=0, atol=float(tick) * 1.1):
        end = float(grid[-1])
    return Timeline(times, end, *size, rate, float(tick), has_audio)


def decode(ff, video, inspect=None, until=None):
    """A single pass for both timestamps and optional streaming pixel analysis."""
    vf = "showinfo=checksum=0"
    if inspect is None:
        output = ["-f", "null", "-"]
    else:
        vf += ",scale=160:90:flags=area,format=gray"
        output = ["-f", "rawvideo", "-"]
    limit = ["-t", until] if until is not None else []
    with ff.pipe(*limit, *source(video), "-map", "0:V:0", "-vf", vf,
                 "-fps_mode", "passthrough", *output) as (proc, log):
        stream = proc.stdout
        if inspect is not None:
            while data := stream.read(160 * 90):
                if len(data) != 160 * 90:
                    raise ValueError("Incomplete decoded frame")
                inspect(np.frombuffer(data, dtype=np.uint8))
        else:
            stream.read()
        ff.finish(proc, log)
        return read_timeline(log)
