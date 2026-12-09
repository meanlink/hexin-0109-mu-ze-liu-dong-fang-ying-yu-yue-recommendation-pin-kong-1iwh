"""Count consent-scoped fatigue budget and reserve invitation attempts atomically."""
from domain import audience, sessions
from domain.sessions import error, first, pick, token

DAY = 86400
LEAD_SECONDS = 900


def local_day(timestamp, offset):
    shift = offset * 60
    return ((timestamp + shift) // DAY) * DAY - shift


def consumed(conn, household, timestamp, *, exclude=""):
    return conn.execute("""
        SELECT * FROM invitation_attempts WHERE household=? AND invitation!=?
        AND ((state='reserved' AND expires_at>?) OR state IN ('dispatching','sent','ambiguous'))
        ORDER BY charged_at,invitation
    """, (household, exclude, timestamp)).fetchall()


def balance(conn, profile, grant, timestamp, *, exclude=""):
    day = local_day(timestamp, profile["utc_offset_mins"])
    week_start = day - DAY * 6
    counted = consumed(conn, profile["household"], timestamp, exclude=exclude)
    count_week = sum(week_start <= row["charged_at"] <= timestamp for row in counted)
    today = [row for row in counted if day <= row["charged_at"] <= timestamp]
    count_channel = sum(row["channel"] == grant["channel"] for row in today)
    amounts = {
        "today_household": max(0, profile["daily_cap"] - len(today)),
        "rolling_week_household": max(0, profile["weekly_cap"] - count_week),
        "today_channel": max(0, grant["daily_cap"] - count_channel),
    }
    return {**amounts, "allowed_now": min(amounts.values()), "local_day_start": day, "rolling_week_start": week_start}


def duplicate(conn, profile, screening, timestamp, *, exclude="", rows=None):
    today = local_day(timestamp, profile["utc_offset_mins"])
    if rows is None:
        rows = consumed(conn, profile["household"], timestamp, exclude=exclude)
    overlapping = [
        row for row in rows
        if row["screening"] != screening["screening"]
        and row["show_start"] < screening["ends"] and row["show_end"] > screening["starts"]
    ]
    for row in rows:
        if row["screening"] == screening["screening"]:
            return "screening_duplicate"
        if row["programme"] == screening["programme"] and row["charged_at"] >= today:
            return "programme_already_invited"
    if overlapping:
        # Batch-load current statuses instead of one show lookup per attempt.
        names = [row["screening"] for row in overlapping]
        placeholders = ",".join("?" for _ in names)
        statuses = {
            row["screening"]: row["status"]
            for row in conn.execute(
                f"SELECT screening,status FROM screenings WHERE screening IN ({placeholders})", names,
            ).fetchall()
        }
        if any(statuses.get(name) == "announced" for name in names):
            return "household_show_overlap"
    return None


def expire(conn, timestamp):
    conn.execute("UPDATE invitation_attempts SET state='expired' WHERE state='reserved' AND expires_at<=?", (timestamp,))


def attempt(conn, invitation):
    return first(conn, "SELECT * FROM invitation_attempts WHERE invitation=?", (invitation,), "unknown_invitation")


def batch(conn, batch_reference):
    return first(conn, "SELECT * FROM recommendation_batches WHERE batch=?", (batch_reference,), "unknown_batch")


def consent_and_profile(conn, household, channel, timestamp):
    profile = audience.home(conn, household)
    issue, grant = audience.eligible(conn, household, channel, timestamp)
    if issue:
        error("Household is outside an authorized invitation window", issue, 409)
    return profile, grant


def reserve(conn, body, role):
    reference = token(body.get("invitation"), "invitation")
    batch_reference = token(body.get("batch"), "batch")
    screening = token(body.get("screening"), "screening")
    now = sessions.now()
    expire(conn, now)
    existing = conn.execute("SELECT * FROM invitation_attempts WHERE invitation=?", (reference,)).fetchone()
    if existing:
        if (existing["batch"], existing["screening"]) != (batch_reference, screening):
            error("Invitation identifier is already bound to another candidate", "attempt_reuse", 409)
        return dict(existing)
    selected = batch(conn, batch_reference)
    if now >= selected["expires_at"]:
        error("Recommendation batch expired; refresh before reserving delivery", "batch_expired", 409)
    option = first(conn, "SELECT * FROM invitation_options WHERE batch=? AND screening=?", (batch_reference, screening),
                   "unlisted_screening")
    event = sessions.show(conn, screening)
    home, grant = consent_and_profile(conn, selected["household"], selected["channel"], now)
    if home["revision"] != selected["household_revision"] or grant["revision"] != selected["consent_revision"]:
        error("Consent or household settings changed since ranking", "batch_profile_changed", 409)
    if event["revision"] != option["revision"] or event["status"] != "announced" or event["starts"] - now < LEAD_SECONDS:
        error("Screening changed or is too close to send an invitation", "screening_unavailable", 409)
    conflict = duplicate(conn, home, event, now)
    if conflict:
        error("Another invitation already covers this household programme or time", conflict, 409)
    quotas = balance(conn, home, grant, now)
    if quotas["allowed_now"] == 0:
        error("The remaining sending allowance is exhausted", "fatigue_exhausted", 409)
    cutoff = min(selected["expires_at"], grant["ends"], event["starts"] - LEAD_SECONDS + 1)
    conn.execute("INSERT INTO invitation_attempts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'reserved',NULL,NULL)", (
        reference, batch_reference, screening, event["revision"], event["programme"], event["starts"], event["ends"],
        home["household"], home["revision"], grant["channel"], grant["revision"], now, cutoff,
    ))
    return dict(attempt(conn, reference))


def read_balance(conn, body, role):
    household = token(body.get("household"), "household")
    channel = pick(body.get("channel"), "channel", audience.CHANNELS)
    now = sessions.now()
    home = audience.home(conn, household)
    failure, grant = audience.eligible(conn, household, channel, now)
    if failure:
        return {"household": household, "channel": channel, "restriction": failure, "allowed_now": 0}
    return {"household": household, "channel": channel, **balance(conn, home, grant, now)}
