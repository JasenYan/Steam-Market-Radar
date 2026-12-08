"""Serve Radar on loopback, optionally mounted below a URL prefix."""

import json
import logging
import radar_admin
import os
import re
import threading
from datetime import date, timedelta
from hashlib import sha256
from hmac import compare_digest
from threading import Lock
from time import monotonic

from flask import abort, redirect, request, session, url_for
from jinja2 import BaseLoader
from waitress import serve
from werkzeug.middleware.dispatcher import DispatcherMiddleware
from werkzeug.wrappers import Response

import app as radar
import radar16
import radar_storage
import steam_browser_bundle
import game_favorites
import sample_retention

PREFIX = os.environ.get("RADAR_URL_PREFIX", "").rstrip("/")
if PREFIX and not re.fullmatch(r"(?:/[A-Za-z0-9_-]+)+", PREFIX):
    raise ValueError("RADAR_URL_PREFIX must contain URL path segments")
web = radar.app
PATH_ATTRIBUTE = re.compile(r"""((?:href|src|action)=["'])/(?![/])""")
JS_PATH = re.compile(r"""(['"`])(/(?:queue171|game|timezone|status|potential|stop)(?=[/?'"`]))""")


class PrefixedTemplateLoader(BaseLoader):
    def __init__(self, original):
        self.original = original

    def get_source(self, environment, template):
        source, filename, fresh = self.original.get_source(environment, template)
        source = PATH_ATTRIBUTE.sub(lambda m: m[1] + PREFIX + "/", source)
        source = JS_PATH.sub(lambda m: m[1] + PREFIX + m[2], source)
        if template == "index.html" and not ADMIN_ENABLED:
            source = source.replace(
                '<nav class="settings-nav">',
                '<p class="muted" role="status">&#27492;&#39029;&#38754;&#20165;&#20379;&#26597;&#30475;&#12290;</p>'
                '<style>main form[method="post" i]:not(#storage-mode-form), #stopbtn,'
                '#queue171-panel th:last-child,#queue171-panel td:last-child'
                '{display:none!important}</style><nav class="settings-nav">',
                1,
            )
        return source, filename, fresh


web.jinja_loader = PrefixedTemplateLoader(web.jinja_loader)


_report_lock = Lock()
_last_report_request = float("-inf")


def refresh_public_report():
    global _last_report_request
    today = date.fromisoformat(radar.today())
    period = request.form.get("period", "daily")
    zone = request.form.get("zone") or radar16.zone_key()
    if zone != radar16.zone_key():
        return "只能生成服务器当前时区的报告。其他时区可查看已有归档。", 400
    try:
        day = date.fromisoformat(request.form.get("day") or today.isoformat())
    except ValueError:
        return "评估日期无效。", 400
    if period == "daily":
        if not today - timedelta(days=6) <= day <= today:
            return "在线补算支持最近 7 个自然日。", 400
    elif period == "weekly":
        day -= timedelta(days=day.weekday())
        if day + timedelta(days=6) >= today or day < today - timedelta(days=35):
            return "请选择最近五周内已结束的一周。", 400
    else:
        return "无效的报告类型。", 400
    if not _report_lock.acquire(blocking=False):
        return "报告正在生成，请稍后刷新。", 429
    try:
        stamp = monotonic()
        if stamp - _last_report_request < 15:
            return redirect(url_for("home", view="potential", day=day.isoformat(), period=period, zone=zone), 303)
        _last_report_request = stamp
        if period == "daily":
            radar16.evaluate_daily(day.isoformat())
        else:
            radar16.evaluate_week(day.isoformat())
    finally:
        _report_lock.release()
    return redirect(url_for("home", view="potential", day=day.isoformat(), period=period, zone=zone), 303)



ADMIN_ENABLED = bool(os.environ.get("RADAR_AUTH_DIR") and os.environ.get("RADAR_PUBLIC_ORIGIN"))
if ADMIN_ENABLED:
    signed_in, same_origin, deny, role, role_denied = radar_admin.install(
        web, radar.db, os.environ["RADAR_AUTH_DIR"], os.environ["RADAR_PUBLIC_ORIGIN"], PREFIX or "/",
        json.loads(os.environ.get("RADAR_INITIAL_ADMIN_HASHES", "{}")),
    )
