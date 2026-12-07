"""Group game history by the sampling calendar and calculate daily maxima."""
from datetime import datetime, timedelta, timezone

BEIJING = timezone(timedelta(hours=8))
FIELDS = ("reviews", "positive", "cnreviews", "cnpositive", "players", "followers", "price")

def merge_max(a, b):
    if a is None:
        return b
    return a if b is None else max(a,b)


def today():
    return datetime.now(BEIJING).date()


def groups(history, archived, current, maxima):
    by_day = {}
    for row in history:
        day = row["ts"][:10]
        group = by_day.setdefault(day, {"day": day, "rows": [], "maxima": dict.fromkeys(FIELDS),
                                      "current": day == current, "archived": day in archived})
        group["rows"].append(row)
        for field in FIELDS:
            group["maxima"][field] = merge_max(group["maxima"][field], row.get(field))
    for day, values in maxima.items():
        if day in by_day:
            for field in FIELDS:
                by_day[day]["maxima"][field] = merge_max(by_day[day]["maxima"][field], values[field])
    return list(by_day.values())
