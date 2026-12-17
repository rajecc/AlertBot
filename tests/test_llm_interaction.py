"""Regression tests for the AlertBot LLM interaction boundary.

Only external systems are faked: aiogram is not installed in the test venv and
the Hugging Face client/network is replaced. No real secrets or DB are used.
"""
import asyncio
import importlib.util
import inspect
import logging
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, str(REPO_ROOT / filename))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text):
        self.sent.append((chat_id, text))


class FakeMessage:
    def __init__(self, text):
        self.text = text
        self.from_user = types.SimpleNamespace(full_name="Иван Иванов")


class LlmInteractionTest(unittest.TestCase):
    """Load real project modules once; every test class patches its own seams."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.old_cwd = os.getcwd()
        os.chdir(cls.tmp.name)
        cls.saved_modules = {
            name: sys.modules.get(name)
            for name in (
                "aiogram", "aiogram.types", "aiogram.filters", "huggingface_hub",
                "config", "database", "ai_tools", "user_handlers",
            )
        }

        aiogram = types.ModuleType("aiogram")
        aiogram.Router = lambda: types.SimpleNamespace(message=lambda *a, **k: (lambda fn: fn))
        aiogram.F = types.SimpleNamespace(text=None)
        aiogram.Bot = object
        aiogram_types = types.ModuleType("aiogram.types")
        aiogram_types.ReplyKeyboardMarkup = lambda **k: None
        aiogram_types.KeyboardButton = lambda **k: None
        aiogram_types.Message = object
        aiogram_types.CallbackQuery = object
        aiogram_filters = types.ModuleType("aiogram.filters")
        aiogram_filters.CommandStart = object
        sys.modules.update({
            "aiogram": aiogram,
            "aiogram.types": aiogram_types,
            "aiogram.filters": aiogram_filters,
        })

        hf = types.ModuleType("huggingface_hub")
        hf.InferenceClient = lambda **k: None
        sys.modules["huggingface_hub"] = hf

        config = types.ModuleType("config")
        config.Config = object
        config.load_config = lambda: types.SimpleNamespace(
            tg_bot=types.SimpleNamespace(
                hf_token="dummy-token",
                group_id=-1001234567890,
                target_user_id=987654321,
                hf_model="dummy/model",
            )
        )
        sys.modules["config"] = config

        cls.database = _load("database", "database.py")
        cls.database.DB_PATH = str(Path(cls.tmp.name, "database.db"))
        cls.ai_tools = _load("ai_tools", "ai_tools.py")
        cls.user_handlers = _load("user_handlers", "user_handlers.py")

    @classmethod
    def tearDownClass(cls):
        os.chdir(cls.old_cwd)
        for name, old in cls.saved_modules.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old
        cls.tmp.cleanup()

    def run_handler(self, text):
        bot = FakeBot()
        asyncio.run(self.user_handlers.forward_messages(FakeMessage(text), bot))
        return bot

    # 1. The handler passes the message text, not the metadata dict, to the LLM.
    def test_handler_passes_message_text_to_analyze(self):
        model_reply = "[Тип: Начало простоя]\n[Цех: 3]\n[Агрегат: ЛМ-789]"
        with mock.patch.object(
            self.user_handlers, "analyze_production_message", return_value=model_reply
        ) as analyze, mock.patch.object(
            self.user_handlers, "process_response", return_value="summary"
        ) as process:
            bot = self.run_handler("Простаивает агрегат ЛМ-789 в цехе 3")
        analyze.assert_called_once_with("Простаивает агрегат ЛМ-789 в цехе 3")
        process.assert_called_once_with(model_reply)
        self.assertEqual(self.user_handlers.GROUP_ID, -1001234567890)
        self.assertEqual(self.user_handlers.TARGET_USER_ID, 987654321)
        self.assertEqual(bot.sent, [(987654321, "summary")])

    def test_evaluate_model_uses_configured_model_name(self):
        calls = {}

        class Completions:
            def create(self, **kwargs):
                calls.update(kwargs)
                return types.SimpleNamespace(
                    choices=[types.SimpleNamespace(message=types.SimpleNamespace(content="ok"))]
                )

        fake_client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=Completions())
        )
        with mock.patch.object(self.ai_tools, "client", fake_client):
            result = self.ai_tools.evaluate_model("prompt")
        self.assertEqual(result, "ok")
        self.assertEqual(calls["model"], "dummy/model")

    # 2. A failing model call must not raise NameError while handling the original error,
    #    must not leak the exception details/token, and its output must stay parseable.
    def test_model_failure_returns_parseable_output_and_hides_secret(self):
        secret = "hf_test_secret_token"
        error = RuntimeError(f"401 Unauthorized for token {secret}")
        with mock.patch.object(
            self.ai_tools, "evaluate_model", side_effect=error
        ), mock.patch.object(
            self.user_handlers, "process_response", wraps=self.ai_tools.process_response
        ) as parser, self.assertLogs(level=logging.WARNING) as logs:
            bot = self.run_handler("цех 12, утечка")
        self.assertEqual(len(bot.sent), 1)
        self.assertIsInstance(parser.call_args.args[0], str)
        self.assertIn("[Тип: ошибка]", bot.sent[0][1])
        self.assertIn("RuntimeError", "\n".join(logs.output))
        self.assertIn("[redacted]", "\n".join(logs.output))
        self.assertNotIn(secret, "\n".join(logs.output))
        self.assertNotIn(secret, bot.sent[0][1])

    # 3. The declared return type matches the actual string returned by process_response.
    def test_process_response_annotation_is_str(self):
        annotation = inspect.signature(self.ai_tools.process_response).return_annotation
        self.assertIs(annotation, str)


if __name__ == "__main__":
    unittest.main()
