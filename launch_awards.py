"""Keep the strongest daily award from the first seven release dates."""

import gzip
import json
from datetime import date, timedelta

RANK = {"潜力": 1, "高潜力": 2}
LABEL = {rank: name for name, rank in RANK.items()}
BACKFILL_KEY = "launch_awards_v1"


def save(db, zone, day, games):
    rows = (
        (game["id"], zone, day, game["age"], RANK[game["state"]])
        for game in games
        if isinstance(game.get("age"), int) and 0 <= game["age"] <= 6
        and game.get("state") in RANK
    )
    db.executemany("""INSERT INTO launch_awards(appid,zone,day,age,rank) VALUES(?,?,?,?,?)
        ON CONFLICT(appid,zone,day) DO UPDATE SET rank=excluded.rank, age=excluded.age
        WHERE excluded.rank > launch_awards.rank""", rows)


def prepare(db, release_day):
    db.execute("""CREATE TABLE IF NOT EXISTS launch_awards(
        appid INTEGER NOT NULL, zone TEXT NOT NULL, day TEXT NOT NULL,
        age INTEGER NOT NULL, rank INTEGER NOT NULL, PRIMARY KEY(appid,zone,day))""")
    if db.execute("SELECT 1 FROM settings WHERE key=?", (BACKFILL_KEY,)).fetchone():
        return
    for day, zone, payload in db.execute("SELECT day,zone,payload FROM potential_records WHERE period='daily'"):
        save(db, zone, day, [json.loads(payload)])
    for day, zone, payload in db.execute("SELECT day,zone,payload FROM potential_revisions"):
        if isinstance(payload, bytes):
            payload = gzip.decompress(payload)
        save(db, zone, day, json.loads(payload))
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='potential_changes'").fetchone():
        rows = db.execute("""SELECT c.day,c.zone,c.appid,c.current,g.released,g.release_utc
            FROM potential_changes c JOIN games g ON g.id=c.appid
            WHERE c.current IS NOT NULL AND c.current <> 'null'""")
        for day, zone, appid, payload, released, utc in rows:
            game = json.loads(payload)
            if game.get("state") not in RANK:
                continue
            try:
                age = (date.fromisoformat(day) - date.fromisoformat(release_day(released, utc, zone))).days
            except (TypeError, ValueError):
                continue
            save(db, zone, day, [dict(game, id=appid, age=age)])
    db.execute("INSERT INTO settings VALUES (?, '1')", (BACKFILL_KEY,))


def for_game(db, appid, zone):
    return [dict(day=day, age=age, state=LABEL[rank]) for day, age, rank in db.execute(
        "SELECT day,age,rank FROM launch_awards WHERE appid=? AND zone=? ORDER BY day", (appid, zone))]



def timeline(db, appid, zone, released, today):
    try:
        start = date.fromisoformat(released)
        current = date.fromisoformat(today)
    except (TypeError, ValueError):
        return []
    last = start + timedelta(days=6)
    awards = dict(db.execute(
        "SELECT day,rank FROM launch_awards WHERE appid=? AND zone=? AND day BETWEEN ? AND ?",
        (appid, zone, start.isoformat(), last.isoformat())))
    if not awards:
        return []
    reports = {row[0] for row in db.execute(
        "SELECT day FROM potential_runs WHERE period='daily' AND zone=? AND day BETWEEN ? AND ?",
        (zone, start.isoformat(), last.isoformat()))}
    evaluated = {row[0] for row in db.execute(
        "SELECT day FROM potential_records WHERE period='daily' AND zone=? AND id=? AND day BETWEEN ? AND ?",
        (zone, appid, start.isoformat(), last.isoformat()))}
    rows = []
    for age in range(7):
        date_value = start + timedelta(days=age)
        day = date_value.isoformat()
        rank = awards.get(day)
        if rank:
            state = LABEL[rank]
        elif date_value > current:
            state = "尚未到期"
        elif day in evaluated:
            state = "未获标记"
        elif day in reports:
            state = "日报未收录"
        else:
            state = "暂无日报"
        rows.append(dict(day=day, age=age, rank=rank, state=state))
    return rows
