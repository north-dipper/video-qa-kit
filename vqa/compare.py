"""Local picture and soundtrack differences on a shared playback timeline."""
from contextlib import contextmanager
from dataclasses import dataclass
import math

import numpy as np

from . import audio
from .media import source
from .probe import runs

WIDTH, HEIGHT = 320, 180
BLOCK = 8
BLOCK_THRESHOLD = 8.0
TRANSIENT_RISE_DB = 15.0


def nearest(times, stamps):
    right = np.minimum(len(times) - 1, np.searchsorted(times, stamps))
    left = np.maximum(0, right - 1)
    return np.where(stamps - times[left] <= times[right] - stamps, left, right)


def align(old, new):
    """Keep short-lived changes from either version, without warping the edit."""
    if any(np.any(np.diff(t.times) <= 0) for t in (old, new)):
        raise ValueError("Non-increasing timestamps; run probe before comparing")
    start, end = max(old.times[0], new.times[0]), min(old.end, new.end)
    if start >= end:
        raise ValueError("No overlapping presentation times")
    times = np.union1d(old.times, new.times)
    times = times[(times >= start) & (times < end)]
    a, b = nearest(old.times, times), nearest(new.times, times)
    keep = np.r_[True, (np.diff(a) != 0) | (np.diff(b) != 0)]
    return times[keep], a[keep], b[keep]


@contextmanager
def pictures(ff, video):
    """Read selected positions in order with only the current image in memory."""
    vf = f"scale={WIDTH}:{HEIGHT}:flags=area,format=rgb24"
    with ff.pipe(*source(video), "-map", "0:V:0", "-vf", vf,
                 "-fps_mode", "passthrough", "-f", "rawvideo", "-") as (p, _):
        n, current = -1, None

        def get(index):
            nonlocal n, current
            while n < index:
                raw = p.stdout.read(WIDTH * HEIGHT * 3)
                if len(raw) != WIDTH * HEIGHT * 3:
                    raise ValueError("Video ended before the indexed presentation time")
                current = np.frombuffer(raw, dtype=np.uint8).reshape(HEIGHT, WIDTH, 3)
                n += 1
            return current
        yield get
        while p.stdout.read(65536):
            pass


