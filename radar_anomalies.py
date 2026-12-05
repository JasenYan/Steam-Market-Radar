"""Independent sample checks for anomaly labels in the daily radar."""

from datetime import timedelta
from math import sqrt
from statistics import median

HOUR = timedelta(hours=1)
MIN_GAP = timedelta(minutes=15)


def wilson_bounds(positive, total):
    rate = positive / total
    z2 = 1.96 ** 2
    denominator = 1 + z2 / total
    center = (rate + z2 / (2 * total)) / denominator
    radius = 1.96 * sqrt(rate * (1 - rate) / total + z2 / (4 * total ** 2)) / denominator
    return center - radius, center + radius


def online_drop(points, anchor):
    recent = [row for row in points if anchor - 4 * HOUR <= row["_time"] <= anchor]
    if len(recent) < 5:
        return None
    before, high, *checks = recent[-5:]
    if anchor - checks[-1]["_time"] > 2 * HOUR:
        return None
    if checks[-1]["_time"] - before["_time"] > 3 * HOUR:
        return None
    sequence = [before, high, *checks]
    if any(b["_time"] - a["_time"] < MIN_GAP for a, b in zip(sequence, sequence[1:])):
        return None
    baseline = min(before["players"], high["players"])
    remaining = max(row["players"] for row in checks)
    if baseline - remaining >= 100 and remaining <= baseline * .2:
        values = " / ".join(str(row["players"]) for row in checks)
        return f"在线短时骤降 · 基线至少 {baseline} 人，连续三次在线 {values} 人"
    return None


def review_windows(history, online, release, anchor):
    reviews = [
        row for row in history
        if release <= row["_time"] <= anchor and row["reviews"] is not None
        and row["positive"] is not None and 0 <= row["positive"] <= row["reviews"]
    ]
    if len(reviews) < 4 or anchor - reviews[-1]["_time"] > 4 * HOUR:
        return []
    endpoints = reviews[-4:]
    windows = []
    for left, right in zip(endpoints, endpoints[1:]):
        start, end = left["_time"], right["_time"]
        duration = end - start
        if not HOUR <= duration <= 8 * HOUR:
            return []
        count = right["reviews"] - left["reviews"]
        positive = right["positive"] - left["positive"]
        if not 0 <= positive <= count:
            return []
        samples = [row for row in online if start < row["_time"] <= end]
        times = [start, *(row["_time"] for row in samples), end]
        if len(samples) < 3 or any(b - a > HOUR for a, b in zip(times, times[1:])):
            return []
        players = median(row["players"] for row in samples)
        windows.append((players, count, positive, count * (HOUR / duration)))
    return windows


def daily_anomalies(history, release, anchor):
    """Label only patterns present in three separate checks."""
    online = [
        row for row in history
        if release <= row["_time"] <= anchor and row["players"] is not None and row["players"] >= 0
    ]
    reasons = []
    drop = online_drop(online, anchor)
    if drop:
        reasons.append(drop)
    windows = review_windows(history, online, release, anchor)
    if not windows:
        return reasons

    if all(players <= 30 and count >= 25 and rate >= 12
           for players, count, _, rate in windows):
        reasons.append("评价增长与在线偏离 · 连续三段在线中位数 ≤30，且各新增 ≥25 条评价")

    if all(players <= 30 and count >= 25 and positive / count >= .95
           and wilson_bounds(positive, count)[0] >= .80
           for players, count, positive, _ in windows):
        reasons.append("好评集中且在线偏低 · 连续三段各新增 ≥25 条评价，新增好评率 ≥95%")

    return reasons



def watch_signals(history, release, anchor):
    """Delayed cross-metric review cues, kept separate from red anomaly flags."""
    online = [row for row in history if release <= row["_time"] <= anchor
              and row["players"] is not None and row["players"] >= 0]
    windows = review_windows(history, online, release, anchor)
    if not windows:
        return []
    signals = []
    reviews = next(row["reviews"] for row in reversed(history)
                   if release <= row["_time"] <= anchor and row["reviews"] is not None
                   and row["positive"] is not None and 0 <= row["positive"] <= row["reviews"])
    counts = " / ".join(str(count) for _, count, _, _ in windows)
    if anchor - release >= 24 * HOUR and reviews >= 100 and all(
        players <= 30 and rate <= 1 for players, _, _, rate in windows
    ):
        signals.append(f"持续观察：在线偏低、累计评价 {reviews} 条，三段新增 {counts} 条")
    if anchor - release >= 48 * HOUR and all(players >= 500 for players, _, _, _ in windows):
        rates = [rate for _, _, _, rate in windows]
        if max(rates) <= 1 and rates[-1] <= rates[0]:
            signals.append(f"持续观察：在线高位，三段新增评价 {counts} 条")
    return signals
