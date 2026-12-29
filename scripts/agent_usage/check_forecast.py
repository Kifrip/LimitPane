"""Replay the panel's base pace against subsequent local observations, offline."""

from statistics import mean

from widget import DAY, daily_rate, history


def errors(samples):
    """Absolute errors over non-overlapping 24h ± 1h intervals, in percentage points."""
    rows = sorted(samples)
    available = 0
    for i, (start, used, reset) in enumerate(rows):
        if start < available or used >= 100 or start + DAY >= reset:
            continue
        target = start + DAY
        best = None
        previous = used
        for ts, value, end in rows[i + 1:]:
            # Do not score across a changed window or a return to zero.
            if ts > target + 3600 or ts >= reset or abs(end - reset) >= 600:
                break
            if previous > 0 and value == 0:
                break
            previous = value
            if ts >= target - 3600 and (best is None or abs(ts - target) < abs(best[0] - target)):
                best = ts, value
        if best is None:
            continue
        rate = daily_rate(rows[:i], {"used": used, "reset": reset}, start)
        if rate is None:
            continue
        ts, actual = best
        projected = min(100, used + rate * (ts - start) / DAY)
        yield abs(projected - actual)
        available = max(target, ts)


if __name__ == "__main__":
    data = history()
    for label in ("Codex", "Claude Pro", "Gemini"):
        samples = data.get(label, [])
        results = list(errors(samples))
        mae = f"{mean(results):.1f} pp" if results else "unknown"
        print(f"{label}: {len(results)} pairs, mean absolute error {mae}, "
              f"weekly 100% observed: {any(u >= 100 for _, u, _ in samples)}")
