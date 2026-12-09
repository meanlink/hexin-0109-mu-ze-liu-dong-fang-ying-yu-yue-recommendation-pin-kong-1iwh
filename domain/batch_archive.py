"""Durable per-batch artifact archive.

Candidate batches are first-class SQLite records (transactional and idempotent
by batch reference).  This module additionally writes each issued batch as a
versioned JSON artifact next to the database so an interrupted write can be
reopened with the last complete old version and retrying the same batch
number never accumulates duplicate slots.
"""
import json
import os
from pathlib import Path

from domain import budget, sessions
from domain.sessions import error, token
from runtime import atomic


def default_directory(conn=None):
    configured = os.environ.get("SERVICE_BATCH_DIR")
    if configured:
        return Path(configured)
    if conn is not None:
        try:
            row = conn.execute("PRAGMA database_list").fetchone()
            # PRAGMA database_list columns: seq, name, file
            database_file = row[2] if row else None
            if database_file and database_file != ":memory:":
                return Path(database_file).resolve().parent / "batches"
        except Exception:
            pass
    return Path("data") / "batches"


class BatchArchive:
    """One JSON artifact per batch number with a retained ``.prev`` copy."""

    def __init__(self, directory=None):
        self.directory = Path(directory) if directory is not None else default_directory()
        self.directory.mkdir(parents=True, exist_ok=True)

    def artifact_path(self, batch):
        # Batch references already match [A-Z][A-Z0-9-]{1,49}, so the id is a
        # safe single path component.
        return self.directory / f"{batch}.json"

    @staticmethod
    def slot_signature(document):
        return tuple((int(slot["position"]), slot["screening"]) for slot in document.get("slots", []))

    def save(self, batch, document):
        batch = token(batch, "batch")
        document = dict(document)
        document["batch"] = batch
        path = self.artifact_path(batch)
        incoming = self.slot_signature(document)
        existing, source = atomic.read_last_complete(path)
        if (
            existing is not None
            and existing.get("batch") == batch
            and self.slot_signature(existing) == incoming
        ):
            # Retry of the same batch number with the same slot set: no new
            # version and, crucially, no additional vacant slots.
            return {
                "batch": batch, "idempotent": True,
                "version": int(existing.get("version", 1)),
                "slot_count": len(incoming), "source": source.name if source else "current",
                "path": str(path),
            }
        version = int(existing.get("version", 0)) + 1 if existing is not None else 1
        document["version"] = version
        document["saved_at"] = sessions.now()
        atomic.atomic_write_json(path, document, keep_previous=True)
        return {
            "batch": batch, "idempotent": False, "version": version,
            "slot_count": len(incoming), "source": "current", "path": str(path),
        }

    def load(self, batch):
        document, _source = atomic.read_last_complete(self.artifact_path(token(batch, "batch")))
        return document

    def reopen(self):
        """Open a fresh handle to the same directory, as after a process restart."""
        return BatchArchive(self.directory)


def build_artifact(conn, batch_reference):
    saved = budget.batch(conn, batch_reference)
    options = conn.execute("""
        SELECT o.position, o.screening, o.relevance, o.revision AS option_revision,
               s.title, s.programme, s.activity, s.language, s.starts, s.ends,
               s.captioned, s.seats, s.status
        FROM invitation_options o JOIN screenings s ON s.screening = o.screening
        WHERE o.batch=? ORDER BY o.position
    """, (batch_reference,)).fetchall()
    frozen = conn.execute("SELECT combo_json FROM batch_send_sets WHERE batch=?",
                          (batch_reference,)).fetchone()
    household = conn.execute("SELECT score_scale,ordinal_fingerprint FROM households WHERE household=?",
                             (saved["household"],)).fetchone()
    return {
        "batch": batch_reference,
        "household": saved["household"],
        "channel": saved["channel"],
        "criteria": {
            "horizon_days": saved["horizon_days"],
            "result_limit": saved["result_limit"],
            "household_revision": saved["household_revision"],
            "consent_revision": saved["consent_revision"],
        },
        "score_scale": household["score_scale"] if household else None,
        "ordinal_fingerprint": household["ordinal_fingerprint"] if household else None,
        "issued_at": saved["issued_at"],
        "expires_at": saved["expires_at"],
        "slots": [
            {
                "position": row["position"],
                "screening": row["screening"],
                "title": row["title"],
                "programme": row["programme"],
                "activity": row["activity"],
                "language": row["language"],
                "starts": row["starts"],
                "ends": row["ends"],
                "captioned": row["captioned"],
                "seats": row["seats"],
                "screening_status": row["status"],
                "screening_revision": row["option_revision"],
                "relevance": row["relevance"],
            }
            for row in options
        ],
        "coherent_send_set": json.loads(frozen["combo_json"]) if frozen else None,
    }


def archive_batch(conn, body, role):
    batch_reference = token(body.get("batch"), "batch")
    budget.batch(conn, batch_reference)  # 404 unless the batch was generated
    document = build_artifact(conn, batch_reference)
    directory = body.get("archive_dir") or default_directory(conn)
    if directory is not None and not isinstance(directory, (str, Path)):
        error("archive_dir must be a directory path")
    archive = BatchArchive(directory)
    result = archive.save(batch_reference, document)
    return {
        **result,
        "slots": [slot["screening"] for slot in document["slots"]],
        "coherent_send_set": document["coherent_send_set"],
        "household": document["household"],
        "channel": document["channel"],
    }
