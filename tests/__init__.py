"""Shared tour fixture and transaction-level public command calls."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app import seed
from domain.seed import ASK, BOOK, HOME, OFFER, RECEIPT
from runtime.dispatch import invoke
from runtime.errors import BusinessError


class CinemaCase(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.database = Path(temp.name) / "tour.sqlite"
        self.clock = 1_795_900_000
        fixed = patch("domain.sessions.now", side_effect=lambda: self.clock)
        fixed.start()
        self.addCleanup(fixed.stop)
        seed(self.database)

    def call(self, command, body, role="operator"):
        return invoke(command, body, role, self.database)

    def refuses(self, command, body, code, role="operator"):
        with self.assertRaises(BusinessError) as captured:
            self.call(command, body, role)
        self.assertEqual(captured.exception.code, code)

    def plan(self, **changes):
        return self.call("recommend-tour", {**ASK, **changes})

    def reserve(self, **changes):
        return self.call("reserve-invitation", {**BOOK, **changes})

    def handoff(self, **changes):
        return self.call("start-provider-handoff", {**OFFER, **changes})

    def delivered(self, **changes):
        return self.call("record-provider-receipt", {**RECEIPT, **changes})

    def cancel(self, screening="MORNING-01", **changes):
        return self.call("cancel-screening", {"screening": screening, "previous": 1, "cancellation": "CANCELED-RUN",
                                              **changes})

    def optout(self, **changes):
        return self.call("withdraw-channel-consent", {"household": HOME["household"], "channel": "sms",
                                                      "event": "OPT-OUT-RIVER", "previous": 1, **changes})

    def starts(self):
        self.plan()
        self.reserve()
        return self.handoff()
