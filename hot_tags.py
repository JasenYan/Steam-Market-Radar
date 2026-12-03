from datetime import timedelta
from math import log1p
from statistics import median

GENERAL_TAGS = frozenset("""
singleplayer|single-player|multiplayer|indie|casual|action|adventure|simulation|strategy|rpg|2d|3d|free to play|early access|relaxing|colorful|atmospheric|cute|stylized|funny|arcade|great soundtrack|controller|co-op|online co-op|combat|classic|old school|immersive|战斗|经典|老派|沉浸式|单人|多人|独立|休闲|动作|冒险|模拟|策略|角色扮演|免费开玩|抢先体验|放松|色彩丰富|氛围感|可爱|风格化|搞笑|街机|合作|在线合作
""".strip().split("|"))


def game_heat(players, reviews):
    return 100 * (
        .6 * min(1, log1p(players) / log1p(1000))
        + .4 * min(1, log1p(reviews) / log1p(500))
    )


def rank_hot_tags(games, anchor, limit=12):
    """Rank specific Steam tags using recent, paired game metrics."""
    released = [game for game in games if not game["upcoming"]]
    online_cutoff = (anchor - timedelta(hours=24)).isoformat(timespec="seconds")
    review_cutoff = (anchor - timedelta(days=7)).isoformat(timespec="seconds")
    latest = anchor.isoformat(timespec="seconds")
    groups = {}
    for game in released:
        for tag in dict.fromkeys((game["tags"] or "").split(" | ")):
            if tag and tag.casefold() not in GENERAL_TAGS:
                groups.setdefault(tag, []).append(game)

    ranked = []
    for tag, members in groups.items():
        count = len(members)
        samples = [
            game for game in members
            if game["players"] is not None and game["players"] >= 0
            and game["reviews"] is not None and game["reviews"] >= 0
            and online_cutoff <= (game["players_ts"] or "") <= latest
            and review_cutoff <= (game["reviews_ts"] or "") <= latest
        ]
        if len(samples) < 3 or len(samples) * 2 < count:
            continue
        players = median(game["players"] for game in samples)
        reviews = median(game["reviews"] for game in samples)
        typical = game_heat(players, reviews)
        hot_games = sorted(
            (game_heat(game["players"], game["reviews"]) for game in samples),
            reverse=True,
        )
        hot_games = [heat for heat in hot_games if heat >= 40]
        standout = median(hot_games[:3]) if len(hot_games) >= 2 else typical
        score = .55 * typical + .45 * max(typical, standout)
        if score > 0:
            ranked.append(dict(tag=tag, count=count, sampled=len(samples),
                               players=players, reviews=reviews, score=score, hot_count=len(hot_games)))
    ranked.sort(key=lambda row: (-row["score"], -row["sampled"], row["tag"].casefold(), row["tag"]))
    return ranked[:limit]

