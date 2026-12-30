from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from ambient_transcriber.storage import initialize_database


class StorageTests(unittest.TestCase):
    def test_schema_and_fts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.sqlite3"
            result = initialize_database(path)
            self.assertTrue(result["ok"])
            con = sqlite3.connect(path)
            con.execute(
                "INSERT INTO sessions(origin, title, started_at) VALUES (?, ?, ?)",
                ("technical_probe", "Test", "2026-08-03T19:00:00+0200"),
            )
            session_id = con.execute("SELECT last_insert_rowid()").fetchone()[0]
            con.execute(
                "INSERT INTO segments(session_id, started_at_ms, ended_at_ms, source_kind, final_text) VALUES (?,0,1000,?,?)",
                (session_id, "imported_mixed", "bonjour réunion"),
            )
            con.commit()
            rows = con.execute("SELECT rowid FROM segments_fts WHERE segments_fts MATCH 'réunion'").fetchall()
            con.close()
            self.assertEqual(len(rows), 1)


if __name__ == "__main__":
    unittest.main()
