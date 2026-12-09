"""Touring film locations, audience accessibility and versioned screenings."""
from dataclasses import dataclass
import re
import time

from runtime.errors import BusinessError

ACTIVITIES = ("documentary", "family", "shorts", "animation", "discussion")
LANGUAGES = ("zh", "en", "es", "silent")


def now():
    return int(time.time())


def error(detail, code="invalid_input", status=400):
    raise BusinessError(detail, status, code=code)


def token(value, label):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Z][A-Z0-9-]{1,49}", value):
        error(f"{label} needs a valid circulation reference")
    return value


def integer(value, label, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        error(f"{label} must be an integer in {minimum}..{maximum}")
    return value


def note(value, label, limit=160):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\x00" in value:
        error(f"{label} must contain readable text up to {limit} characters")
    return value.strip()


def pick(value, label, choices):
    if value not in choices:
        error(f"Unknown {label}")
    return value


def flag(value, label):
    if type(value) is not bool:
        error(f"{label} needs a Boolean value")
    return int(value)


def first(conn, statement, params, missing):
    row = conn.execute(statement, params).fetchone()
    if row is None:
        error("No corresponding touring cinema record", missing, 404)
    return row


def venue(conn, site):
    return first(conn, "SELECT * FROM venues WHERE venue=?", (site,), "unknown_venue")


def show(conn, event):
    return first(conn, "SELECT * FROM screenings WHERE screening=?", (event,), "unknown_screening")


def register(conn, body, role):
    reference = token(body.get("venue"), "venue")
    district = token(body.get("district"), "district")
    label = note(body.get("label"), "label", 80)
    chairs = integer(body.get("capacity"), "capacity", 8, 2000)
    wheelchair = flag(body.get("step_free"), "step_free")
    limit = integer(body.get("licensed_until"), "licensed_until", 1, 4_000_000_000)
    params = reference, district, label, chairs, wheelchair, limit
    conn.execute("INSERT INTO venues VALUES(?,?,?,?,?,?) ON CONFLICT(venue) DO NOTHING", params)
    saved = venue(conn, reference)
    if tuple(saved) != params:
        error("Venue reference is bound to a different tour site or permit", "venue_bound", 409)
    return dict(saved)


@dataclass(frozen=True)
class Slot:
    activity: str
    language: str
    title: str
    starts: int
    ends: int
    captioned: int
    seats: int

    @classmethod
    def read(cls, body):
        starts = integer(body.get("starts"), "starts", 1, 4_000_000_000)
        return cls(
            pick(body.get("activity"), "activity", ACTIVITIES),
            pick(body.get("language"), "language", LANGUAGES),
            note(body.get("title"), "title", 100),
            starts,
            integer(body.get("ends"), "ends", starts + 1, starts + 21600),
            flag(body.get("captioned"), "captioned"),
            integer(body.get("seats"), "seats", 1, 2000),
        )


def publish(conn, body, role):
    identifier = token(body.get("screening"), "screening")
    site = token(body.get("venue"), "venue")
    film = token(body.get("programme"), "programme")
    previous = integer(body.get("previous"), "previous", 0, 20000)
    proposed = Slot.read(body)
    hosting = venue(conn, site)
    if proposed.ends > hosting["licensed_until"] or proposed.seats > hosting["capacity"]:
        error("Show exceeds the venue's available capacity or licence", "venue_limit", 409)
    known = conn.execute("SELECT * FROM screenings WHERE screening=?", (identifier,)).fetchone()
    if known and (known["status"] != "announced" or known["programme"] != film):
        error("Cancelled show or replaced programme needs a fresh screening reference", "terminal_screening", 409)
    if (known["revision"] if known else 0) != previous:
        error("Screening changed before the latest announcement", "stale_screening", 409)
    if conn.execute("""
        SELECT 1 FROM screenings WHERE venue=? AND status='announced' AND screening!=?
        AND starts<? AND ends>?
    """, (site, identifier, proposed.ends, proposed.starts)).fetchone():
        error("Touring show overlaps existing projection on the same site", "venue_overlap", 409)
    conn.execute("""
        INSERT INTO screenings VALUES(?,?,?,?,?,?,?,?,?,?,?,'announced',NULL)
        ON CONFLICT(screening) DO UPDATE SET
           venue=excluded.venue, activity=excluded.activity, language=excluded.language,
           title=excluded.title, starts=excluded.starts, ends=excluded.ends,
           captioned=excluded.captioned, seats=excluded.seats, revision=excluded.revision
    """, (identifier, site, film, *vars(proposed).values(), previous + 1))
    return dict(show(conn, identifier))


def cancel(conn, body, role):
    identifier = token(body.get("screening"), "screening")
    reference = token(body.get("cancellation"), "cancellation")
    expected = integer(body.get("previous"), "previous", 1, 20000)
    entry = show(conn, identifier)
    if entry["status"] == "cancelled":
        if entry["cancellation"] == reference:
            return dict(entry)
        error("Screening already permanently cancelled", "terminal_screening", 409)
    if entry["revision"] != expected:
        error("Screening was revised since cancellation", "stale_screening", 409)
    conn.execute("UPDATE screenings SET status='cancelled',revision=revision+1,cancellation=? WHERE screening=?",
                 (reference, identifier))
    return dict(show(conn, identifier))


def opportunities(conn, start, end):
    return conn.execute("""
        SELECT s.*,v.label AS venue_name,v.district,v.step_free FROM screenings s
        JOIN venues v ON v.venue=s.venue
        WHERE s.status='announced' AND s.starts>=? AND s.starts<? ORDER BY s.starts,s.screening
    """, (start, end))


def programme_card(conn, body, role):
    reference = token(body.get("screening"), "screening")
    event = show(conn, reference)
    return {"screening": dict(event), "venue": dict(venue(conn, event["venue"])),
            "still_bookable": event["status"] == "announced" and event["starts"] > now()}