web.jinja_env.globals["radar_admin_enabled"] = ADMIN_ENABLED
web.config["RADAR_COMPANY_BIND_ENABLED"] = ADMIN_ENABLED
if ADMIN_ENABLED:
    game_favorites.install(web, radar, lambda: session.get("radar_admin") if signed_in() else None, role, deny)


def admin_signed_in():
    return ADMIN_ENABLED and signed_in()


def admin_role():
    return role() if ADMIN_ENABLED else ""


def admin_deny():
    return deny() if ADMIN_ENABLED else abort(403)


def admin_role_denied():
    return role_denied() if ADMIN_ENABLED else abort(403)


def radar_can(feature):
    if not admin_signed_in():
        return False
    role = admin_role()
    if feature == "personal":
        return role in ("super", "collector", "user")
    if feature == "collect":
        return role in ("super", "collector")
    return role == "super"


web.jinja_env.globals["radar_can"] = radar_can

with radar.db() as db:
    for table in ("rules","task_queue171"):
        if "owner" not in {row[1] for row in db.execute("PRAGMA table_info("+table+")")}:
            db.execute("ALTER TABLE "+table+" ADD COLUMN owner TEXT")

def can_manage_owned(owner):
    return radar_can("super") or (radar_can("collect") and bool(owner) and owner == session.get("radar_admin"))

web.jinja_env.globals["can_manage_owned"] = can_manage_owned
radar.app.config["RADAR_CAN_MANAGE_OWNED"] = can_manage_owned



def protect_collection_controls():
    if request.method == "POST" and (
        request.path in {"/market-reports/generate", "/date-report/since", "/storage/report-mode", "/rules", "/potential/config", "/timezone", "/release-default", "/settings"}
        or re.fullmatch(r"/(?:rules/[0-9]+/[^/]+|rules16/[0-9]+/edit)",request.path)
    ) and not radar_can("super"):
        return admin_role_denied() if admin_signed_in() else admin_deny()

    if request.path == "/" and request.args.get("view") == "settings" and not radar_can("collect"):
        if not admin_signed_in():
            return redirect(url_for("home", _anchor="radar-admin-login"), 303)
        return redirect(url_for("home"), 303)

    if request.path == "/browser-import" and request.method in {"GET","HEAD"} and not radar_can("collect"):
        return admin_role_denied() if admin_signed_in() else admin_deny()
    if (request.path in {'/', '/export'} and request.args.get('view') == 'watch') or re.fullmatch(r'/watch/\d+', request.path):
        if not ADMIN_ENABLED:
            abort(403)
        if not signed_in():
            return deny()
    if ADMIN_ENABLED and request.method == "POST":
        if request.path in {"/admin/login", "/admin/logout", "/admin/register"}:
            return None
        if signed_in():
            if not same_origin():
                abort(403)
            if request.path == "/date-report/since" and role() in ("super","collector"):
                return None
            if request.path == "/market-reports/generate" and role() in ("super", "collector"):
                return None

            if admin_role() == "collector":
                if re.fullmatch(r"/rules16/[0-9]+",request.path):
                    return None
                rule = re.fullmatch(r"/(?:rules/([0-9]+)/(?:delete|toggle)|rules16/([0-9]+)/edit)",request.path)
                queue = re.fullmatch(r"/queue171/([^/]+)/cancel",request.path)
                if rule or queue:
                    with radar.db() as db:
                        if rule:
                            row=db.execute("SELECT owner FROM rules WHERE id=?",(int(rule[1] or rule[2]),)).fetchone()
                        else:
                            row=db.execute("SELECT owner FROM task_queue171 WHERE id=? AND trigger='manual'",(queue[1],)).fetchone()
                    if row and can_manage_owned(row[0]):
                        return None
                    return admin_role_denied()
            allowed = re.fullmatch(r"/(?:collect|stop|resume-auto|retry16|followers16|favorites/\d+|game/\d+/refresh|queue171/[^/]+/cancel|(?:publisher|developer)/(?:collect|refresh|bind-homepage)|(?:publishers|developers)/add|potential/run|browser-import)", request.path)
            if role() == "user" and not re.fullmatch(r"/(?:favorites|watch)/\d+", request.path):
                return role_denied()
            if role() not in ("super", "user") and not (allowed or re.fullmatch(r"/watch/\d+", request.path)):
                return role_denied()
            return None
        if request.path != "/potential/run":
            return deny()
    if request.method == 'POST' and request.path == '/storage/report-mode':
        return set_report_mode()
    if request.method == "POST" and request.path == "/potential/run":
        return refresh_public_report()
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        abort(403)


