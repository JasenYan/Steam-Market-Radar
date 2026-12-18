"""Compressed report snapshots with browser-side PDF output."""
from collections import Counter
from weekly_report import enrich_week, weekly_tier, week_groups
from datetime import date, timedelta
from hot_tags import GENERAL_TAGS, game_heat
from statistics import median
from urllib.parse import urlsplit
from os import environ
import gzip
import json

from flask import abort, redirect, render_template, request, url_for


def install(web, radar, may_generate):
    web.jinja_env.globals['week_groups'] = week_groups
    web.jinja_env.globals['market_reports_available'] = True
    with radar.db() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS market_report_archive (
            period TEXT, start_day TEXT, end_day TEXT NOT NULL, created TEXT NOT NULL,
            payload BLOB NOT NULL, PRIMARY KEY(period,start_day))""")

    @web.get("/market-reports")
    def market_reports():
        today = date.fromisoformat(radar.now()[:10])
        with radar.db() as db:
            rows = db.execute("""SELECT period,start_day,end_day,created,length(payload) AS bytes
                FROM market_report_archive ORDER BY start_day DESC,period LIMIT 100""").fetchall()
        return render_template("market_report_index.html", archive=rows, may_generate=may_generate(),
                               yesterday=(today-timedelta(days=1)).isoformat())

    @web.get("/market-reports/<period>/<start>")
    def market_report(period, start):
        with radar.db() as db:
            row = db.execute("SELECT * FROM market_report_archive WHERE period=? AND start_day=?",(period,start)).fetchone()
        if row is None:
            abort(404)
        return render_template("market_report_view.html", report=json.loads(gzip.decompress(row["payload"])),
                               row=row, origin=(environ.get("RADAR_PUBLIC_ORIGIN") or request.host_url).rstrip("/"),
                               printed=request.args.get("print") == "1",
                               exported=radar.now(), orientation="landscape" if request.args.get("paper")=="landscape" else "portrait")

    @web.post("/market-reports/generate")
    def market_report_generate():
        if not may_generate():
            abort(403)
        period=request.form.get("period","")
        if period not in ("daily","weekly"):
            abort(400)
        try:
            start=date.fromisoformat(request.form.get("day",""))
        except ValueError:
            abort(400)
        if period=="weekly":
            start-=timedelta(days=start.weekday())
        end=start+timedelta(days=6 if period=="weekly" else 0)
        if end>=date.fromisoformat(radar.now()[:10]):
            return "请选择已经结束的日期或周（北京时间）。",400
        with radar.db() as db:
            report=build(db,period,start,end)
            body=gzip.compress(json.dumps(report,ensure_ascii=False,separators=(",",":")).encode(),mtime=0)
            if period == "weekly":
                db.execute("CREATE TABLE IF NOT EXISTS pending_market_weeks(day TEXT PRIMARY KEY, created TEXT)")
                db.execute("DELETE FROM pending_market_weeks WHERE day=?", (start.isoformat(),))
            db.execute("INSERT OR REPLACE INTO market_report_archive VALUES (?,?,?,?,?)",
                       (period,start.isoformat(),end.isoformat(),radar.now(),body))
        return redirect(url_for("market_report",period=period,start=start.isoformat()),303)


def build(db,period,start,end):
    lo,hi=start.isoformat(),end.isoformat()
    stop=(end+timedelta(days=1)).isoformat()
    previous=(start-(end-start)-timedelta(days=1)).isoformat()
    games=db.execute("""
        SELECT g.id,g.name,g.cn,g.released,g.tags,g.cover,
            (SELECT max(s.players) FROM snapshots s WHERE s.id=g.id AND s.ts>=g.released AND s.ts<?) AS peak,
            (SELECT reviews FROM snapshots s WHERE s.id=g.id AND s.reviews IS NOT NULL AND s.ts>=g.released AND s.ts<? ORDER BY s.ts DESC LIMIT 1) AS reviews,
            (SELECT positive FROM snapshots s WHERE s.id=g.id AND s.reviews IS NOT NULL AND s.ts>=g.released AND s.ts<? ORDER BY s.ts DESC LIMIT 1) AS positive
        FROM games g WHERE g.upcoming=0 AND g.released BETWEEN ? AND ?
          AND g.released GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
    """,(stop,stop,stop,lo,hi)).fetchall()
    before=db.execute("""SELECT count(*) FROM games WHERE upcoming=0 AND released>=? AND released<?
        AND released GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'""",(previous,lo)).fetchone()[0]
    grades={}
    assessments=[]
    for aid,payload in db.execute("""SELECT id,payload FROM potential_records WHERE period=? AND day=? AND zone='Asia/Shanghai'""",(period,lo)):
        data=json.loads(payload)
        grade=data.get("state")
        if period == "weekly":
            grade = weekly_tier(data)
            data["state"] = grade
            grades[aid] = grade
        elif grade in ("高潜力","潜力","观察"):
            grades[aid]=grade
        if grade in ("高潜力","潜力"):
            assessments.append(dict(id=aid, **{key:data.get(key) for key in (
                "name","state","age","score","players","peak_players","avg_players","coverage",
                "reviews","growth","week_growth","observed_days","positive","reason","stage","data_anomalies","review_watch")}))
    ranked=sorted(games,key=lambda g:(g["peak"] is None,-(g["peak"] or 0),-(g["reviews"] or 0),g["id"]))
    featured=[dict(id=g["id"],name=g["name"],peak=g["peak"],reviews=g["reviews"],
                   rate=round(100*g["positive"]/g["reviews"]) if g["reviews"] and g["positive"] is not None else None,
                   grade=grades.get(g["id"])) for g in ranked[:12]]
    tags=Counter(tag for g in games for tag in set((g["tags"] or "").split(" | ")) if tag)
    report=dict(total=len(games),previous=before,cn=sum(bool(g["cn"]) for g in games),
                online=sum(g["peak"] is not None for g in games),rated=sum(g["reviews"] is not None for g in games),
                high=sum(grades.get(g["id"])=="高潜力" for g in games),featured=featured,tags=tags.most_common(8),
                daily=sorted(Counter(g["released"] for g in games).items()))


    if period=="daily":
        covers={}
        for game in games:
            cover=game["cover"] or ""
            try:
                host=urlsplit(cover)
                if host.scheme=="https" and (host.hostname or "").endswith((".steamstatic.com",".akamaihd.net",".cdn.queniuqe.com")):
                    covers[game["id"]]=cover
            except ValueError:
                continue
        today_ids={g["id"] for g in games}
        report["today_assessments"]=[dict(g,cover=covers.get(g["id"])) for g in assessments if g["id"] in today_ids]
        report["tracking"]=[{k:g[k] for k in ("id","name","state","age","score","peak_players","growth")} for g in assessments if g["id"] not in today_ids]
        report["launch_trend"]=[]
        first=start-timedelta(days=6)
        counts=dict(db.execute("SELECT released,count(*) FROM games WHERE upcoming=0 AND released BETWEEN ? AND ? GROUP BY released",(first.isoformat(),lo)))
        for i in range(7):
            day=(first+timedelta(days=i)).isoformat()
            report["launch_trend"].append((day,counts.get(day,0)))
    else:
        by_id={g["id"]:g for g in games}
        report["weekly_assessments"]=[]
        for g in sorted(assessments,key=lambda x:(x["state"]!="高潜力",-(x["score"] or 0),x["id"])):
            sample=by_id.get(g["id"])
            if sample is None:
                continue
            cover=sample["cover"] or ""
            try:
                url=urlsplit(cover)
                if url.scheme!="https" or not (url.hostname or "").endswith((".steamstatic.com",".akamaihd.net",".cdn.queniuqe.com")):
                    cover=""
            except ValueError:
                cover=""
            report["weekly_assessments"].append(dict(g,cover=cover,peak=sample["peak"],reviews=sample["reviews"],positive=sample["positive"]))
        days=Counter(g["released"] for g in games)
        report["weekdays"]=[((start+timedelta(days=i)).isoformat(),days[(start+timedelta(days=i)).isoformat()]) for i in range(7)]
        report["week_peak"]=max(report["weekdays"],key=lambda x:x[1])
        report["potential"]=sum(g["state"]=="潜力" for g in report["weekly_assessments"])
        report["online_leaders"]=[dict(name=g["name"],id=g["id"],v=g["peak"]) for g in ranked if g["peak"] is not None][:8]
        report["review_leaders"]=[dict(name=g["name"],id=g["id"],v=g["reviews"])
                                  for g in sorted(games,key=lambda x:(-(x["reviews"] or 0),x["id"])) if g["reviews"] is not None][:8]
        report["frequency"]=tags.most_common(12)
        enrich_week(db, report, start, by_id, grades)
    groups={}
    for game in games:
        for tag in set((game["tags"] or "").split(" | ")):
            if tag and tag.casefold() not in GENERAL_TAGS:
                groups.setdefault(tag,[]).append(game)
    hot=[]
    for tag,members in groups.items():
        paired=[g for g in members if g["peak"] is not None and g["reviews"] is not None]
        if len(paired)<3 or len(paired)*2<len(members):
            continue
        p=median(g["peak"] for g in paired)
        r=median(g["reviews"] for g in paired)
        typical=game_heat(p,r)
        leading=sorted((game_heat(g["peak"],g["reviews"]) for g in paired),reverse=True)
        leading=[v for v in leading if v>=40]
        standout=median(leading[:3]) if len(leading)>=2 else typical
        score=.55*typical+.45*max(typical,standout)
        if score>0:
            hot.append((tag,round(score,1),len(members),len(paired),p,r))
    report["hot_tags"]=sorted(hot,key=lambda x:(-x[1],-x[3],x[0].casefold()))[:12]
    if period=='daily':
        add_daily_movements(db,report,start)
    return report


