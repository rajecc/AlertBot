"""SQLite regression tests for error persistence; real DB is never opened."""
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))


class ErrorStorageTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old_cwd = os.getcwd()
        os.chdir(tmp.name)
        self.addCleanup(os.chdir, old_cwd)
        sys.modules.pop("database", None)
        import database
        self.addCleanup(sys.modules.pop, "database", None)
        self.database = database
        database.DB_PATH = str(Path(tmp.name, "test.db"))
        database.init_db()

    def rows(self):
        with sqlite3.connect(self.database.DB_PATH) as conn:
            return conn.execute(
                "SELECT workshop_num, unit_num, time, info, author FROM errors ORDER BY id"
            ).fetchall()

    def test_save_error_data_binds_all_fields_without_author(self):
        self.database.save_error_data(12, "ПА-05", "10:11:12", "Гидравлическая утечка")
        self.assertEqual(
            self.rows(),
            [(12, "ПА-05", "10:11:12", "Гидравлическая утечка", None)],
        )

    def test_save_breakdown_stores_author(self):
        self.database.save_breakdown(3, "ЛМ-789", "10:11:12", "Поломка", "Иван Иванов")
        self.assertEqual(
            self.rows(),
            [(3, "ЛМ-789", "10:11:12", "Поломка", "Иван Иванов")],
        )


if __name__ == "__main__":
    unittest.main()
