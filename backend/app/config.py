"""Settings, read from environment variables (and backend/.env if present)."""
import logging
import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = BACKEND_DIR.parent
load_dotenv(BACKEND_DIR / ".env")

log = logging.getLogger("cartwise.config")

# ---- Database ---------------------------------------------------------------------------------
# Local SQLite is the default and needs no account. Supabase (PostgreSQL) is optional:
#   DATABASE_PROVIDER=supabase  +  SUPABASE_DB_URL=postgresql://...  (Supabase > Connect > Session pooler)
# DATABASE_URL, if set, overrides everything (used by the tests).
DATA_DIR = BACKEND_DIR / "data"
DATABASE_PROVIDER = os.getenv("DATABASE_PROVIDER", "sqlite").strip().lower() or "sqlite"
SQLITE_DB_PATH = Path(os.getenv("SQLITE_DB_PATH") or (DATA_DIR / "cartwise.db"))
if not SQLITE_DB_PATH.is_absolute():
    SQLITE_DB_PATH = (PROJECT_DIR / SQLITE_DB_PATH).resolve()
BACKUP_DIR = DATA_DIR / "backups"


def _pg(url: str) -> str:
    # Supabase shows "postgresql://..." or "postgres://..."; SQLAlchemy needs the driver name.
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def _database_url() -> str:
    explicit = (os.getenv("DATABASE_URL") or "").strip()
    if explicit:
        return _pg(explicit)
    if DATABASE_PROVIDER == "supabase":
        supa = (os.getenv("SUPABASE_DB_URL") or "").strip()
        if supa:
            return _pg(supa)
        log.warning("DATABASE_PROVIDER=supabase but SUPABASE_DB_URL is empty: using local SQLite instead")
    return f"sqlite:///{SQLITE_DB_PATH.as_posix()}"


DATABASE_URL = _database_url()
IS_POSTGRES = DATABASE_URL.startswith("postgresql")
IS_SQLITE = DATABASE_URL.startswith("sqlite")

# ---- AIPriceHistory (Amazon price history, server-side only) -----------------------------------
AIPRICEHISTORY_API_KEY = os.getenv("AIPRICEHISTORY_API_KEY", "").strip()
AIPRICEHISTORY_MCP_URL = os.getenv("AIPRICEHISTORY_MCP_URL", "https://aipricehistory.com/api/mcp").strip()
HISTORY_LOOKBACK_DAYS = int(os.getenv("HISTORY_LOOKBACK_DAYS", "30"))

# ---- Price tracking ---------------------------------------------------------------------------
PRICE_CHECK_HOURS = max(6, min(24, int(os.getenv("PRICE_CHECK_HOURS", "12"))))

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
GEMINI_API_KEY = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()

# Which AI to use: "claude", "gemini", "none", or "auto" (Claude if its key is set, else Gemini).
_provider = os.getenv("LLM_PROVIDER", "auto").strip().lower()
if os.getenv("LLM_ENABLED", "1") == "0":
    _provider = "none"
if _provider == "auto":
    _provider = "claude" if ANTHROPIC_API_KEY else ("gemini" if GEMINI_API_KEY else "none")
if (_provider == "claude" and not ANTHROPIC_API_KEY) or (_provider == "gemini" and not GEMINI_API_KEY):
    _provider = "none"
LLM_PROVIDER = _provider
LLM_ENABLED = LLM_PROVIDER != "none"

FAST_MODEL = os.getenv("CW_FAST_MODEL", "claude-haiku-5-5")      # matching tie-breaks, review summaries
WRITER_MODEL = os.getenv("CW_WRITER_MODEL", "claude-sonnet-5-5")  # recommendation explanation
GEMINI_MODEL = os.getenv("CW_GEMINI_MODEL", "gemini-3.5-flash-lite")  # used for every Gemini call

DEMO_STORE_DIR = PROJECT_DIR / "demo-store"
DEMO_CATALOG = Path(os.getenv("CW_DEMO_CATALOG", DEMO_STORE_DIR / "catalog.json"))
EXTENSION_DIR = PROJECT_DIR / "extension"

HISTORY_DAYS = 60   # how far back CartWise's own observations are shown