def add_daily_movements(db, report, day):
    prior=(day-timedelta(days=1)).isoformat()
    def load(target):
        return {aid:json.loads(payload) for aid,payload in db.execute(
            "SELECT id,payload FROM potential_records WHERE period='daily' AND zone='Asia/Shanghai' AND day=?", (target,))}
    current=load(day.isoformat())
    previous=load(prior)
    order={"潜力":1,"高潜力":2}
    totals=Counter()
    dropped=[]
    def age_key(game):
        age=game.get("age")
        return (age if isinstance(age,int) else 999, -(game.get("score") or 0),game["id"])
    for game in report["tracking"]+report["today_assessments"]:
        before=previous.get(game["id"],{}).get("state")
        game["previous_state"]=before
        status=""
        if previous:
            new=order[game["state"]]
            old=order.get(before,0)
            if not old:status="新增上榜"
            elif new>old:status="晋级"
            elif new<old:status="降档"
        game["movement"]=status
        if status:totals[status]+=1
    if previous and current:
        for aid,old in previous.items():
            if old.get("state") not in order:
                continue
            new=current.get(aid)
            if new and new.get("state") in order:
                continue
            old_age=old.get("age")
            age=new.get("age") if new else (old_age+1 if isinstance(old_age,int) else None)
            if new and new.get("state") in ("观察","未入选"):
                movement="掉出潜力榜"
            elif not new and isinstance(age,int) and age>=7:
                movement="跟踪期结束"
            else:
                movement="当日无评估"
            totals[movement]+=1
            shown=new or old
            dropped.append(dict(id=aid,name=shown.get("name") or old.get("name") or str(aid),age=age,
                                previous_state=old["state"],state=new.get("state") if new else "—",
                                score=new.get("score") if new else None,movement=movement))
    report["tracking"].sort(key=age_key)
    report["movement_summary"]=dict(totals)
    report["movement_available"]=bool(previous and current)
    report["exits"]=sorted(dropped,key=age_key)