web.before_request_funcs.setdefault(None, []).insert(0, protect_collection_controls)

import market_reports
market_reports.install(web, radar, lambda: ADMIN_ENABLED and signed_in() and admin_role() == "super")

@web.post("/date-report/since")
def save_date_report_since():
    if not ADMIN_ENABLED or not signed_in() or not same_origin():
        abort(403)
    if role() not in ("super","collector"):
        return role_denied()
    since = request.form.get("since", "").strip()
    if since and (not re.fullmatch(r"[1-9][0-9]{3}-(?:0[1-9]|1[0-2])", since) or since > radar.today()[:7]):
        return "请输入有效且已到的统计起始月份。", 400
    with radar.db() as db:
        db.execute("INSERT OR REPLACE INTO settings VALUES ('date_report_since',?)", (since,))
    return redirect(url_for("home",view="reports"),303)



@web.after_request
def fix_redirect(response):
    target = response.headers.get("Location", "")
    if PREFIX and target.startswith("/") and not target.startswith(("//", PREFIX + "/")):
        response.headers["Location"] = PREFIX + target
    return response


@web.after_request
def mount_static_scripts(response):
    if (PREFIX and request.method == "GET" and request.endpoint == "static"
            and request.path.endswith(".js") and response.status_code == 200):
        response.direct_passthrough = False
        source = response.get_data(as_text=True)
        response.set_data(JS_PATH.sub(lambda m: m[1] + PREFIX + m[2], source))
        response.headers.pop("ETag", None)
        response.headers.pop("Last-Modified", None)
    return response


def serve_radar():
    with radar.db() as connection:
        connection.execute(
            "UPDATE runs SET finished=?, summary=?, result=? WHERE finished IS NULL",
            (radar.now(), "上次运行中断", "interrupted"),
        )
    try:
        radar16.evaluate_daily(radar.today())
    except Exception:
        logging.exception("Unable to prepare the current potential report")
    radar.taskqueue171.launch()
    threading.Thread(target=market_reports.run_auto_archive, args=(radar, web.logger), daemon=True).start()
    threading.Thread(target=sample_retention.run, args=(radar.db, web.logger), daemon=True).start()
    if ADMIN_ENABLED:
        threading.Thread(target=game_favorites.scheduler, args=(radar,), daemon=True).start()
    threading.Thread(target=radar.scheduler, daemon=True).start()
    application = DispatcherMiddleware(Response("Not Found", status=404), {PREFIX: web}) if PREFIX else web
    serve(application, host="127.0.0.1", port=int(os.environ.get("RADAR_PORT", "8765")), threads=8)



def report_storage():
    with radar.db() as connection:
        return radar_storage.measure(connection, radar.DB)


web.jinja_env.globals["report_storage"] = report_storage
web.jinja_env.globals["storage_admin_enabled"] = bool(os.environ.get("RADAR_STORAGE_ADMIN_SHA256"))


@web.post("/storage/report-mode")
def set_report_mode():
    if ADMIN_ENABLED and signed_in():
        return save_storage_mode()
    expected = os.environ.get("RADAR_STORAGE_ADMIN_SHA256", "").strip().lower()
    if not re.fullmatch(r"[a-f0-9]{64}", expected):
        abort(403)
    supplied = request.form.get("admin_key", "").strip()
    if not compare_digest(sha256(supplied.encode()).hexdigest(), expected):
        return "管理密钥无效。", 403
    return save_storage_mode()


def save_storage_mode():
    value = request.form.get("mode")
    if value not in radar_storage.MODES:
        return "未知保存方式。", 400
    with radar.db() as connection:
        radar_storage.set_mode(connection, value)
    return redirect(url_for("home", view="settings", _anchor="report-storage"), 303)



steam_browser_bundle.install(web, radar)


if __name__ == "__main__":
    serve_radar()
