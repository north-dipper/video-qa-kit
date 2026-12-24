"""Synthetic examples only. All endpoints must come from the first pass."""
import unittest
from types import SimpleNamespace

import numpy as np

from vqa.plan import interval_gaps, sample


def movie(fps, seconds):
    count = fps * seconds
    return SimpleNamespace(count=count, times=np.arange(count) / fps, end=seconds)


def pick(t, budget, spans, policy="balanced", events=()):
    refs = [dict(id=str(i), frames=[a, b], search=[a, b]) for i, (a, b) in enumerate(spans)]
    overview, rows = sample(t, budget, events, [], [], policy, refs)
    return set(overview), {r["frame"] for r in rows}


class IntervalTests(unittest.TestCase):
    def test_five_frame_distance_and_release(self):
        # Endpoints are five apart. Only two interior samples remain after neighbors.
        t = movie(5, 4)
        span = (5, 10)
        events = [(0.31, "contact", "test")]
        overview, got = pick(t, 10, [span], events=events)
        self.assertEqual(got, overview | set(range(4, 12)))
        self.assertEqual(list(interval_gaps(span, got)), [])
        self.assertIn(2, pick(t, 11, [span], events=events)[1])

    def test_short_finishes_before_long_and_event_split(self):
        t = movie(5, 8)
        a, b = (5, 20), (25, 30)
        events = [(0.31, "contact", "test")]
        overview, got = pick(t, 18, [a, b], events=events)
        self.assertEqual(len(overview), 8)
        self.assertTrue(set(range(25, 31)) <= got)
        self.assertFalse({2, 13} & got)
        self.assertEqual(got | {2}, pick(t, 19, [a, b], events=events)[1])
        self.assertEqual(got | {2, 13}, pick(t, 20, [a, b], events=events)[1])

    def test_long_span_leaves_other_events_visible(self):
        events = [(6, "contact", "one"), (6.5, "switch", "two"),
                  (7, "start", "three"), (7.5, "end", "four")]
        o, got = pick(movie(24, 8), 24, [(24, 120)], events=events)
        self.assertEqual(len(got), 24)
        self.assertEqual(len(o), 8)
        self.assertTrue({23, 25, 119, 121} <= got)
        self.assertEqual(sum(25 < x < 119 for x in got - o), 6)
        self.assertEqual({x for x in got - o if x >= 140}, {155, 156, 157, 167, 169, 180})
        self.assertTrue({144, 156, 168, 180} <= got)

    def test_unspent_slots_resume_next_interval_mid_round(self):
        # 6 overview, 7 neighbors, 3 for long spans, 2 around frame 40.
        # The remaining 1 must go to the second span, not restart at the first.
        t = movie(20, 6)
        o, got = pick(t, 19, [(0, 20), (60, 80)], events=[(2, "end", "x")])
        self.assertEqual(got - o, {1, 19, 21, 59, 61, 79, 81, 5, 10, 65, 70, 39, 41})

    def test_unspent_slots_skip_overlaps_filled_by_events(self):
        t = movie(24, 4)
        # The midpoint already covers the event. Unused slot goes to the last probe.
        o, got = pick(t, 13, [(24, 48)], events=[(1.5, "switch", "x")])
        self.assertEqual(got - o, {23, 25, 47, 49, 30, 35, 36, 37, 42})
        # A new event fills the left gap. Recompute and split the right one.
        o, got = pick(t, 15, [(24, 48)], events=[(33/24, "switch", "x")])
        self.assertEqual(got - o, {23, 25, 47, 49, 30, 32, 33, 34, 36, 39, 42})

    def test_findings_and_cuts_share_the_reserved_slots(self):
        t = movie(24, 4)
        refs = [dict(id="x", frames=[24, 48], search=[24, 48])]
        items = [dict(type="test", frames=[60])]
        o, rows = sample(t, 12, [], items, [dict(frame=84)], suspects=refs)
        self.assertEqual({r["frame"] for r in rows} - set(o), {23, 25, 47, 49, 30, 36, 60, 84})

    def test_interleaved_duplicate_intervals(self):
        t = movie(20, 6)
        a, b = (0, 20), (60, 80)
        for budget in range(13, 46):
            o, chosen = pick(t, budget, [a, a, b])
            self.assertEqual((o, chosen), pick(t, budget, [a, b]))
            i, j = (sum(x < n < y for n in chosen) for x, y in [a, b])
            self.assertIn(i-j, [0, 1])
            self.assertEqual(len(chosen), budget)

    def test_nested_intervals_and_disjoint_runs(self):
        t = movie(8, 6)
        o, chosen = pick(t, 32, [(0, 24), (8, 16)])
        self.assertTrue(set(range(25)) <= chosen)
        self.assertFalse(list(interval_gaps((0, 24), chosen)))
        self.assertEqual(list(interval_gaps((3, 12), {12, 8, 7, 3, 1, 22})),
                         [[4, 6], [9, 11]])

    def test_legacy_probes_and_no_search_keep_old_behavior(self):
        t = movie(24, 4)
        events = [(0.31, "contact", "test")]
        _, old = pick(t, 11, [(24, 48)], "legacy", events)
        _, new = pick(t, 11, [(24, 48)], events=events)
        self.assertTrue({30, 36, 42} <= old)
        self.assertNotIn(8, old)
        self.assertTrue({8, 36} <= new)
        self.assertFalse({30, 42} & new)
        _, rows = sample(t, 15, [(0.31, "contact", "test")], [], [],
                         suspects=[dict(id="x", frames=[24, 48])])
        self.assertIn(8, [r["frame"] for r in rows])

    def test_no_interior_and_end_of_file(self):
        t = movie(1, 5)
        o, got = pick(t, 20, [(3, 4)])
        self.assertTrue({3, 4} <= o)
        self.assertEqual(got, set(range(5)))
        self.assertEqual(list(interval_gaps((3, 4), got)), [])
