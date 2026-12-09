"""Household preferences and time-bounded consent by invitation channel."""
from domain import sessions
from domain.sessions import error, first, flag, integer, pick, token

CHANNELS = ("sms", "email", "print")


def home(conn, reference):
    return first(conn, "SELECT * FROM households WHERE household=?", (reference,), "unknown_household")


def profile(conn, body, role):
    household = token(body.get("household"), "household")
    district = token(body.get("district"), "district")
    locale = pick(body.get("locale"), "locale", sessions.LANGUAGES)
    step = flag(body.get("step_free"), "step_free")
    caption = flag(body.get("wants_caption"), "wants_caption")
    size = integer(body.get("audience_size"), "audience_size", 1, 12)
    offset = integer(body.get("utc_offset_mins"), "utc_offset_mins", -720, 840)
    if offset % 15:
        error("Household offset must be a quarter-hour value")
    daily = integer(body.get("daily_cap"), "daily_cap", 1, 8)
    weekly = integer(body.get("weekly_cap"), "weekly_cap", daily, 24)
    previous = integer(body.get("previous"), "previous", 0, 20000)
    existing = conn.execute("SELECT * FROM households WHERE household=?", (household,)).fetchone()
    if (existing["revision"] if existing else 0) != previous:
        error("Household settings changed before save", "stale_household", 409)
    if existing and existing["utc_offset_mins"] != offset:
        error("Delivery day boundary is pinned to the season's contact scope", "offset_pinned", 409)
    conn.execute("""
        INSERT INTO households VALUES(?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(household) DO UPDATE SET
            district=excluded.district,locale=excluded.locale,step_free=excluded.step_free,
            wants_caption=excluded.wants_caption,audience_size=excluded.audience_size,
            daily_cap=excluded.daily_cap,weekly_cap=excluded.weekly_cap,revision=excluded.revision
    """, (household, district, locale, step, caption, size, offset, daily, weekly, previous + 1))
    choices = body.get("interests", {})
    if not isinstance(choices, dict) or len(choices) > len(sessions.ACTIVITIES):
        error("Supply a dictionary of recognised screening interests")
    records = []
    for activity, affinity in choices.items():
        records.append((household, pick(activity, "activity", sessions.ACTIVITIES),
                        integer(affinity, "interest affinity", 1, 100)))
    conn.execute("DELETE FROM interest_topics WHERE household=?", (household,))
    conn.executemany("INSERT INTO interest_topics VALUES(?,?,?)", records)
    return household_card(conn, body, role)


def channels(conn, household, channel):
    return conn.execute("""
        SELECT * FROM channel_permissions WHERE household=? AND channel=? ORDER BY revision DESC LIMIT 1
    """, (household, channel)).fetchone()


def consent(conn, body, role):
    identity = token(body.get("household"), "household")
    channel = pick(body.get("channel"), "channel", CHANNELS)
    evidence = token(body.get("consent_ref"), "consent_ref")
    profile = home(conn, identity)
    previous = integer(body.get("previous"), "previous", 0, 20000)
    starts = integer(body.get("starts"), "starts", 1, 4_000_000_000)
    ends = integer(body.get("ends"), "ends", starts + 1, min(4_000_000_000, starts + 180 * 86400))
    cap = integer(body.get("daily_cap"), "daily_cap", 1, profile["daily_cap"])
    current = channels(conn, identity, channel)
    if (current["revision"] if current else 0) != previous:
        error("Channel consent changed before confirmation", "stale_consent", 409)
    if ends <= sessions.now():
        error("Consent must include a still-valid future interval", "consent_expired", 409)
    conn.execute("""
        UPDATE channel_permissions SET state='replaced' WHERE household=? AND channel=? AND state='granted'
    """, (identity, channel))
    conn.execute("INSERT INTO channel_permissions VALUES(?,?,?,?,?,?,?,'granted')",
                 (identity, channel, previous + 1, evidence, starts, ends, cap))
    return dict(channels(conn, identity, channel))


def withdraw(conn, body, role):
    identity = token(body.get("household"), "household")
    channel = pick(body.get("channel"), "channel", CHANNELS)
    witness = token(body.get("event"), "event")
    expected = integer(body.get("previous"), "previous", 1, 20000)
    previous = conn.execute("SELECT * FROM opt_out_events WHERE event=?", (witness,)).fetchone()
    if previous is not None:
        if (previous["household"], previous["channel"], previous["revision"]) != (identity, channel, expected):
            error("Opt-out witness has already confirmed a different request", "witness_reuse", 409)
        return dict(previous)
    current = channels(conn, identity, channel)
    if current is None or current["state"] != "granted" or current["revision"] != expected:
        error("Consent already changed or ended", "stale_consent", 409)
    timestamp = sessions.now()
    conn.execute("""
        UPDATE channel_permissions SET state='withdrawn' WHERE household=? AND channel=? AND revision=?
    """, (identity, channel, expected))
    conn.execute("INSERT INTO opt_out_events VALUES(?,?,?,?,?)", (witness, identity, channel, expected, timestamp))
    return dict(first(conn, "SELECT * FROM opt_out_events WHERE event=?", (witness,), "unknown_optout"))


def eligible(conn, household, channel, timestamp):
    receipt = channels(conn, household, channel)
    if receipt is None or receipt["state"] != "granted":
        return "consent_missing", receipt
    if not receipt["starts"] <= timestamp < receipt["ends"]:
        return "consent_window_closed", receipt
    return None, receipt


def household_card(conn, body, role):
    identifier = token(body.get("household"), "household")
    household = home(conn, identifier)
    preferences = conn.execute("SELECT activity,affinity FROM interest_topics WHERE household=? ORDER BY activity",
                               (identifier,))
    grants = [dict(row) for channel in CHANNELS if (row := channels(conn, identifier, channel)) is not None]
    return {"household": dict(household), "interests": dict(preferences), "channels": grants}
