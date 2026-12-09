"""Rank accessible nearby sessions and diversify a household's candidate choices."""
from collections import Counter
import json

from domain import audience, budget, scales, sessions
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
    # Lightweight records keep the greedy adjusted-key hot loop off sqlite3.Row
    # indexing while preserving the original greedy selection exactly.
    records = [
        {"row": event, "base": value, "venue": event["venue"],
         "activity": event["activity"], "starts": event["starts"],
         "screening": event["screening"]}
        for event, value in items
    ]
    remaining = records
    ordered = []
    activities, venues = Counter(), Counter()
    while remaining and len(ordered) < limit:
        best_index = 0
        best_key = None
        for index, record in enumerate(remaining):
            key = (
                -(record["base"] - 55 * venues[record["venue"]] - 36 * activities[record["activity"]]),
                record["starts"], record["screening"],
            )
            if best_key is None or key < best_key:
                best_key, best_index = key, index
        chosen = remaining.pop(best_index)
        if venues[chosen["venue"]] >= 2 or activities[chosen["activity"]] >= 2:
            # Diversity cap: the picked row is consumed/removed but not listed.
            continue
        ordered.append((chosen["row"], chosen["base"]))
        venues.update((chosen["venue"],))
        activities.update((chosen["activity"],))
    return ordered


def frozen_or_live_combo(conn, saved, candidates, remaining, *, freeze=False):
    """Return the issued joint-send combination, pinning it on first issuance."""
    row = conn.execute("SELECT combo_json FROM batch_send_sets WHERE batch=?",
                       (saved["batch"],)).fetchone()
    if row is not None:
        return json.loads(row["combo_json"]), True
    combo = compatible_preview(candidates, remaining["allowed_now"]) if remaining else []
    if freeze:
        conn.execute(
            "INSERT INTO batch_send_sets(batch,combo_json,frozen_at) VALUES(?,?,?)",
            (saved["batch"], json.dumps(combo, ensure_ascii=False, separators=(",", ":")), sessions.now()),
        )
        return combo, True
    return combo, False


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


def historic(conn, saved, *, exclusion=None, freeze_combo=False):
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
        if grant["revision"] != saved["consent_revision"]:
            problem = "batch_profile_changed"
        elif home["revision"] != saved["household_revision"] and not audience.batch_preferences_equivalent(
            conn, saved, home,
        ):
            problem = "batch_profile_changed"
        elif now >= saved["expires_at"]:
            problem = "batch_expired"
        else:
            remaining = budget.balance(conn, home, grant, now)
            if not remaining["allowed_now"]:
                problem = "fatigue_exhausted"
    attempt_rows = budget.consumed(conn, saved["household"], now) if problem is None else []
    candidates = [] if problem else [
        dict(row) for row in options if row["starts"] - now >= budget.LEAD_SECONDS
        and budget.duplicate(conn, home, row, now, rows=attempt_rows) is None
    ]
    combo, combo_frozen = frozen_or_live_combo(
        conn, saved, candidates, remaining, freeze=freeze_combo,
    ) if remaining is not None else ([], False)
    return {"batch": saved["batch"], "household": saved["household"], "channel": saved["channel"],
            "expires_at": saved["expires_at"], "status": "ready" if candidates else "hold",
            "restriction": problem or (None if candidates else "no_eligible_screenings"),
            "remaining": remaining, "candidates": candidates, "excluded": exclusion or {},
            "coherent_send_set": combo, "issued_send_set": combo, "send_set_pinned": combo_frozen}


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
    batch_fingerprint = scales.ordinal_fingerprint(preferences)
    candidates = []
    exclusions = Counter()
    attempt_rows = budget.consumed(conn, household, now)
    for event in sessions.opportunities(conn, now + budget.LEAD_SECONDS, now + horizon * budget.DAY):
        issue = excluded(home, event) or budget.duplicate(conn, home, event, now, rows=attempt_rows)
        if issue:
            exclusions[issue] += 1
        else:
            candidates.append((event, attraction(home, event, preferences, now)))
    expires_at = min(now + BATCH_TTL, grant["ends"])
    conn.execute("""
        INSERT INTO recommendation_batches(
            batch,household,household_revision,channel,consent_revision,issued_at,
            expires_at,horizon_days,result_limit,ordinal_fingerprint)
        VALUES(?,?,?,?,?,?,?,?,?,?)
    """, (
        batch_ref, household, home["revision"], channel, grant["revision"], now, expires_at, horizon, limit,
        batch_fingerprint,
    ))
    ranked = shortlist(candidates, limit)
    conn.executemany("INSERT INTO invitation_options VALUES(?,?,?,?,?)", [
        (batch_ref, row["screening"], row["revision"], rank, score)
        for rank, (row, score) in enumerate(ranked, 1)
    ])
    return historic(conn, budget.batch(conn, batch_ref), exclusion=dict(exclusions), freeze_combo=True)


def saved_batch(conn, body, role):
    reference = token(body.get("batch"), "batch")
    return historic(conn, budget.batch(conn, reference))
