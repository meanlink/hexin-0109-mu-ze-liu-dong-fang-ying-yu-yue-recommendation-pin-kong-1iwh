CREATE TABLE households(
    household TEXT PRIMARY KEY,
    district TEXT NOT NULL,
    locale TEXT NOT NULL,
    step_free INTEGER NOT NULL CHECK(step_free IN (0,1)),
    wants_caption INTEGER NOT NULL CHECK(wants_caption IN (0,1)),
    audience_size INTEGER NOT NULL CHECK(audience_size BETWEEN 1 AND 12),
    utc_offset_mins INTEGER NOT NULL,
    daily_cap INTEGER NOT NULL CHECK(daily_cap > 0),
    weekly_cap INTEGER NOT NULL CHECK(weekly_cap >= daily_cap),
    revision INTEGER NOT NULL CHECK(revision > 0)
);
CREATE TABLE interest_topics(
    household TEXT NOT NULL REFERENCES households(household),
    activity TEXT NOT NULL,
    affinity INTEGER NOT NULL CHECK(affinity BETWEEN 1 AND 100),
    PRIMARY KEY(household,activity)
);
CREATE TABLE channel_permissions(
    household TEXT NOT NULL REFERENCES households(household),
    channel TEXT NOT NULL CHECK(channel IN ('sms','email','print')),
    revision INTEGER NOT NULL CHECK(revision > 0),
    consent_ref TEXT UNIQUE NOT NULL,
    starts INTEGER NOT NULL,
    ends INTEGER NOT NULL CHECK(ends > starts),
    daily_cap INTEGER NOT NULL CHECK(daily_cap > 0),
    state TEXT NOT NULL CHECK(state IN ('granted','withdrawn','replaced')),
    PRIMARY KEY(household,channel,revision)
);
CREATE UNIQUE INDEX current_permission ON channel_permissions(household,channel) WHERE state='granted';
CREATE TABLE opt_out_events(
    event TEXT PRIMARY KEY,
    household TEXT NOT NULL,
    channel TEXT NOT NULL,
    revision INTEGER NOT NULL,
    withdrawn_at INTEGER NOT NULL,
    FOREIGN KEY(household,channel,revision) REFERENCES channel_permissions(household,channel,revision)
);
