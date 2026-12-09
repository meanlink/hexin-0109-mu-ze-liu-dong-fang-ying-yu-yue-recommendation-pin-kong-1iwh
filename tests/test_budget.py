from concurrent.futures import ThreadPoolExecutor

from domain.budget import DAY, local_day
from domain.seed import ASK, BOOK, FAMILY
from runtime.errors import BusinessError
from tests import CinemaCase


class FatigueBudgetTests(CinemaCase):
    def test_two_concurrent_batches_cannot_both_claim_sms_allowance(self):
        self.plan()
        self.plan(batch="OTHER-BATCH")

        def acquire(body):
            try:
                return self.call("reserve-invitation", body)["state"]
            except BusinessError as exc:
                return exc.code

        alternative = {**BOOK, "batch": "OTHER-BATCH", "invitation": "INVITE-SECOND", "screening": "AFTERNOON-02"}
        with ThreadPoolExecutor(max_workers=2) as jobs:
            responses = list(jobs.map(acquire, [BOOK, alternative]))
        self.assertCountEqual(responses, ["reserved", "fatigue_exhausted"])

    def test_household_programme_deduplicates_across_contact_channels(self):
        self.starts()
        self.delivered()
        proposal = self.plan(batch="EMAIL-LANE", channel="email", limit=10)
        selected = [row["programme"] for row in proposal["candidates"]]
        self.assertNotIn("FILM-1", selected)
        self.assertEqual(proposal["excluded"]["programme_already_invited"], 1)

    def test_household_screening_time_deduplicates_across_venues(self):
        self.starts()
        self.delivered()
        second = self.plan(batch="OTHER-ROOM", channel="email", limit=10)
        self.assertNotIn("RIVER-OVERLAP", [row["screening"] for row in second["candidates"]])
        self.assertEqual(second["excluded"]["household_show_overlap"], 1)

    def test_local_midnight_uses_pinned_offset(self):
        beginning = local_day(self.clock, 480)
        self.assertEqual(local_day(beginning - 1, 480), beginning - DAY)
        self.assertEqual(local_day(beginning, 480), beginning)

    def test_expired_reservation_releases_daily_budget_without_sending(self):
        self.plan()
        booked = self.reserve()
        self.clock = booked["expires_at"]
        self.assertEqual(self.reserve()["state"], "expired")
        fresh = self.plan(batch="FRESH-AFTER")
        self.assertEqual(fresh["remaining"]["allowed_now"], 1)

    def test_shared_household_budget_caps_two_distinct_channel_receipts(self):
        self.starts()
        self.delivered()
        self.plan(batch="FIRST-EMAIL", channel="email", limit=10)
        self.reserve(invitation="INVITE-DOC", batch="FIRST-EMAIL", screening="EVENING-03")
        balance = self.call("current-fatigue-budget", {**ASK, "channel": "email"})
        self.assertEqual(balance["today_channel"], 1)
        self.assertEqual(balance["today_household"], 0)
        self.assertEqual(balance["allowed_now"], 0)
