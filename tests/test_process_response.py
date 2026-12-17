"""Regression tests for process_response persistence and message formatting.

Each test loads the real ai_tools.py and database.py against an isolated
temporary SQLite database. Only the external config/HuggingFace imports are
stubbed, so no credentials, network calls, or repository database.db are used.
"""
import importlib.util
import os
import sqlite3
import sys
import tempfile
import types
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent


class FixedDatetime:
    @classmethod
    def now(cls):
        return datetime(2026, 12, 17, 12, 34, 56)


class ProcessResponseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.old_cwd = os.getcwd()
        self.addCleanup(os.chdir, self.old_cwd)
        self.saved_modules = {
            name: sys.modules.get(name)
            for name in ("database", "ai_tools", "config", "huggingface_hub")
        }
        self.addCleanup(self._restore_modules)
        os.chdir(self.tmp.name)

        fake_hf = types.ModuleType("huggingface_hub")

        class InferenceClient:
            def __init__(self, *args, **kwargs):
                pass

        fake_hf.InferenceClient = InferenceClient
        sys.modules["huggingface_hub"] = fake_hf

        fake_config = types.ModuleType("config")
        fake_config.Config = object
        fake_config.load_config = lambda: types.SimpleNamespace(
            tg_bot=types.SimpleNamespace(
                hf_token="test-token",
                group_id=-1001234567890,
                target_user_id=123456789,
                hf_model="test/model",
            )
        )
        sys.modules["config"] = fake_config

        db_spec = importlib.util.spec_from_file_location(
            "database", str(REPO_ROOT / "database.py")
        )
        self.assertIsNotNone(db_spec)
        self.assertIsNotNone(db_spec.loader)
        database = importlib.util.module_from_spec(db_spec)
        sys.modules["database"] = database
        db_spec.loader.exec_module(database)
        self.database = database
        self.db_path = Path(self.tmp.name, "database.db")

        ai_spec = importlib.util.spec_from_file_location(
            "ai_tools", str(REPO_ROOT / "ai_tools.py")
        )
        self.assertIsNotNone(ai_spec)
        self.assertIsNotNone(ai_spec.loader)
        ai_tools = importlib.util.module_from_spec(ai_spec)
        sys.modules["ai_tools"] = ai_tools
        ai_spec.loader.exec_module(ai_tools)
        self.ai_tools = ai_tools

    def _restore_modules(self):
        for name, old in self.saved_modules.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old

    def reset_db(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM errors")
            conn.execute("DELETE FROM downtimes")

    def error_rows(self):
        with sqlite3.connect(self.db_path) as conn:
            return conn.execute(
                "SELECT workshop_num, unit_num, time, info, author FROM errors ORDER BY id"
            ).fetchall()

    def downtime_rows(self):
        with sqlite3.connect(self.db_path) as conn:
            return conn.execute(
                "SELECT workshop_num, unit_num, start_time, end_time FROM downtimes ORDER BY id"
            ).fetchall()

    def process(self, response):
        with mock.patch.object(self.ai_tools, "datetime", FixedDatetime):
            return self.ai_tools.process_response(response)

    def test_error_with_info_persists_once_and_preserves_multiline_info(self):
        for label in ("Появление ошибки", '"Появление ошибки"'):
            with self.subTest(label=label):
                self.reset_db()
                response = (
                    f"[Тип: {label}]\n"
                    "[Цех: 12]\n"
                    "[Агрегат: ПА-05]\n"
                    "[Информация: Гидравлическая утечка,\n"
                    "требуется срочный ремонт]\n"
                )
                with mock.patch.object(
                    self.ai_tools,
                    "save_error_data",
                    wraps=self.database.save_error_data,
                ) as save:
                    result = self.process(response)
                self.assertEqual(save.call_count, 1)
                self.assertEqual(
                    self.error_rows(),
                    [
                        (
                            12,
                            "ПА-05",
                            "12:34:56",
                            "Гидравлическая утечка, требуется срочный ремонт",
                            None,
                        )
                    ],
                )
                self.assertEqual(self.downtime_rows(), [])
                self.assertEqual(
                    result,
                    f"[Тип: {label}]\n[Цех: 12]\n\n[Агрегат: ПА-05]\n"
                    "[Информация: Гидравлическая утечка, требуется срочный ремонт]",
                )

    def test_error_without_info_persists_empty_description(self):
        for label in ("Появление ошибки", '"Появление ошибки"'):
            with self.subTest(label=label):
                self.reset_db()
                response = f"[Тип: {label}]\n[Цех: 12]\n[Агрегат: ПА-05]\n"
                with mock.patch.object(
                    self.ai_tools,
                    "save_error_data",
                    wraps=self.database.save_error_data,
                ) as save:
                    result = self.process(response)
                self.assertEqual(save.call_count, 1)
                self.assertEqual(
                    self.error_rows(),
                    [(12, "ПА-05", "12:34:56", "", None)],
                )
                self.assertEqual(self.downtime_rows(), [])
                self.assertEqual(
                    result,
                    f"[Тип: {label}]\n[Цех: 12]\n[Время: 12:34:56]\n[Агрегат: ПА-05]",
                )

    def test_start_downtime_persists_once_with_and_without_info(self):
        for label in ("Начало простоя", '"Начало простоя"'):
            for info in (None, "Дополнительно"):
                with self.subTest(label=label, info=info):
                    self.reset_db()
                    response = f"[Тип: {label}]\n[Цех: 3]\n[Агрегат: ЛМ-789]\n"
                    if info is not None:
                        response += f"[Информация: {info}]\n"
                    with mock.patch.object(
                        self.ai_tools,
                        "save_start_downtime",
                        wraps=self.database.save_start_downtime,
                    ) as save:
                        result = self.process(response)
                    self.assertEqual(save.call_count, 1)
                    self.assertEqual(self.error_rows(), [])
                    rows = self.downtime_rows()
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0][0:2], (3, "ЛМ-789"))
                    self.assertRegex(
                        rows[0][2], r"^\d{4}-\d{2}-\d{2} 12:34:56$"
                    )
                    self.assertIsNone(rows[0][3])
                    if info is None:
                        self.assertEqual(
                            result,
                            f"[Тип: {label}]\n[Цех: 3]\n[Время: 12:34:56]\n[Агрегат: ЛМ-789]",
                        )
                    else:
                        self.assertEqual(
                            result,
                            f"[Тип: {label}]\n[Цех: 3]\n\n[Агрегат: ЛМ-789]\n"
                            f"[Информация: {info}]",
                        )

    def test_end_downtime_persists_once_with_and_without_info(self):
        for label in ("Устранение простоя", '"Устранение простоя"'):
            for info in (None, "Дополнительно"):
                with self.subTest(label=label, info=info):
                    self.reset_db()
                    self.database.save_start_downtime(3, "ЛМ-789", "10:00:00")
                    response = f"[Тип: {label}]\n[Цех: 3]\n[Агрегат: ЛМ-789]\n"
                    if info is not None:
                        response += f"[Информация: {info}]\n"
                    with mock.patch.object(
                        self.ai_tools,
                        "save_end_downtime",
                        wraps=self.database.save_end_downtime,
                    ) as save:
                        result = self.process(response)
                    self.assertEqual(save.call_count, 1)
                    self.assertEqual(self.error_rows(), [])
                    rows = self.downtime_rows()
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0][0:2], (3, "ЛМ-789"))
                    self.assertRegex(
                        rows[0][2], r"^\d{4}-\d{2}-\d{2} 10:00:00$"
                    )
                    self.assertRegex(
                        rows[0][3], r"^\d{4}-\d{2}-\d{2} 12:34:56$"
                    )
                    if info is None:
                        self.assertEqual(
                            result,
                            f"[Тип: {label}]\n[Цех: 3]\n[Время: 12:34:56]\n[Агрегат: ЛМ-789]",
                        )
                    else:
                        self.assertEqual(
                            result,
                            f"[Тип: {label}]\n[Цех: 3]\n\n[Агрегат: ЛМ-789]\n"
                            f"[Информация: {info}]",
                        )

    def test_unknown_type_does_not_change_database(self):
        for info in (None, "Дополнительно"):
            with self.subTest(info=info):
                self.reset_db()
                response = "[Тип: Неизвестно]\n[Цех: 3]\n[Агрегат: ЛМ-789]\n"
                if info is not None:
                    response += f"[Информация: {info}]\n"
                with mock.patch.object(
                    self.ai_tools, "save_error_data"
                ) as save_error, mock.patch.object(
                    self.ai_tools, "save_start_downtime"
                ) as save_start, mock.patch.object(
                    self.ai_tools, "save_end_downtime"
                ) as save_end:
                    result = self.process(response)
                self.assertEqual(save_error.call_count, 0)
                self.assertEqual(save_start.call_count, 0)
                self.assertEqual(save_end.call_count, 0)
                self.assertEqual(self.error_rows(), [])
                self.assertEqual(self.downtime_rows(), [])
                if info is None:
                    self.assertEqual(
                        result,
                        "[Тип: Неизвестно]\n[Цех: 3]\n[Время: 12:34:56]\n[Агрегат: ЛМ-789]",
                    )
                else:
                    self.assertEqual(
                        result,
                        "[Тип: Неизвестно]\n[Цех: 3]\n\n[Агрегат: ЛМ-789]\n"
                        f"[Информация: {info}]",
                    )


if __name__ == "__main__":
    unittest.main()
