CREATE TABLE venues(
    venue TEXT PRIMARY KEY,
    district TEXT NOT NULL,
    label TEXT NOT NULL,
    capacity INTEGER NOT NULL CHECK(capacity > 0),
    step_free INTEGER NOT NULL CHECK(step_free IN (0,1)),
    licensed_until INTEGER NOT NULL
);
CREATE TABLE screenings(
    screening TEXT PRIMARY KEY,
    venue TEXT NOT NULL REFERENCES venues(venue),
    programme TEXT NOT NULL,
    activity TEXT NOT NULL,
    language TEXT NOT NULL,
    title TEXT NOT NULL,
    starts INTEGER NOT NULL,
    ends INTEGER NOT NULL CHECK(ends > starts),
    captioned INTEGER NOT NULL CHECK(captioned IN (0,1)),
    seats INTEGER NOT NULL CHECK(seats > 0),
    revision INTEGER NOT NULL CHECK(revision > 0),
    status TEXT NOT NULL CHECK(status IN ('announced','cancelled')),
    cancellation TEXT UNIQUE
);
CREATE INDEX programme_sailing_window ON screenings(starts,venue,status);
