import json
import sqlite3
from datetime import datetime, timezone, timedelta
from urllib.parse import urlsplit
from pathlib import Path

from bs4 import BeautifulSoup
from flask import jsonify, render_template, request, url_for


def install(app, radar):
    bookmark = "javascript:" + " ".join(
        line.strip() for line in Path(__file__).with_name("steam-bookmark.js").read_text(encoding="utf-8").splitlines()
    )

    @app.route("/browser-import", methods=["GET", "POST"])
    def browser_import():
        entries, raw, message, error = [], "", "", ""
        outcomes = []
        is_json = request.accept_mimetypes.best == 'application/json'
        if request.method == "POST":
            try:
                uploaded = request.files.get("bundle")
                blob = uploaded.read(400001) if uploaded else request.form.get("verified_json", "").encode("utf-8")
                if len(blob) > 400000:
                    raise ValueError("文件过大，请缩小采集批次。")
                payload = json.loads(blob)
                entries = validate(payload, radar)
                if request.form.get("confirm") == "1":
                    with radar.db() as db:
                        samples = validated_metrics(payload)
                        sampled = 0
                        added = 0
                        outcomes = []
                        for entry in entries:
                            cols = ",".join(entry)
                            marks = ",".join("?" for _ in entry)
                            wrote = db.execute(
                                f"INSERT INTO games ({cols}) VALUES ({marks}) ON CONFLICT(id) DO NOTHING",
                                tuple(entry.values())).rowcount
                            added += wrote
                            updated = False
                            if not wrote:
                                updated = bool(db.execute(
                                    "UPDATE games SET name=CASE WHEN name=english AND ?<>? THEN ? ELSE name END,"
                                    "cover=CASE WHEN coalesce(cover,'')='' THEN ? ELSE cover END "
                                    "WHERE id=? AND ((name=english AND ?<>?) OR (coalesce(cover,'')='' AND ?<>''))",
                                    (entry['name'],entry['english'],entry['name'],entry['cover'],entry['id'],
                                     entry['name'],entry['english'],entry['cover'])).rowcount)
                            if entry['id'] in samples:
                                ts,price,rev,pos,cn,cnpos=samples[entry['id']]
                                if price is not None:
                                    db.execute("UPDATE games SET price=? WHERE id=? AND price IS NULL",(price,entry['id']))
                                if rev is not None or cn is not None:
                                    sampled+=db.execute("INSERT INTO snapshots(id,ts,reviews,positive,cnreviews,cnpositive,price) VALUES(?,?,?,?,?,?,?) ON CONFLICT(id,ts) DO NOTHING",
                                                        (entry['id'],ts,rev,pos,cn,cnpos,price)).rowcount
                            outcomes.append(dict(name=entry['name'], added=bool(wrote), updated=updated, href=url_for('game', aid=entry['id'])))
                    message = f"入库完成：新增 {added} 款，补齐名称或封面 {sum(item['updated'] for item in outcomes)} 款，新增评价采样 {sampled} 条。"
                    if is_json:
                        return jsonify(ok=True, message=message, games=outcomes)
                    entries = []
                else:
                    raw = blob.decode("utf-8")
                    message = f"待确认 {len(entries)} 款游戏。未核验或超出批次的项目不会写入。"
            except (ValueError, TypeError, AttributeError, KeyError) as exc:
                error = str(exc) if type(exc) is ValueError else "文件格式错误，请使用采集书签导出的文件。"
            except sqlite3.Error:
                app.logger.exception("Browser import write failed")
                error = "数据库暂时无法写入，未保存本批游戏。请稍后重试。"
            if error and is_json:
                return jsonify(ok=False, message=error), 400
        return render_template("browser_import.html", bookmark=bookmark, entries=entries, raw=raw,
                               message=message, error=error, outcomes=outcomes, v="publishers")


def validate(payload, radar):
    kind = payload["kind"]
    company = payload["company"].strip()
    games = payload["games"]
    if payload.get("version") != 1 or kind not in ("developer", "publisher") or not 1 <= len(company) <= 150 or not 1 <= len(games) <= 500:
        raise ValueError("采集文件缺少有效的公司或游戏列表。")
    result = {}
    for g in games:
        aid = g["id"]
        if type(aid) is not int or not 0 < aid <= 4294967295 or g["type"] != "game":
            raise ValueError("文件包含无效 AppID 或非游戏项目。")
        def names(key):
            values = g.get(key, [])
            if not isinstance(values,list) or len(values)>50 or any(not isinstance(v,str) or len(v)>150 for v in values):
                raise ValueError("公司资料格式错误。")
            return values
        developers, publishers = names("developers"), names("publishers")
        if company.casefold() not in {v.casefold() for v in (developers if kind=="developer" else publishers)}:
            raise ValueError(f"AppID {aid} 的公司归属与文件不一致。")
        title = g["name"].strip()
        localized = (g.get("localized_name") or "").strip()
        display_name = localized if 0 < len(localized) <= 300 else title
        cover = g.get("header_image") or ""
        u = urlsplit(cover)
        host = u.hostname or ""
        if u.scheme!="https" or not host.endswith((".steamstatic.com",".akamaihd.net")) or len(cover)>1000: cover=""
        rd = g["release_date"]
        if not title or len(title)>300 or type(rd.get("coming_soon")) is not bool:
            raise ValueError(f"AppID {aid} 缺少有效名称或发售状态。")
        released, release_raw, _, precision, _ = radar.release_values(rd, None)
        lang = BeautifulSoup(g.get("supported_languages","")[:5000], "html.parser").get_text(" ", strip=True)
        result[aid] = dict(id=aid,name=display_name,english=title,released=released,release_raw=release_raw,
                           release_precision=precision,upcoming=int(rd["coming_soon"]),languages=lang,
                           cn=int("Simplified Chinese" in lang),tw=int("Traditional Chinese" in lang),
                           cover=cover,developers=" | ".join(developers),publishers=" | ".join(publishers),
                           free=int(g.get("is_free") is True),early=0,demo=0,updated=radar.now())
    return list(result.values())



def validated_metrics(payload):
    result={}
    for game in payload["games"]:
        try:
            stamp=datetime.fromisoformat(game["sampled_at"])
            if stamp.tzinfo is None:continue
            if not timedelta(minutes=-5)<=datetime.now(timezone.utc)-stamp<=timedelta(days=7):continue
            stamp=stamp.astimezone(timezone(timedelta(hours=8))).replace(tzinfo=None).isoformat(timespec="seconds")
            m=game["metrics"]
            price=m.get("price")
            if type(price) not in (int,float) or not 0<=price<=100000:price=None
            def pair(key):
                v=m.get(key)
                if isinstance(v,list) and len(v)==2 and all(type(n) is int for n in v) and 0<=v[1]<=v[0]<=100000000:return v
                return None,None
            result[game["id"]]=(stamp,price,*pair("all"),*pair("schinese"))
        except (KeyError,TypeError,ValueError,AttributeError):
            continue
    return result
