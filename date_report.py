from collections import Counter, defaultdict
from datetime import date, timedelta
from statistics import median

from flask import render_template, request


def precise(value):
    try:
        return date.fromisoformat(value) if len(value) == 10 else None
    except (ValueError, TypeError):
        return None


def show(radar):
    today = date.fromisoformat(radar.today())
    with radar.db() as db:
        config = db.execute("SELECT value FROM settings WHERE key='date_report_since'").fetchone()
    since = config[0] if config else ""
    month = today.isoformat()[:7]
    args = request.args.to_dict()
    args.pop("group", None)
    args.update(view="reports", sort="released", dir="desc")
    by_date = defaultdict(list)
    future, unknown = defaultdict(list), defaultdict(list)
    actual = []
    for game in radar.filtered(radar.rows(), args):
        raw = game.get("released") or "TBA"
        day = precise(raw)
        if day and since and raw[:7] < since:
            continue
        if not day:
            unknown[raw].append(game)
        elif day > today or game.get("upcoming"):
            future[raw].append(game)
        else:
            by_date[raw].append(game)
            actual.append(raw)

    def summarize(groups):
        output = []
        for key, games in groups:
            reviews = [g["reviews"] for g in games if g["reviews"] is not None]
            output.append((key, len(games), sum(bool(g["cn"]) for g in games), median(reviews) if reviews else None))
        return output

    months = defaultdict(list)
    for key in sorted(by_date, reverse=True):
        months[key[:7]].append((key, by_date[key]))
    older = [(key, sum(len(g) for _, g in values), sum(bool(x["cn"]) for _, g in values for x in g), summarize(values))
             for key, values in months.items() if key != month]
    scale = request.args.get("interval", "day")
    scale = scale if scale in ("day","month","year") else "day"
    if scale == "day":
        counts = Counter(d for d in actual if d.startswith(month))
        first = today.replace(day=1)
        series = [(d.isoformat(), counts[d.isoformat()]) for d in (first+timedelta(days=i) for i in range(today.day))]
    else:
        width = 7 if scale == "month" else 4
        counts = Counter(d[:width] for d in actual)
        series = sorted(counts.items())
    return render_template("date_report.html", v="reports", today=today.isoformat(), since=since, interval=scale,
                           series=series, maximum=max((n for _,n in series),default=0) or 1,
                           current=summarize(months.get(month,[])), older=older,
                           future=summarize(sorted(future.items())), unknown=summarize(sorted(unknown.items())))
