"""Collect data for the floating subscriptions panel: limits, forecast, resets.

Reset news comes from public trackers without keys. Their text is untrusted:
it is only displayed, never executed, and links are limited to x.com.
"""

import contextlib
import copy
import fcntl
import json
import math
import os
import re
import selectors
import statistics
import subprocess
import threading
import time
import urllib.request
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from datetime import UTC, datetime

import localization
import recent_pace
import reset_predictions
from localization import joined, tr
from panel_data import DATA, HOME, digest, write

DAY = 86400
WEEK = 7 * DAY
SESSION = 5 * 3600
OUT = DATA / "widget.json"
USAGE = DATA / "usage.json"  # Read by t3-autopilot when it picks a model.
SEEN = DATA / "widget-seen.json"
CATALOG = "https://claude-resets.com/api/resets"
PROFILES = {
    "Tibo": ("Codex", "1953337039510003712", "thsottiaux"),
    "Mohan": ("Gemini", "1086145626633494528", "_mohansolo"),
}
PROFILE_URL = "https://api.fxtwitter.com/2/profile/id:{}/statuses?with_replies=true"
POST_TTL = 2 * 3600
ROLLOVER_MARGIN = 15 * 60  # Allow for rounded deadlines and slow concurrent provider calls.
# Trackers that also publish announcements before a reset happens.
STATUS = {
    "Codex": "https://codex-resets.com/api/v1/status",
    "Gemini": "https://gemini-resets.com/api/v1/status",
}
TRACKED = {"codex": "Codex", "claude": "Claude", "gemini": "Gemini"}
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def epoch(value):
    try:
        return datetime.fromisoformat(value).timestamp()
    except (TypeError, ValueError):
        return None


def day(ts):
    d = datetime.fromtimestamp(ts)
    return tr("collector_date", tr("collector_month_" + MONTHS[d.month - 1]), d.day, d.strftime("%H:%M"))


def clean(text, size=160):
    text = " ".join("".join(c if c.isprintable() else " " for c in str(text or "")).split())
    return text if len(text) <= size else text[: size - 1] + "…"


def link(url):
    return url if isinstance(url, str) and url.startswith("https://x.com/") else None


# --- limits -----------------------------------------------------------------


class ClaudeReading(dict):
    """The CLI can flush a complete result several seconds before it exits."""

    def __init__(self, row, finished):
        super().__init__(row)
        self._finished = finished

    def confirm(self):
        return self._finished.result()


def _claude_output(process, deadline, ready, finished):
    """Read one bounded JSON document, even when it arrives in fragments without a newline."""
    output = bytearray()
    invalid = False
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise TimeoutError
            chunk = process.stdout.read1(65536)
            if not chunk:
                break
            if ready.done() or invalid:
                # A second document or trailing garbage invalidates the preview.
                invalid = invalid or bool(chunk.strip())
                continue
            output.extend(chunk)
            if len(output) > 1024 * 1024:
                invalid = True
                continue
            if not chunk.rstrip().endswith(b"]"):
                continue
            try:
                rows = json.loads(output)
            except (ValueError, RecursionError):
                continue  # A split can land just after a nested array.
            if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
                continue
            row = rows[0]
            if (row.get("provider") == "claude" and not row.get("error")
                    and isinstance(row.get("usage"), dict)
                    and window(row["usage"].get("secondary")) is not None
                    and process.poll() in (None, 0)):
                ready.set_result(ClaudeReading(row, finished))
    status = process.wait(timeout=max(0, deadline - time.monotonic()))
    return status == 0 and not invalid


def claude_cli(cmd, timeout=90):
    """Publish a validated preview while CodexBar closes its terminal normally."""
    ready, finished = Future(), Future()

    def read():
        success = False
        deadline = time.monotonic() + timeout
        try:
            with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL) as process:
                try:
                    success = _claude_output(process, deadline, ready, finished)
                except (OSError, ValueError, OverflowError, subprocess.TimeoutExpired):
                    if process.poll() is None:
                        process.kill()
        except OSError:
            pass
        finally:
            finished.set_result(success)
            if not ready.done():
                ready.set_result(None)

    threading.Thread(target=read, name="Claude CLI output").start()
    return ready.result()


def codexbar(provider, source=None):
    cmd = ["codexbar", "usage", "--provider", provider, "--json"]
    if source:
        cmd += ["--source", source]
    if provider == "claude" and source == "cli":
        return claude_cli(cmd)
    try:
        p = subprocess.run(
            cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            timeout=12 if provider == "copilot" else 90, check=False
        )
        if p.returncode:
            return None
        row = json.loads(p.stdout)[0]
        return row if row.get("usage") else None
    except (subprocess.SubprocessError, OSError, ValueError, LookupError, AttributeError, TypeError):
        return None


def window(raw):
    used = raw.get("usedPercent") if isinstance(raw, dict) else None
    if type(used) not in (int, float) or not math.isfinite(used) or used < 0:
        return None
    return {"used": min(float(used), 100.0), "reset": epoch(raw.get("resetsAt"))}


def subscription(name, label, week, short):
    week = window(week)
    # `label` matches the name used in quotas.jsonl, the source of burn history.
    return week and {"name": name, "label": label, "week": week, "short": window(short)}


def github_month():
    """Observe the active gh account without signing in or changing task routing."""
    try:
        result = subprocess.run(
            ["gh", "api", "--hostname", "github.com", "/copilot_internal/user", "--jq",
             "{login,quota_reset_date_utc,quota_snapshots:{premium_interactions:"
             ".quota_snapshots.premium_interactions,chat:.quota_snapshots.chat}}"],
            env={**os.environ, "GH_PROMPT_DISABLED": "1"}, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=12, check=True,
        )
        data = json.loads(result.stdout)
        login = data["login"]
        reset = epoch(data["quota_reset_date_utc"])
        if not reset or not isinstance(login, str) or not login:
            return None
        for key in ("premium_interactions", "chat"):
            quota = data["quota_snapshots"].get(key)
            if not isinstance(quota, dict) or quota.get("unlimited") is not False:
                continue
            size, left = quota.get("entitlement"), quota.get("percent_remaining")
            if type(size) not in (int, float) or not size > 0:
                continue
            if type(left) not in (int, float) or not 0 <= left <= 100:
                return None
            return {"used": 100 - left, "reset": reset, "kind": key,
                    "series": digest(f"gh/{login.lower()}/{key}/{size}")}
    except (OSError, ValueError, LookupError, TypeError, AttributeError, subprocess.SubprocessError):
        pass
    return None


