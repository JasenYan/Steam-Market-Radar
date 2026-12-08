"""Session authentication for Radar's administrative operations."""

from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from secrets import token_urlsafe
from hashlib import sha256
from pypinyin import lazy_pinyin
from pathlib import Path
from unicodedata import normalize
import re
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

from flask import jsonify, redirect, render_template, request, session, url_for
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
        if 'role' not in {row[1] for row in db.execute("PRAGMA table_info(radar_admin_users)")}:
            db.execute("ALTER TABLE radar_admin_users ADD COLUMN role TEXT NOT NULL DEFAULT 'super'")
        if 'revision' not in {row[1] for row in db.execute("PRAGMA table_info(radar_admin_users)")}:
            db.execute("ALTER TABLE radar_admin_users ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")
        db.execute("CREATE TABLE IF NOT EXISTS radar_daily_views(day TEXT PRIMARY KEY, views INTEGER NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS radar_daily_visitors(day TEXT, visitor TEXT, PRIMARY KEY(day,visitor))")
        for name, password_hash in initial_accounts.items():
            if not db.execute("SELECT 1 FROM radar_admin_users WHERE username=?", (name,)).fetchone():
                db.execute("INSERT INTO radar_admin_users(username,password_hash,activated,role) VALUES (?,?,0,'super')",
                           (name, password_hash))

    failures = defaultdict(deque)
    guard = Lock()

    def same_origin():
        header = request.headers.get("Origin")
        if not header:
            referer = urlsplit(request.headers.get("Referer", ""))
            header = f"{referer.scheme}://{referer.netloc}"
        return header == origin

    def authenticated():
        name = session.get("radar_admin")
        if not name:
            return False
        with database() as db:
            row = db.execute("SELECT role,revision FROM radar_admin_users WHERE username=?", (name,)).fetchone()
        return bool(row and row[0] not in ("pending", "deleted") and row[1] == session.get("radar_revision", 0))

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
        with database() as db:
            exists = db.execute("SELECT 1 FROM radar_admin_users WHERE username=?", (name,)).fetchone()
        if not exists or max(len(password), len(replacement)) > 256:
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
            row = db.execute("SELECT password_hash,activated,role,revision FROM radar_admin_users WHERE username=?", (name,)).fetchone()
            if not row or not check_password_hash(row[0], password):
                return jsonify(ok=False, message="账号或密码错误。"), 401
            if row[2] in ("pending", "deleted"):
                return jsonify(ok=False, message="账号待审核或已停用。"), 403
            if not row[1]:
                if not replacement:
                    return jsonify(ok=False, setup=True, message="首次登录请设置新密码。"), 428
                if len(replacement) < 6 or replacement == password:
                    return jsonify(ok=False, setup=True, message="新密码至少 6 个字符，且须与初始密码不同。"), 400
                saved = db.execute("""UPDATE radar_admin_users SET password_hash=?,activated=1
                                      WHERE username=? AND activated=0 AND revision=?""",
                                   (generate_password_hash(replacement), name, row[3]))
                if saved.rowcount != 1:
                    return jsonify(ok=False, message="该账号已激活，请用新密码登录。"), 409
        session.clear()
        session.permanent = True
        session["radar_admin"] = name
        session["radar_revision"] = row[3]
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

    app.jinja_env.globals["radar_admin_name"] = lambda: session.get("radar_admin", "") if authenticated() else ""
    def role():
        name = session.get("radar_admin")
        if not name:
            return ""
        with database() as db:
            row = db.execute("SELECT role FROM radar_admin_users WHERE username=?", (name,)).fetchone()
        return row[0] if row else ""

    def role_denied():
        if request.headers.get("Sec-Fetch-Mode") == "navigate" or "text/html" in request.headers.get("Accept", ""):
            return redirect(url_for("home", view="settings", _anchor="radar-forbidden"), 303)
        response = jsonify(ok=False, message="此操作仅限超级管理员。")
        response.headers["X-Radar-Super-Required"] = "1"
        return response, 403

    def center(message="", status=200):
        with database() as db:
            accounts = db.execute("SELECT username,role,activated FROM radar_admin_users ORDER BY role DESC,username").fetchall()
            traffic = db.execute("""SELECT v.day,v.views,
                (SELECT count(*) FROM radar_daily_visitors u WHERE u.day=v.day)
                FROM radar_daily_views v ORDER BY v.day DESC LIMIT 30""").fetchall()
        return render_template("admin_center.html", accounts=accounts, message=message, traffic=traffic), status

    @app.get("/admin/center")
    def radar_admin_center():
        if not authenticated():
            return deny()
        if role() != "super":
            return role_denied()
        return center("管理员已添加。" if request.args.get("added") == "1" else "")

    @app.post("/admin/center/accounts")
    def radar_admin_create():
        if not authenticated():
            return deny()
        if role() != "super" or not same_origin():
            return role_denied()
        name = normalize("NFKC", request.form.get("nickname", "").strip())
        pinyin = request.form.get("pinyin", "").strip().lower()
        if not 1 <= len(name) <= 5 or not name.isalnum() or not re.fullmatch("[a-z]{1,40}", pinyin):
            return center("请输入最多 5 个字的昵称和对应的姓名全拼。", 400)
        hashed = generate_password_hash(pinyin)
        duplicate = False
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            names = db.execute("SELECT username FROM radar_admin_users")
            duplicate = any(normalize("NFKC", row[0]).casefold() == name.casefold() for row in names)
            if not duplicate:
                db.execute("INSERT INTO radar_admin_users(username,password_hash,activated,role) VALUES(?,?,0,'collector')",
                           (name, hashed))
        if duplicate:
            return center("该昵称已经使用过，请换一个。", 409)
        return redirect(url_for("radar_admin_center", added=1), 303)

    @app.route("/admin/register", methods=["GET", "POST"])
    def radar_register():
        if request.method == "GET":
            return render_template("register.html")
        if not same_origin():
            return render_template("register.html", message="请求来源无效。"), 403
        name = normalize("NFKC", request.form.get("nickname", "").strip())
        password = request.form.get("password", "")
        if not 1 <= len(name) <= 5 or not name.isalnum() or not 8 <= len(password) <= 128:
            return render_template("register.html", message="昵称最多 5 个字，密码需要 8 至 128 个字符。"), 400
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            if any(normalize("NFKC", row[0]).casefold() == name.casefold() for row in db.execute("SELECT username FROM radar_admin_users")):
                return render_template("register.html", message="该昵称不可用。"), 409
            db.execute("INSERT INTO radar_admin_users(username,password_hash,activated,role) VALUES(?,?,1,'pending')", (name,generate_password_hash(password)))
        return render_template("register.html", message="已提交，请等待管理员审核。", submitted=True)

    @app.get("/admin/pinyin")
    def radar_admin_pinyin():
        if not authenticated() or role() != "super":
            return jsonify(pinyin=""),403
        nick = request.args.get("nickname","")[:5]
        return jsonify(pinyin=re.sub("[^a-z]", "", "".join(lazy_pinyin(nick)).lower()))

    @app.post("/admin/center/update-account")
    def update_account():
        if not authenticated() or role() != "super" or not same_origin():
            return role_denied()
        name = request.form.get("username","")
        action = request.form.get("action","")
        password = request.form.get("password","")
        with database() as db:
            if action == "approve":
                db.execute("UPDATE radar_admin_users SET role='user' WHERE role='pending' AND username=?", (name,))
            elif action == "delete":
                db.execute("UPDATE radar_admin_users SET role='deleted',revision=revision+1 WHERE role IN ('collector','user','pending') AND username=?", (name,))
            elif action in ("make_user", "make_collector"):
                new_role = "collector" if action == "make_collector" else "user"
                db.execute("UPDATE radar_admin_users SET role=?,revision=revision+1 WHERE role IN ('collector','user') AND role<>? AND username=?", (new_role,new_role,name))
            elif action == "reset" and 8 <= len(password) <= 128:
                db.execute("UPDATE radar_admin_users SET password_hash=?, activated=0, revision=revision+1 WHERE role IN ('collector','user') AND username=?", (generate_password_hash(password),name))
            else:
                return center("请选择有效操作，临时密码需要 8 至 128 个字符。",400)
        return redirect(url_for("radar_admin_center", updated=1),303)

    @app.after_request
    def count_page(response):
        if request.method != "GET" or response.status_code != 200 or response.mimetype != "text/html":
            return response
        if request.headers.get("Sec-Fetch-Mode") != "navigate" and "text/html" not in request.headers.get("Accept", ""):
            return response
        visitor = request.cookies.get("radar_visitor","")
        fresh = not re.fullmatch(r"[A-Za-z0-9_-]{24}",visitor)
        if fresh:
            visitor = token_urlsafe(18)
        day = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
        digest = sha256(day.encode()+app.secret_key+visitor.encode()).hexdigest()
        try:
            with database() as db:
                db.execute("INSERT INTO radar_daily_views VALUES (?,1) ON CONFLICT(day) DO UPDATE SET views=views+1",(day,))
                db.execute("INSERT OR IGNORE INTO radar_daily_visitors VALUES (?,?)",(day,digest))
                if fresh:
                    response.set_cookie("radar_visitor",visitor,max_age=2592000,secure=True,httponly=True,samesite="Lax",path=cookie_path or "/")
        except Exception:
            app.logger.exception("Unable to record page view")
        return response

    app.jinja_env.globals["radar_admin_role"] = role
    return authenticated, same_origin, deny, role, role_denied
