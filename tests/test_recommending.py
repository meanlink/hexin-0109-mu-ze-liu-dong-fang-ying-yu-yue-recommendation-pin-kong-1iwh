from domain.seed import ASK, BOOK, FAMILY
from tests import CinemaCase


class InvitationRankingTests(CinemaCase):
    def test_best_local_family_activity_followed_by_other_venue_and_activity(self):
        ranked = self.plan(limit=10)
        selected = ranked["candidates"]
        self.assertEqual(selected[0]["screening"], FAMILY)
        self.assertNotEqual(selected[0]["venue"], selected[1]["venue"])
        self.assertNotEqual(selected[0]["activity"], selected[1]["activity"])

    def test_invalid_accessible_options_excluded_and_counted(self):
        results = self.plan(limit=10)
        restricted = {row["screening"] for row in results["candidates"]}
        self.assertNotIn("ATTIC-05", restricted)
        self.assertNotIn("FRENCH-06", restricted)
        self.assertEqual(results["excluded"]["venue_access"], 1)
        self.assertEqual(results["excluded"]["caption_required"], 1)

    def test_batch_retry_returns_current_no_candidates_after_expiry(self):
        plan = self.plan()
        self.clock = plan["expires_at"]
        response = self.plan()
        self.assertEqual(response["restriction"], "batch_expired")
        self.assertEqual(response["candidates"], [])

    def test_already_ranked_cancelled_candidate_is_no_longer_exposed(self):
        self.plan()
        self.cancel()
        replayed = self.call("recommendation-batch", {"batch": ASK["batch"]})
        self.assertNotIn(FAMILY, [row["screening"] for row in replayed["candidates"]])
        self.refuses("reserve-invitation", BOOK, "screening_unavailable")

    def test_no_contact_channel_never_produces_candidates(self):
        absent = self.plan(channel="print")
        self.assertEqual(absent["status"], "hold")
        self.assertEqual(absent["restriction"], "consent_missing")

    def test_batch_reference_requires_same_criteria_on_retry(self):
        self.plan(horizon_days=3)
        self.refuses("recommend-tour", {**ASK, "horizon_days": 7}, "batch_reuse")

    def test_joint_send_preview_respects_quota_and_disjoint_intervals(self):
        batch = self.plan(channel="email", limit=10)
        self.assertGreater(len(batch["candidates"]), 2)
        self.assertEqual(len(batch["coherent_send_set"]), 2)
        names = set(batch["coherent_send_set"])
        first, second = [entry for entry in batch["candidates"] if entry["screening"] in names]
        self.assertNotEqual(first["programme"], second["programme"])
        self.assertLessEqual(first["ends"], second["starts"])
        self.assertEqual(len(self.plan(batch="SMS-PREVIEW", channel="sms")["coherent_send_set"]), 1)

    def test_generic_joint_preview_finds_compatible_lower_ranked_option(self):
        from domain.recommending import compatible_preview

        def ticket(screening, programme, start, end):
            return {"screening": screening, "programme": programme,
                    "starts": start, "ends": end}

        pool = [
            ticket("A", "FILM-1", 10, 20), ticket("B", "FILM-2", 15, 25),
            ticket("C", "FILM-1", 20, 30), ticket("D", "FILM-3", 20, 30),
        ]
        self.assertEqual(compatible_preview(pool, 3), ["A", "D"])
        self.assertEqual(compatible_preview(pool, 0), [])
