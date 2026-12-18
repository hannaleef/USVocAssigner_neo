from types import SimpleNamespace
import unittest

import numpy as np

from audio.data_load import USVEvent
from voc_assign.ratio_corr import match_validation_events


def match(intervals, truth):
    results = [SimpleNamespace(event=USVEvent(*event)) for event in intervals]
    return set(match_validation_events(results, np.asarray(truth, dtype=float)))


class ValidationMatchingTests(unittest.TestCase):
    def test_tolerance_applies_separately_to_both_boundaries(self):
        events = [(32.3732, 32.387)]
        self.assertEqual(match(events, [(32.3812, 32.387)]), set())
        self.assertEqual(match(events, [(32.3732, 32.395)]), set())
        self.assertEqual(match(events, [(32.3782, 32.392)]), {(0, 0)})

    def test_close_calls_use_distinct_rows_even_when_both_prefer_the_same_row(self):
        events = [(1.001, 1.021), (1.005, 1.025)]
        truth = [(1.002, 1.022), (0.997, 1.017)]
        self.assertEqual(match(events, truth), {(0, 1), (1, 0)})
        self.assertEqual(match(events[::-1], truth), {(0, 0), (1, 1)})

    def test_exact_match_beats_nearby_duplicate_and_truth_is_used_once(self):
        events = [(1, 1.02), (1.001, 1.021)]
        self.assertEqual(match(events, [(1.001, 1.021)]), {(1, 0)})
        self.assertEqual(match(events, []), set())
