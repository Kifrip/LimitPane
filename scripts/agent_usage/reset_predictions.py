"""Forward-only 24h hypotheses. No deadlines, recommendations or notifications for routing."""

import json
import re
from collections import Counter

import localization
from localization import joined, tr
from panel_data import DATA, write

DAY = 86400
HOUR = 3600
PROVIDERS = ("Codex", "Claude", "Gemini", "Copilot")
SIGNALS = {
    "hint": "collector_hint",
    "watch": "collector_watch",
    "streak": "collector_streak",
    "interval": "collector_interval",
}
AUTHORS = {"Tibo": "Codex", "Mohan": "Gemini"}
TENTATIVE = re.compile(r"\b(maybe|might|considering|how about|thinking (?:of|about)|should (?:we|i)|what if)\b", re.I)
COMPLETED = re.compile(r"\b(already|yesterday|just reset|was reset|has been|have reset|done|pressed|resetting)\b", re.I)
PROMISE = re.compile(r"\b(?:will|we['’]ll|i['’]ll|going to|scheduled|tomorrow we)\b", re.I)


def times(items, observed, name, now):
    """Use only dated historical full resets. Merge several reports of one event."""
    public = [e["ts"] for e in items
              if e.get("resetType") in ("regular", "full") and e.get("verification") in ("curated", "upstream")
              and not e.get("conditions") and e.get("scope") in (None, "all", "everyone")
              and e.get("resetCoverage") in (None, "all") and e["ts"] <= now]
    personal = [event["at"] for event in observed if event["name"] == name and event["at"] <= now]
    result = []
    for ts in sorted(public + personal):
        if not result or ts - result[-1] >= 6 * HOUR:
            result.append(ts)
    return result


def signals(dates, news, now):
    """Each signal has one evidence key. Do not keep extending a window on every poll."""
    for row in news:
        text = row.get("quote", row.get("text", ""))
        if COMPLETED.search(text) or PROMISE.search(text):
            continue
        if row.get("name") in AUTHORS and TENTATIVE.search(text) and 0 <= now - row.get("posted", 0) < 7200:
            yield "hint", row["id"], tr(SIGNALS["hint"])
        elif row["id"].startswith("watch-") and row["id"] != "watch-None":
            yield "watch", row["id"], tr(SIGNALS["watch"])
    if len(dates) < 2:
        return
    age = now - dates[-1]
    anchor = str(int(dates[-1]))
    gap = dates[-1] - dates[-2]
    if 12 * HOUR <= gap <= 36 * HOUR and 12 * HOUR <= age < 30 * HOUR:
        yield "streak", anchor, tr("collector_streak_reason", round(gap / HOUR))
    # Historical frequency conditional on having already waited this long.
    gaps = [b - a for a, b in zip(dates, dates[1:])][-30:]
    relevant = [value for value in gaps if value > age]
    near = sum(value <= age + DAY for value in relevant)
    if len(relevant) >= 8 and near * 2 >= len(relevant):
        yield "interval", anchor, tr("collector_interval_reason", near, len(relevant))


def readings(data):
    result = {s["name"].split(" · ")[0]: s["week"] | {"ts": s["ts"]} for s in data["subs"]}
    if data.get("copilot"):
        result["Copilot"] = data["copilot"]
    return result


def settle(record, sample, drop, now):
    """Only the account can confirm a hit. Two low readings may straddle the deadline."""
    if sample and sample.get("series") != record.get("series"):
        return "unknown"
    if sample and sample["ts"] == now:
        if now - record["last"] > HOUR or (sample.get("reset") or 0) <= now:
            record["gap"] = True
        record["last"] = now
    if drop and record["from"] < drop["at"] <= record["until"]:
        if drop["confirmed"]:
            record["observed"] = drop["at"]
            return "hit"
        if now - drop["at"] < 2 * HOUR:
            return "pending"
    if now < record["until"]:
        return "pending"
    if record.get("gap") or record["last"] < record["until"] - HOUR:
        return "unknown"
    return "miss"


def repeated(kind, key, used):
    if f"{kind}/{key}" in used:
        return True
    # A later catalog entry can move a previously observed account reset back a few minutes.
    if kind in ("interval", "streak"):
        return any(abs(int(token.split("/")[1]) - int(key)) < 6 * HOUR
                   for token in used if token.startswith(kind + "/"))
    return False


