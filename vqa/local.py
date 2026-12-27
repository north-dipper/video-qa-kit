"""Suggest a few changes concentrated in one region, without judging their meaning."""
import numpy as np


def blocks(delta):
    return delta.reshape(18, 5, 32, 5).mean(axis=(1, 3))


def region(grid):
    # A 2x2 neighborhood avoids reacting to a single small edge in motion.
    return (grid[1:, 1:] + grid[1:, :-1] + grid[:-1, 1:] + grid[:-1, :-1]) / 4


class Changes:
    """A rolling three-image window of 160 x 90 luminance thumbnails."""
    def __init__(self):
        self.older = self.previous = self.prior = self.center = None
        self.hits = []
        self.caption_masks = {}
        self.n = 0

    def add(self, gray):
        if self.previous is not None:
            delta = blocks(np.abs(gray - self.previous))
            if self.center is not None and self.center.max() >= 32:
                self.measure(delta, gray)
            self.prior, self.center = self.center, delta
        self.older, self.previous = self.previous, gray
        self.n += 1

    def measure(self, following, gray):
        # Prefer localized changes over cuts, motion across the frame and fades.
        if self.center.mean() >= 16 or (self.center > 16).mean() >= .20:
            return
        # A transient returns to its starting state after one presentation.
        blink = np.minimum(self.center, following) - blocks(np.abs(gray - self.older))
        signal = region(blink)
        kind = "transient"
        if self.prior is not None:
            # A step persists, but the same region is quieter on both sides.
            neighbors = np.maximum(self.prior, following)
            step = region(self.center - neighbors)
            if step.max() >= signal.max():
                signal, kind = step, "step"
        y, x = np.unravel_index(signal.argmax(), signal.shape)
        score = float(signal[y, x])
        cx, cy = x+1, y+1
        if self.prior is not None:
            # A tiny object can occupy a single tile. Require a quiet surround
            # on both sides so a moving edge cannot win on its own amplitude.
            padded = np.pad(neighbors, 1)
            windows = np.lib.stride_tricks.sliding_window_view(padded, (3, 3))
            localized = self.center - 2 * windows.max(axis=(-2, -1))
            row, col = np.unravel_index(localized.argmax(), self.center.shape)
            small = float(localized[row, col])
            if small > score:
                score, kind, cx, cy = small, "step", col+.5, row+.5
        if score < 32:
            return
        self.hits.append((score, self.n-1, float(cx), float(cy), kind))
        if kind == "step" and cy >= 13:
            # Only consider narrow, centered strokes in the lower band. Do
            # not suppress a concurrent strong step elsewhere in the shot.
            change = (self.previous - self.older).reshape(90, 160)
            stripe = change[65:]
            mask = np.abs(stripe) > 35
            rows, cols = np.nonzero(mask)
            if (len(np.unique(cols)) >= 16 and 2 <= np.ptp(rows) <= 12
                    and abs(np.median(cols) - 80) <= 16 and np.max(self.center[:13]) < 32
                    and np.count_nonzero(mask) < .9*(np.ptp(rows)+1)*(np.ptp(cols)+1)):
                self.caption_masks[self.n-1] = np.packbits([stripe > 35, stripe < -35], axis=1)

    def caption_steps(self, t, cues):
        """Require both SRT edges and opposite, spatially matching contrast changes."""
        omitted = {}
        for i, row in enumerate(cues, 1):
            a,b = (int(t.times.searchsorted(row[k]-1e-9)) for k in ("start","end"))
            if a not in self.caption_masks or b not in self.caption_masks or a >= b:
                continue
            first, last = self.caption_masks[a], self.caption_masks[b][::-1]
            same = np.unpackbits(first & last).sum()
            total = np.unpackbits(first | last).sum()
            if total and same / total >= .60:
                for n in (a,b):
                    omitted[n] = dict(frame=n, cue=i, time=round(float(t.times[n]), 7),
                                      mask_overlap=round(float(same/total), 3))
        return omitted

    def select(self, t, limit=2, *, exclude=()):
        result = []
        for score, n, x, y, kind in sorted(self.hits, key=lambda hit: -hit[0]):
            if n in exclude:
                continue
            if any(abs(t.times[n]-t.times[r["frame"]]) < .5 for r in result):
                continue
            w, h = max(1, round(t.width*.4)), max(1, round(t.height*.4))
            left = min(t.width-w, max(0, round(x*t.width/32 - w/2)))
            top = min(t.height-h, max(0, round(y*t.height/18 - h/2)))
            result.append(dict(id=f"spot:{len(result)+1}", kind=kind, frame=n, frames=[n-1, n, n+1],
                               time=round(float(t.times[n]), 9), crop=[left, top, w, h],
                               contrast=round(score, 2)))
            if len(result) == limit:
                break
        return result


def prioritize(signals, chosen, limit, add):
    """Charge only new frames, keep at least half the remaining slots for regular cues."""
    allowance = (limit-len(chosen)) // 2
    for signal in signals:
        cost = sum(n not in chosen for n in signal["frames"])
        if cost <= allowance:
            for n in signal["frames"]:
                add(n, f"局部突变候选 {signal['id']}")
            allowance -= cost