def archive_closed_periods(radar):
    """Catch up missed dates after restart without replacing manual reports."""
    today=date.fromisoformat(radar.now()[:10])
    yesterday=today-timedelta(days=1)
    latest_week=today-timedelta(days=today.weekday()+7)
    with radar.db() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS market_report_auto (
            period TEXT PRIMARY KEY, last_day TEXT NOT NULL)""")
        db.execute("CREATE TABLE IF NOT EXISTS pending_market_weeks(day TEXT PRIMARY KEY, created TEXT)")
        ready = db.execute("""
            SELECT p.day,p.created FROM pending_market_weeks p JOIN potential_runs r
            ON r.day=p.day AND r.period='weekly' AND r.zone='Asia/Shanghai'
        """).fetchall()
    for day, stamp in ready:
        start = date.fromisoformat(day)
        with radar.db() as db:
            db.execute("BEGIN")
            report = build(db, "weekly", start, start+timedelta(days=6))
            db.rollback()
            body = gzip.compress(json.dumps(report, ensure_ascii=False, separators=(",",":")).encode(), mtime=0)
            db.execute("""UPDATE market_report_archive SET payload=?, created=?
                WHERE period='weekly' AND start_day=? AND created=?
                AND EXISTS (SELECT 1 FROM pending_market_weeks WHERE day=? AND created=?)""",
                (body, radar.now(), day, stamp, day, stamp))
            db.execute("DELETE FROM pending_market_weeks WHERE day=? AND created=?", (day, stamp))
    for period,latest,days in (("daily",yesterday,1),("weekly",latest_week,7)):
        with radar.db() as db:
            row=db.execute("SELECT last_day FROM market_report_auto WHERE period=?",(period,)).fetchone()
        start=date.fromisoformat(row[0])+timedelta(days=days) if row else latest
        while start<=latest:
            if radar.status.get("running"):
                return
            end=start+timedelta(days=days-1)
            lo=start.isoformat()
            with radar.db() as db:
                exists=db.execute("SELECT 1 FROM market_report_archive WHERE period=? AND start_day=?",(period,lo)).fetchone()
                if not exists:
                    # Read every report metric against the same database snapshot.
                    db.execute("BEGIN")
                    report=build(db,period,start,end)
                    db.rollback()
                    body=gzip.compress(json.dumps(report,ensure_ascii=False,separators=(",",":")).encode(),mtime=0)
                    stamp = radar.now()
                    inserted = db.execute("INSERT OR IGNORE INTO market_report_archive VALUES (?,?,?,?,?)",
                                          (period,lo,end.isoformat(),stamp,body))
                    if inserted.rowcount and period == "weekly" and not report["week_ready"]:
                        db.execute("INSERT OR REPLACE INTO pending_market_weeks VALUES (?,?)", (lo, stamp))
                db.execute("""INSERT INTO market_report_auto VALUES (?,?)
                    ON CONFLICT(period) DO UPDATE SET last_day=max(last_day,excluded.last_day)""",(period,lo))
            start+=timedelta(days=days)


def run_auto_archive(radar, logger):
    from threading import Event

    wait=Event()
    while True:
        try:
            if not radar.status.get("running"):
                archive_closed_periods(radar)
        except Exception:
            logger.exception("Market report automatic archive failed")
        wait.wait(30)
