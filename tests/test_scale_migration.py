"""Acceptance tests for the survey scale migration and frozen batch readback."""
from domain.seed import ASK, BOOK, HOME, OFFER
from tests import CinemaCase


class SurveyScaleMigrationTests(CinemaCase):
    new_scale_body = {
        **HOME,
        "previous": 1,
        "score_scale": "SURVEY-5",
        "interests": {"family": 5, "animation": 4, "documentary": 3},
    }

    def test_equivalent_scale_reregistration_keeps_order_and_joint_combo(self):
        original = self.plan()
        original_order = [row["screening"] for row in original["candidates"]]
        original_combo = list(original["coherent_send_set"])
        self.assertEqual(original_order[0], "MORNING-01")
        self.assertEqual(original_combo, ["MORNING-01"])

        card = self.call("set-household-preferences", self.new_scale_body)
        self.assertEqual(card["profile_kind"], "scale_equivalent")
        self.assertEqual(card["score_scale"], "SURVEY-5")

        replay = self.call("recommendation-batch", {"batch": ASK["batch"]})
        self.assertIsNone(replay["restriction"])
        self.assertEqual([row["screening"] for row in replay["candidates"]], original_order)
        self.assertEqual(replay["coherent_send_set"], original_combo)

        # Retrying the same batch reference through recommend-tour returns the
        # same frozen batch instead of regenerating or reordering it.
        retried = self.plan()
        self.assertEqual([row["screening"] for row in retried["candidates"]], original_order)
        self.assertEqual(retried["coherent_send_set"], original_combo)

    def test_handoff_readback_is_unchanged_after_equivalent_reregistration(self):
        self.plan()
        self.reserve()
        authorized = self.handoff()
        readback = self.handoff()
        self.assertTrue(authorized["authorized"])
        self.assertEqual(readback, {
            "invitation": BOOK["invitation"],
            "delivery_ref": OFFER["delivery_ref"],
            "authorized": False,
            "state": "dispatching",
            "detail": "handoff_recorded",
        })

        self.call("set-household-preferences", self.new_scale_body)

        after = self.handoff()
        self.assertEqual(after, readback)
        trace = self.call("invitation-trace", BOOK)
        self.assertEqual(trace["attempt"]["state"], "dispatching")
        self.assertEqual(trace["attempt"]["handoff_ref"], OFFER["delivery_ref"])
        self.assertEqual(trace["receipts"], [])

    def test_relative_order_preserved_even_when_raw_new_scale_values_are_sent(self):
        original = self.plan(limit=10)
        original_order = [row["screening"] for row in original["candidates"]]

        # No scale field: the community's new-scale raw values arrive through
        # the ordinary preferences command, but the relative ordering is intact.
        self.call("set-household-preferences", {
            **HOME, "previous": 1,
            "interests": {"family": 5, "animation": 4, "documentary": 3},
        })
        replay = self.call("recommendation-batch", {"batch": ASK["batch"]})
        self.assertIsNone(replay["restriction"])
        self.assertEqual([row["screening"] for row in replay["candidates"]], original_order)

    def test_real_preference_reversal_still_invalidates_the_old_batch(self):
        self.plan()
        self.call("set-household-preferences", {
            **HOME, "previous": 1,
            "interests": {"animation": 95, "documentary": 80, "family": 60},
        })
        replay = self.call("recommendation-batch", {"batch": ASK["batch"]})
        self.assertEqual(replay["restriction"], "batch_profile_changed")
        self.assertEqual(replay["candidates"], [])

    def test_scale_catalogue_accepts_aliases_and_switch_command(self):
        catalogue = self.call("score-scales", {})
        scales = {entry["scale"] for entry in catalogue["scales"]}
        self.assertEqual(catalogue["canonical_scale"], "LEGACY-100")
        self.assertIn("LEGACY-100", scales)
        self.assertIn("SURVEY-5", scales)

        switched = self.call("set-household-score-scale",
                             {"household": HOME["household"], "score_scale": "new", "previous": 1})
        self.assertEqual(switched["score_scale"], "SURVEY-5")

        # An unregistered scale token with in-range integer values is accepted
        # as an order-preserving raw registration rather than rejected.
        accepted = self.call("set-household-preferences", {
            **HOME, "previous": 2, "score_scale": "NO-SUCH-SCALE",
            "interests": {"family": 5, "animation": 4, "documentary": 3},
        })
        self.assertEqual(accepted["score_scale"], "NO-SUCH-SCALE")

        # Values outside the canonical 1..100 column remain invalid.
        self.refuses("set-household-preferences", {
            **HOME, "previous": 3, "score_scale": "NO-SUCH-SCALE",
            "interests": {"family": 999},
        }, "invalid_input")

    def test_equivalent_mapping_keeps_ordinal_fingerprint(self):
        from domain import scales

        old = {"family": 90, "animation": 70, "documentary": 62}
        new_raw = {"family": 5, "animation": 4, "documentary": 3}
        canonical = scales.canonical_interests(new_raw, "SURVEY-5")
        self.assertTrue(scales.relative_preferences_preserved(old, canonical))
        self.assertEqual(scales.ordinal_fingerprint(old), scales.ordinal_fingerprint(canonical))

    def test_unregistered_community_scale_with_preserved_order_still_freezes_batch(self):
        original = self.plan()
        original_order = [row["screening"] for row in original["candidates"]]
        # A community-specific 1..10 survey form under an unregistered token.
        card = self.call("reregister-household-preferences", {
            **HOME, "previous": 1, "score_scheme": "COMMUNITY-10",
            "interests": {"family": 10, "animation": 8, "documentary": 6},
        })
        self.assertEqual(card["score_scale"], "COMMUNITY-10")
        replay = self.call("recommendation-batch", {"batch": ASK["batch"]})
        self.assertIsNone(replay["restriction"])
        self.assertEqual([row["screening"] for row in replay["candidates"]], original_order)

    def test_scale_switch_alias_command_updates_active_scale(self):
        switched = self.call("switch-survey-scale",
                             {"household": HOME["household"], "scale": "SURVEY-5", "previous": 1})
        self.assertEqual(switched["score_scale"], "SURVEY-5")
        card = self.call("household-card", {"household": HOME["household"]})
        self.assertEqual(card["household"]["revision"], 2)
