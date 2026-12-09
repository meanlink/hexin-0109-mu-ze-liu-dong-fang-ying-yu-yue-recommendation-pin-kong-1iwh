-- Survey scale migration, equivalent re-registration and mid-course corrections.
ALTER TABLE households ADD COLUMN score_scale TEXT NOT NULL DEFAULT 'LEGACY-100';
ALTER TABLE households ADD COLUMN ordinal_fingerprint TEXT;
ALTER TABLE households ADD COLUMN profile_kind TEXT NOT NULL DEFAULT 'registered';

ALTER TABLE recommendation_batches ADD COLUMN ordinal_fingerprint TEXT;

CREATE TABLE household_profile_revisions(
    household TEXT NOT NULL REFERENCES households(household),
    revision INTEGER NOT NULL CHECK(revision > 0),
    score_scale TEXT NOT NULL,
    profile_kind TEXT NOT NULL CHECK(profile_kind IN ('registered','scale_equivalent','corrected')),
    ordinal_fingerprint TEXT NOT NULL,
    canonical_digest TEXT NOT NULL,
    changed_at INTEGER NOT NULL,
    correction_ref TEXT,
    PRIMARY KEY(household,revision)
);

-- The joint-send combination issued with a batch is frozen at generation so
-- later equivalent scale re-registration cannot move it.
CREATE TABLE batch_send_sets(
    batch TEXT PRIMARY KEY REFERENCES recommendation_batches(batch),
    combo_json TEXT NOT NULL,
    frozen_at INTEGER NOT NULL
);

-- Witnessed mid-course preference corrections, idempotent by correction ref.
CREATE TABLE preference_corrections(
    correction TEXT PRIMARY KEY,
    household TEXT NOT NULL REFERENCES households(household),
    batch TEXT REFERENCES recommendation_batches(batch),
    previous_revision INTEGER NOT NULL,
    new_revision INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('scale_equivalent','corrected')),
    payload_digest TEXT NOT NULL,
    created_at INTEGER NOT NULL
);

-- Per-slot disposition after a correction: the reserved first slot is pinned;
-- every other slot carries an explicit sendable flag and machine-readable reason.
CREATE TABLE batch_slot_reviews(
    correction TEXT NOT NULL REFERENCES preference_corrections(correction),
    batch TEXT NOT NULL REFERENCES recommendation_batches(batch),
    position INTEGER NOT NULL CHECK(position > 0),
    screening TEXT NOT NULL REFERENCES screenings(screening),
    invitation TEXT,
    verdict TEXT NOT NULL CHECK(verdict IN ('pinned','sendable','blocked')),
    sendable INTEGER NOT NULL CHECK(sendable IN (0,1)),
    reason TEXT NOT NULL,
    detail TEXT,
    reviewed_at INTEGER NOT NULL,
    PRIMARY KEY(correction,batch,position)
);

CREATE INDEX slot_review_batch ON batch_slot_reviews(batch,position);