def measure(a, b):
    # Mean absolute channel difference, including changes of colour at equal luma.
    delta = np.abs(np.subtract(a, b, dtype=np.int16))
    totals = delta.reshape(HEIGHT, WIDTH // BLOCK, BLOCK * 3).sum(axis=2, dtype=np.int32)
    blocks = np.add.reduceat(totals, np.arange(0, HEIGHT, BLOCK), axis=0) / (BLOCK * BLOCK * 3)
    if HEIGHT % BLOCK:
        blocks[-1] *= BLOCK / (HEIGHT % BLOCK)
    y, x = np.unravel_index(blocks.argmax(), blocks.shape)
    return float(blocks[y, x]), int(x * BLOCK), int(y * BLOCK)


def differences(ff, args, old, new):
    times, a, b = align(old, new)
    scores = np.empty(len(times))
    locations = []
    with pictures(ff, args.video) as first, pictures(ff, args.new) as second:
        for i, (j, k) in enumerate(zip(a, b)):
            scores[i], x, y = measure(first(j), second(k))
            locations.append((x, y))
    return Comparison(times, a, b, scores, locations, min(old.end, new.end))


@dataclass
class Comparison:
    times: np.ndarray
    old: np.ndarray
    new: np.ndarray
    scores: np.ndarray
    locations: list
    end: float

    def window(self, start, end):
        # Include the image already on screen at start.
        lo = max(0, int(self.times.searchsorted(start + 1e-7, side="right")) - 1)
        hi = int(self.times.searchsorted(end - 1e-7))
        if start >= self.end or end <= self.times[0]:
            return None
        return lo, max(lo, hi - 1)

    def peak(self, lo, hi):
        return int(lo + self.scores[lo:hi + 1].argmax())

    def spans(self, cuts=()):
        changed = self.scores >= BLOCK_THRESHOLD
        segments = []
        for lo, hi in runs(changed):
            if segments and self.times[lo] - self.times[segments[-1][1]+1] <= 0.125:
                segments[-1][1] = hi
            else:
                segments.append([lo, hi])
        # Adjacent changed shots may have completely different subjects.
        breaks = sorted({int(self.times.searchsorted(c - 1e-7)) for c in cuts})
        for lo, hi in segments:
            for split in breaks:
                if split > hi:
                    break
                if lo < split <= hi:
                    yield lo, split - 1
                    lo = split
            yield lo, hi

    def point(self, i):
        x, y = self.locations[i]
        return dict(old_frame=int(self.old[i]), new_frame=int(self.new[i]),
                    block_delta=round(float(self.scores[i]), 3),
                    block=[x, y, BLOCK, min(BLOCK, HEIGHT - y)])


class SegmentLevels:
    """Measure the same playback interval on each cut before shift correction."""
    def __init__(self, findings):
        self.pending = []
        self.position = 0
        for row in findings:
            if row["type"] not in ("silence", "clipping") or "intervals" in row:
                continue
            start, end = (round(s * audio.SR) for s in row["segment"])
            if 0 <= start < end:
                self.pending.append((start, end, row, np.zeros((2, 3), dtype=np.float64)))
        self.pending.sort(key=lambda entry: entry[0], reverse=True)
        self.active = []

    def add(self, x, y):
        n = min(len(x), len(y))
        if not n:
            return
        stop = self.position + n
        while self.pending and self.pending[-1][0] < stop:
            self.active.append(self.pending.pop())
        for start, end, row, stats in self.active:
            a, b = max(0, start-self.position), min(n, end-self.position)
            for totals, block in zip(stats, (x, y)):
                samples = np.abs(block[a:b])
                totals[0] += np.sum(samples**2, dtype=np.float64)
                totals[1] = max(totals[1], samples.max())
                totals[2] += np.count_nonzero(samples.max(axis=1) >= .999)
            if end <= stop:
                count, channels = end-start, x.shape[1]
                levels = dict(sample_rate=audio.SR, channels=channels, samples_per_channel=count,
                              time_base="playback", segment=[start/audio.SR, end/audio.SR])
                for key, (energy, peak, hits) in zip(("old", "new"), stats):
                    levels[key] = dict(
                        rms_dbfs=round(10*math.log10(energy/(count*channels)), 2) if energy else None,
                        peak_dbfs=round(20*math.log10(peak), 2) if peak else None,
                        all_zero=not bool(peak), near_full_scale_samples=int(hits))
                row["levels"] = levels
        self.active = [entry for entry in self.active if entry[1] > stop]
        self.position = stop


def estimate_shift(ff, old, new, findings=()):
    """Only compensate a whole-track shift when independent windows agree."""
    offsets = []
    windows = 0
    meter = SegmentLevels(findings)
    with audio.pcm(ff, old, None) as a, audio.pcm(ff, new, None) as b:
        if a.getnchannels() != b.getnchannels():
            return None, 0, 0
        while True:
            x, y = audio.read_block(a), audio.read_block(b)
            if meter.pending or meter.active:
                meter.add(x, y)
            if min(len(x), len(y)) < audio.SR // 4:
                break
            windows += 1
            lag = audio.delay_ms(y, x)  # positive means the new audio is later
            if lag is not None:
                offsets.append(round(lag * audio.SR / 1000))
    # A moving offset can indicate an edit or clock drift. A mean offset
    # would create artificial differences throughout the entire track.
    lag = None
    if offsets and len(offsets) * 2 > windows and max(offsets) - min(offsets) <= 1:
        lag = round(float(np.median(offsets)))
    return lag, len(offsets), windows


def residual_peak(p, q, taper, energy):
    """Return the dominant 10 Hz bin and whether it carries a fifth of the power."""
    if len(p) != len(taper):
        return 0, False
    # Subtract first. Comparing magnitudes alone can cancel an added tone
    # depending on its phase relative to the existing soundtrack.
    spectrum = np.fft.rfft((p - q) * taper, axis=0)
    # The tapered sinusoid's peak amplitude is twice its FFT magnitude
    # divided by the window sum. Divide squared amplitude by two for RMS².
    power = np.mean(np.abs(spectrum[1:-1])**2, axis=1)
    peak = int(power.argmax())
    return peak + 1, 2 * power[peak] >= 0.2 * energy * taper.sum()**2


def local_review_gates(ratio, reference):
    """Return sustained gates and rises over the local median for short sounds."""
    # Include small residuals on audible music even below the reporting
    # cutoff. Omit silence and likely edits rather than counting them as quiet.
    background = np.where(reference, np.maximum(ratio, -36.0), np.nan)
    fallback = np.percentile(background[reference], 75)
    floors = np.full(len(ratio), fallback)
    rise = np.zeros(len(ratio))
    for i in range(len(ratio)):
        before = background[max(0, i-50):max(0, i-10)]
        after = background[i+11:i+51]
        near = np.concatenate((before, after))
        near = near[np.isfinite(near)]
        # A global fallback can guide a sustained review but cannot
        # establish that a single window stands out from its neighbours.
        if len(near) >= 5:
            median, floors[i] = np.percentile(near, [50, 75])
            rise[i] = ratio[i] - median
    return np.round(np.clip(floors + 6, -30, -6), 1), rise


def classify_windows(db, ratio, gain, tones):
    """Adapt only to widespread, diffuse differences of similar-level tracks."""
    eligible = (db >= -50) & (ratio >= -30)
    audible = db - ratio >= -50
    # Don't treat silence, a track replacement, a gain edit or a sustained
    # tonal layer as evidence for raising the recording's noise floor.
    reference = audible & (ratio < -6) & (gain < 1) & ~tones
    diffuse = reference & eligible
    count = int(np.count_nonzero(diffuse))
    fraction = count / max(1, int(np.count_nonzero(audible)))
    # A single localized edit can cover a fifth of a short video. Require
    # diffuse differences across at least three quarters of the timeline.
    noisy = (count >= 5 and fraction >= 0.20 and
             sum(float(part.mean()) >= 0.10 for part in np.array_split(diffuse[audible], 4)) >= 3)
    if noisy:
        gate, rise = local_review_gates(ratio, reference)
    else:
        gate, rise = np.full(len(db), -30.0), np.zeros(len(db))
    rise[(db < -40) | (rise < TRANSIENT_RISE_DB)] = 0
    strong_gate = -6.0 if noisy else -16.0
    strong = (db >= -40) & ((ratio >= strong_gate) | (gain >= 1))
    # On a noisy pair the usual -36 dB tail can connect an isolated
    # transient to many seconds of unrelated recompression residue.
    grow = strong | ((db >= -50) & (ratio >= (gate if noisy else -36)))
    # A real level difference can be too quiet for a strong event. Keep
    # it eligible for review even in a particularly noisy passage.
    above = (ratio >= gate) | (gain >= 1)
    tonal = eligible & tones & ~above
    weak = eligible & (above | tones)
    strictest = float(gate.max())
    limits = dict(high_residual=noisy, diffuse_fraction=round(fraction, 4),
                  review_relative_db=strictest, review_relative_db_range=[float(gate.min()), strictest],
                  strong_relative_db=strong_gate,
                  review_rms_dbfs=-50, strong_rms_dbfs=-40, min_review_s=0.5)
    if noisy:
        limits["transient_min_rise_db"] = TRANSIENT_RISE_DB
    return strong, grow, weak, tonal, rise, limits


def change_spans(strong, grow, db, ratio):
    """Separate abrupt, quieter residuals from the edges of a strong change."""
    level, relative = np.diff(db), np.diff(ratio)
    # Require the same abrupt transition on both scales. Preserve gradual
    # decays and adjacent strong edits. Weak spans remain available for review.
    rising = (level >= TRANSIENT_RISE_DB) & (relative >= TRANSIENT_RISE_DB) & ~strong[:-1]
    falling = (level <= -TRANSIENT_RISE_DB) & (relative <= -TRANSIENT_RISE_DB) & ~strong[1:]
    split = rising | falling
    for lo, hi in runs(grow):
        start = lo
        for end in (np.flatnonzero(split[lo:hi]) + lo).tolist() + [hi]:
            if strong[start:end+1].any():
                yield start, end
            start = end + 1


def sound(ff, old, new, *, findings=()):
    """Compare 100 ms windows in the overlap after correcting for a constant delay."""
    offset, matched, windows = estimate_shift(ff, old, new, findings)
    lag = offset or 0
    skip = [max(0, -lag), max(0, lag)]
    noise, relative, gains, peaks, tones = [], [], [], [], []
    exact = True
    lengths = skip.copy()
    step = audio.SR // 10
    taper = np.hanning(step)[:, None]
    with audio.pcm(ff, old, None) as a, audio.pcm(ff, new, None) as b:
        if a.getnchannels() != b.getnchannels():
            return dict(state="channel_change", changes=[])
        a.readframes(skip[0])
        b.readframes(skip[1])
        while True:
            x, y = audio.read_block(a), audio.read_block(b)
            lengths[0] += len(x)
            lengths[1] += len(y)
            n = min(len(x), len(y))
            if not n:
                if not max(len(x), len(y)):
                    break
                continue
            exact &= np.array_equal(x[:n], y[:n])
            for i in range(0, n, step):
                p, q = x[i:min(n, i + step)], y[i:min(n, i + step)]
                energy = float(np.mean((p-q)**2))
                before = max(float(np.mean(p**2)), 1e-16)
                after = max(float(np.mean(q**2)), 1e-16)
                db = 10 * math.log10(max(energy, 1e-16))
                noise.append(db)
                relative.append(db - 10 * math.log10(max(before, after)))
                gains.append(abs(10 * math.log10(before / after)))
                peak, tonal = 0, False
                if db >= -50 and relative[-1] >= -30:
                    peak, tonal = residual_peak(p, q, taper, energy)
                peaks.append(peak)
                tones.append(tonal)

    # Significant relative energy starts an event. Retain its quieter decay,
    # but ignore isolated low-level codec differences on a loud soundtrack.
    db = np.asarray(noise)
    ratio = np.asarray(relative)
    changes, candidates = [], []
    shared = min(n - s for n, s in zip(lengths, skip))
    if shared <= 0:
        raise ValueError("No comparable samples in the two audio tracks")

    def event(lo, hi):
        first = lo * step
        last = min((hi+1) * step, shared)

        def segment(start):
            return [(first + start) / audio.SR, (last + start) / audio.SR]

        return dict(segment=segment(skip[0]), new_segment=segment(skip[1]),
                    peak_rms_dbfs=round(float(db[lo:hi+1].max()), 2),
                    peak_relative_db=round(float(ratio[lo:hi+1].max()), 2))

    # A sustained tone can dip in relative power under brighter music.
    # Extend it only while the same bin dominates every eligible window.
    peaks = np.asarray(peaks)
    tones = np.asarray(tones, dtype=bool)
    for lo, hi in runs((peaks[:-1] != 0) & (peaks[:-1] == peaks[1:])):
        span = tones[lo:hi+2]
        if len(span) >= 5 and span.any():
            span[:] = True
    # Two simultaneous notes can swap dominance for one window. Require
    # tonal support at the same frequency on both sides and no actual gap.
    tones[1:-1] |= (peaks[1:-1] != 0) & (peaks[:-2] == peaks[2:]) & tones[:-2] & tones[2:]
    strong, grow, weak, tonal, rise, limits = classify_windows(db, ratio, np.asarray(gains), tones)
    if shared % step:
        rise[-1] = 0  # A truncated last window is not a full 100 ms measurement.
    for lo, hi in change_spans(strong, grow, db, ratio):
        changes.append(event(lo, hi))
        weak[lo:hi+1] = False
        rise[lo:hi+1] = 0
    for lo, hi in runs(weak):
        if min((hi+1)*step, shared) - lo*step >= audio.SR // 2:
            item = event(lo, hi)
            item["tonal"] = bool(tonal[lo:hi+1].any())
            candidates.append(item)
            rise[lo:hi+1] = 0
    # Do not reissue existing evidence or stretch a brief spike into its tail.
    for lo, hi in runs(rise > 0):
        item = event(lo, hi)
        item["tonal"] = False
        item["transient_rise_db"] = round(float(rise[lo:hi+1].max()), 1)
        candidates.append(item)
    candidates.sort(key=lambda item: item["segment"][0])
    length_change = abs(lengths[0] - lengths[1]) > audio.SR * 0.025
    if changes or length_change:
        state = "changed"
    elif lag:
        state = "shifted"
    elif candidates:
        state = "review"
    elif exact and lengths[0] == lengths[1]:
        state = "unchanged"
    else:
        state = "below_threshold"
    return dict(state=state, changes=changes, candidates=candidates, limits=limits,
                offset_ms=round(offset * 1000 / audio.SR, 3) if offset is not None else None,
                matched_windows=matched, windows=windows, overlap_s=shared / audio.SR,
                duration_s=[n/audio.SR for n in lengths], length_change=length_change)
