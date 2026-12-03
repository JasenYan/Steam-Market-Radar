"""Review cues for the daily radar, independent of potential scoring."""

from datetime import timedelta


def daily_anomalies(metrics, previous_average, reviews, players, anchor, exact_release):
    """Return human-readable reasons when sufficiently recent samples disagree."""
    reasons = []
    average = metrics["avg_players"]
    ratio = metrics["online_ratio"]
    if (
        metrics["fresh_online"]
        and metrics["matched_buckets"] >= 3
        and ratio is not None and 0 <= ratio <= 0.30
        and metrics["average_ratio"] is not None and metrics["average_ratio"] <= 0.30
        and previous_average is not None and previous_average >= 100
        and average is not None and previous_average - average >= 100
    ):
        reasons.append(
            f"在线大幅回落 · 同时段下降 {1 - ratio:.0%}，"
            f"24 小时均值 {previous_average:.0f} → {average:.0f}"
        )

    growth = metrics["growth"]
    if (
        average is not None and growth is not None and growth >= 0
        and reviews is not None and players is not None
        and (metrics["release_hours"] >= 24 if exact_release else metrics["age"] >= 2)
        and anchor - reviews["_time"] <= timedelta(hours=4)
        and anchor - players["_time"] <= timedelta(hours=4)
        and abs(reviews["_time"] - players["_time"]) <= timedelta(hours=2)
    ):
        if (growth >= 100 and average <= 20) or (average >= 500 and growth <= 3):
            reasons.append(f"评价与在线差异显著 · 约 24 小时新增评价 {growth:g}，均在线 {average:.1f}")
    return reasons

def short_online_drop(history, anchor):
    """Require two high samples followed by two low samples within three hours."""
    points = [
        row for row in history
        if row["players"] is not None and row["players"] >= 0
        and anchor - timedelta(hours=4) <= row["_time"] <= anchor
    ]
    if len(points) < 4:
        return None
    before, high, low, latest = points[-4:]
    if (
        anchor - latest["_time"] > timedelta(hours=2)
        or latest["_time"] - before["_time"] > timedelta(hours=3)
        or high["_time"] - before["_time"] < timedelta(minutes=15)
        or latest["_time"] - low["_time"] < timedelta(minutes=15)
    ):
        return None
    baseline = min(before["players"], high["players"])
    remaining = max(low["players"], latest["players"])
    if baseline - remaining >= 100 and remaining <= baseline * 0.20:
        return (
            f"在线短时骤降 · 连续两次由至少 {baseline} 人降至至多 {remaining} 人"
            f"（下降 {1 - remaining / baseline:.0%}）"
        )
    return None