def copilot_month():
    row = codexbar("copilot")
    if row:
        usage = row.get("usage")
        primary = usage.get("primary") if isinstance(usage, dict) else None
        if (month := window(primary)) and month["reset"]:
            return month
    # Older LaunchAgents predate this setting. New installations explicitly opt in.
    return github_month() if os.environ.get("LIMITS_GITHUB_FALLBACK", "1") == "1" else None


def limits(progress=None):
    """Return subscriptions and saved resets reported by the accounts themselves."""
    found_subs, found_saved = {}, {}
    pending = None

    def snapshot():
        subs = [copy.deepcopy(found_subs[k]) for k in ("codex", "claude", "agy") if k in found_subs]
        saved = {k: copy.deepcopy(found_saved[k]) for k in ("codex", "claude", "copilot") if k in found_saved}
        return subs, saved

    with ThreadPoolExecutor(4) as pool:
        tasks = {
            pool.submit(codexbar, "codex", "oauth"): ("codex", "Codex", "Codex"),
            # Only OAuth reports saved Claude resets. It needs a one-time approval in CodexBar.
            pool.submit(
                lambda: codexbar("claude", "oauth") or codexbar("claude", "cli")
            ): ("claude", "Claude", "Claude Pro"),
            pool.submit(codexbar, "antigravity"): ("agy", None, None),
            pool.submit(copilot_month): ("copilot", None, None),
        }
        for index, future in enumerate(as_completed(tasks), 1):
            key, name, label = tasks[future]
            result = future.result()
            if isinstance(result, ClaudeReading):
                pending = result
            updated = False
            if key in ("codex", "claude") and result:
                usage = result["usage"]
                sub = subscription(name, label, usage.get("secondary"), usage.get("primary"))
                if sub:
                    found_subs[key] = sub
                    updated = True
                credit = result.get("resetCredits")
                if isinstance(credit, dict) and isinstance(credit.get("available"), int):
                    found_saved[key] = {
                        "count": credit["available"],
                        "until": epoch(credit.get("nextExpiresAt")),
                    }
                    updated = True
            elif key == "agy" and result:
                extra = {
                    w.get("id", "").removeprefix("antigravity-quota-summary-"): w.get("window")
                    for w in result["usage"].get("extraRateWindows") or []
                }
                gemini = subscription("Gemini · AG", "Gemini", extra.get("gemini-weekly"), extra.get("gemini-5h"))
                if gemini:
                    found_subs[key] = gemini
                    updated = True
            elif key == "copilot" and result:
                found_saved[key] = result
                updated = True
            complete = index == len(tasks)
            if progress is not None and (updated or (complete and (found_subs or found_saved))):
                progress(*snapshot(), complete)
    # Only previews may use an unconfirmed reading. Revert to the last good
    # reading on failure before writing history, alerts or routing decisions.
    if pending is not None and not pending.confirm():
        found_subs.pop("claude", None)
        found_saved.pop("claude", None)
        if progress is not None:
            progress(*snapshot(), True)
    return snapshot()


# --- forecast ---------------------------------------------------------------


def burned(samples, since):
    """Percent points spent after `since`, counted separately in every weekly window."""
    windows = []  # [reset, peak before since, peak after since, first value after since]
    for ts, used, reset in sorted(samples):
        w = next((w for w in windows if abs(w[0] - reset) < 600), None)
        if not w:
            windows.append(w := [reset, None, None, None])
        if ts < since:
            w[1] = max(w[1] or 0, used)
        else:
            w[2] = max(w[2] or 0, used)
            w[3] = used if w[3] is None else w[3]
    total = 0
    for reset, before, after, first in windows:
        if after is None:
            continue
        if before is None:
            # A window opened after `since` began at zero. Otherwise its start is unknown.
            before = 0 if reset - WEEK >= since else first
        total += max(after - before, 0)
    return total


def daily_rate(samples, week, now):
    """Take the faster of the last day and the longer average, so warnings come early."""
    if not week["reset"]:
        return None
    samples = [tuple(s) for s in samples if s[0] <= now and s[2] is not None]
    samples.append((now, week["used"], week["reset"]))
    start = min(s[0] for s in samples)
    rates = []
    if now - start >= DAY:
        rates.append(burned(samples, now - DAY))
    elapsed = (now - (week["reset"] - WEEK)) / DAY
    if elapsed >= 1:
        rates.append(week["used"] / elapsed)
    elif now - start >= DAY:
        since = max(start, now - WEEK)
        rates.append(burned(samples, since) / ((now - since) / DAY))
    return max(rates, default=None)


