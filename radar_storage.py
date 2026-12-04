import gzip
import json
from pathlib import Path

MODES = {"full", "compact"}
KEY = "potential_storage_mode"


def ensure_tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS potential_changes(
        seq INTEGER PRIMARY KEY, day TEXT NOT NULL, zone TEXT NOT NULL,
        created TEXT NOT NULL, appid INTEGER NOT NULL, previous TEXT, current TEXT
    )""")


def mode(db):
    row = db.execute("SELECT value FROM settings WHERE key=?", (KEY,)).fetchone()
    return row[0] if row and row[0] in MODES else "full"


def set_mode(db, value):
    if value not in MODES:
        raise ValueError(value)
    db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)", (KEY, value))


def payload(game):
    if game is None:
        return None
    return {field: game.get(field) for field in
            ("name", "state", "tier", "stage", "score", "players", "reviews", "positive", "data_anomalies")}


def signature(game):
    if game is None:
        return None
    anomalies = tuple(sorted(reason.split(" · ", 1)[0] for reason in game.get("data_anomalies") or ()))
    return game.get("state"), game.get("tier"), anomalies


def save_revision(db, day, zone, previous_run, games, created):
    before = {row["id"]: json.loads(row["payload"]) for row in db.execute(
        "SELECT id,payload FROM potential_records WHERE period='daily' AND day=? AND zone=?", (day, zone))}
    if mode(db) == "full":
        if previous_run:
            original = json.dumps(list(before.values()), ensure_ascii=False).encode("utf-8")
            db.execute("INSERT INTO potential_revisions(day,zone,created,config,payload) VALUES (?,?,?,?,?)",
                       (day, zone, previous_run["created"], previous_run["config"], gzip.compress(original, mtime=0)))
        return
    if not previous_run:
        baseline = db.execute("""SELECT day FROM potential_runs
            WHERE period='daily' AND zone=? AND day<? ORDER BY day DESC LIMIT 1""", (zone, day)).fetchone()
        if baseline:
            before = {row["id"]: json.loads(row["payload"]) for row in db.execute(
                "SELECT id,payload FROM potential_records WHERE period='daily' AND day=? AND zone=?", (baseline[0], zone))}
    after = {game["id"]: game for game in games}
    db.executemany("""INSERT INTO potential_changes(day,zone,created,appid,previous,current)
                   VALUES(?,?,?,?,?,?)""",
        ((day, zone, created, appid,
          json.dumps(payload(before.get(appid)), ensure_ascii=False),
          json.dumps(payload(after.get(appid)), ensure_ascii=False))
         for appid in sorted(before.keys() | after.keys())
         if signature(before.get(appid)) != signature(after.get(appid))))


def compress_history(db):
    """Losslessly pack prior text revisions and keep their row IDs."""
    count = 0
    while True:
        batch = db.execute("SELECT revision,payload FROM potential_revisions WHERE typeof(payload)='text' LIMIT 10").fetchall()
        if not batch:
            return count
        for revision, text in batch:
            original = text.encode("utf-8")
            packed = gzip.compress(original, mtime=0)
            if gzip.decompress(packed) != original:
                raise RuntimeError("Revision verification failed")
            db.execute("UPDATE potential_revisions SET payload=? WHERE revision=?", (packed, revision))
            count += 1


def measure(db, path):
    path = Path(path)
    def size(suffix):
        f = Path(str(path) + suffix)
        try:
            return f.stat().st_size
        except FileNotFoundError:
            return 0
    count, used = db.execute("SELECT count(*),coalesce(sum(length(CAST(payload AS BLOB))),0) FROM potential_revisions").fetchone()
    daily = db.execute("SELECT coalesce(sum(length(CAST(payload AS BLOB))),0) FROM potential_records WHERE period='daily'").fetchone()[0]
    changes, change_bytes = db.execute("SELECT count(*),coalesce(sum(length(CAST(previous AS BLOB))+length(CAST(current AS BLOB))),0) FROM potential_changes").fetchone()
    reusable = db.execute("PRAGMA freelist_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0]
    def mib(value):
        return f"{value / 1048576:.2f} MiB"
    backups = sum(f.stat().st_size for f in path.parent.glob("radar-*.sqlite3"))
    return dict(mode=mode(db), db=mib(size("")), wal=mib(size("-wal")), backups=mib(backups), revisions=count,
                revision_size=mib(used), current_size=mib(daily), changes=changes,
                change_size=mib(change_bytes), reusable=mib(reusable))

