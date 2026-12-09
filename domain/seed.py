"""A touring district festival with real consent windows and delivery bookkeeping."""
from domain import sessions
from domain.commands import OPERATIONS
from runtime.errors import BusinessError

HOME = {"household": "HOME-RIVER", "district": "WATERFRONT", "locale": "zh", "step_free": True,
        "wants_caption": True, "audience_size": 3, "utc_offset_mins": 480, "daily_cap": 2, "weekly_cap": 4,
        "interests": {"family": 90, "animation": 70, "documentary": 62}, "previous": 0}
ASK = {"batch": "DEMO-BATCH", "household": HOME["household"], "channel": "sms"}
FAMILY = "MORNING-01"
EMAIL = {**ASK, "batch": "ALT-BATCH", "channel": "email"}
BOOK = {"invitation": "INVITE-FAMILY", "batch": ASK["batch"], "screening": FAMILY}
OFFER = {"invitation": BOOK["invitation"], "delivery_ref": "VENDOR-FAMILY"}
RECEIPT = {**OFFER, "receipt": "SENT-FAMILY", "outcome": "sent", "previous": 0}


def run(conn, command, body, role="operator"):
    handler, roles = OPERATIONS[command]
    if role not in roles:
        sessions.error("Role cannot invoke operation", "forbidden", 403)
    return handler(conn, body, role)


def seed(conn):
    if conn.execute("SELECT 1 FROM service_metadata WHERE name='demo:tour-invites'").fetchone():
        return {"household": HOME["household"], "tour": "River schoolyard season"}
    now = sessions.now()
    for venue, label, district, step in (
        ("YARD", "River schoolyard", "WATERFRONT", True),
        ("PAVILION", "Wooden lane pavilion", "WATERFRONT", True),
        ("WAREHOUSE", "Chalk port warehouse", "DOCKLANDS", True),
        ("CLOCKHOUSE", "Clockhouse attic", "HILLSIDE", False),
    ):
        run(conn, "register-tour-venue", {"venue": venue, "label": label, "district": district,
                                        "step_free": step, "capacity": 70, "licensed_until": now + 30 * 86400},
            "admin")
    for identifier, title, programme, location, activity, delay, lang, caption in (
        (FAMILY, "沿河的邮包", "FILM-1", "YARD", "family", 3600, "zh", True),
        ("AFTERNOON-02", "柳条篮", "FILM-2", "PAVILION", "animation", 9600, "zh", True),
        ("EVENING-03", "染布手艺人", "FILM-3", "WAREHOUSE", "documentary", 15000, "zh", True),
        ("LATE-SHORT-04", "夜班望台", "FILM-4", "YARD", "shorts", 22000, "silent", False),
        ("ATTIC-05", "钟楼楼梯", "FILM-5", "CLOCKHOUSE", "family", 4600, "zh", True),
        ("FRENCH-06", "没有字幕的旅程", "FILM-6", "WAREHOUSE", "family", 4300, "en", False),
        ("REPEAT-07", "沿河的邮包重映", "FILM-1", "PAVILION", "family", 19000, "zh", True),
        ("RIVER-OVERLAP", "夜巡中的河狸", "FILM-8", "PAVILION", "documentary", 4100, "zh", True),
    ):
        run(conn, "publish-screening", {"screening": identifier, "title": title, "programme": programme,
                                        "venue": location, "activity": activity, "language": lang,
                                        "captioned": caption, "starts": now + delay, "ends": now + delay + 900,
                                        "seats": 36, "previous": 0})
    run(conn, "set-household-preferences", HOME)
    for channel, cap in (("sms", 1), ("email", 2)):
        run(conn, "add-channel-consent", {**ASK, "channel": channel, "consent_ref": f"RELEASE-{channel.upper()}",
                                          "starts": now - 900, "ends": now + 7 * 86400, "daily_cap": cap, "previous": 0})
    conn.execute("INSERT INTO service_metadata VALUES('demo:tour-invites','installed')")
    return {"household": HOME["household"], "tour": "River schoolyard season"}


def demo(conn):
    available = run(conn, "recommend-tour", ASK)
    held = run(conn, "reserve-invitation", BOOK)
    handoff = run(conn, "start-provider-handoff", OFFER)
    retry = run(conn, "start-provider-handoff", OFFER)
    dirty = None
    try:
        run(conn, "record-provider-receipt", {**RECEIPT, "delivery_ref": "WRONG-ID"})
    except BusinessError as fault:
        dirty = fault.payload()
    confirmed = run(conn, "record-provider-receipt", RECEIPT)
    echo = run(conn, "record-provider-receipt", RECEIPT)
    capped = run(conn, "recommend-tour", {**ASK, "batch": "SMS-PROPOSE-2"})
    alternate = run(conn, "recommend-tour", EMAIL)
    return {"recommendation": available, "reservation": held, "handoff": handoff, "repeated_handoff": retry,
            "dirty_receipt": dirty, "receipt": confirmed, "duplicate_receipt": echo, "exhausted": capped,
            "other_channel": alternate}
