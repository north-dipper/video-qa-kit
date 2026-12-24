"""Synthetic timing only. Do not tune the allocator on labelled film frames."""
from types import SimpleNamespace
import unittest

import numpy as np

from vqa.plan import sample


KINDS = ("switch", "contact", "start", "end")


def timeline(seconds=72):
    return SimpleNamespace(times=np.arange(seconds * 24) / 24, end=seconds, count=seconds * 24)


def counts(events, frames):
    chosen = {f["frame"] for f in frames}
    return {kind: sum(all(round(s * 24) + d in chosen for d in (-1, 0, 1))
                      for s, k, _ in events if k == kind) for kind in KINDS}


class AllocationTests(unittest.TestCase):
    def test_four_rotations_and_previous_policy(self):
        t = timeline()
        for shift in range(4):
            events = [(i + .5, KINDS[(i + shift) % 4], "test") for i in range(72)]
            overview, frames = sample(t, 144, events, [], [])
            previous, old = sample(t, 144, events, [], [], allocation="legacy")
            self.assertEqual(previous, overview)
            self.assertEqual(overview, list(range(0, 1728, 24)))
            self.assertEqual(list(counts(events, old).values()), [12, 12, 0, 0])
            self.assertEqual(list(counts(events, frames).values()), [6, 6, 6, 6])
            self.assertEqual((overview, frames), sample(t, 144, events[::-1], [], []))

    def test_sparse_kinds_release_windows_to_busy_kinds(self):
        events = [(i + .5, "end" if i == 70 else "contact", "trial") for i in range(72)]
        _, frames = sample(timeline(), 144, events, [], [])
        self.assertEqual(list(counts(events, frames).values()), [0, 23, 0, 1])

    def test_issues_and_cuts_share_the_round(self):
        events = [(i + .5, KINDS[i % 4], "test") for i in range(48)]
        items = [dict(type="black_frames", frames=[i*24+12]) for i in range(48, 60)]
        cuts = [dict(frame=i*24+12) for i in range(60, 72)]
        _, frames = sample(timeline(), 144, events, items, cuts)
        self.assertEqual(list(counts(events, frames).values()), [4, 4, 4, 4])
        ns = {f["frame"] for f in frames}
        for start in (48, 60):
            self.assertEqual(sum(i*24+12 in ns for i in range(start, start+12)), 4)

    def test_tiny_budget_keeps_centers_before_context(self):
        events = [(i + .5, kind, "test") for i, kind in enumerate(KINDS)]
        overview, frames = sample(timeline(4), 8, events, [], [])
        self.assertEqual({f["frame"] for f in frames} - set(overview), {12, 36, 60, 84})

    def test_repeated_timestamps_and_edges(self):
        t = timeline(4)
        events = [(0, "start", "first"), (4, "end", "last"),
                  (1.5, "switch", "one"), (1.5, "contact", "two")]
        for budget in (1, 2, 9, 12, 144):
            overview, frames = sample(t, budget, events, [], [])
            self.assertEqual((overview, frames), sample(t, budget, events[::-1] * 2, [], []))
            ns = [f["frame"] for f in frames]
            self.assertEqual(ns, sorted(set(ns)))
            self.assertEqual(len(ns), min(budget, t.count))
            self.assertTrue(all(0 <= n < t.count for n in ns))
            if budget >= 12:
                reasons = " ".join(next(f["reasons"] for f in frames if f["frame"] == 36))
                self.assertIn("one", reasons)
                self.assertIn("two", reasons)
                self.assertTrue({0, 1, 35, 36, 37, 94, 95} <= set(ns))
