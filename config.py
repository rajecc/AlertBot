from dataclasses import dataclass
from pathlib import Path

from environs import Env

# Repository root (this file lives next to main.py); .env is expected here.
BASE_DIR = Path(__file__).resolve().parent

# Existing production model; used when HF_MODEL is not set.
DEFAULT_HF_MODEL = "google/gemma-2-27b-it"


@dataclass
class TgBot:
    token: str
    hf_token: str
    group_id: int
    target_user_id: int
    hf_model: str


@dataclass
class Config:
    tg_bot: TgBot


def load_config(path: str | Path | None = None) -> Config:
    if path is None:
        path = BASE_DIR / ".env"

    env: Env = Env()
    env.read_env(path, recurse=False)

    return Config(
        tg_bot=TgBot(
            token=env('BOT_TOKEN'),
            hf_token=env('HF_TOKEN'),
            group_id=env.int('GROUP_ID'),
            target_user_id=env.int('TARGET_USER_ID'),
            hf_model=env.str('HF_MODEL', DEFAULT_HF_MODEL),
        )
    )
