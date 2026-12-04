import json
import sqlite3
import sys
from pathlib import Path

import radar_storage

path = Path(sys.argv[1])
backup = Path(sys.argv[2])
with sqlite3.connect(path, timeout=45) as db:
    db.execute("BEGIN IMMEDIATE")
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as src, sqlite3.connect(backup) as dst:
        src.backup(dst)
    before = db.execute("SELECT coalesce(sum(length(CAST(payload AS BLOB))),0) FROM potential_revisions").fetchone()[0]
    radar_storage.ensure_tables(db)
    radar_storage.set_mode(db, "compact")
    count = radar_storage.compress_history(db)
    after = db.execute("SELECT coalesce(sum(length(CAST(payload AS BLOB))),0) FROM potential_revisions").fetchone()[0]
    if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
        raise RuntimeError("Database verification failed")
with sqlite3.connect(path, timeout=45) as db:
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    free = db.execute("PRAGMA freelist_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0]
    if free >= 1048576:
        db.execute("VACUUM")
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
print(json.dumps(dict(compressed=count, before=before, after=after, backup=backup.name,
                      database_bytes=path.stat().st_size)))