def forecast(samples, window, now, scheduled=None, *, session=False, jitter=0, monthly=False):
    """Build a single concise forecast line while keeping recent pace estimates internally."""
    used, reset = window["used"], window["reset"]
    if used >= 100:
        return {"level": "bad", "text": tr("collector_exhausted")}
    if not reset or reset <= now:
        return {"level": "ok", "text": tr("collector_not_started") if not used else tr("collector_reset_unknown")}
    early = bool(scheduled and now < scheduled < reset)
    target = scheduled if early else reset
    periods = (recent_pace.TEN_MINUTES, 1, 4) + (() if session else (24,))
    estimates = recent_pace.rates(samples, now, used, reset, periods, jitter=jitter)
    for item in estimates:
        rate = item["perHour"]
        item.update(level="ok", text=tr("collector_no_estimate"))
        if rate is None:
            continue
        spare = 100 - used - rate * (target - now) / 3600
        if spare < 0:
            empty = now + (100 - used) * 3600 / rate
            end = datetime.fromtimestamp(empty)
            when = end.strftime("%H:%M") if end.date() == datetime.fromtimestamp(now).date() else day(empty)
            item.update(level="bad" if empty < target - DAY else "warn",
                        text=tr("collector_empty_at", when), emptyAt=empty)
        else:
            amount = tr("collector_under_one") if 0 < spare < 1 else tr("collector_remaining", f"{spare:.0f}")
            item.update(text=amount, level="warn" if spare < 20 else "ok")
    extra = (
        {"target": target, "early": early, "estimates": estimates}
        if any(item["perHour"] is not None for item in estimates)
        else {}
    )
    if session:
        elapsed = SESSION - (reset - now)
        if not 0 <= elapsed < SESSION or elapsed < 1800 or not used:
            return {"level": "ok", "text": tr("collector_after_half_hour"), **extra}
        spare = 100 - used * SESSION / elapsed
        if spare < 0:
            empty = now + (100 - used) * elapsed / used
            return {"level": "warn", "text": tr("collector_short_runs_out", day(empty)), **extra}
        amount = (tr("collector_under_one") if 0 < spare < 1
                  else (tr("collector_approx", round(spare)) if round(spare) > 0 else tr("collector_zero")))
        return {"level": "ok", "text": tr("collector_left_by", day(reset), amount), **extra}
    left = (reset - now) / DAY
    pace_text = tr("collector_pace", f"{(100 - used) / max(left, 1):.0f}")
    if monthly:
        day_rate = next((x["perHour"] for x in estimates if x["hours"] == 24 and x["perHour"] is not None), None)
        elapsed_month = (now - (reset - 30 * DAY)) / DAY
        rate = day_rate * 24 if day_rate is not None else (used / elapsed_month if elapsed_month >= 1 else None)
    else:
        rate = daily_rate(samples, window, now)
    if rate is None:
        return {"level": "ok", "text": tr("collector_few_data", pace_text), **extra}
    spare = 100 - used - rate * left
    if early:
        spare_early = 100 - used - rate * (target - now) / DAY
        if spare_early <= 0:
            return {"level": "bad", "text": tr("collector_left_by", day(target), tr("collector_zero")), **extra}
        amount = tr("collector_under_one") if 0 < spare_early < 1 else tr("collector_approx", round(spare_early))
        return {"level": "warn" if spare < 0 else "ok",
                "text": tr("collector_left_by", day(target), amount), **extra}
    if spare >= 0:
        amount = (tr("collector_under_one") if 0 < spare < 1
                  else (tr("collector_approx", round(spare)) if round(spare) > 0 else tr("collector_zero")))
        return {"level": "ok", "text": tr("collector_left_by", day(reset), amount), **extra}
    empty = now + (100 - used) / rate * DAY
    return {
        "level": "bad" if empty < reset - DAY else "warn",
        "text": tr("collector_runs_out", day(empty), pace_text),
        **extra,
    }


def update_estimates(data, old, samples):
    """Keep only recent numeric readings. Failed polls never advance the clock."""
    now = data["updated"]
    series = data["paceHistory"] = {}
    previous = old.get("paceHistory", {})

    def estimate(key, window, ts, seed=(), scheduled=None, period=None):
        cutoff = ts - recent_pace.LOOKBACK
        if period and window.get("reset"):
            cutoff = max(cutoff, window["reset"] - period)
        rows = [r for r in previous.get(key, []) if isinstance(r, (list, tuple)) and len(r) == 3
                and type(r[0]) in (int, float) and cutoff <= r[0] < ts]
        # Backfill the extra hours on upgrade, never mix sparse readings into recent data.
        first = rows[0][0] if rows else ts
        if seed and ts == now and first > cutoff:
            rows = sorted(r for r in seed if cutoff <= r[0] < first) + rows
        if ts <= now:
            rows.append([ts, window["used"], window.get("reset")])
        series[key] = rows[-1500:]
        # Antigravity can revise Gemini usage slightly in either direction.
        # Keep the actual readings for routing and reset detection.
        jitter = 2 if key in ("Gemini · AG", "Gemini · AG/5h") else 0
        return forecast(series[key], window, ts, scheduled, session=period == SESSION,
                        jitter=jitter, monthly=period is None)

    for sub in data["subs"]:
        name, ts = sub["name"], sub["ts"]
        sub["forecast"] = estimate(name, sub["week"], ts, samples.get(sub["label"], []),
                                   sub.get("earlyReset"), WEEK)
        short = sub.get("short")
        sub["shortForecast"] = None
        if short and short.get("reset") and 0 < short["reset"] - ts <= SESSION + 60:
            value = estimate(name + "/5h", short, ts, period=SESSION)
            if short["used"]:
                sub["shortForecast"] = value
    month = data.get("copilot")
    if month:
        key = "Copilot/" + (month.get("series") or "premium")
        month.setdefault("ts", old.get("updated", 0))
        deadline = next((r["scheduled"] for r in data["news"]
                         if r.get("name") == "Copilot" and r.get("scheduled")), None)
        fresh = month["ts"] == now and not month.get("monitorOnly", True)
        month["forecast"] = estimate(key, month, month["ts"], scheduled=deadline if fresh else None)

    # A provider may omit one window on the first poll after login. Retain its
    # measurements without claiming a new sample or routing against a missing limit.
    for key, rows in previous.items():
        if key in series or not isinstance(rows, list):
            continue
        if key.removesuffix("/5h") not in INSTANCES and not key.startswith("Copilot/"):
            continue
        kept = [r for r in rows[-1500:] if isinstance(r, (list, tuple)) and len(r) == 3
                and type(r[0]) in (int, float) and now - recent_pace.LOOKBACK <= r[0] <= now
                and type(r[2]) in (int, float) and r[2] > now]
        if kept:
            series[key] = kept


