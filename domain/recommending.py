"""Rank accessible nearby sessions and diversify a household's candidate choices."""
from collections import Counter

from domain import audience, budget, sessions
from domain.sessions import error, integer, pick, token

BATCH_TTL = 100


def excluded(home, event):
    if home["step_free"] and not event["step_free"]:
        return "venue_access"
    if home["wants_caption"] and not event["captioned"] and event["language"] != "silent":
        return "caption_required"
    if event["language"] not in (home["locale"], "silent") and not event["captioned"]:
        return "language"
    if event["seats"] < home["audience_size"]:
        return "party_capacity"
    return None


def attraction(home, event, interests, now):
    match = interests.get(event["activity"], 8)
    closeness = 35 if home["district"] == event["district"] else 0
    recency = max(0, 28 - (event["starts"] - now) // 14400)
    return match + closeness + recency


def shortlist(items, limit):
    remaining = list(items)
    ordered = []
    activities, venues = Counter(), Counter()
    while remaining and len(ordered) < limit:
        def adjusted(pair):
            row, base = pair
            return (-(base - 55 * venues[row["venue"]] - 36 * activities[row["activity"]]),
                    row["starts"], row["screening"])

        event, value = min(remaining, key=adjusted)
        remaining.remove((event, value))
        if venues[event["venue"]] >= 2 or activities[event["activity"]] >= 2:
            continue
        ordered.append((event, value))
        venues.update((event["venue"],))
        activities.update((event["activity"],))
    return ordered


def compatible_preview(candidates, allowance):
    """Suggest a jointly feasible send set without claiming the remaining quota."""
    proposed = []
    programmes = set()
    for candidate in candidates:
        if len(proposed) >= allowance:
            break
        if candidate["programme"] in programmes:
            continue
        if any(other["starts"] < candidate["ends"] and other["ends"] > candidate["starts"]
               for other in proposed):
            continue
        proposed.append(candidate)
        programmes.add(candidate["programme"])
    return [entry["screening"] for entry in proposed]


def historic(conn, saved, *, exclusion=None):
    options = conn.execute("""
        SELECT s.screening,s.title,s.programme,s.venue,s.activity,s.starts,s.ends,o.relevance
        FROM invitation_options o JOIN screenings s ON s.screening=o.screening
        WHERE o.batch=? AND s.revision=o.revision AND s.status='announced' ORDER BY o.position
    """, (saved["batch"],))
    now = sessions.now()
    home = audience.home(conn, saved["household"])
    problem, grant = audience.eligible(conn, saved["household"], saved["channel"], now)
    remaining = None
    if problem is None:
        if grant["revision"] != saved["consent_revision"] or home["revision"] != saved["household_revision"]:
            problem = "batch_profile_changed"
        elif now >= saved["expires_at"]:
            problem = "batch_expired"
        else:
            remaining = budget.balance(conn, home, grant, now)
            if not remaining["allowed_now"]:
                problem = "fatigue_exhausted"
    candidates = [] if problem else [
        dict(row) for row in options if row["starts"] - now >= budget.LEAD_SECONDS
        and budget.duplicate(conn, home, row, now) is None
    ]
    return {"batch": saved["batch"], "household": saved["household"], "channel": saved["channel"],
            "expires_at": saved["expires_at"], "status": "ready" if candidates else "hold",
            "restriction": problem or (None if candidates else "no_eligible_screenings"),
            "remaining": remaining, "candidates": candidates, "excluded": exclusion or {},
            "coherent_send_set": compatible_preview(candidates, remaining["allowed_now"]) if remaining else []}


def recommend(conn, body, role):
    batch_ref = token(body.get("batch"), "batch")
    household = token(body.get("household"), "household")
    channel = pick(body.get("channel"), "channel", audience.CHANNELS)
    horizon = integer(body.get("horizon_days", 7), "horizon_days", 1, 14)
    limit = integer(body.get("limit", 5), "limit", 1, 10)
    home = audience.home(conn, household)
    now = sessions.now()
    prior = conn.execute("SELECT * FROM recommendation_batches WHERE batch=?", (batch_ref,)).fetchone()
    if prior:
        if (prior["household"], prior["channel"], prior["horizon_days"], prior["result_limit"]) != (
            household, channel, horizon, limit
        ):
            error("Batch reference already records different outreach criteria", "batch_reuse", 409)
        return historic(conn, prior)
    reason, grant = audience.eligible(conn, household, channel, now)
    if reason:
        return {"batch": batch_ref, "household": household, "channel": channel,
                "status": "hold", "restriction": reason, "candidates": []}
    cap = budget.balance(conn, home, grant, now)
    if not cap["allowed_now"]:
        return {"batch": batch_ref, "household": household, "channel": channel, "remaining": cap,
                "status": "hold", "restriction": "fatigue_exhausted", "candidates": []}
    preferences = dict(conn.execute("SELECT activity,affinity FROM interest_topics WHERE household=?", (household,)))
    candidates = []
    exclusions = Counter()
    for event in sessions.opportunities(conn, now + budget.LEAD_SECONDS, now + horizon * budget.DAY):
        issue = excluded(home, event) or budget.duplicate(conn, home, event, now)
        if issue:
            exclusions[issue] += 1
        else:
            candidates.append((event, attraction(home, event, preferences, now)))
    expires_at = min(now + BATCH_TTL, grant["ends"])
    conn.execute("INSERT INTO recommendation_batches VALUES(?,?,?,?,?,?,?,?,?)", (
        batch_ref, household, home["revision"], channel, grant["revision"], now, expires_at, horizon, limit,
    ))
    conn.executemany("INSERT INTO invitation_options VALUES(?,?,?,?,?)", [
        (batch_ref, row["screening"], row["revision"], rank, score)
        for rank, (row, score) in enumerate(shortlist(candidates, limit), 1)
    ])
    return historic(conn, budget.batch(conn, batch_ref), exclusion=dict(exclusions))


def saved_batch(conn, body, role):
    reference = token(body.get("batch"), "batch")
    return historic(conn, budget.batch(conn, reference))
