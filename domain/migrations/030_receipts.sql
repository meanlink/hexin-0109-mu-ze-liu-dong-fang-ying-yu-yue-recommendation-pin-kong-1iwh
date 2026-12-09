CREATE TABLE invitation_receipts(
    receipt TEXT PRIMARY KEY,
    invitation TEXT NOT NULL REFERENCES invitation_attempts(invitation),
    revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2),
    delivery_ref TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK(outcome IN ('sent','undelivered','ambiguous')),
    recorded_at INTEGER NOT NULL,
    policy_observation TEXT NOT NULL,
    UNIQUE(invitation,revision)
);
CREATE TABLE reservation_stops(
    witness TEXT PRIMARY KEY,
    invitation TEXT NOT NULL UNIQUE REFERENCES invitation_attempts(invitation),
    stopped_at INTEGER NOT NULL
);
