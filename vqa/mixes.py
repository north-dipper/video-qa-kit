"""Lossless, sample-accurate comparison of two explicit, aligned final mixes."""
from contextlib import contextmanager
import re

import numpy as np

from .media import fingerprint, source


def inspect(ff, path):
    # Read the actual first audio stream, not the extension or an assumed CD rate.
    with ff.pipe(*source(path), "-map", "0:a:0", "-af", "ashowinfo", "-frames:a", 1,
                 "-f", "null", "-") as (proc, log):
        proc.stdout.read()
        ff.finish(proc, log)
        log.seek(0)
        text = log.read().decode(errors="replace")
    codec = re.search(r"^\s*Stream #0:.*?Audio: (\w+)", text, re.M)
    fmt = re.search(r"Parsed_ashowinfo.*?\bchannels:(\d+)\s+chlayout:(.*?)\s+rate:(\d+)", text)
    if not codec or not fmt or not re.fullmatch(r"pcm_[suif]\d+(?:le|be)?|flac|alac", codec[1]):
        raise ValueError("--mixes requires lossless linear PCM, FLAC or ALAC inputs")
    return dict(file=path.name, sha256=fingerprint(path), codec=codec[1],
                channels=int(fmt[1]), layout=fmt[2], sample_rate=int(fmt[3]))


@contextmanager
def samples(ff, path, channels, rate):
    # No resampling, channel remapping or 16-bit quantisation. Float64 exactly
    # represents normalized integer PCM through 32 bits, including 24-bit WAV.
    with ff.pipe(*source(path), "-map", "0:a:0", "-c:a", "pcm_f64le",
                 "-f", "f64le", "-") as (proc, _):
        def read():
            raw = proc.stdout.read(rate * channels * 8)
            x = np.frombuffer(raw, "<f8").reshape(-1, channels)
            if not np.isfinite(x).all():
                raise ValueError("Non-finite audio samples in mix")
            return x
        yield read


def compare(ff, old, new):
    left, right = inspect(ff, old), inspect(ff, new)
    if any(left[k] != right[k] for k in ("sample_rate", "channels", "layout")):
        raise ValueError("--mixes requires matching sample rates and channel layouts")
    rate, channels = left["sample_rate"], left["channels"]
    counts = [0, 0]
    spans = []
    with samples(ff, old, channels, rate) as first, samples(ff, new, channels, rate) as second:
        while True:
            a, b = first(), second()
            if not len(a) and not len(b):
                break
            n = min(len(a), len(b))
            pos = min(counts)
            counts[0] += len(a)
            counts[1] += len(b)
            hit = np.flatnonzero(np.any(a[:n] != b[:n], axis=1)) + pos
            if not hit.size:
                continue
            # Coalesce nearby runs for listening. Exact count excludes equal samples.
            for group in np.split(hit, np.flatnonzero(np.diff(hit) > rate // 10) + 1):
                start, end = int(group[0]), int(group[-1]) + 1
                if spans and start - spans[-1][1] < rate // 10:
                    spans[-1][1] = end
                    spans[-1][2] += len(group)
                else:
                    spans.append([start, end, len(group)])
    if min(counts) == 0:
        raise ValueError("Empty mix")
    return dict(old=left, new=right, sample_rate=rate, samples=counts,
                state="changed" if spans or counts[0] != counts[1] else "unchanged",
                changes=[dict(segment=[a/rate, b/rate], sample_range=[a, b], changed_samples=n)
                         for a, b, n in spans])
