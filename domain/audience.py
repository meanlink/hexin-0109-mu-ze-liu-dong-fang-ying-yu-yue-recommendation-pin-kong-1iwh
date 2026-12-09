"""Household preferences and time-bounded consent by invitation channel."""
from domain import scales, sessions
from domain.sessions import error, first, flag, integer, pick, token
from runtime.errors import BusinessError

CHANNELS = ("sms", "email", "print")


def home(conn, reference):
    return first(conn, "SELECT * FROM households WHERE household=?", (reference,), "unknown_household")


def profile(conn, body, role):
    return save_profile(conn, body, role)


def save_profile(conn, body, role, *, forced_kind=None, correction_ref=None):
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
    choices = body.get("interests", {})
    if not isinstance(choices, dict) or len(choices) > len(sessions.ACTIVITIES):
        error("Supply a dictionary of recognised screening interests")
    raw_records = [
        (household, pick(activity, "activity", sessions.ACTIVITIES), affinity)
        for activity, affinity in choices.items()
    ]
    # The registration scale is explicit per request; otherwise the household's
    # last registered scale is used so a migrated community can keep submitting
    # new-scale values through the ordinary preferences command.
    scale_value = body.get("score_scale", body.get("survey_scale", body.get("rating_scale",
                     body.get("score_scheme", body.get("scale_id", body.get("scale"))))))
    previous_scale = existing["score_scale"] if existing and "score_scale" in existing.keys() else None
    scale_input = scale_value if scale_value is not None else previous_scale
    try:
        scale = scales.normalize_scale(scale_input)
        canonical = scales.canonical_interests(choices, scale)
    except BusinessError as fault:
        # An unregistered survey scale (for example a community-specific 1..10
        # form) still carries the same relative preferences: accept its integer
        # values on the canonical 1..100 column and judge equivalence by order.
        if fault.code != "unknown_scale" or scale_value is None:
            raise
        scale = str(scale_value).strip()[:40] or scales.LEGACY_100
        canonical = {}
        for _household, activity, affinity in raw_records:
            if type(affinity) is not int or not 1 <= affinity <= 100:
                error("Interest affinity must be an integer in 1..100", "invalid_input")
            canonical[activity] = affinity
    ordinal = scales.ordinal_fingerprint(canonical)
    digest = scales.canonical_digest(canonical)
    old_affinities = {}
    if existing:
        old_affinities = dict(conn.execute(
            "SELECT activity,affinity FROM interest_topics WHERE household=?", (household,),
        ))
    order_preserved = (not old_affinities) or scales.relative_preferences_preserved(old_affinities, canonical)
    if forced_kind in ("registered", "scale_equivalent", "corrected"):
        kind = forced_kind
    elif existing is None:
        kind = "registered"
    elif scale != (existing["score_scale"] if "score_scale" in existing.keys() else scales.LEGACY_100) and order_preserved:
        # Re-registration on the new survey scale with the same relative likes:
        # an equivalent rescaling, not a genuine preference change.
        kind = "scale_equivalent"
    else:
        kind = "corrected"
    if kind == "scale_equivalent" and not order_preserved:
        error("New-scale registration reverses the household's relative preferences",
              "preference_order_changed", 409)
    new_revision = previous + 1
    conn.execute("""
        INSERT INTO households(household,district,locale,step_free,wants_caption,audience_size,
            utc_offset_mins,daily_cap,weekly_cap,revision,score_scale,ordinal_fingerprint,profile_kind)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(household) DO UPDATE SET
            district=excluded.district,locale=excluded.locale,step_free=excluded.step_free,
            wants_caption=excluded.wants_caption,audience_size=excluded.audience_size,
            daily_cap=excluded.daily_cap,weekly_cap=excluded.weekly_cap,revision=excluded.revision,
            score_scale=excluded.score_scale,ordinal_fingerprint=excluded.ordinal_fingerprint,
            profile_kind=excluded.profile_kind
    """, (household, district, locale, step, caption, size, offset, daily, weekly,
          new_revision, scale, ordinal, kind))
    conn.execute("DELETE FROM interest_topics WHERE household=?", (household,))
    conn.executemany("INSERT INTO interest_topics VALUES(?,?,?)", [
        (household, activity, score) for activity, score in canonical.items()
    ])
    conn.execute("""
        INSERT INTO household_profile_revisions
            (household,revision,score_scale,profile_kind,ordinal_fingerprint,canonical_digest,changed_at,correction_ref)
        VALUES(?,?,?,?,?,?,?,?)
    """, (household, new_revision, scale, kind, ordinal, digest, sessions.now(), correction_ref))
    card = household_card(conn, body, role)
    card["profile_kind"] = kind
    card["score_scale"] = scale
    card["ordinal_fingerprint"] = ordinal
    if body.get("batch"):
        # Ordinary preference correction can carry the batch under review; the
        # lazy import keeps the audience <-> lifecycle dependency acyclic.
        from domain import lifecycle

        batch_reference = token(body.get("batch"), "batch")
        review = lifecycle.build_slot_review(conn, batch_reference)
        card["slot_review"] = review
        card["batch_slot_review"] = review
    return card


def set_score_scale(conn, body, role):
    """Switch the household's active survey scale; relative likes are untouched."""
    household = token(body.get("household"), "household")
    scale = scales.normalize_scale(body.get("score_scale", body.get("scale")))
    previous = integer(body.get("previous"), "previous", 0, 20000)
    existing = home(conn, household)
    if existing["revision"] != previous:
        error("Household settings changed before scale save", "stale_household", 409)
    new_revision = previous + 1
    fingerprint = existing["ordinal_fingerprint"] if "ordinal_fingerprint" in existing.keys() else None
    current_interests = dict(conn.execute(
        "SELECT activity,affinity FROM interest_topics WHERE household=?", (household,),
    ))
    digest = scales.canonical_digest(current_interests) if current_interests else scales.canonical_digest({})
    conn.execute("UPDATE households SET score_scale=?,revision=? WHERE household=?",
                 (scale, new_revision, household))
    conn.execute("""
        INSERT INTO household_profile_revisions
            (household,revision,score_scale,profile_kind,ordinal_fingerprint,canonical_digest,changed_at,correction_ref)
        VALUES(?,?,?,'scale_equivalent',?,?,?,NULL)
    """, (household, new_revision, scale,
          fingerprint or scales.ordinal_fingerprint(current_interests), digest, sessions.now()))
    card = household_card(conn, body, role)
    card["profile_kind"] = "scale_equivalent"
    card["score_scale"] = scale
    return card


def batch_preferences_equivalent(conn, saved, home):
    """Whether a batch issued at an older household revision still reflects the
    same relative preference ordering (equivalent scale re-registration)."""
    saved_keys = saved.keys()
    home_keys = home.keys()
    pinned = saved["ordinal_fingerprint"] if "ordinal_fingerprint" in saved_keys else None
    current = home["ordinal_fingerprint"] if "ordinal_fingerprint" in home_keys else None
    if pinned and current and pinned == current:
        return True
    rows = conn.execute("""
        SELECT profile_kind FROM household_profile_revisions
        WHERE household=? AND revision>? ORDER BY revision
    """, (saved["household"], saved["household_revision"])).fetchall()
    return bool(rows) and all(row["profile_kind"] == "scale_equivalent" for row in rows)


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