def previous_report(path, history_path):
    """Keep the numeric history usable even when the presentation file is unavailable."""
    try:
        old = json.loads(path.read_bytes())
        if not isinstance(old, dict):
            old = {}
    except (OSError, ValueError):
        old = {}
    if not isinstance(old.get("paceHistory"), dict) or not old["paceHistory"]:
        old["paceHistory"] = {}
        with contextlib.suppress(OSError, ValueError):
            saved = json.loads(history_path.read_bytes())
            if isinstance(saved, dict):
                old["paceHistory"] = saved
    return old


def partial_report(old, subs, accounts, samples, now):
    """Show completed providers without advancing history, alerts or routing."""
    previous = {s["name"]: s for s in old.get("subs", [])}
    live = [dict(s, ts=now) for s in subs]
    for sub in live:
        cached = previous.get(sub["name"], {})
        early = cached.get("earlyReset")
        if (early and now < early < (sub["week"].get("reset") or 0)
                and cached["week"].get("reset") == sub["week"].get("reset")
                and sub["week"]["used"] >= cached["week"]["used"]):
            sub["earlyReset"] = early
    report = {"updated": now, "subs": live, "news": old.get("news", []),
              "saved": old.get("saved", []), "cadence": old.get("cadence", [])}
    if accounts.get("copilot"):
        report["copilot"] = dict(accounts["copilot"], ts=now, monitorOnly=True)
    update_estimates(report, old, samples)
    report.pop("paceHistory")
    previous.update((s["name"], s) for s in live)
    report["subs"] = [previous[name] for name in INSTANCES if name in previous]
    for key in ("copilot", "warning", "predictions", "messages"):
        if key in old and key not in report:
            report[key] = old[key]
    report["previewAt"] = now
    report["updated"] = old.get("updated", now)
    return report


def history():
    result = {}
    with contextlib.suppress(OSError):
        for line in (DATA / "quotas.jsonl").read_text().splitlines():
            with contextlib.suppress(ValueError, KeyError, TypeError):
                row = json.loads(line)
                if reset := epoch(row["reset"]):
                    result.setdefault(row["label"], []).append(
                        (row["ts"], row["used"], reset)
                    )
    return result


# --- reset news -------------------------------------------------------------


def fetch(url):
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "limits-panel/1.0"})
        with urllib.request.urlopen(request, timeout=20) as r:
            return json.loads(r.read(3_000_000))
    except (OSError, ValueError):
        return None


def events(catalog):
    for key, name in TRACKED.items():
        rows = []
        for e in ((catalog or {}).get("providers", {}).get(key) or {}).get("events", []):
            ts = epoch(e.get("date"))
            if e.get("kind") == "reset" and ts:
                rows.append(dict(e, ts=ts))
        yield key, name, sorted(rows, key=lambda e: e["ts"])


def saved_resets(catalog, accounts, now):
    """Prefer the account's own count. Otherwise show public offers still open."""
    rows = []
    for key, name, items in events(catalog):
        if key in accounts:
            if accounts[key]["count"]:
                n, until = accounts[key]["count"], accounts[key]["until"]
                rows.append(
                    {"name": name, "count": n, "until": until, "sure": True, "url": None}
                )
            continue
        for e in items:
            until = epoch(e.get("usableUntil"))
            if e.get("resetType") == "banked" and until and until > now:
                rows.append(
                    {
                        "name": name,
                        "count": 1,
                        "until": until,
                        "sure": False,
                        "url": link(e.get("url")),
                    }
                )
    return sorted(rows, key=lambda r: r["until"] or float("inf"))


def announced(name, status):
    """Resets promised for the future, and unofficial hints from the tracker."""
    data = (status or {}).get("data") or {}
    rows = []

    def add(kind, level, title, item):
        # Codex Resets nests the post under `source`, Gemini Resets keeps it flat.
        url = item.get("tweet_url") or (item.get("source") or {}).get("url")
        rows.append(
            {
                "id": f"{kind}-{item.get('id') or item.get('tweet_id') or url}",
                "name": name,
                "level": level,
                "title": tr("collector_provider_title", name, title),
                "text": tr("collector_local_notice") if item.get("localConfirmed") else clean(item.get("text")),
                "url": link(url),
            }
        )

    if s := data.get("scheduled_reset"):
        ts = epoch(s.get("scheduled_for"))
        full = (s.get("status", "scheduled") == "scheduled"
                and s.get("reset_type", "regular") in ("regular", "full")
                and s.get("scope") in (None, "all", "everyone"))
        if full:
            source = s.get("source") if isinstance(s.get("source"), dict) else {}
            url = link(s.get("tweet_url") or source.get("url"))
            author = {"Codex": "thsottiaux", "Gemini": "_mohansolo", "Claude": "ClaudeDevs"}.get(name)
            primary = (author and re.fullmatch(rf"https://x\.com/{author}/status/[0-9]{{1,20}}", url or "", re.I)
                       and str(source.get("author", author)).lower() == author.lower())
            if primary:
                label = tr("collector_author", author)
            elif s.get("localConfirmed"):
                label = tr("collector_confirmed")
            else:
                label = tr("collector_tracker")
            add("scheduled", "soon", tr("collector_approximate_date", label, day(ts)) if ts else label, s)
            if ts and not s.get("localConfirmed"):
                rows[-1]["quote"] = rows[-1]["text"]
                rows[-1]["text"] = tr("collector_estimated", rows[-1]["quote"])
            if ts:
                rows[-1]["scheduled"] = ts
                rows[-1]["announcedAt"] = epoch(s.get("announced_at"))
        elif s.get("status", "scheduled") == "scheduled":
            add("notice", "hint", tr("collector_conditions"), s)
    if w := data.get("active_watch"):
        chance = w.get("reset_chance_percent")
        label = tr("collector_chance", chance) if isinstance(chance, int) else tr("collector_possible")
        add("watch", "hint", label, w)
    return rows


