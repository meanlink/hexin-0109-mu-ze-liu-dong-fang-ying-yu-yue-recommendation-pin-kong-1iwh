"""Prevent pending invitations and hand already-exposed audiences into venue triage."""
from domain import budget, sessions
from domain.sessions import error, first, token

RESPONSE = {
    "reserved": "release_unsent",
    "dispatching": "verify_provider",
    "ambiguous": "verify_provider",
    "sent": "update_venue_notice",
}


def records(conn, event):
    rows = conn.execute("""
        SELECT t.*,a.state AS current_delivery_state,a.channel
        FROM cancellation_triage t JOIN invitation_attempts a ON a.invitation=t.invitation
        WHERE t.screening=? ORDER BY opened_at,invitation
    """, (event["screening"],))
    return {"screening": event["screening"], "cancellation": event["cancellation"],
            "triage": [dict(row) for row in rows]}


def sweep(conn, body, role):
    screening = token(body.get("screening"), "screening")
    witness = token(body.get("cancellation"), "cancellation")
    event = sessions.show(conn, screening)
    if event["status"] != "cancelled" or event["cancellation"] != witness:
        error("Cancellation docket must match the final screening decision", "wrong_cancellation", 409)
    now = sessions.now()
    budget.expire(conn, now)
    affected = conn.execute("""
        SELECT invitation,state FROM invitation_attempts
        WHERE screening=? AND state IN ('reserved','dispatching','sent','ambiguous') ORDER BY invitation
    """, (screening,)).fetchall()
    for invitation, state in affected:
        response = RESPONSE[state]
        entered = conn.execute("""
            INSERT INTO cancellation_triage VALUES(?,?,?,?,?,?,NULL,NULL)
            ON CONFLICT(invitation) DO NOTHING
        """, (invitation, screening, witness, state, response, now)).rowcount
        if entered and state == "reserved":
            conn.execute("UPDATE invitation_attempts SET state='stopped' WHERE invitation=? AND state='reserved'",
                         (invitation,))
    return records(conn, event)


def complete(conn, body, role):
    invitation = token(body.get("invitation"), "invitation")
    reference = token(body.get("venue_notice_ref"), "venue_notice_ref")
    triage = first(conn, "SELECT * FROM cancellation_triage WHERE invitation=?", (invitation,), "unknown_triage")
    attempt = budget.attempt(conn, invitation)
    if triage["response"] == "release_unsent":
        error("Unsent invitation was already stopped; no venue notice is required", "already_suppressed", 409)
    if attempt["state"] in ("dispatching", "ambiguous"):
        error("Verify the provider outcome before closing cancellation triage", "provider_confirmation_required", 409)
    if triage["cleared_at"] is not None and triage["venue_notice_ref"] != reference:
        error("Venue follow-up already confirmed under a different docket", "triage_closed", 409)
    conn.execute("""
        UPDATE cancellation_triage SET cleared_at=?,venue_notice_ref=? WHERE invitation=? AND cleared_at IS NULL
    """, (sessions.now(), reference, invitation))
    return dict(first(conn, "SELECT * FROM cancellation_triage WHERE invitation=?", (invitation,), "unknown_triage"))


def read(conn, body, role):
    screening = token(body.get("screening"), "screening")
    return records(conn, sessions.show(conn, screening))
