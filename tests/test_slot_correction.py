"""Mid-course preference corrections: pinned first reservation and slot reasons."""
from domain.seed import ASK, BOOK, HOME
from tests import CinemaCase

CORRECTED_INTERESTS = {"animation": 95, "family": 80, "documentary": 60}


def correction_body(previous=1, interests=None, correction="CORR-RIVER-1", batch=ASK["batch"]):
    return {
        "correction": correction,
        "batch": batch,
        "household": HOME["household"],
        "district": HOME["district"],
        "locale": HOME["locale"],
        "step_free": HOME["step_free"],
        "wants_caption": HOME["wants_caption"],
        "audience_size": HOME["audience_size"],
        "utc_offset_mins": HOME["utc_offset_mins"],
        "daily_cap": HOME["daily_cap"],
        "weekly_cap": HOME["weekly_cap"],
        "previous": previous,
        "interests": interests if interests is not None else CORRECTED_INTERESTS,
    }


class SlotCorrectionTests(CinemaCase):
    def test_read_only_review_reports_every_slot_when_nothing_reserved(self):
        plan = self.plan()
        review = self.call("review-batch-slots", {"batch": ASK["batch"]})
        self.assertEqual(review["batch"], ASK["batch"])
        self.assertIsNone(review["pinned"])
        self.assertEqual(review["summary"]["total_slots"], len(plan["candidates"]))
        self.assertEqual(review["summary"]["sendable"], len(plan["candidates"]))
        self.assertEqual(review["summary"]["blocked"], 0)
        for slot in review["slots"]:
            self.assertTrue(slot["sendable"])
            self.assertEqual(slot["reason"], "eligible_now")

    def test_pinned_first_reservation_is_kept_and_vacancies_have_reasons(self):
        plan = self.plan()
        order = [row["screening"] for row in plan["candidates"]]
        self.assertEqual(order[0], "MORNING-01")
        self.reserve()  # INVITE-FAMILY holds the first sms slot

        result = self.call("correct-preferences", correction_body())
        review = result["slot_review"]

        # The already-reserved first slot is pinned to its invitation and is
        # neither replaced nor re-ranked away.
        pinned = review["pinned"]
        self.assertEqual(pinned["position"], 1)
        self.assertEqual(pinned["screening"], "MORNING-01")
        self.assertEqual(pinned["invitation"], BOOK["invitation"])
        self.assertTrue(pinned["kept"])
        self.assertFalse(pinned["replaced"])
        self.assertEqual(pinned["reason"], "reserved_first_pinned")

        # Slot order is the frozen batch order; every slot carries a verdict
        # and an explicit reason (can-send or cannot-send).
        self.assertEqual([slot["screening"] for slot in review["slots"]], order)
        for slot in review["slots"]:
            self.assertIn(slot["verdict"], ("pinned", "sendable", "blocked"))
            self.assertIsInstance(slot["sendable"], bool)
            self.assertTrue(slot["reason"])
            self.assertEqual(slot["sendable"], slot["verdict"] != "blocked")

        by_screening = {slot["screening"]: slot for slot in review["slots"]}
        self.assertEqual(by_screening["MORNING-01"]["verdict"], "pinned")
        # The sms channel daily cap is one and the pinned reservation holds it:
        # generic vacancies are blocked by fatigue, except the same programme
        # re-show which is explained by programme deduplication first.
        self.assertEqual(by_screening["REPEAT-07"]["reason"], "programme_already_invited")
        self.assertFalse(by_screening["REPEAT-07"]["sendable"])
        for screening in ("AFTERNOON-02", "EVENING-03", "LATE-SHORT-04"):
            self.assertEqual(by_screening[screening]["reason"], "fatigue_exhausted", screening)
            self.assertFalse(by_screening[screening]["sendable"])
        self.assertEqual(review["summary"]["pinned"], 1)
        self.assertEqual(review["summary"]["blocked"], 4)

        # The pinned invitation itself remains exactly as reserved.
        trace = self.call("invitation-trace", BOOK)
        self.assertEqual(trace["attempt"]["state"], "reserved")
        self.assertEqual(trace["attempt"]["screening"], "MORNING-01")

    def test_email_batch_with_remaining_quota_marks_compatible_vacancies_sendable(self):
        plan = self.plan(batch="CORR-EMAIL", channel="email", limit=10)
        order = [row["screening"] for row in plan["candidates"]]
        self.assertEqual(order[0], "MORNING-01")
        self.assertIn("AFTERNOON-02", plan["coherent_send_set"])
        self.reserve(invitation="INVITE-EMAIL-1", batch="CORR-EMAIL", screening=order[0])

        body = correction_body(previous=1, batch="CORR-EMAIL",
                               correction="CORR-EMAIL-1")
        result = self.call("correct-preferences", body)
        review = result["slot_review"]
        self.assertEqual(review["pinned"]["screening"], "MORNING-01")
        self.assertEqual(review["pinned"]["invitation"], "INVITE-EMAIL-1")

        by_screening = {slot["screening"]: slot for slot in review["slots"]}
        self.assertEqual(by_screening["AFTERNOON-02"]["verdict"], "sendable")
        self.assertTrue(by_screening["AFTERNOON-02"]["sendable"])
        self.assertEqual(by_screening["AFTERNOON-02"]["reason"], "eligible_now")
        self.assertEqual(by_screening["EVENING-03"]["reason"], "eligible_now")
        # FILM-1 is already held by the pinned reservation.
        self.assertEqual(by_screening["REPEAT-07"]["reason"], "programme_already_invited")
        self.assertFalse(by_screening["REPEAT-07"]["sendable"])

    def test_correction_witness_is_idempotent_and_rejects_different_payload(self):
        self.plan()
        self.reserve()
        body = correction_body()
        first = self.call("correct-preferences", body)
        self.assertFalse(first["replayed"])
        second = self.call("correct-preferences", body)
        self.assertTrue(second["replayed"])
        self.assertEqual(
            [s["screening"] for s in second["slot_review"]["slots"]],
            [s["screening"] for s in first["slot_review"]["slots"]],
        )
        # Household revision advanced exactly once.
        card = self.call("household-card", {"household": HOME["household"]})
        self.assertEqual(card["household"]["revision"], 2)

        changed = correction_body(interests={"animation": 70, "family": 90, "documentary": 62})
        self.refuses("correct-preferences", changed, "correction_reuse")

    def test_preference_save_with_batch_returns_slot_review(self):
        self.plan()
        self.reserve()
        response = self.call("set-household-preferences", {
            **HOME, "previous": 1, "batch": ASK["batch"],
            "interests": CORRECTED_INTERESTS,
        })
        review = response["slot_review"]
        self.assertEqual(review["pinned"]["screening"], "MORNING-01")
        self.assertEqual(review["pinned"]["invitation"], BOOK["invitation"])
        self.assertTrue(all(slot["reason"] for slot in review["slots"]))

    def test_review_command_replays_persisted_correction(self):
        self.plan()
        self.reserve()
        self.call("correct-preferences", correction_body())
        replayed = self.call("review-batch-slots",
                             {"batch": ASK["batch"], "correction": "CORR-RIVER-1"})
        self.assertTrue(replayed["replayed"])
        self.assertEqual(replayed["pinned"]["reason"], "reserved_first_pinned")

    def test_review_unknown_correction_is_not_found(self):
        self.plan()
        self.refuses("review-batch-slots", {"batch": ASK["batch"], "correction": "NO-SUCH"},
                     "unknown_correction")
