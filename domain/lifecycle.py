"""Mid-course preference corrections and immutable-batch slot reconciliation.

When preferences are corrected while a batch is already being worked, the
first slot that already holds a quota reservation is pinned to its invitation
and is never replaced by a re-ranking.  Every remaining slot is re-evaluated
against the current profile, consent, schedule, duplicate and quota state and
returns an explicit ``sendable`` flag plus a stable machine-readable reason.
"""
import hashlib
import json

from domain import audience, budget, recommending, sessions
from domain.sessions import error, token

PINNED_REASON = "reserved_first_pinned"
SENDABLE_REASON = "eligible_now"

REASON_DETAILS = {
    "venue_access": "Household requires a step-free venue",
    "caption_required": "Household requires captioned screenings",
    "language": "Screening language is outside the household locale",
    "party_capacity": "Venue seats fewer than the household party",
    "screening_duplicate": "This household already has an invitation for this screening",
    "programme_already_invited": "This programme was already invited to the household today",
    "household_show_overlap": "Another invited screening overlaps this time interval",
    "fatigue_exhausted": "Household or channel sending allowance is exhausted",
    "batch_expired": "The recommendation batch has expired",
    "consent_missing": "No granted channel consent is on record",
    "consent_window_closed": "Channel consent is outside its valid window",
    "screening_unavailable": "Screening was cancelled, revised or is too close to start",
    "unknown_scale": "Survey scale is not registered",
}


