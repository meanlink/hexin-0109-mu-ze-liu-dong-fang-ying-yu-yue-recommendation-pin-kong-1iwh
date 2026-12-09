CREATE TABLE recommendation_batches(
    batch TEXT PRIMARY KEY,
    household TEXT NOT NULL REFERENCES households(household),
    household_revision INTEGER NOT NULL,
    channel TEXT NOT NULL,
    consent_revision INTEGER NOT NULL,
    issued_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL CHECK(expires_at > issued_at),
    horizon_days INTEGER NOT NULL CHECK(horizon_days BETWEEN 1 AND 14),
    result_limit INTEGER NOT NULL CHECK(result_limit BETWEEN 1 AND 10),
    FOREIGN KEY(household,channel,consent_revision) REFERENCES channel_permissions(household,channel,revision)
);
CREATE TABLE invitation_options(
    batch TEXT NOT NULL REFERENCES recommendation_batches(batch),
    screening TEXT NOT NULL REFERENCES screenings(screening),
    revision INTEGER NOT NULL,
    position INTEGER NOT NULL CHECK(position > 0),
    relevance INTEGER NOT NULL,
    PRIMARY KEY(batch,screening),
    UNIQUE(batch,position)
);
CREATE TABLE invitation_attempts(
    invitation TEXT PRIMARY KEY,
    batch TEXT NOT NULL,
    screening TEXT NOT NULL,
    screening_revision INTEGER NOT NULL,
    programme TEXT NOT NULL,
    show_start INTEGER NOT NULL,
    show_end INTEGER NOT NULL CHECK(show_end > show_start),
    household TEXT NOT NULL REFERENCES households(household),
    household_revision INTEGER NOT NULL,
    channel TEXT NOT NULL,
    consent_revision INTEGER NOT NULL,
    charged_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('reserved','expired','stopped','dispatching','sent','undelivered','ambiguous')),
    handoff_ref TEXT UNIQUE,
    dispatched_at INTEGER,
    FOREIGN KEY(batch,screening) REFERENCES invitation_options(batch,screening),
    FOREIGN KEY(household,channel,consent_revision) REFERENCES channel_permissions(household,channel,revision)
);
CREATE INDEX invite_household_charge ON invitation_attempts(household,charged_at,state);
CREATE INDEX dispatch_screening ON invitation_attempts(household,screening,state);