def advance(state, data, history, live):
    now = data["updated"]
    samples = readings(data)
    seen = state["observed"]
    forecasts = state["forecasts"]
    # A scheduled notice often disappears at rollout, before the second
    # account reading. Retain only timing information, never the post text.
    notices = state.setdefault("notices", {})
    drops = {name.split(" · ")[0]: d for name, d in data.get("usageDrops", {}).items()}
    for name in PROVIDERS:
        sample, drop = samples.get(name), drops.get(name)
        news = [n for n in data["news"] if AUTHORS.get(n["name"], n["name"]) == name]
        pending = notices.setdefault(name, {})
        for key, notice in list(pending.items()):
            if now > notice["target"] + 8 * HOUR:  # six hours of drift plus two to confirm
                del pending[key]
        for n in news:
            target = n.get("scheduled")
            if not (n["id"].startswith("scheduled-") and target and now < target <= now + 7 * DAY):
                continue
            key = n["id"] if n["id"] != "scheduled-None" else str(target)
            notice = pending.setdefault(key, {"first": now, "series": (sample or {}).get("series")})
            notice["target"] = target
            posted = n.get("announcedAt")
            if posted and 0 < posted <= now and target - posted <= 7 * DAY:
                notice.setdefault("posted", posted)
        issued = [r for r in forecasts if r["name"] == name]
        if issued and issued[-1]["outcome"] == "pending":
            record = issued[-1]
            # A delayed feed can reveal that the announcement actually predated us.
            already_known = any(n.get("announcedAt") and n["announcedAt"] <= record["from"]
                                and n.get("scheduled", 0) > record["from"] for n in news)
            record["outcome"] = "unknown" if already_known else settle(record, sample, drop, now)
            if record["outcome"] != "pending":
                record["checked"] = now
        if drop and drop["confirmed"] and state["since"] < drop["at"] <= now:
            if not any(e["name"] == name and e["at"] == drop["at"] for e in seen):
                at = drop["at"]
                observation = {"name": name, "at": at, "announced": False}
                # Only a notice seen before the first low reading can qualify.
                # A later announcement can already be present during confirmation.
                # Date-only announcements can be estimated at the end of the day.
                # Allow up to half a day early, but only six hours of late rollout.
                matches = [notice for notice in pending.values()
                           if notice["first"] < at and -12 * HOUR <= at - notice["target"] <= 6 * HOUR
                           and notice.get("series") == (sample or {}).get("series")
                           and not notice.get("used")]
                if matches:
                    matched = min(matches, key=lambda n: abs(n["target"] - at))
                    observation["announced"] = True
                    if matched.get("posted", at) < at:
                        observation["announcedAt"] = matched["posted"]
                    matched["used"] = True
                seen.append(observation)
        # News is stored separately from our predictions. A future notice, a
        # direct commitment or an in-progress reset must never earn us a prediction.
        blocked = state["blocked"]
        for n in news:
            text = n.get("quote", n.get("text", ""))
            if n["id"].startswith("scheduled-") or PROMISE.search(text) or COMPLETED.search(text):
                pause = 2 * HOUR if COMPLETED.search(text) else DAY
                until = n.get("scheduled") or (n.get("posted") or now) + pause
                blocked[name] = max(until, blocked.get(name, 0))
        if (drop or not sample or sample["ts"] != now or (sample.get("reset") or 0) <= now + DAY
                or blocked.get(name, 0) >= now or name not in live
                or (issued and (issued[-1]["outcome"] == "pending" or issued[-1]["until"] >= now))):
            continue
        dates = times(history.get(name, []), seen, name, now)
        if dates and now - dates[-1] < 2 * HOUR:
            continue
        used = {key for record in issued for key in record["evidence"]}
        evidence = {f"{kind}/{key}": reason for kind, key, reason in signals(dates, news, now)
                    if not repeated(kind, key, used)}
        if evidence:
            reason = joined(evidence.values())
            forecasts.append({
                "name": name, "from": now, "until": now + DAY, "version": 1,
                "evidence": list(evidence), "reason": reason, "reasonLanguage": localization.language,
                "reasonLookup": reason.lookup,
                "outcome": "pending", "last": now, "series": sample.get("series"),
                "gap": sample["used"] < 10,
            })
    return summary(state)


def summary(state):
    records = state["forecasts"]

    def counts(name, rows):
        results = Counter(r["outcome"] for r in rows)
        return {"name": name, "hits": results["hit"], "misses": results["miss"], "unknown": results["unknown"]}

    stats = []
    for name in PROVIDERS:
        rows = [r for r in records if r["name"] == name]
        hits = {r["observed"] for r in rows if r["outcome"] == "hit"}
        observed = [e for e in state["observed"] if e["name"] == name]
        announced = [e for e in observed if e.get("announced")]
        leads = [e["at"] - e["announcedAt"] for e in announced if 0 < e.get("announcedAt", 0) < e["at"]]
        stats.append(counts(name, rows) | {
            "unpredicted": sum(e["at"] not in hits for e in observed),
            "observed": len(observed), "announced": len(announced),
            "untracked": sum("announced" not in e for e in observed),
            "timed": len(leads), "leadSeconds": sum(leads),
        })
    by_signal = [counts(tr(label), (r for r in records if any(k.startswith(key + "/") for k in r["evidence"])))
                 for key, label in SIGNALS.items()]
    latest = sorted(records, key=lambda r: (r["outcome"] == "pending", r["from"]), reverse=True)[:12]
    forecasts = []
    for record in latest:
        row = {k: record[k] for k in ("name", "from", "until", "reason", "outcome")}
        if "reasonLookup" in record:
            row["reason"] = localization.restore(record["reasonLookup"])
        else:
            # Keep original details when possible. Older logs only identify the signals.
            summary_reason = joined(tr(SIGNALS.get(key.partition("/")[0], "collector_past_signal"))
                                    for key in record["evidence"])
            if record.get("reasonLanguage") == localization.language:
                row["reason"] = localization.Message(record["reason"], summary_reason.lookup)
            else:
                row["reason"] = summary_reason
        forecasts.append(row)
    return {"since": state["since"], "stats": stats, "signals": by_signal, "forecasts": forecasts}


def update(data, history, live, path=DATA / "reset-predictions.json"):
    # The widget lock serializes writers. Never overwrite an unreadable journal.
    try:
        try:
            state = json.loads(path.read_text())
        except FileNotFoundError:
            state = {"since": data["updated"], "observed": [], "forecasts": [], "blocked": {}}
        report = advance(state, data, history, live)
        write(path, json.dumps(state, ensure_ascii=False))
        data["predictions"] = report
    except (OSError, ValueError, LookupError, TypeError, AttributeError):
        data["warning"] = joined([data.get("warning"), tr("collector_prediction_failed")])
