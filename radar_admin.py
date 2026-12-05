"""Session authentication for Radar's administrative operations."""

from collections import defaultdict, deque
from datetime import timedelta
from pathlib import Path
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

from flask import jsonify, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash



def install(app, database, state_dir, origin, cookie_path, initial_accounts):
    state_dir = Path(state_dir)
    app.secret_key = (state_dir / "admin-session.key").read_bytes()
    app.config.update(
        SESSION_COOKIE_NAME="radar_admin",
        SESSION_COOKIE_PATH=cookie_path or "/",
        SESSION_COOKIE_SECURE=True,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        SESSION_REFRESH_EACH_REQUEST=False,
    )
    with database() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS radar_admin_users(
            username TEXT PRIMARY KEY, password_hash TEXT NOT NULL, activated INTEGER NOT NULL
        )""")
        for name, password_hash in initial_accounts.items():
            if not db.execute("SELECT 1 FROM radar_admin_users WHERE username=?", (name,)).fetchone():
                db.execute("INSERT INTO radar_admin_users VALUES (?,?,0)",
                           (name, password_hash))

    with database() as db:
        known_users = {row[0] for row in db.execute('SELECT username FROM radar_admin_users')}
    failures = defaultdict(deque)
    guard = Lock()

    def same_origin():
        header = request.headers.get("Origin")
        if not header:
            referer = urlsplit(request.headers.get("Referer", ""))
            header = f"{referer.scheme}://{referer.netloc}"
        return header == origin

    def authenticated():
        return bool(session.get("radar_admin"))

    def deny():
        if request.headers.get("Sec-Fetch-Mode") == "navigate" or "text/html" in request.headers.get("Accept", ""):
            return redirect(url_for("home", view="settings", _anchor="radar-admin-login"), 303)
        result = jsonify(ok=False, message="请先登录管理员账号。")
        result.headers["X-Radar-Admin-Required"] = "1"
        return result, 403

    @app.post("/admin/login")
    def radar_admin_login():
        if not same_origin():
            return jsonify(ok=False, message="请求来源无效。"), 403
        name = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        replacement = request.form.get("new_password", "")
        if name not in known_users or max(len(password), len(replacement)) > 256:
            return jsonify(ok=False, message="账号或密码错误。"), 401
        stamp = monotonic()
        with guard:
            attempts = failures[name]
            while attempts and stamp - attempts[0] >= 60:
                attempts.popleft()
            if len(attempts) >= 10:
                return jsonify(ok=False, message="尝试次数过多，请一分钟后再试。"), 429
            attempts.append(stamp)
        with database() as db:
            row = db.execute("SELECT password_hash,activated FROM radar_admin_users WHERE username=?", (name,)).fetchone()
            if not row or not check_password_hash(row[0], password):
                return jsonify(ok=False, message="账号或密码错误。"), 401
            if not row[1]:
                if not replacement:
                    return jsonify(ok=False, setup=True, message="首次登录请设置新密码。"), 428
                if len(replacement) < 6 or replacement == password:
                    return jsonify(ok=False, setup=True, message="新密码至少 6 个字符，且须与初始密码不同。"), 400
                saved = db.execute("""UPDATE radar_admin_users SET password_hash=?,activated=1
                                      WHERE username=? AND activated=0""",
                                   (generate_password_hash(replacement), name))
                if saved.rowcount != 1:
                    return jsonify(ok=False, message="该账号已激活，请用新密码登录。"), 409
        session.clear()
        session.permanent = True
        session["radar_admin"] = name
        return jsonify(ok=True)

    @app.post("/admin/logout")
    def radar_admin_logout():
        if not same_origin():
            return jsonify(ok=False, message="请求来源无效。"), 403
        session.clear()
        return jsonify(ok=True)

    @app.after_request
    def prevent_shared_caching(response):
        if response.mimetype == "text/html" or request.path.startswith("/admin/"):
            response.headers["Cache-Control"] = "private, no-store"
            response.vary.add("Cookie")
        return response

    app.jinja_env.globals["radar_admin_name"] = lambda: session.get("radar_admin", "")
    return authenticated, same_origin, deny

