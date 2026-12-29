"""Offline tests using synthetic quota readings."""

import unittest

from recent_pace import TEN_MINUTES, rates

NOW = 1_800_000_000
RESET = NOW + 86400


def sample(minutes, used, end=RESET):
    return NOW - minutes * 60, used, end


class RecentPace(unittest.TestCase):
    def test_jitter_rebound_is_flat_across_both_windows(self):
        rows = [sample(m, v) for m, v in [(65, 12), (60, 10), (30, 11),
                                          (15, 12), (10, 10), (5, 11)]]
        original = rows.copy()
        windows = (TEN_MINUTES, 1)
        for used in (10, 11, 12, 13):
            with self.subTest(used=used):
                gain = max(0, used - 12)
                self.assertEqual(rates(rows, NOW, used, RESET, windows, jitter=2), [
                    {"hours": TEN_MINUTES, "span": 600, "perHour": gain * 6},
                    {"hours": 1, "span": 3600, "perHour": gain},
                ])
        self.assertEqual(rows, original)
        self.assertEqual(rates(rows, NOW, 12, RESET, windows), [
            {"hours": TEN_MINUTES, "span": 600, "perHour": 12},
            {"hours": 1, "span": 600, "perHour": None},
        ])

    def test_jitter_stops_at_zero_or_cumulative_drop(self):
        for values, expected in [((2, 0, 1, 1), 1.5), ((12, 11, 10, 9), 0)]:
            with self.subTest(values=values):
                rows = [sample(m, v) for m, v in zip((60, 40, 20), values)]
                self.assertEqual(rates(rows, NOW, values[-1], RESET, (1,), jitter=2),
                                 [{"hours": 1, "span": 2400, "perHour": expected}])

    def test_sparse_bootstrap_then_recent_spike(self):
        rows = [sample(m, 10) for m in range(260, 19, -40)]
        rows.extend(sample(m, 10) for m in range(18, 0, -3))
        self.assertEqual(rates(reversed(rows), NOW, 22, RESET), [
            {"hours": 1, "span": 3600, "perHour": 12},
            {"hours": 4, "span": 14400, "perHour": 3},
        ])

    def test_interpolate_both_boundaries(self):
        rows = [sample(m, v) for m, v in [(30, 60), (70, 40), (110, 40),
                (150, 40), (190, 40), (230, 30), (270, 10)]]
        one, four = rates(rows, NOW, 65, RESET)
        self.assertEqual(one, {"hours": 1, "span": 3600, "perHour": 20})
        self.assertEqual(four, {"hours": 4, "span": 14400, "perHour": 10})

    def test_partial_coverage_and_zero(self):
        for seconds, expected in [(1799, None), (1800, 0), (3000, 0), (3001, None)]:
            with self.subTest(seconds=seconds):
                result = rates([(NOW - seconds, 9, RESET + 599)], NOW, 9, RESET)
                self.assertEqual(result, [
                    {"hours": h, "span": seconds if seconds <= 3000 else 0,
                     "perHour": expected} for h in (1, 4)])

    def test_stop_at_first_discontinuity_even_if_older_rows_match(self):
        for barrier in [sample(45, 10.01), sample(45, 8, RESET - 600),
                        sample(45, 8, RESET + 600), sample(45, 8, None),
                        sample(45, 8, NOW), sample(45, 8, float("nan")), sample(81, 8)]:
            with self.subTest(barrier=barrier):
                rows = [sample(90, 2), barrier, sample(30, 10), sample(3, 11)]
                self.assertEqual(rates(rows, NOW, 12, RESET), [
                    {"hours": h, "span": 1800, "perHour": 4} for h in (1, 4)])

    def test_ignore_invalid_duplicate_and_future_samples(self):
        valid = sample(40, 4)
        rows = [valid, None, (), sample(-3, 90), sample(0, 99), valid,
                sample(20, float("nan")), sample(20, True), sample(20, 101),
                sample(20, -1), sample(20, "5"), (float("inf"), 0, RESET),
                sample(10, 0), sample(10, 10), sample(5, 10**400)]
        for history in (rows, reversed(rows)):
            self.assertEqual(rates(history, NOW, 6, RESET), [
                {"hours": h, "span": 2400, "perHour": 3} for h in (1, 4)])

    def test_deadlines_must_match_current_and_adjacent_readings(self):
        for shift in (-300, 600):
            rows = [sample(60, 2, RESET + shift), sample(30, 4, RESET + 300)]
            self.assertEqual(rates(rows, NOW, 5, RESET)[1],
                             {"hours": 4, "span": 1800, "perHour": 2})

    def test_missing_history_or_invalid_current_reading(self):
        empty = [{"hours": h, "span": 0, "perHour": None} for h in (1, 4)]
        self.assertEqual(rates([], NOW, 10, RESET), empty)
        for args in [(NOW, 10, NOW), (NOW, 10, None), (NOW, 10, float("inf")),
                     (NOW, False, RESET), (NOW, 101, RESET), (None, 10, RESET)]:
            self.assertEqual(rates([sample(40, 2)], *args), empty)


if __name__ == "__main__":
    unittest.main()