def profile_posts(feed, now, name):
    """Public timeline includes other people's replies and nested conversations."""
    if not isinstance(feed, dict) or feed.get("code") != 200 or not isinstance(feed.get("results"), list):
        return None
    provider, author_id, handle = PROFILES[name]
    own = False
    rows = {}
    for group in feed["results"]:
        if not isinstance(group, dict):
            continue
        posts = group.get("statuses") if isinstance(group.get("statuses"), list) else [group]
        for post in posts:
            if not isinstance(post, dict) or post.get("type") != "status":
                continue
            author = post.get("author")
            if (not isinstance(author, dict) or author.get("id") != author_id
                    or author.get("screen_name") != handle):
                continue
            key, ts, body = post.get("id"), post.get("created_timestamp"), post.get("text")
            if (not isinstance(key, str) or not re.fullmatch(r"[0-9]{1,20}", key)
                    or type(ts) is not int or not isinstance(body, str)):
                continue
            own = True
            if not 0 <= now - ts < POST_TTL:
                continue
            body = re.sub(r"https?://\S+", " ", body, flags=re.I)
            reset = re.search(r"\breset(?:s|ting)?\b", body, re.I)
            refresh = re.search(r"\b(?:refresh|replenish)(?:es|ed|ing)?\b", body, re.I)
            quota = re.search(r"\b(?:limits?|quotas?)\b", body, re.I)
            if provider == "Gemini":
                if not ((reset or refresh) and (quota or re.search(r"\b(?:gemini|antigravity)\b", body, re.I))):
                    continue
            elif not (reset or (refresh and quota)):
                continue
            rows[key] = {"id": name.lower() + "-" + key, "name": name, "level": "hint",
                         "title": tr("collector_mention", provider, name), "text": clean(body),
                         "url": f"https://x.com/{handle}/status/{key}", "posted": ts}
    return list(rows.values()) if own else None


def post_id(row):
    if row.get("name") not in ("Codex", "Tibo", "Mohan", "Gemini"):
        return None
    match = re.search(r"/status/([0-9]+)(?:[/?#]|$)", row.get("url") or "")
    if not match:
        match = re.fullmatch(r"(?:(?:scheduled|watch|notice|tibo|mohan)-)?([0-9]+)", row["id"])
    return match[1] if match else None


def add_profile(data, old, feed, name, history_rows=None, status=None):
    """Merge after computing quota priority. An X mention alone is never a deadline."""
    now = data["updated"]
    provider = PROFILES[name][0]
    posts = profile_posts(feed, now, name)
    state = old.get(name.lower(), {})
    start = state.get("start", old.get("updated", now))
    if posts is None and now - (state.get("ok") or start) >= 1800:
        data["warning"] = joined([data["warning"], tr("collector_profile_down", name)])
    data[name.lower()] = {"start": start, "ok": now if posts is not None else state.get("ok")}
    # Keep a recent hint through a transient failure or a busy timeline. Once a
    # tracker has covered it, do not resurrect it after cancellation/rollover.
    by_id = {r["id"]: r for r in old.get("news", []) if r.get("name") == name}
    for row in posts or []:
        if not by_id.get(row["id"], {}).get("rollout"):
            by_id[row["id"]] = row
    if provider in ("Codex", "Gemini") and status:
        latest = (status.get("data") or {}).get("latest_reset")
        if isinstance(latest, dict):
            source = latest.get("source")
            ts = epoch(latest.get("announced_at"))
            url = link(source.get("url")) if isinstance(source, dict) else None
            match = re.fullmatch(r"https://x\.com/\w+/status/([0-9]{1,20})", url or "")
            valid = (latest.get("kind") == "reset" and latest.get("announced") is True
                     if provider == "Gemini"
                     else latest.get("reset_type", "regular") in ("regular", "full"))
            if match and source.get("type") == "x_post" and valid and ts and start < ts <= now:
                key = name.lower() + "-" + match[1]
                by_id[key] = {"id": key, "name": name, "level": "hint", "posted": ts, "rollout": True,
                              "title": tr("collector_reported", provider),
                              "text": clean(latest.get("text")), "url": url}
    covered = {k: until for k, until in state.get("covered", {}).items() if until > now}
    for row in data["news"] + old.get("news", []) + (history_rows or []):
        if row.get("name") == provider and (key := post_id(row)):
            covered[key] = now + POST_TTL
    data[name.lower()]["covered"] = covered
    # Public history can precede the actual account reset. Keep the rollout
    # visible through the first low reading, without duplicating an active notice.
    active = {post_id(r) for r in data["news"] if r["name"] == provider}
    confirmed_at = max((d["at"] for sub, d in data.get("usageDrops", {}).items()
                        if sub.split(" · ")[0] == provider and d["confirmed"]), default=0)
    for row in sorted(by_id.values(), key=lambda r: r["posted"], reverse=True):
        if row["posted"] < start or row["posted"] <= confirmed_at or now - row["posted"] >= POST_TTL:
            continue
        key = post_id(row)
        if row.get("rollout") and key not in active:
            data["news"].append(row)
        elif key not in covered and f"{provider}/scheduled-{key}" not in data["retiredResets"]:
            data["news"].append(row)


def period_matches(name, before, current):
    """Allow deadline jitter or a new full period starting between the two polls."""
    old, new = before["reset"], current["reset"]
    if abs(new - old) < 600:
        return True
    # At zero the provider may keep reporting a full period from now until first use.
    shortest, longest = (28 * DAY, 31 * DAY) if name == "Copilot" else (WEEK, WEEK)
    return (new > old and before["ts"] + shortest - 600 <= new <= current["ts"] + longest + 600
            and new - longest < old)


