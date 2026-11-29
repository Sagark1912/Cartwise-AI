import os
import sys
from pathlib import Path

# Tests use a throwaway SQLite database and never call the AI or price-history APIs.
HERE = Path(__file__).resolve().parent
TEST_DB = HERE / "test.db"
for f in (TEST_DB, HERE / "test.db-wal", HERE / "test.db-shm"):
    if f.exists():
        f.unlink()
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB.as_posix()}"
os.environ["SQLITE_DB_PATH"] = str(TEST_DB)
os.environ["LLM_ENABLED"] = "0"
os.environ["AIPRICEHISTORY_API_KEY"] = ""
sys.path.insert(0, str(HERE.parent))
