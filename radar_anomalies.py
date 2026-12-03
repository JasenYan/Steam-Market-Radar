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
