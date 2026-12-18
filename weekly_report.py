import json
from collections import Counter, defaultdict
from datetime import timedelta
from statistics import median


def weekly_tier(data):
    """Mirror the radar's weekly171 display grades, including older records."""
    state = data.get("state")
    if data.get("algorithm") in ("2.2", "2.3") and state != "周度潜力":
        return state
    if state in ("周度潜力", "潜力"):
        score = data.get("score") or 0
        if data.get("algorithm") in ("2.0", "2.1") or data.get("weekly_method") == "weekly171":
            if data.get("high_confirmed") and score >= 90:
                return "高潜力"
        elif state == "周度潜力" and score >= 85:
            return "高潜力"
        return "潜力"
    return "重点候选" if data.get("candidate") else state


def enrich_week(db, report, start, games, grades):
    dates = [d for d, _ in report["weekdays"]]
    prior = [(start - timedelta(days=7-i)).isoformat() for i in range(7)]
    previous = dict(db.execute("""
        SELECT released, count(*) FROM games WHERE upcoming=0
        AND released BETWEEN ? AND ? GROUP BY released
    """, (prior[0], prior[-1])))
    report["prior_counts"] = [previous.get(d, 0) for d in prior]
    report["week_ready"] = bool(grades or db.execute("""
        SELECT 1 FROM potential_runs WHERE period='weekly'
        AND zone='Asia/Shanghai' AND day=?
    """, (dates[0],)).fetchone())
    history = defaultdict(dict)
    for aid, day, payload in db.execute("""
        SELECT id, day, payload FROM potential_records WHERE period='daily'
        AND zone='Asia/Shanghai' AND day BETWEEN ? AND ?
    """, (dates[0], dates[-1])):
        if aid in games and day >= games[aid]["released"]:
            history[aid][day] = json.loads(payload).get("state")

    levels = {"高潜力": 2, "潜力": 1, "观察": 0, "未入选": 0}
    changes = []
    timeline = {}
    for aid, days in history.items():
        states = [days.get(d) for d in dates]
        timeline[aid] = states
        for i in range(1, 7):
            a, b = states[i-1:i+1]
            if a in levels and b in levels and levels[a] != levels[b]:
                label = ("新增上榜" if not levels[a] else "掉出潜力榜" if not levels[b]
                         else "晋级" if levels[b] > levels[a] else "降档")
                changes.append([dates[i], aid, games[aid]["name"], label, a, b])
    report["week_changes"] = sorted(changes, reverse=True)
    report["change_counts"] = Counter(c[3] for c in changes)
    report["daily_coverage"] = len({d for days in history.values() for d in days})
    report["candidates"] = [[aid, games[aid]["name"]] for aid in sorted(grades)
                            if grades[aid] == "重点候选" and aid in games]
    for game in report["weekly_assessments"]:
        aid = game["id"]
        game["path"] = timeline.get(aid, [None]*7)
        game["released"] = games[aid]["released"]
        game["name"] = games[aid]["name"]
    for field in ("reviews", "peak"):
        values = [g[field] for g in games.values() if g[field] is not None]
        report[field+"_median"] = median(values) if values else None
    report["high"] = sum(g["state"] == "高潜力" for g in report["weekly_assessments"])


def week_groups(assessments):
    """Group at display time so old snapshots and print use the same layout."""
    groups = {label: [] for label in ("爆款热门", "持续高潜力", "数据亮点与风险", "其他入选作品")}
    for game in assessments:
        peak = game.get("peak") or 0
        growth = game.get("week_growth") or 0
        reviews = game.get("reviews") or 0
        positive = game.get("positive")
        streak = longest = 0
        for state in game.get("path") or []:
            streak = streak + 1 if state == "高潜力" else 0
            longest = max(longest, streak)
        notes = []
        if peak >= 5000:
            notes.append(f"在线峰值 {peak:,} 人")
        if growth >= 500:
            notes.append(f"周内新增 {growth:,} 条评价")
        if longest >= 3:
            notes.append(f"周内连续 {longest} 天高潜力")
        if reviews >= 100 and positive is not None:
            rate = 100 * positive / reviews
            if rate >= 95 or rate < 70:
                notes.append(f"{reviews:,} 条评价中好评率 {rate:.1f}%" + ("，口碑分化" if rate < 70 else ""))
        if peak >= 5000 or growth >= 1000:
            label = "爆款热门"
        elif game["state"] == "高潜力" and longest >= 3:
            label = "持续高潜力"
        elif notes:
            label = "数据亮点与风险"
        else:
            label = "其他入选作品"
        groups[label].append(dict(game, highlight=" · ".join(notes), streak=longest))

    result = []
    for label, games in groups.items():
        if not games:
            continue
        def priority(g):
            peak, growth = g.get("peak") or 0, g.get("week_growth") or 0
            if label == "爆款热门":
                return (-peak, -growth, g["id"])
            return (g["state"] != "高潜力", -g["streak"] if label == "持续高潜力" else 0,
                    -(g.get("score") or 0), -peak, g["id"])
        games.sort(key=priority)
        limit = {"爆款热门": 3, "持续高潜力": 2, "数据亮点与风险": 1}.get(label, 0)
        result.append((label, games[:limit], games[limit:]))
    return result