def payload_digest(body):
    return hashlib.sha256(
        json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def slot_events(conn, batch_reference):
    return conn.execute("""
        SELECT o.position, o.screening, o.revision AS option_revision,
               s.screening AS screening_id, s.title, s.programme, s.activity, s.language,
               s.starts, s.ends, s.captioned, s.seats, s.revision AS screening_revision,
               s.status, v.district, v.step_free
        FROM invitation_options o
        JOIN screenings s ON s.screening = o.screening
        JOIN venues v ON v.venue = s.venue
        WHERE o.batch=? ORDER BY o.position
    """, (batch_reference,)).fetchall()


def active_attempt(attempt, now):
    if attempt["state"] in ("dispatching", "sent", "ambiguous"):
        return True
    return attempt["state"] == "reserved" and attempt["expires_at"] > now


def evaluate_slot(conn, home, event, option, now, consent_problem, quota, batch_expired):
    """Return (verdict, sendable, reason, detail) for one non-pinned slot."""
    if batch_expired:
        return "blocked", False, "batch_expired", REASON_DETAILS["batch_expired"]
    if consent_problem:
        return "blocked", False, consent_problem, REASON_DETAILS.get(consent_problem, consent_problem)
    if event["status"] != "announced" or event["screening_revision"] != option["option_revision"]:
        return "blocked", False, "screening_unavailable", REASON_DETAILS["screening_unavailable"]
    if event["starts"] - now < budget.LEAD_SECONDS:
        return "blocked", False, "screening_unavailable", REASON_DETAILS["screening_unavailable"]
    issue = recommending.excluded(home, event)
    if issue:
        return "blocked", False, issue, REASON_DETAILS.get(issue, issue)
    conflict = budget.duplicate(conn, home, event, now)
    if conflict:
        return "blocked", False, conflict, REASON_DETAILS.get(conflict, conflict)
    if quota is not None and quota["allowed_now"] == 0:
        return "blocked", False, "fatigue_exhausted", REASON_DETAILS["fatigue_exhausted"]
    return "sendable", True, SENDABLE_REASON, "Meets accessibility, schedule, duplicate and quota checks"


def _slot_view(option, *, verdict, sendable, reason, detail, attempt):
    return {
        "position": option["position"],
        "screening": option["screening"],
        "title": option["title"],
        "programme": option["programme"],
        "activity": option["activity"],
        "starts": option["starts"],
        "ends": option["ends"],
        "verdict": verdict,
        "sendable": bool(sendable),
        "reason": reason,
        "detail": detail,
        "invitation": attempt["invitation"] if attempt is not None else None,
        "state": attempt["state"] if attempt is not None else None,
    }


def build_slot_review(conn, batch_reference, *, correction=None, persist=False):
    saved = budget.batch(conn, batch_reference)
    now = sessions.now()
    home = audience.home(conn, saved["household"])
    consent_problem, grant = audience.eligible(conn, saved["household"], saved["channel"], now)
    quota = budget.balance(conn, home, grant, now) if consent_problem is None else None
    options = slot_events(conn, batch_reference)
    attempts = conn.execute(
        "SELECT * FROM invitation_attempts WHERE batch=? ORDER BY charged_at,invitation",
        (batch_reference,),
    ).fetchall()
    attempts_by_screening = {}
    for attempt in attempts:
        attempts_by_screening.setdefault(attempt["screening"], attempt)

    pinned_position = None
    for option in options:
        attempt = attempts_by_screening.get(option["screening"])
        if attempt is not None and active_attempt(attempt, now):
            pinned_position = option["position"]
            break

    batch_expired = now >= saved["expires_at"]
    slots = []
    pinned_view = None
    counts = {"pinned": 0, "sendable": 0, "blocked": 0}
    for option in options:
        attempt = attempts_by_screening.get(option["screening"])
        if option["position"] == pinned_position:
            counts["pinned"] += 1
            pinned_view = {
                "position": option["position"],
                "screening": option["screening"],
                "programme": option["programme"],
                "invitation": attempt["invitation"],
                "state": attempt["state"],
                "kept": True,
                "replaced": False,
                "reason": PINNED_REASON,
                "detail": "First slot holding quota is pinned to its existing invitation",
            }
            slots.append(_slot_view(
                option, verdict="pinned", sendable=True, reason=PINNED_REASON,
                detail=pinned_view["detail"], attempt=attempt,
            ))
            continue
        verdict, sendable, reason, detail = evaluate_slot(
            conn, home, option, option, now, consent_problem, quota, batch_expired,
        )
        counts[verdict] += 1
        slots.append(_slot_view(option, verdict=verdict, sendable=sendable, reason=reason,
                                detail=detail, attempt=attempt))

    report = {
        "batch": batch_reference,
        "household": saved["household"],
        "channel": saved["channel"],
        "correction": correction,
        "reviewed_at": now,
        "pinned": pinned_view,
        "slots": slots,
        "summary": {"total_slots": len(slots), **counts},
        "current_remaining": quota,
        "restriction": consent_problem or ("batch_expired" if batch_expired else None),
    }
    if persist and correction is not None:
        conn.execute("DELETE FROM batch_slot_reviews WHERE correction=? AND batch=?",
                     (correction, batch_reference))
        conn.executemany("""
            INSERT INTO batch_slot_reviews
                (correction,batch,position,screening,invitation,verdict,sendable,reason,detail,reviewed_at)
            VALUES(?,?,?,?,?,?,?,?,?,?)
        """, [
            (correction, batch_reference, slot["position"], slot["screening"], slot["invitation"],
             slot["verdict"], 1 if slot["sendable"] else 0, slot["reason"], slot["detail"], now)
            for slot in slots
        ])
    return report


def load_slot_review(conn, correction_row):
    rows = conn.execute("""
        SELECT * FROM batch_slot_reviews WHERE correction=? AND batch=? ORDER BY position
    """, (correction_row["correction"], correction_row["batch"])).fetchall()
    batch = conn.execute("SELECT channel FROM recommendation_batches WHERE batch=?",
                         (correction_row["batch"],)).fetchone()
    slots = [{
        "position": row["position"], "screening": row["screening"],
        "invitation": row["invitation"], "verdict": row["verdict"],
        "sendable": bool(row["sendable"]), "reason": row["reason"], "detail": row["detail"],
        "state": None,
    } for row in rows]
    pinned = next((slot for slot in slots if slot["verdict"] == "pinned"), None)
    return {
        "batch": correction_row["batch"],
        "household": correction_row["household"],
        "channel": batch["channel"] if batch is not None else None,
        "correction": correction_row["correction"],
        "reviewed_at": correction_row["created_at"],
        "pinned": pinned,
        "slots": slots,
        "summary": {
            "total_slots": len(slots),
            "pinned": sum(1 for s in slots if s["verdict"] == "pinned"),
            "sendable": sum(1 for s in slots if s["verdict"] == "sendable"),
            "blocked": sum(1 for s in slots if s["verdict"] == "blocked"),
        },
        "replayed": True,
    }


def correct_preferences(conn, body, role):
    correction = token(body.get("correction"), "correction")
    batch_reference = body.get("batch")
    if batch_reference is not None:
        batch_reference = token(batch_reference, "batch")
    digest = payload_digest(body)
    prior = conn.execute("SELECT * FROM preference_corrections WHERE correction=?",
                         (correction,)).fetchone()
    if prior is not None:
        if prior["payload_digest"] != digest or (prior["batch"] or None) != batch_reference:
            error("Correction witness already confirms a different preference change",
                  "correction_reuse", 409)
        return {"correction": correction, "status": "corrected", "replayed": True,
                "slot_review": load_slot_review(conn, prior)}
    card = audience.save_profile(conn, body, role, forced_kind="corrected", correction_ref=correction)
    new_revision = card["household"]["revision"]
    conn.execute("""
        INSERT INTO preference_corrections
            (correction,household,batch,previous_revision,new_revision,kind,payload_digest,created_at)
        VALUES(?,?,?,?,?,'corrected',?,?)
    """, (correction, card["household"]["household"], batch_reference,
          new_revision - 1, new_revision, digest, sessions.now()))
    review = build_slot_review(conn, batch_reference, correction=correction, persist=True) \
        if batch_reference is not None else None
    return {
        "correction": correction,
        "status": "corrected",
        "replayed": False,
        "household": card["household"],
        "interests": card["interests"],
        "channels": card["channels"],
        "profile_kind": card["profile_kind"],
        "score_scale": card["score_scale"],
        "ordinal_fingerprint": card["ordinal_fingerprint"],
        "slot_review": review,
    }


def slot_review_command(conn, body, role):
    batch_reference = token(body.get("batch"), "batch")
    correction = body.get("correction")
    if correction:
        correction = token(correction, "correction")
        prior = conn.execute("SELECT * FROM preference_corrections WHERE correction=?",
                             (correction,)).fetchone()
        if prior is None:
            error("Unknown correction witness", "unknown_correction", 404)
        if prior["batch"] != batch_reference:
            error("Correction witness belongs to a different batch", "correction_batch_mismatch", 409)
        return load_slot_review(conn, prior)
    return build_slot_review(conn, batch_reference)