def account_drop(name, before, current, event, now):
    if before and before.get("series") != current.get("series"):
        return None
    if event:
        old_reset = event.get("oldReset", event["reset"])
        if not 0 <= now - event["at"] < POST_TTL or now >= min(old_reset, event["reset"]):
            event = None
        elif not event["confirmed"] and now + ROLLOVER_MARGIN >= old_reset:
            event = None
    previous_ts = before.get("ts") if before else None
    if current.get("ts") != now or (previous_ts is not None and now <= previous_ts):
        return event
    if event and event["confirmed"]:
        return event
    if (current.get("reset") or 0) <= now:
        return None
    used = current["used"]
    if event:
        first = {"ts": event["at"], "reset": event["reset"]}
        if (used <= 10 and event["from"] - used >= 10
                and current["reset"] - first["reset"] <= now - first["ts"] + 600
                and period_matches(name, first, current)):
            return dict(event, confirmed=now - first["ts"] >= 60)
        return None
    if (previous_ts is not None and now - previous_ts <= 6 * 3600
            and (before.get("reset") or 0) > now + ROLLOVER_MARGIN
            and used <= 5 and before["used"] - used >= 10 and period_matches(name, before, current)):
        return {"at": now, "from": before["used"], "to": used, "oldReset": before["reset"],
                "reset": current["reset"], "confirmed": False}
    return None


def account_drops(data, old):
    """Keep account evidence for scoring. Return only macOS notifications."""
    def readings(report):
        result = {s["name"]: s["week"] | {"ts": s["ts"]} for s in report.get("subs", [])
                  if s["name"] in INSTANCES}
        if report.get("copilot"):
            result["Copilot"] = report["copilot"]
        return result

    alerts = []
    previous = readings(old)
    events = old.get("usageDrops", {})
    for name, current in readings(data).items():
        pending = events.get(name)
        if name == "Gemini · AG" and not pending:
            pending = old.get("geminiDrop")
        event = account_drop(name, previous.get(name), current, pending, data["updated"])
        if not event:
            continue
        data.setdefault("usageDrops", {})[name] = event
        if not event["confirmed"]:
            continue
        provider = name.split(" · ")[0]
        tier = tr("collector_chat") if current.get("kind") == "chat" else tr("collector_premium")
        title = tr("collector_monthly_drop", tier) if name == "Copilot" else tr("collector_weekly_drop", provider)
        alerts.append({
            "name": tr("collector_usage", provider), "id": f"{provider.lower()}-drop-{event['at']}", "level": "soon",
            "title": title,
            "text": tr("collector_drop", f"{event['from']:.1f}", f"{event['to']:.1f}"),
            "url": None,
        })
    return alerts


def cadence(catalog, now):
    rows = []
    for _, name, items in events(catalog):
        items = [e for e in items if e["ts"] <= now]
        if len(items) < 4:
            continue
        gaps = [b["ts"] - a["ts"] for a, b in zip(items, items[1:], strict=False)][-10:]
        rows.append(
            {
                "name": name,
                "ago": (now - items[-1]["ts"]) / DAY,
                "typical": statistics.median(gaps) / DAY,
                "url": link(items[-1].get("url")),
            }
        )
    return rows


def recent(catalog, now):
    for _, name, items in events(catalog):
        for e in items:
            if 0 <= now - e["ts"] < 2 * DAY:
                banked = e.get("resetType") == "banked"
                yield {
                    "id": str(e.get("id")), "name": name,
                    "title": tr("collector_extra" if banked else "collector_reset", name),
                    "text": clean(e.get("note")),
                    "url": link(e.get("url")),
                }


def on_screen(row):
    # Tracker text goes in as an argument, so it cannot become AppleScript.
    return [
        "osascript", "-e", "on run argv",
        "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
        "-e", "end run", "--", row["title"], row["text"],
    ]  # fmt: skip


def deliver(command):
    try:
        return not subprocess.run(
            command, capture_output=True, timeout=60, check=False
        ).returncode
    except (OSError, subprocess.SubprocessError):
        return False


def notify(rows):
    """Show each event once and retry a failure next time.

    The first run only remembers existing public events.
    """
    try:
        seen = json.loads(SEEN.read_text())
    except (OSError, ValueError):
        seen = None
    done = list(seen or [])
    for row in rows:
        key = post_id(row)
        aliases = [row["id"]]
        if key:
            aliases.append(("mohan-" if row["name"] in ("Mohan", "Gemini") else "tibo-") + key)
        known = any(k in done for k in aliases) or (
            key and (key in done or any(f"{kind}-{key}" in done for kind in ("scheduled", "watch", "notice"))))
        if known or seen is None or deliver(on_screen(row)):
            done.extend(k for k in aliases if k not in done)
    if done != seen:
        write(SEEN, json.dumps(done[-300:]))


# --- output -----------------------------------------------------------------


def local_announcements(now):
    """Fixed, independently confirmed provider notices when a tracker lacks a future feed."""
    try:
        extra = json.loads((DATA / "confirmed-resets.json").read_text())
    except (OSError, ValueError):
        return {}
    result = {}
    for name in (*TRACKED.values(), "Copilot"):
        item = extra.get(name) if isinstance(extra, dict) else None
        if not isinstance(item, dict) or item.get("confirmed") is not True:
            continue
        at = epoch(item.get("scheduled_for"))
        posted = epoch(item.get("announced_at"))
        if not posted or not at or not posted <= now < at <= posted + WEEK:
            continue
        result[name] = {"data": {"scheduled_reset": {
            "id": f"{name}-{int(posted)}", "text": tr("collector_local_notice"),
            "announced_at": item["announced_at"], "scheduled_for": item["scheduled_for"],
            "reset_type": "full", "tweet_url": link(item.get("url")), "localConfirmed": True,
        }}}
    return result


