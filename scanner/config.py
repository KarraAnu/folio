import os
import tomllib
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = PROJECT_ROOT / "config.toml"
DB_PATH = PROJECT_ROOT / "scanner.db"
REPORTS_DIR = PROJECT_ROOT / "reports"


def load_config() -> dict:
    load_dotenv(PROJECT_ROOT / ".env")
    with open(CONFIG_PATH, "rb") as f:
        return tomllib.load(f)


def fmp_api_key() -> str | None:
    return os.environ.get("FMP_API_KEY") or None
