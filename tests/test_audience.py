from domain.seed import ASK, HOME, OFFER
from tests import CinemaCase


class AudienceTests(CinemaCase):
    def test_withdrawn_consent_cannot_authorize_pending_invitation(self):
        self.plan()
        self.reserve()
        self.optout()
        self.refuses("start-provider-handoff", OFFER, "consent_missing")
        alternate = self.plan(batch="FRESH-EMAIL", channel="email")
        self.assertEqual(alternate["status"], "ready")

    def test_expiry_is_half_open(self):
        grant = self.call("household-card", HOME)["channels"][0]
        self.clock = grant["ends"]
        report = self.plan(batch="EXPIRED-CONSENT")
        self.assertEqual(report["restriction"], "consent_window_closed")

    def test_future_consent_cannot_be_used_early(self):
        self.call("add-channel-consent", {**ASK, "channel": "print", "starts": self.clock + 300,
                  "ends": self.clock + 1200, "consent_ref": "PAPER-01", "previous": 0, "daily_cap": 1})
        response = self.plan(batch="BEFORE-PAPER", channel="print")
        self.assertEqual(response["restriction"], "consent_window_closed")

    def test_malformed_preference_reverts_household_revision(self):
        self.refuses("set-household-preferences", {**HOME, "previous": 1, "interests": {"random": 10}},
                     "invalid_input")
        durable = self.call("household-card", HOME)
        self.assertEqual(durable["household"]["revision"], 1)
        self.assertIn("family", durable["interests"])

    def test_cannot_change_daily_boundary_to_resend_more(self):
        self.refuses("set-household-preferences", {**HOME, "previous": 1, "utc_offset_mins": 60}, "offset_pinned")

    def test_old_consent_revision_cannot_overwrite_opt_out(self):
        self.optout()
        params = {**ASK, "previous": 0, "consent_ref": "RESUB-MINE", "starts": self.clock - 1,
                  "ends": self.clock + 3600, "daily_cap": 1}
        self.refuses("add-channel-consent", params, "stale_consent")

    def test_changed_consent_version_removes_preexisting_batch_candidates(self):
        self.plan()
        self.call("add-channel-consent", {**ASK, "previous": 1, "consent_ref": "RESUB-NEW",
                  "starts": self.clock - 1, "ends": self.clock + 3600, "daily_cap": 1})
        response = self.call("recommendation-batch", {"batch": ASK["batch"]})
        self.assertEqual(response["restriction"], "batch_profile_changed")
