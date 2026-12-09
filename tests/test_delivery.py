from concurrent.futures import ThreadPoolExecutor

from domain.seed import BOOK, HOME, OFFER, RECEIPT
from tests import CinemaCase


class DeliveryTests(CinemaCase):
    def test_two_sender_retries_get_only_one_authorization(self):
        self.plan()
        self.reserve()
        with ThreadPoolExecutor(max_workers=2) as jobs:
            values = list(jobs.map(lambda _: self.handoff()["authorized"], range(2)))
        self.assertCountEqual(values, [True, False])

    def test_forged_provider_reference_cannot_change_invitation(self):
        self.starts()
        self.refuses("record-provider-receipt", {**RECEIPT, "delivery_ref": "NOT-AUTHORIZED"}, "wrong_delivery_ref")
        before = self.call("invitation-trace", BOOK)
        self.assertEqual(before["attempt"]["state"], "dispatching")
        self.assertEqual(before["receipts"], [])

    def test_duplicate_receipt_does_not_create_extra_delivery(self):
        self.starts()
        first = self.delivered()
        self.assertEqual(first, self.delivered())
        traced = self.call("invitation-trace", BOOK)
        self.assertEqual(len(traced["receipts"]), 1)

    def test_late_receipt_reports_channel_withdrawal_and_stays_auditable(self):
        self.starts()
        self.optout()
        observed = self.delivered()
        self.assertEqual(observed["policy_observation"], "permission_changed_after_offer")
        self.assertEqual(observed["outcome"], "sent")
        self.assertEqual(self.plan(batch="NO-LATER")["restriction"], "consent_missing")

    def test_uncertain_provider_outcome_consumes_cap_until_definitive_failure(self):
        self.starts()
        unknown = self.delivered(outcome="ambiguous")
        self.assertEqual(unknown["revision"], 1)
        held_back = self.plan(batch="UNK-AGAIN")
        self.assertEqual(held_back["restriction"], "fatigue_exhausted")
        confirmed = self.delivered(receipt="FAIL-VENDOR", previous=1, outcome="undelivered")
        self.assertEqual(confirmed["revision"], 2)
        self.assertEqual(self.plan(batch="SAFE-TO-TRY")["status"], "ready")

    def test_final_send_receipt_never_rewritten_to_restore_fatigue_capacity(self):
        self.starts()
        self.delivered()
        self.refuses("record-provider-receipt", {**RECEIPT, "receipt": "NEW-PROOF", "previous": 1,
                     "outcome": "undelivered"}, "terminal_receipt")

    def test_cancelled_screening_closes_permission_before_handoff(self):
        self.plan()
        self.reserve()
        self.cancel()
        self.refuses("start-provider-handoff", OFFER, "screening_unavailable")

    def test_stalled_handoff_can_be_reconciled_without_reopening_sender(self):
        self.starts()
        self.clock += 700
        audit = self.call("review-provider-outbox", {"household": HOME["household"]})
        self.assertEqual(audit["handshakes_needing_provider_confirmation"][0]["invitation"], BOOK["invitation"])
        self.assertFalse(self.handoff()["authorized"])

    def test_future_staff_action_does_not_delay_consent_or_validity_checks(self):
        self.plan()
        reserved = self.reserve()
        self.clock = reserved["expires_at"]
        self.refuses("start-provider-handoff", OFFER, "reservation_closed")
        trace = self.call("invitation-trace", BOOK)
        self.assertEqual(trace["attempt"]["state"], "expired")
        self.assertIsNone(trace["attempt"]["handoff_ref"])
