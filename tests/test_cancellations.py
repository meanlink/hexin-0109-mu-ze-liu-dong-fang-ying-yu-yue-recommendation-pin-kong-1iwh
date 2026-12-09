from domain.seed import BOOK, FAMILY, OFFER
from tests import CinemaCase


class CancellationTriageTests(CinemaCase):
    def sweep(self, **changes):
        return self.call("triage-cancelled-invites", {"screening": FAMILY, "cancellation": "CANCELED-RUN", **changes})

    def test_sweep_stops_unsent_attempt_and_releases_today_budget(self):
        self.plan()
        self.reserve()
        self.cancel()
        affected = self.sweep()
        self.assertEqual(affected["triage"][0]["response"], "release_unsent")
        self.assertEqual(affected["triage"][0]["current_delivery_state"], "stopped")
        self.refuses("start-provider-handoff", OFFER, "reservation_closed")
        self.assertEqual(self.plan(batch="OTHER-SHOW")["status"], "ready")

    def test_sent_receipt_remains_auditable_after_cancellation(self):
        self.starts()
        self.delivered()
        self.cancel()
        affected = self.sweep()["triage"][0]
        self.assertEqual(affected["response"], "update_venue_notice")
        resolved = self.call("record-venue-cancellation-notice", {
            "invitation": BOOK["invitation"], "venue_notice_ref": "ENTRANCE-BOARD",
        })
        self.assertEqual(resolved["venue_notice_ref"], "ENTRANCE-BOARD")
        trace = self.call("invitation-trace", BOOK)
        self.assertEqual(trace["receipts"][0]["outcome"], "sent")
        self.assertEqual(self.plan(batch="AFTER-VERIFIED-CANCEL")["restriction"], "fatigue_exhausted")

    def test_inflight_provider_state_blocks_triage_closure(self):
        self.starts()
        self.cancel()
        state = self.sweep()["triage"][0]
        self.assertEqual(state["response"], "verify_provider")
        close = {"invitation": BOOK["invitation"], "venue_notice_ref": "OUTDOOR-FRAME"}
        self.refuses("record-venue-cancellation-notice", close, "provider_confirmation_required")
        self.delivered(outcome="undelivered")
        self.assertIsNotNone(self.call("record-venue-cancellation-notice", close)["cleared_at"])

    def test_only_the_actual_cancellation_may_stop_attempts(self):
        self.plan()
        self.reserve()
        self.cancel()
        self.refuses("triage-cancelled-invites", {"screening": FAMILY, "cancellation": "NOT-THIS-ONE"},
                     "wrong_cancellation")
        preserved = self.call("invitation-trace", BOOK)
        self.assertEqual(preserved["attempt"]["state"], "reserved")

    def test_repeat_sweep_does_not_reassign_triage_response(self):
        self.starts()
        self.cancel()
        started = self.sweep()["triage"][0]
        self.delivered()
        again = self.sweep()["triage"][0]
        self.assertEqual(again["response"], started["response"])
        self.assertEqual(again["current_delivery_state"], "sent")
