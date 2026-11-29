"""Local backup of the SQLite database.

Run any time:   .venv\\Scripts\\python -m app.backup
A backup is also made automatically before every schema migration. The newest 10 are kept.
Uses SQLite's online backup API, so it is safe while the server is running.
"""
import logging
import sqlite3
from datetime import datetime

from . import config

log = logging.getLogger("cartwise.backup")
KEEP = 10


def backup(reason: str = "manual") -> str | None:
    if not config.IS_SQLITE or not config.SQLITE_DB_PATH.exists():
        log.info("Backup skipped: not using a local SQLite file")
        return None
    config.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = config.BACKUP_DIR / f"cartwise-{stamp}-{reason}.db"
    src = sqlite3.connect(config.SQLITE_DB_PATH)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    old = sorted(config.BACKUP_DIR.glob("cartwise-*.db"))[:-KEEP]
    for f in old:
        f.unlink(missing_ok=True)
    log.info("Database backed up to %s", target)
    return str(target)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    path = backup()
    print(f"Backup written to {path}" if path else "Nothing to back up (no local SQLite database)")