def confirmed_events(catalog, now):
    """Only explicit future resets. Historical and manually redeemable gifts are not forecasts."""
    result = {}
    for _, name, items in events(catalog):
        for item in items:
            if (item["ts"] <= now or item.get("resetType") not in ("regular", "full")
                    or item.get("verification") not in ("curated", "upstream")
                    or item.get("conditions") or item.get("resetCoverage") not in (None, "all")
                    or item.get("scope") not in (None, "all", "everyone")):
                continue
            result[name] = {"data": {"scheduled_reset": {
                "id": item.get("id"), "text": item.get("note"), "tweet_url": item.get("url"),
                "scheduled_for": item["date"], "reset_type": item["resetType"],
            }}}
            break
    return result


def pending_news(old, subs, statuses, now):
    """Retire an announcement once the account has actually rolled over, even at the same deadline."""
    previous = {s["name"]: s for s in old.get("subs", [])}
    if old.get("copilot"):
        previous["Copilot"] = {"week": old["copilot"], "ts": old["copilot"].get("ts", old["updated"])}
    retired = {k: v for k, v in old.get("retiredResets", {}).items() if v > now}
    news = []
    for name, status in statuses.items():
        cached = [n for n in old.get("news", []) if n.get("name") == name]
        rows = announced(name, status) if status else cached
        for row in rows:
            at = row.get("scheduled")
            if not at:
                news.append(row)
                continue
            key = name + "/" + row["id"]
            if at <= now or key in retired:
                continue
            sub = next((s for s in subs if s["name"].split(" · ")[0] == name), None)
            if sub and sub["ts"] == now:
                before = previous.get(sub["name"], {})
                seen = any(n.get("id") == row["id"] for n in cached)
                announced_at = row.get("announcedAt")
                # A new announcement immediately after an earlier reset must survive that earlier drop.
                watching = seen or (announced_at and before.get("ts", 0) >= announced_at)
                last = before.get("week", {})
                # A normal rollover before the announcement leaves that announcement pending.
                if watching and at < (last.get("reset") or 0) and last.get("used", 0) > sub["week"]["used"]:
                    retired[key] = at
                    continue
            news.append(row)
    return news, retired


def cached_news(old):
    """Keep prior event IDs and deadlines across upgrades, without reusing obsolete labels."""
    for row in old.get("news", []):
        if row.get("messages"):
            # Retain exact source attribution and quoted text through offline polls.
            row = dict(row)
            messages = row.pop("messages")
            try:
                rendered = {key: localization.restore(messages[key]) for key in ("title", "text")
                            if key in messages}
            except (TypeError, ValueError, KeyError):
                pass  # Fall through to the legacy cached labels.
            else:
                yield row | rendered
                continue
        if old.get("uiLanguage") == localization.language or not row.get("title"):
            yield row
            continue
        name = row["name"]
        if name in PROFILES:
            yield row | {"title": tr("collector_mention", PROFILES[name][0], name)}
        elif at := row.get("scheduled"):
            # Earlier English snapshots embedded the estimate prefix in the post.
            if old.get("uiLanguage") == "en" and "quote" not in row:
                prefix = localization.english["collector_estimated"].removesuffix("%1$@")
                if (body := row.get("text") or "").startswith(prefix):
                    row = row | {"quote": body[len(prefix):]}
            text = tr("collector_estimated", row["quote"]) if "quote" in row else tr("collector_cached_notice")
            yield row | {"title": tr("collector_cached_title", name, day(at)), "text": text}
        else:
            yield row | {"title": tr("collector_cached_possible", name),
                         "text": row.get("text") or tr("collector_cached_update")}


def build(old, subs, accounts, statuses, catalog, samples, now):
    names = {s["name"] for s in subs}
    for s in subs:
        s["ts"] = now
    # Keep the last good reading with its own time when a provider fails.
    subs = subs + [dict(s) for s in old.get("subs", []) if s["name"] not in names]
    # Old cache files can still contain the retired Antigravity third-party pool.
    order = list(INSTANCES)
    subs = [s for s in subs if s["name"] in INSTANCES]
    subs.sort(key=lambda s: order.index(s["name"]))
    down = [name for name, status in statuses.items() if not status]
    down += [] if catalog else [tr("collector_history")]
    statuses = {**confirmed_events(catalog, now), **statuses}
    # GitHub fallback covers a different account or quota. Keep it observational.
    monthly = accounts.get("copilot")
    readings = list(subs)
    if monthly and not monthly.get("series") and not (old.get("copilot") or {}).get("series"):
        readings.append({"name": "Copilot", "week": monthly, "ts": now})
    news, retired = pending_news(old, readings, statuses, now)
    upcoming = {n["name"]: n["scheduled"] for n in news if n.get("scheduled", 0) > now}
    for s in subs:
        name = s["name"].split(" · ")[0]
        deadline = upcoming.get(name)
        s.pop("earlyReset", None)
        if (deadline and statuses.get(name) and s["ts"] == now
                and now < deadline < (s["week"].get("reset") or 0)):
            s["earlyReset"] = deadline
    data = {
        "uiLanguage": localization.language,
        "updated": now,
        "subs": subs,
        "saved": saved_resets(catalog, accounts, now) if catalog else old.get("saved", []),
        "news": news,
        "retiredResets": retired,
        "copilot": (monthly | {"ts": now, "monitorOnly": "Copilot" not in statuses or "series" in monthly})
                   if monthly else (dict(old["copilot"]) if old.get("copilot") else None),
        "cadence": cadence(catalog, now) if catalog else old.get("cadence", []),
        "warning": tr("collector_feeds_down", joined(down, ", ")) if down else None,
    }
    update_estimates(data, old, samples)
    return data


# Provider instance in T3 Code and, where one instance has two quotas, its models.
INSTANCES = {
    "Codex": ("codex", None),
    "Claude": ("claudeAgent", None),
    "Gemini · AG": ("antigravity", ["gemini-*"]),
}


# Stop a single busy day from eating any weekly subscription before its reset.
PACE_MARGIN = 15  # Percentage points ahead of an even week, about one day of quota.


