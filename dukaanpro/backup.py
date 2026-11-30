"""Automatic database backups.

Point the backup folder at a Google Drive / OneDrive synced folder (or a USB
drive) and backups go to the cloud automatically.
"""

import sqlite3
from datetime import datetime
from pathlib import Path

PREFIX = "dukaanpro-backup-"


def backup_now(conn: sqlite3.Connection, folder: str | Path, keep: int = 30) -> Path:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{PREFIX}{datetime.now():%Y%m%d-%H%M%S}.db"
    dest = sqlite3.connect(str(target))
    try:
        conn.backup(dest)   # consistent snapshot even while the app is running
    finally:
        dest.close()
    prune(folder, keep)
    return target


def prune(folder: Path, keep: int) -> None:
    files = sorted(folder.glob(f"{PREFIX}*.db"))
    for old in files[:-keep] if keep > 0 else []:
        old.unlink(missing_ok=True)


def list_backups(folder: str | Path) -> list[Path]:
    return sorted(Path(folder).glob(f"{PREFIX}*.db"), reverse=True)


def restore(backup_file: str | Path, live_db: str | Path) -> None:
    """Replace the live database with a backup. Close the app's connection first."""
    src = sqlite3.connect(str(backup_file))
    if src.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        src.close()
        raise ValueError("Backup file is damaged.")
    dest = sqlite3.connect(str(live_db))
    try:
        src.backup(dest)
    finally:
        src.close()
        dest.close()


def due(last_backup: str | None, hours: int = 24) -> bool:
    if not last_backup:
        return True
    try:
        last = datetime.fromisoformat(last_backup)
    except ValueError:
        return True
    return (datetime.now() - last).total_seconds() >= hours * 3600
