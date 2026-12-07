"""Private game favorites and shared Beijing-time Steam refreshes."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event

from flask import redirect, render_template, request, url_for

PATH = "/internal/favorites-refresh"
LIMIT = 500
BEIJING = timezone(timedelta(hours=8))


def day():
    return datetime.now(BEIJING).date().isoformat()


def install(web, radar, account, role, deny):
    with radar.db() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS game_favorites (
                username TEXT NOT NULL, aid INTEGER NOT NULL, added TEXT NOT NULL,
                PRIMARY KEY(username,aid)
            );
            CREATE INDEX IF NOT EXISTS game_favorites_app ON game_favorites(aid);
            CREATE TABLE IF NOT EXISTS favorite_refresh (
                aid INTEGER PRIMARY KEY, day TEXT NOT NULL, checked TEXT NOT NULL,
                price REAL, discount INTEGER, price_ok INTEGER NOT NULL
            );
        """)

    def is_favorite(aid):
        name = account()
        if not name:
            return False
        with radar.db() as db:
            return db.execute("SELECT 1 FROM game_favorites WHERE username=? AND aid=?", (name, aid)).fetchone() is not None

    web.jinja_env.globals["is_favorite"] = is_favorite

    @web.get("/favorites")
    def favorites():
        name = account()
        if not name:
            return deny()
        today = day()
        with radar.db() as db:
            rows = db.execute("""
                SELECT f.aid, g.name, p.price, p.discount, p.checked, p.price_ok,
                       (SELECT players FROM snapshots WHERE id=f.aid AND players IS NOT NULL ORDER BY ts DESC LIMIT 1) AS players,
                       (SELECT reviews FROM snapshots WHERE id=f.aid AND reviews IS NOT NULL ORDER BY ts DESC LIMIT 1) AS reviews
                FROM game_favorites f JOIN games g ON g.id=f.aid
                LEFT JOIN favorite_refresh p ON p.aid=f.aid AND p.day=?
                WHERE f.username=?
                ORDER BY COALESCE(p.discount,0) DESC,f.added DESC,f.aid
            """, (today, name)).fetchall()
        return render_template("favorites.html", games=rows, limit=None if role() == "super" else LIMIT)

    @web.post("/favorites/<int:aid>")
    def change_favorite(aid):
        name = account()
        if not name:
            return deny()
        remove = request.form.get("action") == "remove"
        with radar.db() as db:
            result = change(db, name, aid, remove, role() == "super", radar.now())
        if result == "unknown":
            return render_template("publisher_error.html", error="游戏未收录。"), 404
        if request.form.get("from") == "game":
            return redirect(url_for("game", aid=aid, favorite=result, _anchor="game-favorite"), 303)
        return redirect(url_for("favorites", favorite=result), 303)


def change(db, username, aid, remove, unlimited, stamp):
    db.execute("BEGIN IMMEDIATE")
    if remove:
        db.execute("DELETE FROM game_favorites WHERE username=? AND aid=?", (username, aid))
        return "removed"
    if not db.execute("SELECT 1 FROM games WHERE id=?", (aid,)).fetchone():
        return "unknown"
    if db.execute("SELECT 1 FROM game_favorites WHERE username=? AND aid=?", (username, aid)).fetchone():
        return "saved"
    if not unlimited and db.execute("SELECT count(*) FROM game_favorites WHERE username=?", (username,)).fetchone()[0] >= LIMIT:
        return "full"
    db.execute("INSERT INTO game_favorites VALUES (?,?,?)", (username, aid, stamp))
    return "saved"


def waiting_games(db, today, limit=25):
    return [r[0] for r in db.execute("""
        SELECT DISTINCT f.aid FROM game_favorites f JOIN games g ON g.id=f.aid
        LEFT JOIN favorite_refresh r ON r.aid=f.aid AND r.day=?
        WHERE r.aid IS NULL ORDER BY f.aid LIMIT ?
    """, (today, limit))]


def schedule_once(radar):
    if radar.auto_hold.is_set():
        return
    today = day()
    with radar.db() as db:
        if db.execute("""SELECT 1 FROM task_queue171 WHERE path=? AND
                (state IN ('waiting','running') OR (state='cancelled' AND form=?)) LIMIT 1""",
                (PATH, '{"day": "' + today + '"}')).fetchone():
            return
        if not waiting_games(db, today, 1):
            return
    radar.taskqueue171.submit(PATH, {"day": today}, "auto")


def scheduler(radar):
    pause = Event()
    while True:
        try:
            schedule_once(radar)
        except Exception:
            radar.app.logger.exception("Unable to schedule favorite refresh")
        pause.wait(30)


def refresh(radar, today):
    today = day()
    with radar.db() as db:
        ids = waiting_games(db, today)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda aid: refresh_game(radar, aid, today), ids))
    return f"收藏游戏每日刷新 · 处理 {len(ids)} 款，价格核验 {sum(results)} 款"


def refresh_game(radar, aid, today):
    price = discount = None
    ok = False
    try:
        data = radar.js("https://store.steampowered.com/api/appdetails", appids=aid,
                        cc="CN", l="schinese").get(str(aid), {}).get("data")
        if data and data.get("is_free") is True:
            price, discount, ok = 0, 0, True
        elif data:
            offer = data.get("price_overview") or {}
            final, percent = offer.get("final"), offer.get("discount_percent")
            if (offer.get("currency") == "CNY" and type(final) is int and final >= 0
                    and type(percent) is int and 0 <= percent <= 100):
                price, discount, ok = final / 100, percent, True
    except radar.Stopped:
        raise
    except Exception:
        pass
    radar.snapshot(aid, "all")
    radar.check_stop()
    with radar.db() as db:
        db.execute("""INSERT INTO favorite_refresh VALUES (?,?,?,?,?,?)
            ON CONFLICT(aid) DO UPDATE SET day=excluded.day,checked=excluded.checked,
             price=excluded.price,discount=excluded.discount,price_ok=excluded.price_ok
             WHERE favorite_refresh.day<=excluded.day""", (aid, today, radar.now(), price, discount, ok))
        if ok:
            db.execute("UPDATE games SET price=?,discount=? WHERE id=?", (price, discount, aid))
    return ok