def pace(week, now, models=None):
    """Weekly pace window for t3-autopilot: 50% used allows two children, 95% moves the provider behind the others."""
    if not week or not week["reset"]:
        return None
    start = week["reset"] - WEEK
    allowed = (now - start) / WEEK * 100 + PACE_MARGIN
    extra = {"modelIds": models} if models else {}
    if week["used"] <= allowed:
        return {"kind": "other", "usedPercent": 50.0} | extra
    # The even pace catches up with the usage at this time.
    until = start + (week["used"] - PACE_MARGIN) / 100 * WEEK
    return {
        "kind": "other",
        "usedPercent": 95.0,
        "resetsAt": datetime.fromtimestamp(until, UTC).isoformat(),
    } | extra


def usage_file(data):
    """Return the limits in the format of t3-autopilot's usage file."""

    def iso(ts):
        return datetime.fromtimestamp(ts, UTC).isoformat()

    providers = {}
    for sub in data["subs"]:
        if sub["name"] not in INSTANCES:
            continue
        instance, models = INSTANCES[sub["name"]]
        row = providers.setdefault(
            instance, {"providerInstanceId": instance, "observedAt": sub["ts"], "windows": []}
        )
        row["observedAt"] = min(row["observedAt"], sub["ts"])
        for kind, limit in (("weekly", sub["week"]), ("session", sub["short"])):
            if limit:
                row["windows"].append(
                    {"kind": kind, "usedPercent": limit["used"]}
                    | ({"resetsAt": iso(limit["reset"])} if limit["reset"] else {})
                    | ({"modelIds": models} if models else {})
                    | ({"announcedResetAt": iso(sub["earlyReset"])}
                       if kind == "weekly" and sub.get("earlyReset") else {})
                )
        if window := pace(sub["week"], sub["ts"], models):
            if sub.get("earlyReset"):
                window["paceGuard"] = True
            row["windows"].append(window)
    # Background monitoring alone must not change Copilot routing.
    monthly = data.get("copilot")
    if monthly and not monthly.get("monitorOnly") and monthly.get("ts") == data["updated"]:
        at = next((r.get("scheduled") for r in data["news"] if r["name"] == "Copilot"
                   and r.get("scheduled")), None)
        if monthly.get("reset"):
            limit = {"kind": "monthly", "usedPercent": monthly["used"], "resetsAt": iso(monthly["reset"])}
            if at and data["updated"] < at < monthly["reset"]:
                limit["announcedResetAt"] = iso(at)
            providers["acpRegistry_github_copilot"] = {
                "providerInstanceId": "acpRegistry_github_copilot", "observedAt": data["updated"], "windows": [limit],
            }
    for row in providers.values():
        row["observedAt"] = iso(row["observedAt"])
    return {"updatedAt": iso(data["updated"]), "providers": list(providers.values())}


def zen_warning(now, directory):
    if not (directory / "policy.yaml").is_symlink() or (directory / "policy.yaml").readlink().name != "zen-policy.yaml":
        return None
    try:
        state = json.loads((directory / "zen-status.json").read_text())
        if state.get("error"):
            return tr("collector_zen_failed")
        if 0 <= now - state["checked"] / 1000 < 3 * 3600:
            return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return tr("collector_zen_stale")


def collect_sources(progress=None):
    if os.environ.get("LIMITS_RESET_NEWS") == "0":
        subs, accounts = limits() if progress is None else limits(progress=progress)
        return subs, accounts, {}, None, {}
    with ThreadPoolExecutor(5) as pool:
        feeds = {name: pool.submit(fetch, PROFILE_URL.format(uid))
                 for name, (_, uid, _) in PROFILES.items()}
        catalog = pool.submit(fetch, CATALOG)
        status_futures = {name: pool.submit(fetch, url) for name, url in STATUS.items()}
        subs, accounts = limits() if progress is None else limits(progress=progress)
    return (
        subs,
        accounts,
        {k: v.result() for k, v in status_futures.items()},
        catalog.result(),
        {k: v.result() for k, v in feeds.items()},
    )


def main():
    localization.configure()
    os.umask(0o077)
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (DATA / "widget.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        history_path = DATA / "pace-history.json"
        preview = DATA / "widget-live.json"
        old = previous_report(OUT, history_path)
        old["news"] = list(cached_news(old))
        samples = history()

        def progress(subs, accounts, complete):
            report = partial_report(old, subs, accounts, samples, time.time())
            report["quotasReady"] = complete
            with contextlib.suppress(OSError):
                write(preview, json.dumps(localization.snapshot(report), ensure_ascii=False))

        subs, accounts, statuses, catalog, feeds = collect_sources(progress)
        now = time.time()
        statuses.update(local_announcements(now))
        data = build(old, subs, accounts, statuses, catalog, samples, now)
        history_rows = list(recent(catalog, now)) if catalog else []
        if not feeds:
            data["warning"] = None
            data["saved"] = saved_resets(None, accounts, now)
            data["cadence"] = []
        alerts = account_drops(data, old)
        for name, feed in feeds.items():
            add_profile(data, old, feed, name, history_rows, statuses.get(PROFILES[name][0]))
        live = {name for name in reset_predictions.PROVIDERS
                if statuses.get(name) or (name not in STATUS and catalog)}
        reset_predictions.update(data, {name: items for _, name, items in events(catalog)}, live)
        warning = zen_warning(now, HOME / ".t3-autopilot")
        if warning:
            data["warning"] = joined([warning, data["warning"]])
        write(OUT, json.dumps(localization.snapshot(data), ensure_ascii=False))
        write(USAGE, json.dumps(usage_file(data)))
        with contextlib.suppress(OSError):
            write(history_path, json.dumps(data["paceHistory"], separators=(",", ":")))
        with contextlib.suppress(OSError):
            preview.unlink(missing_ok=True)
        rows = [r for r in data["news"] if r.get("title")]
        rows += history_rows + alerts
        if catalog or SEEN.exists():  # The first run needs the history to stay quiet.
            notify(rows)


if __name__ == "__main__":
    main()
