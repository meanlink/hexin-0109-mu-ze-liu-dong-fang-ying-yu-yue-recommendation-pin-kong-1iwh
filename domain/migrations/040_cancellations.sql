CREATE TABLE cancellation_triage(
    invitation TEXT PRIMARY KEY REFERENCES invitation_attempts(invitation),
    screening TEXT NOT NULL REFERENCES screenings(screening),
    cancellation TEXT NOT NULL,
    observed_state TEXT NOT NULL CHECK(observed_state IN ('reserved','dispatching','sent','ambiguous')),
    response TEXT NOT NULL CHECK(response IN ('release_unsent','verify_provider','update_venue_notice')),
    opened_at INTEGER NOT NULL,
    cleared_at INTEGER,
    venue_notice_ref TEXT UNIQUE,
    CHECK((cleared_at IS NULL AND venue_notice_ref IS NULL)
       OR (cleared_at IS NOT NULL AND venue_notice_ref IS NOT NULL))
);
