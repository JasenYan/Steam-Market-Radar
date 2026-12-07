"""Keep raw samples for seven Beijing calendar days, then retain daily observations."""
from datetime import timedelta
from threading import Event

MARKER = "sample_retention_7d"
SCHEMA = """CREATE TABLE IF NOT EXISTS compacted_snapshot_days (
    id INTEGER NOT NULL, day TEXT NOT NULL, PRIMARY KEY(id,day)
)"""


from sample_history import FIELDS, merge_max, today
MAXIMA_SCHEMA = """CREATE TABLE IF NOT EXISTS snapshot_day_maxima (
    id INTEGER NOT NULL, day TEXT NOT NULL, reviews INTEGER, positive INTEGER, cnreviews INTEGER,
    cnpositive INTEGER, players INTEGER, followers INTEGER, price REAL, PRIMARY KEY(id,day)
)"""


def compact(db, current):
    db.execute("BEGIN IMMEDIATE")
    db.execute(SCHEMA)
    db.execute(MAXIMA_SCHEMA)
    token = current.isoformat()
    marker = db.execute("SELECT value FROM settings WHERE key=?", (MARKER,)).fetchone()
    if marker and marker[0] == token:
        return 0
    cutoff = (current - timedelta(days=6)).isoformat()
    fields = FIELDS
    selected = db.execute("""
        SELECT s.id,s.ts,s.reviews,s.positive,s.cnreviews,s.cnpositive,s.players,s.followers,s.price
        FROM snapshots s
        WHERE s.ts < ?
        ORDER BY s.id,s.ts DESC
    """, (cutoff,)).fetchall()
    from itertools import groupby
    removed = 0
    for (aid, day), group in groupby(selected, lambda row: (row[0], row[1][:10])):
        rows = list(group)
        previous = db.execute("SELECT " + ",".join(fields) + " FROM snapshot_day_maxima WHERE id=? AND day=?", (aid,day)).fetchone()
        maxima = tuple(merge_max(previous[i] if previous else None,
                                max((row[i+2] for row in rows if row[i+2] is not None), default=None))
                       for i in range(len(fields)))
        if previous is None or maxima != tuple(previous):
            db.execute("INSERT OR REPLACE INTO snapshot_day_maxima VALUES (?,?,?,?,?,?,?,?,?)",(aid,day,*maxima))
        online = max((row for row in rows if row[6] is not None), key=lambda row: row[6], default=None)
        global_reviews = next((row for row in rows if row[2] is not None and row[3] is not None), None)
        chinese_reviews = next((row for row in rows if row[4] is not None and row[5] is not None), None)
        followers = next((row for row in rows if row[7] is not None), None)
        price = next((row for row in rows if row[8] is not None), None)
        owners = (global_reviews, global_reviews, chinese_reviews, chinese_reviews, online, followers, price)
        retained = {id(row) for row in owners if row is not None}
        deletes, updates = [], []
        for row in rows:
            if id(row) not in retained:
                deletes.append((aid, row[1]))
                continue
            values = tuple(row[i+2] if row is owner else None for i, owner in enumerate(owners))
            if values != tuple(row[2:]):
                updates.append((*values, aid, row[1]))
        db.executemany("DELETE FROM snapshots WHERE id=? AND ts=?", deletes)
        db.executemany("UPDATE snapshots SET " + ",".join(key + "=?" for key in fields) + " WHERE id=? AND ts=?", updates)
        db.execute("INSERT OR IGNORE INTO compacted_snapshot_days VALUES (?,?)", (aid, day))
        removed += len(deletes)
    db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)", (MARKER, token))
    return removed


def run(database, logger):
    pause = Event()
    while True:
        try:
            with database() as db:
                compact(db, today())
        except Exception:
            logger.exception("Unable to compact historical samples")
        pause.wait(300)
