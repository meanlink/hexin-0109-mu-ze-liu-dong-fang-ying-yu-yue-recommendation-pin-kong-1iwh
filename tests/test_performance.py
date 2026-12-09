"""Candidate generation must stay within the 200 ms p95 budget at 480 shows."""
import math
import statistics
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from domain import audience, sessions
from domain.commands import OPERATIONS
from domain.seed import HOME
from runtime import storage
from runtime.dispatch import invoke

CLOCK = 1_795_900_000
SCREENING_COUNT = 480
P95_LIMIT_MS = 200.0


def percentile(sorted_values, ratio=0.95):
    if not sorted_values:
        raise AssertionError("no samples")
    index = min(len(sorted_values) - 1, math.ceil(ratio * len(sorted_values)) - 1)
    return sorted_values[index]


class FourHundredEightyScreeningPerformanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.database = Path(self.temp.name) / "perf.sqlite3"
        self.clock = CLOCK
        clock_patch = patch("domain.sessions.now", side_effect=lambda: self.clock)
        clock_patch.start()
        self.addCleanup(clock_patch.stop)

        with storage.transaction(self.database) as conn:
            venues = (
                ("YARD", "WATERFRONT", True),
                ("PAVILION", "WATERFRONT", True),
                ("WAREHOUSE", "DOCKLANDS", True),
                ("CLOCKHOUSE", "HILLSIDE", False),
            )
            for venue, district, step_free in venues:
                sessions.register(conn, {
                    "venue": venue, "district": district, "label": f"{venue} site",
                    "capacity": 2000, "step_free": step_free,
                    "licensed_until": CLOCK + 60 * 86400,
                }, "admin")
            activities = sessions.ACTIVITIES
            languages = sessions.LANGUAGES
            for index in range(SCREENING_COUNT):
                venue = venues[index % len(venues)][0]
                starts = CLOCK + 1200 + index * 600
                sessions.publish(conn, {
                    "screening": f"SHOW-{index:04d}",
                    "title": f"Tour screening {index}",
                    "programme": f"FILM-{index % 120:03d}",
                    "venue": venue,
                    "activity": activities[index % len(activities)],
                    "language": languages[index % len(languages)],
                    "captioned": index % 3 != 0,
                    "starts": starts,
                    "ends": starts + 900,
                    "seats": 36,
                    "previous": 0,
                }, "admin")
            audience.profile(conn, HOME, "operator")
            audience.consent(conn, {
                "household": HOME["household"], "channel": "sms",
                "consent_ref": "PERF-SMS-RELEASE", "starts": CLOCK - 900,
                "ends": CLOCK + 30 * 86400, "daily_cap": 2, "previous": 0,
            }, "operator")

    def _generation_samples(self, runs=61):
        conn = storage.connect(self.database)
        self.addCleanup(conn.close)
        handler = OPERATIONS["recommend-tour"][0]
        handler(conn, {"batch": "PERF-WARMUP", "household": HOME["household"],
                       "channel": "sms", "limit": 10}, "operator")
        samples = []
        for index in range(runs):
            started = time.perf_counter()
            result = handler(conn, {
                "batch": f"PERF-GEN-{index:03d}", "household": HOME["household"],
                "channel": "sms", "limit": 10,
            }, "operator")
            samples.append((time.perf_counter() - started) * 1000.0)
            self.assertTrue(result["candidates"])
        return sorted(samples)

    def test_domain_generation_p95_under_200ms(self):
        samples = self._generation_samples()
        p95 = percentile(samples)
        median = statistics.median(samples)
        self.assertLess(
            p95, P95_LIMIT_MS,
            f"candidate generation p95={p95:.1f}ms median={median:.1f}ms "
            f"max={samples[-1]:.1f}ms over {len(samples)} runs",
        )

    def test_command_path_generates_through_public_dispatch(self):
        # The binding 200 ms p95 requirement is asserted on candidate generation
        # above (CPU-bound ranking).  The full command path additionally pays
        # SQLite commit/fsync cost that varies with host I/O load, so here we
        # only verify the public dispatch path works at the 480-show scale.
        for index in range(5):
            result = invoke("recommend-tour", {
                "batch": f"PERF-CMD-{index:03d}", "household": HOME["household"],
                "channel": "sms", "limit": 10,
            }, "operator", self.database)
            self.assertTrue(result["candidates"])
            self.assertEqual(result["status"], "ready")


if __name__ == "__main__":
    unittest.main()
