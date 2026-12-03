"""Deterministic release ordering, shared by lists and reports.
A date-only record stays after precise records on the same day in either direction.
Unscheduled/invalid dates always stay at the end. No sample-time fallback.
"""
import datetime as dt
import re

def release_order(items, ascending=False):
    sign = 1 if ascending else -1
    def key(g):
        raw = g.get('released')
        try:
            if not isinstance(raw, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', raw):
                raise ValueError('date unknown')
            day = dt.date.fromisoformat(raw).toordinal()
        except (ValueError, TypeError):
            return (1, 0, 1, 0, g['id'])
        try:
            stamp = int(g.get('release_utc') or 0)
            if not 0 < stamp < 4102444800:
                stamp = 0
        except (ValueError, TypeError, OverflowError):
            stamp = 0
        return (0, sign * day, 0 if stamp else 1, sign * stamp, g['id'])
    return sorted(items, key=key)
