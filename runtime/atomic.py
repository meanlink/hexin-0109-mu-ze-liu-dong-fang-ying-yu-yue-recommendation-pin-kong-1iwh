"""Crash-safe JSON file writes with a retained last-good previous version.

A write goes to a fixed ``<name>.staging`` file in the same directory (the
same staging convention used by the snapshot and health jobs), is fsynced,
and is then moved into place with ``os.replace`` (atomic on POSIX).  Before
the current document is replaced, the previous complete document is moved to
``<name>.prev``.  Any interruption therefore leaves either the complete new
document or the complete previous one readable; a torn staging file is never
read as a batch artifact.
"""
import json
import os
from pathlib import Path


def fsync_directory(directory):
    try:
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        fd = os.open(str(directory), flags)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def atomic_write_bytes(path, data, *, keep_previous=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_name(path.name + ".staging")
    try:
        with open(staging, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if keep_previous and path.exists():
            # The old complete document becomes the retained last-good version.
            os.replace(path, path.with_name(path.name + ".prev"))
        os.replace(staging, path)
        fsync_directory(path.parent)
    except BaseException:
        # A torn staging fragment is safe to remove; the current/previous
        # documents are never touched by a failed staging write.
        try:
            staging.unlink()
        except OSError:
            pass
        raise
    return path


def atomic_write_json(path, value, *, keep_previous=True):
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return atomic_write_bytes(Path(path), payload.encode("utf-8"), keep_previous=keep_previous)


def read_json_document(path):
    """Return the parsed JSON document or None when missing/torn/invalid."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
        document = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, UnicodeError):
        return None
    return document if isinstance(document, dict) else None


def read_last_complete(path):
    """Read the current document, falling back to the retained previous copy.

    Returns ``(document, source_path)`` or ``(None, None)``.
    """
    path = Path(path)
    for candidate in (path, path.with_name(path.name + ".prev")):
        document = read_json_document(candidate)
        if document is not None and document.get("batch"):
            return document, candidate
    return None, None


def discard_staging(directory, name):
    """Remove leftover staging fragments from an interrupted writer."""
    directory = Path(directory)
    for fragment in directory.glob(f"{name}*.staging"):
        try:
            fragment.unlink()
        except OSError:
            pass
