"""Interruption-safe batch artifacts and idempotent retry by batch number."""
import os
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from domain.batch_archive import BatchArchive
from domain.seed import ASK
from runtime import atomic
from tests import CinemaCase


class BatchArtifactDurabilityTests(CinemaCase):
    def archive_dir(self):
        return str(self.database.parent / "batch-archive")

    def test_archive_command_writes_all_slots_and_retry_is_idempotent(self):
        self.plan()
        body = {"batch": ASK["batch"], "archive_dir": self.archive_dir()}
        first = self.call("archive-batch", body)
        self.assertFalse(first["idempotent"])
        self.assertEqual(first["version"], 1)
        self.assertEqual(first["slot_count"], 5)
        self.assertEqual(first["slots"], [
            "MORNING-01", "AFTERNOON-02", "EVENING-03", "REPEAT-07", "LATE-SHORT-04",
        ])
        self.assertEqual(first["coherent_send_set"], ["MORNING-01"])

        second = self.call("archive-batch", body)
        self.assertTrue(second["idempotent"])
        self.assertEqual(second["slot_count"], 5)
        self.assertEqual(second["version"], 1)

        archive = BatchArchive(self.archive_dir())
        document = archive.load(ASK["batch"])
        self.assertEqual(len(document["slots"]), 5)
        self.assertEqual([slot["position"] for slot in document["slots"]], [1, 2, 3, 4, 5])
        # One current artifact plus the retained previous copy machinery only
        # produces a .prev once a genuinely new version is written.
        self.assertTrue((Path(self.archive_dir()) / f"{ASK['batch']}.json").exists())

    def test_retrying_same_batch_reference_adds_no_options(self):
        self.plan()
        path = self.database

        def option_count():
            conn = sqlite3.connect(path)
            try:
                return conn.execute(
                    "SELECT COUNT(*) FROM invitation_options WHERE batch=?", (ASK["batch"],),
                ).fetchone()[0]
            finally:
                conn.close()

        self.assertEqual(option_count(), 5)
        self.plan()  # identical criteria -> stored batch replay
        self.assertEqual(option_count(), 5)
        replay = self.call("recommendation-batch", {"batch": ASK["batch"]})
        self.assertEqual(len(replay["candidates"]), 5)
        self.assertEqual(option_count(), 5)


class InterruptedWriteRecoveryTests(unittest.TestCase):
    def test_torn_staging_does_not_hide_last_complete_version(self):
        with TemporaryDirectory() as directory:
            archive = BatchArchive(directory)
            version_one = {
                "batch": "BATCH-DUR",
                "slots": [
                    {"position": 1, "screening": "A"},
                    {"position": 2, "screening": "B"},
                    {"position": 3, "screening": "C"},
                ],
            }
            saved = archive.save("BATCH-DUR", version_one)
            self.assertEqual(saved["version"], 1)

            # A writer is interrupted while staging version two: only a torn
            # fragment exists and the complete current document is untouched.
            Path(directory, ".BATCH-DUR.json.worker.staging").write_text("{torn", encoding="utf-8")
            reopened = BatchArchive(directory).load("BATCH-DUR")
            self.assertEqual([s["screening"] for s in reopened["slots"]], ["A", "B", "C"])

            # Crash in the rename window after the old current moved to .prev.
            target = Path(directory, "BATCH-DUR.json")
            previous = Path(directory, "BATCH-DUR.json.prev")
            os.replace(target, previous)
            Path(directory, ".BATCH-DUR.json.worker2.staging").write_text("{torn2", encoding="utf-8")

            reopened = BatchArchive(directory).reopen().load("BATCH-DUR")
            self.assertIsNotNone(reopened)
            self.assertEqual(reopened["version"], 1)
            self.assertEqual([s["screening"] for s in reopened["slots"]], ["A", "B", "C"])

            # Retrying the same batch number with the same slot set writes no
            # duplicate slots and does not advance the version.
            retry = BatchArchive(directory).save("BATCH-DUR", reopened)
            self.assertTrue(retry["idempotent"])
            self.assertEqual(retry["slot_count"], 3)
            final = BatchArchive(directory).load("BATCH-DUR")
            self.assertEqual(len(final["slots"]), 3)

    def test_failed_final_replace_keeps_previous_complete_document(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "BATCH-FAULT.json"
            version_one = {"batch": "BATCH-FAULT", "version": 1, "slots": [
                {"position": 1, "screening": "A"}]}
            version_two = {"batch": "BATCH-FAULT", "version": 2, "slots": [
                {"position": 1, "screening": "A"}, {"position": 2, "screening": "B"}]}
            atomic.atomic_write_json(path, version_one, keep_previous=False)
            atomic.atomic_write_json(path, version_two, keep_previous=True)

            real_replace = os.replace

            def interrupted_replace(src, dst):
                if Path(dst) == path:
                    raise OSError("simulated process interruption")
                return real_replace(src, dst)

            version_three = {"batch": "BATCH-FAULT", "version": 3, "slots": [
                {"position": 1, "screening": "A"},
                {"position": 2, "screening": "B"},
                {"position": 3, "screening": "C"},
            ]}
            with patch("runtime.atomic.os.replace", side_effect=interrupted_replace):
                with self.assertRaises(OSError):
                    atomic.atomic_write_json(path, version_three, keep_previous=True)

            # The failed v3 write already moved complete v2 to .prev before the
            # final replace was interrupted; reopen readers get that old full
            # version rather than a torn or empty document.
            document, source = atomic.read_last_complete(path)
            self.assertEqual(source.name, "BATCH-FAULT.json.prev")
            self.assertEqual(document["version"], 2)
            self.assertEqual([s["screening"] for s in document["slots"]], ["A", "B"])

            # A fresh archive handle (process restart) reads the same last-good
            # version and a retry of the same batch does not duplicate slots.
            archive = BatchArchive(directory)
            reloaded = archive.load("BATCH-FAULT")
            self.assertEqual([s["screening"] for s in reloaded["slots"]], ["A", "B"])
            retry = archive.save("BATCH-FAULT", reloaded)
            self.assertTrue(retry["idempotent"])
            self.assertEqual(retry["slot_count"], 2)

    def test_archive_directory_is_created_on_reopen(self):
        with TemporaryDirectory() as directory:
            nested = Path(directory) / "deep" / "batches"
            archive = BatchArchive(nested)
            meta = archive.save("BATCH-NESTED", {"batch": "BATCH-NESTED",
                                                 "slots": [{"position": 1, "screening": "X"}]})
            self.assertTrue(nested.exists())
            self.assertEqual(meta["slot_count"], 1)
            self.assertEqual(BatchArchive(nested).load("BATCH-NESTED")["slots"][0]["screening"], "X")
