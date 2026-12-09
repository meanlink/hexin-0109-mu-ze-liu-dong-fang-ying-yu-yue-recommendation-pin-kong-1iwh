"""One durable sender handoff and a receipt sequence for every attempted invitation."""
from domain import audience, budget, sessions
from domain.sessions import error, first, integer, pick, token

OUTCOMES = ("sent", "undelivered", "ambiguous")


def offer(conn, body, role):
    identity = token(body.get("invitation"), "invitation")
    reference = token(body.get("delivery_ref"), "delivery_ref")
    now = sessions.now()
    budget.expire(conn, now)
    attempt = budget.attempt(conn, identity)
    if attempt["handoff_ref"] is not None:
        if attempt["handoff_ref"] != reference:
            error("Invitation was already assigned to another sender", "double_handoff", 409)
        return {"invitation": identity, "delivery_ref": reference, "authorized": False,
                "state": attempt["state"], "detail": "handoff_recorded"}
    if attempt["state"] != "reserved":
        error("Invitation reservation is no longer active", "reservation_closed", 409)
    home, consent = budget.consent_and_profile(conn, attempt["household"], attempt["channel"], now)
    if home["revision"] != attempt["household_revision"] or consent["revision"] != attempt["consent_revision"]:
        error("Invitation approval requires current household and consent versions", "permission_changed", 409)
    show = sessions.show(conn, attempt["screening"])
    if show["status"] != "announced" or show["revision"] != attempt["screening_revision"] or (
        show["starts"] - now < budget.LEAD_SECONDS
    ):
        error("Screening changed before transport handoff", "screening_unavailable", 409)
    if issue := budget.duplicate(conn, home, show, now, exclude=identity):
        error("Another invite uses the same household event or time", issue, 409)
    if budget.balance(conn, home, consent, now, exclude=identity)["allowed_now"] == 0:
        error("No slot remains on the current delivery day", "fatigue_exhausted", 409)
    conn.execute("""
        UPDATE invitation_attempts SET charged_at=?,state='dispatching',handoff_ref=?,dispatched_at=?
        WHERE invitation=? AND state='reserved'
    """, (now, reference, now, identity))
    return {"invitation": identity, "delivery_ref": reference, "authorized": True, "household": home["household"],
            "channel": attempt["channel"], "screening": show["screening"], "screening_revision": show["revision"],
            "state": "dispatching"}


def reservation_stop(conn, body, role):
    identity = token(body.get("invitation"), "invitation")
    witness = token(body.get("witness"), "witness")
    event = budget.attempt(conn, identity)
    old = conn.execute("SELECT invitation FROM reservation_stops WHERE witness=?", (witness,)).fetchone()
    if old:
        if old["invitation"] != identity:
            error("Withdrawal witness refers to a distinct invitation", "witness_reuse", 409)
        return dict(event)
    if event["state"] != "reserved" or sessions.now() >= event["expires_at"]:
        error("Stopping is only valid before dispatch", "cannot_stop", 409)
    conn.execute("UPDATE invitation_attempts SET state='stopped' WHERE invitation=?", (identity,))
    conn.execute("INSERT INTO reservation_stops VALUES(?,?,?)", (witness, identity, sessions.now()))
    return dict(budget.attempt(conn, identity))


def observation(conn, attempt, now):
    issue, latest = audience.eligible(conn, attempt["household"], attempt["channel"], now)
    if issue or latest["revision"] != attempt["consent_revision"]:
        return "permission_changed_after_offer"
    show = sessions.show(conn, attempt["screening"])
    if show["status"] != "announced" or show["revision"] != attempt["screening_revision"]:
        return "screening_changed_after_offer"
    return "current"


def receipt(conn, body, role):
    receipt_ref = token(body.get("receipt"), "receipt")
    identity = token(body.get("invitation"), "invitation")
    delivery_ref = token(body.get("delivery_ref"), "delivery_ref")
    prior = integer(body.get("previous", 0), "previous", 0, 1)
    outcome = pick(body.get("outcome"), "outcome", OUTCOMES)
    event = budget.attempt(conn, identity)
    if event["handoff_ref"] != delivery_ref:
        error("Provider receipt must name the authorized handoff", "wrong_delivery_ref", 409)
    replay = conn.execute("SELECT * FROM invitation_receipts WHERE receipt=?", (receipt_ref,)).fetchone()
    if replay:
        if (replay["invitation"], replay["revision"], replay["delivery_ref"], replay["outcome"]) != (
            identity, prior + 1, delivery_ref, outcome
        ):
            error("Receipt reference already confirms another provider event", "receipt_reuse", 409)
        return dict(replay)
    latest = conn.execute("""
        SELECT * FROM invitation_receipts WHERE invitation=? ORDER BY revision DESC LIMIT 1
    """, (identity,)).fetchone()
    if (latest["revision"] if latest else 0) != prior:
        error("Provider outcome revision has already advanced", "stale_receipt", 409)
    if (latest and (event["state"] != "ambiguous" or outcome == "ambiguous")) or (
        latest is None and event["state"] != "dispatching"
    ):
        error("Provider cannot overwrite a final delivery decision", "terminal_receipt", 409)
    timestamp = sessions.now()
    conn.execute("INSERT INTO invitation_receipts VALUES(?,?,?,?,?,?,?)", (
        receipt_ref, identity, prior + 1, delivery_ref, outcome, timestamp, observation(conn, event, timestamp),
    ))
    conn.execute("UPDATE invitation_attempts SET state=? WHERE invitation=?", (outcome, identity))
    return dict(first(conn, "SELECT * FROM invitation_receipts WHERE receipt=?", (receipt_ref,), "unknown_receipt"))


def inspect(conn, body, role):
    identity = token(body.get("invitation"), "invitation")
    attempt = dict(budget.attempt(conn, identity))
    if attempt["state"] == "reserved" and attempt["expires_at"] <= sessions.now():
        attempt["state"] = "expired"
    delivery = conn.execute("SELECT * FROM invitation_receipts WHERE invitation=? ORDER BY revision", (identity,))
    return {"attempt": attempt, "receipts": [dict(receipt) for receipt in delivery]}


def review_outbox(conn, body, role):
    household = token(body.get("household"), "household")
    audience.home(conn, household)
    minutes = integer(body.get("age_minutes", 10), "age_minutes", 1, 1440)
    instead = conn.execute("""
        SELECT invitation,channel,state,handoff_ref,dispatched_at FROM invitation_attempts
        WHERE household=? AND state IN ('dispatching','ambiguous') AND dispatched_at<=?
        ORDER BY dispatched_at,invitation LIMIT 100
    """, (household, sessions.now() - minutes * 60))
    return {"household": household, "handshakes_needing_provider_confirmation": [dict(item) for item in instead]}
