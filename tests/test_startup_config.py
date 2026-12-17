"""Startup-config tests: real environs, temp dirs, repo `.env` never touched.

Run: uv run --with environs python -m unittest discover -s tests -t . -v
"""
import os, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
import config

KEYS = ("BOT_TOKEN", "HF_TOKEN", "GROUP_ID", "TARGET_USER_ID", "HF_MODEL")
DEFAULT_HF_MODEL = "google/gemma-2-27b-it"


class StartupConfigTest(unittest.TestCase):
    def setUp(self):
        saved = {k: os.environ.pop(k) for k in KEYS if k in os.environ}
        self.addCleanup(lambda: (os.environ.update(saved), [os.environ.pop(k, None) for k in KEYS if k not in saved]))

    def load(self, repo):
        with mock.patch.object(config, "BASE_DIR", repo):
            return config.load_config()

    def write_env(self, repo, **overrides):
        values = {
            "BOT_TOKEN": "dummy-bot",
            "HF_TOKEN": "dummy-hf",
            "GROUP_ID": "-1001234567890",
            "TARGET_USER_ID": "123456789",
        }
        values.update(overrides)
        Path(repo, ".env").write_text(
            "".join(f"{key}={value}\n" for key, value in values.items() if value is not None)
        )

    def test_flat_config_loads_dummy_env_from_any_cwd(self):
        self.assertEqual(Path(config.__file__).resolve(), (REPO_ROOT / "config.py").resolve())
        with tempfile.TemporaryDirectory() as repo, tempfile.TemporaryDirectory() as cwd:
            self.write_env(repo)
            old = os.getcwd(); os.chdir(cwd)
            try:
                cfg = self.load(Path(repo))
            finally:
                os.chdir(old)
        self.assertEqual((cfg.tg_bot.token, cfg.tg_bot.hf_token), ("dummy-bot", "dummy-hf"))
        self.assertEqual((cfg.tg_bot.group_id, cfg.tg_bot.target_user_id), (-1001234567890, 123456789))
        self.assertEqual(cfg.tg_bot.hf_model, DEFAULT_HF_MODEL)

    def test_negative_group_id_and_target_user_id_are_integers(self):
        with tempfile.TemporaryDirectory() as repo:
            self.write_env(repo, GROUP_ID="-100999", TARGET_USER_ID="-42")
            cfg = self.load(Path(repo))
        self.assertEqual((cfg.tg_bot.group_id, cfg.tg_bot.target_user_id), (-100999, -42))

    def test_hf_model_can_be_overridden(self):
        with tempfile.TemporaryDirectory() as repo:
            self.write_env(repo, HF_MODEL="custom/model")
            cfg = self.load(Path(repo))
        self.assertEqual(cfg.tg_bot.hf_model, "custom/model")

    def test_missing_and_parent_dotenv_raise_and_repo_env_untouched(self):
        real = REPO_ROOT / ".env"
        before = real.read_bytes() if real.exists() else None
        with tempfile.TemporaryDirectory() as outer:
            repo = Path(outer, "repo"); repo.mkdir()
            for setup in (lambda: None, lambda: Path(outer, ".env").write_text("BOT_TOKEN=outer\nHF_TOKEN=outer\n")):
                setup()
                with self.assertRaises(Exception) as ctx:
                    self.load(repo)
                self.assertIn("BOT_TOKEN", str(ctx.exception))
        self.assertEqual(real.read_bytes() if real.exists() else None, before)

    def test_callers_and_gitignore(self):
        for name in ("main.py", "ai_tools.py", "user_handlers.py"):
            src = (REPO_ROOT / name).read_text()
            self.assertNotIn("config.config", src, name)
            self.assertNotIn("config/.env", src, name)
            self.assertIn("from config import Config, load_config", src, name)
        user_src = (REPO_ROOT / "user_handlers.py").read_text()
        self.assertIn("GROUP_ID = config.tg_bot.group_id", user_src)
        self.assertIn("TARGET_USER_ID = config.tg_bot.target_user_id", user_src)
        ai_src = (REPO_ROOT / "ai_tools.py").read_text()
        self.assertNotIn("google/gemma-2-27b-it", ai_src)
        self.assertEqual(subprocess.run(["git", "check-ignore", "-q", ".env"], cwd=REPO_ROOT).returncode, 0)

    def test_env_example_is_safe_and_documents_config(self):
        example = (REPO_ROOT / ".env.example").read_text()
        for key in ("BOT_TOKEN", "HF_TOKEN", "GROUP_ID", "TARGET_USER_ID", "HF_MODEL"):
            self.assertIn(key, example)
        self.assertNotIn("hf_", example)
        for line in example.splitlines():
            if line.startswith("TARGET_USER_ID="):
                value = line.partition("=")[2]
                self.assertTrue(value)
                self.assertTrue(value.isdigit())
                break
        else:
            self.fail("TARGET_USER_ID is not set in .env.example")

    def test_requirements_lists_runtime_dependencies(self):
        requirements = (REPO_ROOT / "requirements.txt").read_text()
        for package in ("aiogram", "environs", "huggingface_hub"):
            self.assertIn(package, requirements)


if __name__ == "__main__":
    unittest.main()
