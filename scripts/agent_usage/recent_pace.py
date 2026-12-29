"""Short-term quota consumption within the current native reset period."""

from sys import float_info

HOUR = 3600
MAX_GAP = 50 * 60
TEN_MINUTES = 10 / 60
LOOKBACK = 24 * HOUR + MAX_GAP


def _number(value):
    return type(value) in (int, float) and abs(value) <= float_info.max


def rates(rows, now, used, reset, hours=(1, 4), *, jitter=0):
    """Return rates in percentage points per observed hour in this quota period."""
    result = [{"hours": h, "span": 0, "perHour": None} for h in hours]
    if rows is None or not (_number(now) and _number(used) and 0 <= used <= 100
                            and _number(reset) and reset > now):
        return result

    # Keep one extra interval to interpolate at the oldest boundary.
    history = {}
    for row in rows:
        if not isinstance(row, (tuple, list)) or len(row) != 3:
            continue
        ts, value, end = row
        if not (_number(ts) and 0 < now - ts <= LOOKBACK
                and _number(value) and 0 <= value <= 100):
            continue
        age = now - ts
        reading = (value, end if _number(end) else None)
        # Collapse identical samples. Conflicting readings have no reliable order.
        if history.setdefault(age, reading) != reading:
            history[age] = None

    points = [(0, used)]
    # Walking backwards, bound each earlier peak against every newer low.
    low = used
    previous_end = reset
    for age in sorted(history):
        if history[age] is None:
            continue
        value, end = history[age]
        newer_age = points[-1][0]
        if (end is None or end <= now or abs(end - reset) >= 600
                or abs(end - previous_end) >= 600 or age - newer_age > MAX_GAP
                or value > low + jitter or (low == 0 and value > 0)):
            break
        points.append((age, value))
        low = min(low, value)
        previous_end = end

    if jitter:
        # A rebound up to an earlier peak is not new consumption.
        peak = 0
        for i in reversed(range(len(points))):
            age, value = points[i]
            peak = min(used, max(peak, value))
            points[i] = (age, peak)

    for window in result:
        limit = window["hours"] * HOUR
        short = window["hours"] == TEN_MINUTES
        span, start = points[0]
        for age, value in points[1:]:
            # A half-hour bootstrap reading cannot establish a ten-minute trend.
            if short and age - span > 6 * 60:
                break
            if age >= limit:
                start += (value - start) * (limit - span) / (age - span)
                span = limit
                break
            span, start = age, value
        window["span"] = span
        if span >= (limit if short else HOUR / 2):
            window["perHour"] = (used - start) * HOUR / span
    return result
