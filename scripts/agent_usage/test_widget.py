import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import check_forecast
import widget
from widget import DAY, WEEK

NOW = 1_800_000_000


def week(used, days_left):
    return {"used": used, "reset": NOW + days_left * DAY}


class Burn(unittest.TestCase):
    def test_counts_across_a_reset(self):
        old, new = NOW - 0.1 * DAY, NOW - 0.1 * DAY + WEEK
        rows = [(NOW - 2 * DAY, 80, old), (NOW - 0.5 * DAY, 95, old), (NOW, 9, new)]
        self.assertEqual(widget.burned(rows, NOW - DAY), 24)

    def test_stale_reading_is_not_counted_twice(self):
        reset = NOW + 3 * DAY
        rows = [(NOW - 300, 10, reset), (NOW - 200, 8, reset + 2), (NOW - 100, 10, reset)]
        self.assertEqual(widget.burned(rows, NOW - DAY), 0)

    def test_unknown_start_is_not_counted(self):
        self.assertEqual(widget.burned([(NOW, 40, NOW + DAY)], NOW - DAY), 0)


class Replay(unittest.TestCase):
    def test_only_uses_prior_samples_and_nonoverlapping_pairs(self):
        reset = NOW + 4 * DAY
        rows = [(NOW, 30, reset), (NOW + DAY / 2, 50, reset),
                (NOW + DAY, 60, reset), (NOW + 1.5 * DAY, 65, reset)]
        self.assertEqual(list(check_forecast.errors(rows)), [20])

    def test_ignores_resets_and_missing_measurements(self):
        reset = NOW + 4 * DAY
        for row in [(NOW + DAY, 0, reset), (NOW + DAY, 35, reset + DAY),
                    (NOW + DAY + 3601, 35, reset)]:
            self.assertEqual(list(check_forecast.errors([(NOW, 30, reset), row])), [])


class Forecast(unittest.TestCase):
    def test_next_day_forecast_uses_a_month_name_in_local_time(self):
        quota = week(52, 4)
        rows = [(NOW - 3600, 51, quota["reset"]), (NOW - 1800, 51.5, quota["reset"])]
        result = widget.forecast(rows, quota, NOW)["estimates"][1]
        self.assertEqual(result["text"], "0% ≈" + widget.day(NOW + 2 * DAY))
        self.assertEqual(widget.day(widget.datetime(2027, 1, 6, 9, 5).timestamp()), "Jan 6, 09:05")

    def test_gemini_wobble_preserves_both_windows_but_not_real_resets(self):
        def sub(name, used, end=NOW + 7200):
            return {"name": name, "label": name, "week": week(used, 2),
                    "short": {"used": used, "reset": end}}

        old = {}
        for i in range(12):
            used = 41.5 if i != 10 else 41.2
            old = widget.build(old, [sub("Codex", used), sub("Gemini · AG", used)], {}, {}, None,
                               {}, NOW - (11-i)*180)
        codex, gemini = old["subs"]
        for field in ("shortForecast", "forecast"):
            self.assertNotIn("estimates", codex[field])
            self.assertEqual(gemini[field]["estimates"][0]["perHour"], 0)
            self.assertEqual(gemini[field]["estimates"][1]["perHour"], 0)
        self.assertEqual(old["paceHistory"]["Gemini · AG"][-2][1], 41.2)
        reset = widget.build(old, [sub("Gemini · AG", 1)], {}, {}, None, {}, NOW + 180)
        self.assertNotIn("estimates", reset["subs"][-1]["forecast"])

    def test_history_survives_restart_missing_window_and_unreadable_report(self):
        name = "Gemini · AG"
        def read(old, offset, missing=False):
            sub = {"name": name, "label": "Gemini", "week": week(30, 2),
                   "short": None if missing else {"used": 45, "reset": NOW + 7200}}
            return widget.build(old, [sub], {}, {}, None, {}, NOW + offset)

        a = read({}, 0)
        b = read(a, 1800)
        c = read(json.loads(json.dumps(b)), 1980, missing=True)
        self.assertEqual(c["paceHistory"][name + "/5h"], b["paceHistory"][name + "/5h"])
        self.assertIsNone(c["subs"][0]["short"])
        with tempfile.TemporaryDirectory() as tmp:
            path, backup = Path(tmp)/"widget.json", Path(tmp)/"pace-history.json"
            backup.write_text(json.dumps(c["paceHistory"]))
            for content in ("{", "{}", "null"):
                path.write_text(content)
                previous = widget.previous_report(path, backup)
                new = read(previous, 2160)
                self.assertEqual(new["subs"][0]["shortForecast"]["estimates"][1]["perHour"], 0)
                self.assertEqual(new["subs"][0]["forecast"]["estimates"][1]["span"], 2160)
            after_sleep = read(previous, 6000)
            self.assertNotIn("estimates", after_sleep["subs"][0]["forecast"])
            self.assertGreater(len(after_sleep["paceHistory"][name]), 1)

    def test_partial_is_display_only_and_leaves_existing_readings_intact(self):
        def sub(name, used):
            return {"name": name, "label": name, "week": week(used, 2), "short": None}
        old = widget.build({}, [sub("Codex", 10), sub("Claude", 40)], {}, {}, None, {}, NOW)
        original = json.dumps(old)
        fresh = sub("Codex", 14)
        partial = widget.partial_report(old, [fresh], {}, {}, NOW+180)
        self.assertEqual(partial["updated"], NOW)
        self.assertEqual(partial["previewAt"], NOW+180)
        self.assertEqual([(s["week"]["used"], s["ts"]) for s in partial["subs"]],
                         [(14, NOW+180), (40, NOW)])
        self.assertNotIn("paceHistory", partial)
        self.assertNotIn("ts", fresh)
        self.assertEqual(original, json.dumps(old))

    def test_fast_day_beats_slow_average(self):
        w = week(60, 3)
        rows = [(NOW - 1.5 * DAY, 20, w["reset"])]
        self.assertEqual(widget.daily_rate(rows, w, NOW), 40)

    def test_different_rates_project_to_one_deadline(self):
        w = week(60, 5)
        rows = [(NOW - dt * 60, 50, w["reset"]) for dt in range(30, 250, 30)]
        when = NOW + 2 * 3600
        got = widget.forecast(rows, w, NOW, when)
        self.assertEqual([x["text"] for x in got["estimates"]], ["—", "≈20%", "≈35%", "≈35%"])
        self.assertEqual(got["estimates"][-1]["span"], 4 * 3600)
        self.assertEqual(got["target"], when)
        self.assertTrue(got["early"])
        self.assertEqual(w, week(60, 5))
        for date in (NOW, NOW - DAY, NOW + 6 * DAY):
            self.assertEqual(widget.forecast(rows, w, NOW, date), widget.forecast(rows, w, NOW))
        empty = widget.forecast(rows, w, NOW)
        self.assertEqual(empty["level"], "bad")
        for item in empty["estimates"][1:]:
            self.assertTrue(item["text"].startswith("0% ≈"))
            self.assertLess(item["emptyAt"], w["reset"])
        self.assertEqual(empty["estimates"][1]["emptyAt"], NOW + 4 * 3600)

    def test_ten_minutes_require_dense_samples_and_do_not_change_bar(self):
        reset = NOW + 3600
        rows = [(NOW - m * 60, 75 if m >= 3 else 76, reset) for m in (60, 30, 12, 9, 6, 3)]
        got = widget.forecast(rows, {"used": 76, "reset": reset}, NOW)
        ten, one, four, day = got["estimates"]
        self.assertEqual([round(x["hours"] * 60) for x in got["estimates"]], [10, 60, 240, 1440])
        self.assertEqual(ten["span"], 600)
        self.assertEqual(ten["perHour"], 6)
        self.assertEqual(ten["level"], "warn")
        self.assertEqual(got["level"], "ok")
        self.assertEqual(one["perHour"], 1)
        self.assertEqual(four["span"], day["span"])
        for sparse in (rows[3:], rows[:2], rows[:-3]):
            got = widget.forecast(sparse, {"used": 76, "reset": reset}, NOW)
            self.assertIsNone(got.get("estimates", [{}])[0].get("perHour"))

    def test_day_backfill_preserves_dense_samples_and_drops_before_reset(self):
        sub = {"name":"Codex", "label":"Codex", "week":week(60, 2), "short":None}
        reset = sub["week"]["reset"]
        history = {"Codex": [(NOW - m*60, 36, reset) for m in range(1470, 0, -30)]}
        old = {"paceHistory":{"Codex":[[NOW - m*60, 54, reset] for m in range(270, 0, -3)]}}
        data = widget.build(old, [sub], {}, {}, None, history, NOW)
        ten, one, four, daily = data["subs"][0]["forecast"]["estimates"]
        self.assertEqual([x["perHour"] for x in (ten, one, four, daily)], [36, 6, 1.5, 1])
        self.assertEqual(daily["span"], DAY)
        cached = widget.build(data, [], {}, {}, None, {}, NOW + 4000)
        self.assertEqual(cached["paceHistory"], data["paceHistory"])
        new = dict(sub, week=week(1, 2))
        after = widget.build(data, [new], {}, {}, None, history, NOW + 200)
        self.assertNotIn("estimates", after["subs"][0]["forecast"])

    def test_daily_window_fits_normal_three_minute_sampling(self):
        sub = {"name":"Codex", "label":"Codex", "week":week(48, 2), "short":None}
        old = {"paceHistory":{"Codex":[[NOW - i*180, 48 - i/10, sub["week"]["reset"]]
                                       for i in range(480, 0, -1)]}}
        data = widget.build(old, [sub], {}, {}, None, {}, NOW)
        day = data["subs"][0]["forecast"]["estimates"][-1]
        self.assertEqual((day["span"], day["perHour"]), (DAY, 2))

    def test_rounding_zero_pace_and_exact_exhaustion(self):
        w = {"used": 80, "reset": NOW + 3600}
        for start, text in [(80, "≈20%"), (70.1, "<1%"), (70, "≈0%")]:
            got = widget.forecast([(NOW - 1800, start, w["reset"])], w, NOW)
            self.assertEqual(got["estimates"][1]["text"], text)
        self.assertEqual(widget.forecast([], week(100, 2), NOW)["level"], "bad")
        self.assertNotIn("estimates", widget.forecast([], {"used": 0.0, "reset": None}, NOW))

    def test_five_hours_uses_fresh_readings_in_this_window_only(self):
        def read(old, offset, used):
            sub = {"name":"Codex", "label":"Codex", "week":week(20, 1),
                   "short":{"used":used, "reset":NOW + 7200}}
            return widget.build(old, [sub], {}, {}, None, {}, NOW + offset)
        a = read({}, 0, 40)
        self.assertNotIn("estimates", a["subs"][0]["shortForecast"])
        b = read(a, 1800, 50)
        short = b["subs"][0]["shortForecast"]["estimates"]
        self.assertEqual(len(short), 3)
        self.assertEqual(short[1]["text"], "≈20%")
        c = read(b, 1980, 1)
        self.assertNotIn("estimates", c["subs"][0]["shortForecast"])
        self.assertEqual(c["subs"][0]["forecast"]["estimates"][1]["perHour"], 0)

    def test_monthly_history_is_per_series_and_never_used_for_routing(self):
        def read(old, ts, key):
            w = dict(week(30, 10), series=key)
            return widget.build(old, [], {"copilot":w}, {}, None, {}, ts)
        a = read({}, NOW, "a")
        b = read(a, NOW + 1800, "a")
        self.assertEqual(len(b["copilot"]["forecast"]["estimates"]), 4)
        c = read(b, NOW + 1980, "b")
        self.assertNotIn("estimates", c["copilot"]["forecast"])
        self.assertEqual(widget.usage_file(c)["providers"], [])

    def test_future_history_cannot_change_cached_forecast(self):
        w = week(12, 4)
        rows = [(NOW - DAY, 10, w["reset"]), (NOW + 1, 100, w["reset"])]
        self.assertEqual(widget.daily_rate(rows, w, NOW), 4)

    def test_new_window_without_history(self):
        got = widget.forecast([], week(9, 6.9), NOW)
        self.assertNotIn("estimates", got)
        self.assertTrue(got["text"].startswith("Not enough data, "))

    def test_concise_single_line_forecast_texts(self):
        ok = widget.forecast([], week(30, 4), NOW)
        self.assertEqual(ok["level"], "ok")
        self.assertIn("~30% left by ", ok["text"])
        bad = widget.forecast([], week(80, 5), NOW)
        self.assertEqual(bad["level"], "bad")
        self.assertIn("0% at reset · lasts until ~", bad["text"])
        self.assertIn("4%/day pace", bad["text"])
        early = widget.forecast([], week(60, 5), NOW, NOW + 12 * 3600)
        self.assertEqual(early["level"], "warn")
        self.assertIn("~25% left by ", early["text"])
        short_ok = widget.forecast([], {"used": 20, "reset": NOW + 3 * 3600}, NOW, session=True)
        self.assertEqual(short_ok["level"], "ok")
        self.assertIn("~50% left by ", short_ok["text"])
        short_warn = widget.forecast([], {"used": 60, "reset": NOW + 3 * 3600}, NOW, session=True)
        self.assertEqual(short_warn["level"], "warn")
        self.assertIn("0% at reset · lasts until ~", short_warn["text"])
        monthly = widget.forecast([], week(34, 2), NOW, monthly=True)
        self.assertEqual(monthly["level"], "ok")
        self.assertIn("~64% left by ", monthly["text"])


def catalog(**event):
    base = {"id": "1", "date": "2027-01-14T00:00:00Z", "kind": "reset"}
    return {"providers": {"claude": {"events": [dict(base, **event)]}}}


class Resets(unittest.TestCase):
    def test_cached_labels_are_rebuilt_without_losing_the_schedule_or_post(self):
        notice = {"id": "scheduled-1", "name": "Codex", "scheduled": NOW + DAY,
                  "title": "old title", "text": "old estimate"}
        post = {"id": "tibo-2", "name": "Tibo", "title": "old title", "text": "Source post"}
        old = {"news": [notice, post]}
        new, quote = widget.cached_news(old)
        self.assertEqual((new["id"], new["scheduled"]), ("scheduled-1", NOW + DAY))
        self.assertIn("reset announced", new["title"])
        self.assertEqual(quote["text"], post["text"])
        self.assertEqual(list(widget.cached_news(old | {"uiLanguage": "en"})), old["news"])

    def test_public_offer_until_account_answers(self):
        c = catalog(
            resetType="banked", usableUntil="2027-01-16T00:00:00Z", url="https://x.com/a/1"
        )
        self.assertFalse(widget.saved_resets(c, {}, NOW)[0]["sure"])
        used = {"claude": {"count": 0, "until": None}}
        self.assertEqual(widget.saved_resets(c, used, NOW), [])
        self.assertEqual(widget.saved_resets(c, {}, NOW + 5 * DAY), [])

    def test_announcement_is_cleaned(self):
        item = {
            "id": "7",
            "scheduled_for": None,
            "text": "Reset\n\x1b[31m tomorrow " + "x" * 500,
            "source": {"url": "file:///etc/passwd"},
        }
        got = widget.announced(
            "Codex", {"data": {"scheduled_reset": item, "active_watch": None}}
        )
        self.assertIsNone(got[0]["url"])
        self.assertEqual(len(got[0]["text"]), 160)
        self.assertNotIn("\x1b", got[0]["text"])

    def test_gemini_format(self):
        post = {"tweet_id": "9", "tweet_url": "https://x.com/g/9", "text": "Soon"}
        data = {
            "scheduled_reset": dict(post, scheduled_for="2027-01-16T00:00:00Z"),
            "active_watch": dict(post, level="strong"),
        }
        soon, hint = widget.announced("Gemini", {"data": data})
        self.assertEqual((soon["id"], hint["id"]), ("scheduled-9", "watch-9"))
        self.assertEqual(soon["title"], "Gemini: reset reported by tracker · ~" + widget.day(soon["scheduled"]))
        self.assertEqual(hint["title"], "Gemini: possible reset reported by tracker")
        self.assertEqual(soon["url"], post["tweet_url"])

    def test_tracker_estimate_is_not_part_of_the_source_statement(self):
        source = {"author": "thsottiaux", "url": "https://x.com/thsottiaux/status/123"}
        item = {"scheduled_for": "2027-01-16T00:00:00Z", "source": source, "text": "Tomorrow"}
        def news():
            return widget.announced("Codex", {"data": {"scheduled_reset": item}})[0]
        self.assertIn("@thsottiaux", news()["title"])
        self.assertIn("estimated by tracker", news()["text"])
        source["url"] = "https://x.com/other/status/123"
        self.assertNotIn("@thsottiaux", news()["title"])

    def test_notifies_once_and_retries_a_failure(self):
        with tempfile.TemporaryDirectory() as d:
            seen = Path(d) / "seen.json"
            row = {"id": "a", "title": "t", "text": '" & do shell script "x'}
            new = dict(row, id="b")
            with (
                mock.patch.object(widget, "SEEN", seen),
                mock.patch.object(widget, "deliver", side_effect=[False, True]) as deliver,
            ):
                widget.notify([row])
                deliver.assert_not_called()
                for _ in range(3):
                    widget.notify([row, new])
            self.assertEqual(deliver.call_count, 2)
            self.assertEqual(deliver.call_args[0][0][-1], row["text"])
            self.assertEqual(json.loads(seen.read_text()), ["a", "b"])


class Tibo(unittest.TestCase):
    post = {"id": "100001", "type": "status", "created_timestamp": NOW - 60,
            "text": "@example We will reset the limits tomorrow", "url": "https://example.org/",
            "author": {"id": widget.PROFILES["Tibo"][1], "screen_name": "thsottiaux"}}
    feed = {"code": 200, "results": [post]}

    def collect(self, feed, tracker=None, old=None, now=NOW):
        old = old if old is not None else {"updated": NOW - 120}
        sub = {"name": "Codex", "label": "Codex", "week": week(60, 5), "short": None}
        data = widget.build(old, [sub], {}, {"Codex": tracker}, None, {}, now)
        widget.add_profile(data, old, feed, "Tibo")
        return data

    def test_only_recent_own_posts_and_replies(self):
        fake = dict(self.post, id="42")
        others = [None, {}, dict(fake, author=None), dict(fake, author={"screen_name": "thsottiaux"}),
                  dict(fake, author=dict(fake["author"], screen_name="someone")),
                  dict(fake, created_timestamp=NOW-7200), dict(fake, created_timestamp=NOW+1),
                  dict(fake, id="1?evil"), dict(fake, text="hey", quote=self.post)]
        feed = {"code": 200, "results": [*others, {"statuses": [self.post, *others]}, self.post]}
        data = self.collect(feed)
        row, = data["news"]
        self.assertEqual(row["level"], "hint")
        self.assertEqual(row["url"], "https://x.com/thsottiaux/status/" + self.post["id"])
        self.assertNotIn("earlyReset", data["subs"][0])
        self.assertNotIn("announcedResetAt", widget.usage_file(data)["providers"][0]["windows"][0])
        self.assertIn("Codex", data["warning"])
        self.assertEqual(data["tibo"]["ok"], NOW)
        self.assertEqual(self.collect(feed, old={})["news"], [])
        self.assertTrue(widget.profile_posts(dict(feed, results=[dict(fake, text="Refreshing limits")]), NOW, "Tibo"))

    def test_feed_outage_expiry_and_recovery(self):
        data = self.collect(self.feed)
        for bad in (None, {}, {"code": 404}, {"code": 200, "results": []}, ["bad"]):
            cached = self.collect(bad, old=data, now=NOW+120)
            self.assertNotIn("Tibo", cached["warning"])
            self.assertIn("Tibo", self.collect(bad, old=data, now=NOW+1800)["warning"])
            self.assertEqual(cached["news"], data["news"])
            self.assertEqual(cached["tibo"]["ok"], NOW)
        self.assertFalse(self.collect(None, old=cached, now=NOW+7200)["news"])

    def test_tracker_wins_and_notification_is_shared_in_both_orders(self):
        url = "https://x.com/thsottiaux/status/" + self.post["id"]
        status = {"data": {"scheduled_reset": {"id": "different", "source": {"url": url},
                           "scheduled_for": widget.datetime.fromtimestamp(NOW+DAY, widget.UTC).isoformat()}}}
        direct = self.collect(self.feed)
        tracked = self.collect(self.feed, status, direct)
        self.assertEqual([r["level"] for r in tracked["news"]], ["soon"])
        self.assertEqual(tracked["subs"][0]["earlyReset"], NOW+DAY)
        gap = self.collect(None, {"data": {}}, tracked)
        self.assertFalse(self.collect(self.feed, {"data": {}}, gap)["news"])
        for a, b in ((direct, tracked), (tracked, direct)):
            with tempfile.TemporaryDirectory() as d, mock.patch.object(widget, "SEEN", Path(d)/"seen"), \
                    mock.patch.object(widget, "deliver", return_value=True) as deliver:
                widget.notify([])
                widget.notify(a["news"])
                widget.notify(b["news"])
                deliver.assert_called_once()


class ClaudeCli(unittest.TestCase):
    PAYLOAD = json.dumps(
        [{"provider": "claude", "usage": {"secondary": {"usedPercent": 42, "resetsAt": "2027-01-16T00:00:00Z"}}}],
        separators=(",", ":"),
    )

    def _run_gated(self, payload, exit_code, timeout=2):
        code = (
            "import signal, sys; "
            "signal.alarm(5); "
            "sys.stdout.write(sys.argv[1]); sys.stdout.flush(); "
            "data = open(sys.argv[2], 'rb').read(1); "
            "sys.exit(int(sys.argv[3]) if data else 2)"
        )
        with tempfile.TemporaryDirectory() as tmp:
            gate = os.path.join(tmp, "gate")
            os.mkfifo(gate)
            fd = os.open(gate, os.O_RDWR | os.O_NONBLOCK)
            try:
                row = widget.claude_cli([sys.executable, "-c", code, payload, gate, str(exit_code)], timeout=timeout)
                os.write(fd, b"1")
                confirmed = row.confirm() if row is not None else False
                return row, confirmed
            finally:
                os.close(fd)

    def test_early_output_confirmed_after_late_zero_exit(self):
        row, confirmed = self._run_gated(self.PAYLOAD, 0)
        self.assertIsNotNone(row)
        self.assertEqual(row["provider"], "claude")
        self.assertEqual(row["usage"]["secondary"]["usedPercent"], 42)
        self.assertTrue(confirmed)

    def test_late_nonzero_exit_is_not_confirmed(self):
        row, confirmed = self._run_gated(self.PAYLOAD, 1)
        self.assertIsNotNone(row)
        self.assertFalse(confirmed)

    def test_invalid_truncated_and_error_output_rejected(self):
        cases = (
            "",
            "not json",
            '[{"provider":"claude","usage":',
            '{"error":"synthetic failure"}',
            "[]",
            '[{"provider":"claude","error":"failed","usage":{"secondary":{"usedPercent":42}}}]',
            '[{"provider":"other","usage":{"secondary":{"usedPercent":42}}}]',
        )
        for bad in cases:
            with self.subTest(payload=bad):
                row = widget.claude_cli(
                    [sys.executable, "-c", "import sys; sys.stdout.write(sys.argv[1]); sys.stdout.flush()", bad],
                    timeout=2,
                )
                self.assertIsNone(row)

    def test_timeout_is_bounded(self):
        code = "import signal; signal.alarm(5); open(__import__('sys').argv[1], 'rb').read(1)"
        with tempfile.TemporaryDirectory() as tmp:
            gate = os.path.join(tmp, "gate")
            os.mkfifo(gate)
            fd = os.open(gate, os.O_RDWR | os.O_NONBLOCK)
            try:
                started = time.monotonic()
                row = widget.claude_cli([sys.executable, "-c", code, gate], timeout=0.3)
                elapsed = time.monotonic() - started
                os.write(fd, b"1")
            finally:
                os.close(fd)
        self.assertIsNone(row)
        self.assertLess(elapsed, 2.0)

    def test_preview_precedes_exit_and_failed_exit_rolls_back(self):
        for success in (True, False):
            previews = []

            def confirm():
                self.assertEqual(previews, [(["Claude"], ["claude"])])
                return success

            def progress(subs, accounts, complete):
                if complete:
                    previews.append(([s["name"] for s in subs], list(accounts)))

            def usage(provider, source=None):
                if (provider, source) == ("claude", "cli"):
                    row = json.loads(self.PAYLOAD)[0] | {"resetCredits": {"available": 2}}
                    return widget.ClaudeReading(row, mock.Mock(result=confirm))

            with self.subTest(success=success), mock.patch.object(widget, "codexbar", usage), \
                    mock.patch.object(widget, "github_month", return_value=None):
                subs, accounts = widget.limits(progress)
                self.assertEqual([s["name"] for s in subs], ["Claude"] if success else [])
                self.assertEqual(list(accounts), ["claude"] if success else [])
                self.assertEqual(len(previews), 1 if success else 2)
                if not success:
                    self.assertEqual(previews[-1], ([], []))

    def test_working_oauth_skips_terminal(self):
        def usage(provider, source=None):
            if provider == "claude":
                self.assertEqual(source, "oauth")
                return json.loads(self.PAYLOAD)[0]

        with mock.patch.object(widget, "codexbar", usage), mock.patch.object(widget, "github_month", return_value=None):
            subs, _ = widget.limits()
        self.assertEqual([s["name"] for s in subs], ["Claude"])


class Limits(unittest.TestCase):
    def test_reads_every_quota_and_saved_resets(self):
        def usage(provider, source=None):
            if (provider, source) == ("claude", "oauth"):
                return None
            w = {"usedPercent": 5, "resetsAt": "2027-01-16T00:00:00Z"}
            extra = [
                {"id": f"antigravity-quota-summary-{g}-weekly", "window": w}
                for g in ("gemini", "3p")
            ]
            credit = {"available": 2} if provider == "codex" else None
            return {
                "usage": {"primary": None, "secondary": w, "extraRateWindows": extra},
                "resetCredits": credit,
                "pace": {"secondary": {"etaSeconds": 40000}},
            }

        with mock.patch.object(widget, "codexbar", usage), mock.patch.object(widget, "github_month", return_value=None):
            subs, saved = widget.limits()
        self.assertEqual(
            [s["name"] for s in subs], ["Codex", "Claude", "Gemini · AG"]
        )
        self.assertNotIn("paceSeconds", subs[0])
        self.assertNotIn("paceSeconds", subs[2])
        self.assertEqual(saved, {"codex": {"count": 2, "until": None}})

    def test_polls_premium_in_parallel_without_an_announcement(self):
        started = threading.Barrier(4, timeout=3)
        primary = {"usedPercent": 0, "resetsAt": "2027-02-01T00:00:00Z"}

        def usage(provider, source=None):
            started.wait()
            return {"usage": {"primary": primary if provider == "copilot" else None}}

        with mock.patch.object(widget, "codexbar", usage):
            subs, accounts = widget.limits()
        self.assertEqual(subs, [])
        self.assertEqual(accounts["copilot"], widget.window(primary))
        data = widget.build({}, subs, accounts, {}, None, {}, NOW)
        self.assertEqual(data["copilot"]["used"], 0)
        self.assertEqual(widget.usage_file(data)["providers"], [])

    def test_missing_premium_is_not_zero(self):
        self.assertEqual(widget.window({"usedPercent": 100.1})["used"], 100)
        self.assertIsNone(widget.window({"usedPercent": float("inf")}))
        invalid = [None, {}, "bad", {"usedPercent": 0}]
        invalid.extend({"usedPercent": value, "resetsAt": "2027-02-01T00:00:00Z"}
                       for value in (None, False, "0", -1, float("nan")))
        for primary in invalid:
            with self.subTest(primary=primary), mock.patch.object(
                widget, "codexbar", return_value={"usage": {"primary": primary}}
            ), mock.patch.object(widget, "github_month", return_value=None):
                _, accounts = widget.limits()
                self.assertNotIn("copilot", accounts)

    def test_disabled_integrations_make_no_requests(self):
        with mock.patch.dict(widget.os.environ, {"LIMITS_GITHUB_FALLBACK": "0", "LIMITS_RESET_NEWS": "0"}), \
                mock.patch.object(widget, "codexbar", return_value=None), \
                mock.patch.object(widget, "github_month") as github, mock.patch.object(widget, "fetch") as fetch:
            self.assertEqual(widget.collect_sources(), ([], {}, {}, None, {}))
            github.assert_not_called()
            fetch.assert_not_called()

    @mock.patch.dict(widget.os.environ, {"LIMITS_GITHUB_FALLBACK": "1"})
    def test_chat_fallback_keeps_logins_and_quota_types_separate(self):
        def read(login, remaining, key="chat", size=200):
            payload = {"login": login, "quota_reset_date_utc": "2027-02-01T00:00:00Z",
                       "quota_snapshots": {
                           "premium_interactions": {"entitlement": 0, "unlimited": False, "percent_remaining": 0},
                           key: {"entitlement": size, "unlimited": False, "percent_remaining": remaining},
                       }}
            with mock.patch.object(widget, "codexbar", return_value=None), mock.patch.object(
                widget.subprocess, "run", return_value=mock.Mock(stdout=json.dumps(payload))
            ):
                return widget.copilot_month()

        before = read("account_a", 70)
        self.assertEqual(before["used"], 30)
        self.assertNotIn("account_a", json.dumps(before))
        for invalid in (None, -1, 200, False, "100"):
            self.assertIsNone(read("account_a", invalid))
        first = widget.build({}, [], {"copilot": before}, {"Copilot": {}}, None, {}, NOW)
        self.assertFalse(widget.usage_file(first)["providers"])
        def step(old, seconds, month):
            data = widget.build(old, [], {"copilot": month}, {}, None, {}, NOW + seconds)
            data["alerts"] = widget.account_drops(data, old)
            return data
        low = step(first, 180, read("account_a", 100))
        self.assertIn("Copilot Chat", step(low, 360, read("account_a", 99))["alerts"][0]["title"])
        for other in (read("account_b", 100), read("account_a", 100, "premium_interactions"),
                      read("account_a", 100, size=300)):
            self.assertFalse(step(first, 180, other).get("usageDrops"))
            self.assertFalse(step(low, 360, other)["alerts"])

    def test_copilot_source_failure_is_unknown(self):
        with mock.patch.object(widget, "codexbar", return_value=None), mock.patch.object(
            widget.subprocess, "run", side_effect=OSError
        ):
            self.assertIsNone(widget.copilot_month())

    def test_failed_copilot_read_does_not_prompt_or_retry(self):
        error = mock.Mock(returncode=1, stdout='[{"usage":{"primary":{"usedPercent":0}}}]')
        with mock.patch.object(widget.subprocess, "run", return_value=error) as run:
            self.assertIsNone(widget.codexbar("copilot"))
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], ["codexbar", "usage", "--provider", "copilot", "--json"])
        self.assertEqual(run.call_args.kwargs["stdin"], widget.subprocess.DEVNULL)

    def test_quotas_start_with_feeds_and_stream_before_slow_providers(self):
        caller = threading.get_ident()
        started = threading.Barrier(9, timeout=3)
        first = threading.Event()
        results = []
        window = {"usedPercent": 15, "resetsAt": "2027-01-18T00:00:00Z"}

        def fetch(url):
            started.wait()
            self.assertTrue(first.wait(timeout=3))
            return url

        def usage(provider, source=None):
            started.wait()
            if provider == "antigravity":
                extra = {"id": "antigravity-quota-summary-gemini-weekly", "window": window}
                return {"usage": {"extraRateWindows": [extra]}}
            self.assertTrue(first.wait(timeout=3))
            if provider == "copilot":
                return {"usage": {"primary": window}}
            return {"usage": {"secondary": window}, "resetCredits": {"available": 2}}

        def progress(subs, accounts, complete):
            self.assertEqual(threading.get_ident(), caller)
            results.append((subs, accounts))
            self.assertEqual(complete, len(results) == 4)
            first.set()

        with mock.patch.dict(widget.os.environ, {"LIMITS_RESET_NEWS": "1"}), \
                mock.patch.object(widget, "fetch", fetch), mock.patch.object(widget, "codexbar", usage):
            subs, accounts, statuses, catalog, feeds = widget.collect_sources(progress)
        self.assertEqual((statuses, catalog), (widget.STATUS, widget.CATALOG))
        self.assertEqual(feeds, {n: widget.PROFILE_URL.format(i) for n, (_, i, _) in widget.PROFILES.items()})
        self.assertEqual(len(results), 4)
        self.assertEqual(results[0], ([subs[-1]], {}))
        self.assertEqual(results[-1], (subs, accounts))
        self.assertEqual([s["name"] for s in subs], ["Codex", "Claude", "Gemini · AG"])
        self.assertEqual(list(accounts), ["codex", "claude", "copilot"])
        results[0][0][0]["week"]["used"] = 99
        self.assertEqual(subs[-1]["week"]["used"], 15)

    def test_progress_with_news_disabled_and_missing_providers(self):
        credit = {"usage": {"secondary": None}, "resetCredits": {"available": 2}}
        progress = mock.Mock()
        with mock.patch.dict(widget.os.environ, {"LIMITS_RESET_NEWS": "0", "LIMITS_GITHUB_FALLBACK": "0"}), \
                mock.patch.object(widget, "fetch") as fetch, mock.patch.object(
                    widget, "codexbar", lambda provider, *args: credit if provider == "codex" else None):
            result = widget.collect_sources(progress)
        fetch.assert_not_called()
        self.assertEqual(progress.call_args, mock.call([], {"codex": {"count": 2, "until": None}}, True))
        self.assertEqual(result[2:], ({}, None, {}))


class Build(unittest.TestCase):
    def test_claude_displays_both_estimates_at_last_successful_reading(self):
        sub = {"name": "Claude", "label": "Claude Pro", "week": week(5, 3.5),
               "short": {"used": 60, "reset": NOW + 100 * 60}}
        data = widget.build({}, [sub], {}, {}, None, {}, NOW)
        cached = widget.build(data, [], {}, {}, None, {}, NOW + 600)
        self.assertEqual(data["paceHistory"], cached["paceHistory"])
        self.assertEqual(cached["subs"][0]["ts"], NOW)
        for key in ["forecast", "shortForecast"]:
            self.assertEqual(data["subs"][0][key], cached["subs"][0][key])
            self.assertNotIn("estimates", cached["subs"][0][key])
        windows = widget.usage_file(cached)["providers"][0]["windows"]
        self.assertEqual([w["usedPercent"] for w in windows], [5, 60, 50.0])

    def test_aged_out_provider_does_not_return_from_old_cache(self):
        old = {"subs": [{"name": "Claude · AG"}]}
        self.assertEqual(widget.build(old, [], {}, {}, None, {}, NOW)["subs"], [])

    def test_scheduled_reset_preserves_regular_deadline_and_cached_forecast(self):
        scheduled = NOW + DAY / 2
        event = {"scheduled_for": widget.datetime.fromtimestamp(scheduled, widget.UTC).isoformat()}
        subs = [
            {"name": name, "label": label, "week": week(60, 5), "short": None}
            for name, label in (("Codex", "Codex"), ("Claude", "Claude Pro"))
        ]
        feeds = {"Codex": {"data": {"scheduled_reset": event}}}
        rows = [(NOW - 1800, 59.375, NOW + DAY * 5)]
        history = {"Codex": rows, "Claude Pro": rows}
        got = widget.build({}, subs, {}, feeds, None, history, NOW)
        self.assertIn("~25% left by ", got["subs"][0]["forecast"]["text"])
        self.assertEqual(got["subs"][1]["forecast"]["level"], "bad")
        usage = widget.usage_file(got)["providers"][0]["windows"][0]
        self.assertEqual(widget.epoch(usage["resetsAt"]), NOW + 5 * DAY)
        cached = widget.build(got, [], {}, {"Codex": None}, None, {}, NOW + 60)
        self.assertFalse(cached["subs"][0]["forecast"]["early"])
        self.assertEqual(cached["paceHistory"], got["paceHistory"])
        event["reset_type"] = "banked"
        self.assertEqual(widget.build({}, subs, {}, feeds, None, history, NOW)["subs"][0]["forecast"]["level"], "bad")

    def test_failure_keeps_last_reading(self):
        old_sub = {"name": "Codex", "label": "Codex", "week": week(5, 4), "short": None, "ts": 1}
        old = {"subs": [old_sub], "news": [{"id": "n", "name": "Codex"}]}
        got = widget.build(old, [], {}, {"Codex": None, "Gemini": {}}, None, {}, NOW)
        self.assertEqual(got["subs"][0]["ts"], 1)
        self.assertEqual([n["id"] for n in got["news"]], ["n"])
        self.assertIn("Cannot reach", got["warning"])


class EarlyReset(unittest.TestCase):
    def event(self, **kw):
        item = {"id": "future", "scheduled_for": "2027-01-15T09:00:00Z", "reset_type": "full"} | kw
        return {"data": {"scheduled_reset": item}}

    def sample(self, name, used=80):
        return {"name": name, "label": {"Gemini · AG": "Gemini", "Claude": "Claude Pro"}.get(name, name),
                "week": week(used, 4), "short": {"used": 19, "reset": NOW + 7200}}

    def test_all_weekly_providers_and_gemini_model_scope(self):
        for name, source in [("Codex", "Codex"), ("Claude", "Claude"), ("Gemini · AG", "Gemini")]:
            data = widget.build({}, [self.sample(name)], {}, {source: self.event()}, None, {}, NOW)
            weekly, short, pace = widget.usage_file(data)["providers"][0]["windows"]
            self.assertEqual(weekly["announcedResetAt"], "2027-01-15T09:00:00+00:00")
            self.assertEqual(widget.epoch(weekly["resetsAt"]), NOW + 4 * DAY)
            self.assertEqual(short["usedPercent"], 19)
            self.assertEqual((pace["usedPercent"], pace["paceGuard"]), (95, True))
            if source == "Gemini":
                self.assertEqual(weekly["modelIds"], ["gemini-*"])

    def test_no_boost_for_hint_gift_partial_cancelled_or_stale(self):
        for status in [{"data": {"active_watch": {"id": "hint"}}}, self.event(reset_type="banked"),
                       self.event(scope="limited"), self.event(status="cancelled"),
                       self.event(scheduled_for=None), self.event(scheduled_for="2027-01-14T01:00:00Z")]:
            data = widget.build({}, [self.sample("Codex")], {}, {"Codex": status}, None, {}, NOW)
            self.assertNotIn("earlyReset", data["subs"][0])
        old = widget.build({}, [self.sample("Codex")], {}, {"Codex": self.event()}, None, {}, NOW)
        for readings, status in [([], self.event()), ([self.sample("Codex")], None)]:
            data = widget.build(old, readings, {}, {"Codex":status}, None, {}, NOW+60)
            self.assertNotIn("earlyReset", data["subs"][0])

    def test_drop_retires_even_if_announcement_persists_and_new_event_can_follow(self):
        data = {}
        for i, used in enumerate([77, 0, 3]):
            data = widget.build(data, [self.sample("Codex", used)], {}, {"Codex":self.event()}, None, {}, NOW+i)
            self.assertEqual("earlyReset" in data["subs"][0], i == 0)
            self.assertEqual(bool(data["news"]), i == 0)
        data = widget.build(data, [self.sample("Codex", 4)], {}, {"Codex":self.event(id="new")}, None, {}, NOW+3)
        self.assertIn("earlyReset", data["subs"][0])

    def test_personal_rollover_before_global_announcement_keeps_it_pending(self):
        feeds = {"Codex":self.event()}
        first = self.sample("Codex")
        first["week"]["reset"] = NOW + 60
        old = widget.build({}, [first], {}, feeds, None, {}, NOW)
        self.assertNotIn("earlyReset", old["subs"][0])
        after = widget.build(old, [self.sample("Codex", 0)], {}, feeds, None, {}, NOW + 120)
        self.assertEqual(after["subs"][0]["earlyReset"], after["news"][0]["scheduled"])

    def test_copilot_recovers_drop_after_missed_poll_without_routing_stale_usage(self):
        feeds = {"Copilot":self.event()}
        old = widget.build({}, [], {"copilot":week(60, 10)}, feeds, None, {}, NOW)
        missing = widget.build(old, [], {}, feeds, None, {}, NOW + 60)
        self.assertEqual(missing["copilot"]["ts"], NOW)
        self.assertEqual(widget.usage_file(missing)["providers"], [])
        after = widget.build(missing, [], {"copilot":week(0, 10)}, feeds, None, {}, NOW + 120)
        self.assertFalse(after["news"])
        self.assertNotIn("announcedResetAt", widget.usage_file(after)["providers"][0]["windows"][0])

    def test_claude_forward_feed_and_verified_local_copilot(self):
        c = catalog(resetType="full", verification="curated", date="2027-01-15T09:00:00Z")
        data = widget.build({}, [self.sample("Claude")], {}, {}, c, {}, NOW)
        self.assertIn("earlyReset", data["subs"][0])
        self.assertEqual(list(widget.recent(c,NOW)), [])
        with tempfile.TemporaryDirectory() as d, mock.patch.object(widget, "DATA", Path(d)):
            entry = {"confirmed":True, "announced_at":"2027-01-14T12:00:00Z",
                     "scheduled_for":"2027-01-15T09:00:00Z"}
            (Path(d)/"confirmed-resets.json").write_text(json.dumps({"Copilot":entry}))
            feeds = widget.local_announcements(NOW)
            self.assertEqual(widget.local_announcements(NOW+DAY), {})
            self.assertEqual(widget.usage_file(widget.build({}, [], {}, feeds, None, {}, NOW))["providers"], [])
            data = widget.build({}, [], {"copilot":week(55, 10)}, feeds, None, {}, NOW)
            row = widget.usage_file(data)["providers"][0]
            self.assertEqual(row["providerInstanceId"], "acpRegistry_github_copilot")
            self.assertEqual(row["windows"][0]["kind"], "monthly")
            self.assertIn("announcedResetAt", row["windows"][0])


class ZenStatus(unittest.TestCase):
    def test_only_warn_when_installed_and_failed_or_stale(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            self.assertIsNone(widget.zen_warning(NOW, path))
            (path / "policy.yaml").symlink_to(path / "zen-policy.yaml")
            self.assertTrue(widget.zen_warning(NOW, path))
            status = path / "zen-status.json"
            status.write_text(json.dumps({"checked": NOW * 1000}))
            self.assertIsNone(widget.zen_warning(NOW, path))
            self.assertTrue(widget.zen_warning(NOW + 10801, path))
            status.write_text(json.dumps({"checked": NOW * 1000, "error": "down"}))
            self.assertTrue(widget.zen_warning(NOW, path))


class UsageFile(unittest.TestCase):
    def test_only_gemini_is_exported_from_antigravity(self):
        def sub(name, used, short=None):
            return {"name": name, "week": week(used, 1), "short": short, "ts": NOW}

        idle = {"used": 0.0, "reset": None}
        subs = [sub("Codex", 17), sub("Gemini · AG", 4, idle), sub("Claude · AG", 51)]
        got = widget.usage_file({"updated": NOW, "subs": subs})
        codex, agy = got["providers"]
        self.assertEqual(codex["providerInstanceId"], "codex")
        self.assertNotIn("modelIds", codex["windows"][0])
        self.assertEqual(
            [(w["kind"], w["usedPercent"], w["modelIds"][0]) for w in agy["windows"]],
            [("weekly", 4, "gemini-*"), ("session", 0.0, "gemini-*"), ("other", 50.0, "gemini-*")],
        )
        self.assertNotIn("resetsAt", agy["windows"][1])
        self.assertEqual(got["updatedAt"], codex["observedAt"])

    def test_weekly_pace_applies_to_codex_gemini_and_claude(self):
        day = widget.DAY
        reset = NOW + 5 * day  # Two days in: an even week would have used 28.6%, allowed = 43.6%.
        self.assertEqual(widget.pace({"used": 43, "reset": reset}, NOW), {"kind": "other", "usedPercent": 50.0})
        ahead = widget.pace({"used": 50, "reset": reset}, NOW)
        self.assertEqual(ahead["usedPercent"], 95.0)
        until = widget.epoch(ahead["resetsAt"])
        self.assertAlmostEqual(until, reset - 7 * day + 0.35 * 7 * day, delta=1)
        self.assertGreater(until, NOW)
        self.assertIsNone(widget.pace({"used": 50, "reset": None}, NOW))
        self.assertEqual(widget.pace({"used": 15, "reset": NOW + 7 * day}, NOW)["usedPercent"], 50.0)

        # Gemini ahead of weekly pace gets a model-scoped other=95% window even when session is low.
        subs = [
            {"name": "Gemini · AG", "week": {"used": 67.0, "reset": reset}, "short": {"used": 48.0, "reset": NOW + 3600}, "ts": NOW},
            {"name": "Claude", "week": {"used": 25.0, "reset": reset}, "short": {"used": 64.0, "reset": NOW + 3600}, "ts": NOW},
        ]
        got = widget.usage_file({"updated": NOW, "subs": subs})
        by_id = {p["providerInstanceId"]: p["windows"] for p in got["providers"]}
        gemini_other = [w for w in by_id["antigravity"] if w["kind"] == "other"][0]
        self.assertEqual(gemini_other["usedPercent"], 95.0)
        self.assertEqual(gemini_other["modelIds"], ["gemini-*"])
        self.assertIn("resetsAt", gemini_other)
        claude_other = [w for w in by_id["claudeAgent"] if w["kind"] == "other"][0]
        self.assertEqual(claude_other["usedPercent"], 50.0)
        self.assertNotIn("modelIds", claude_other)


class AccountDrops(unittest.TestCase):
    def read(self, old, offset, used, deadline=NOW + 4 * DAY, names=("Gemini · AG",), feeds=None):
        subs, accounts = [], {}
        for name in names:
            if used is None:
                continue
            limit = {"used": used, "reset": deadline}
            if name == "Copilot":
                accounts["copilot"] = limit
            else:
                subs.append({"name": name, "label": name, "week": limit, "short": None})
        data = widget.build(old, subs, accounts, feeds or {}, None, {}, NOW + offset)
        data["alerts"] = widget.account_drops(data, old)
        return data

    def test_account_drop_without_any_public_signal(self):
        start = self.read({}, 0, 74.49)
        low = self.read(start, 180, 0)
        self.assertFalse(low["alerts"])
        self.assertFalse(self.read(low, 360, 74)["alerts"])
        self.assertFalse(self.read(start, 180, 0, NOW + 11 * DAY).get("usageDrops"))
        self.assertFalse(self.read(start, 180, 73).get("usageDrops"))
        confirmed = self.read(low, 360, 1)
        self.assertFalse(confirmed["news"])
        self.assertIn("74.5%", confirmed["alerts"][0]["text"])
        self.assertEqual(self.read(confirmed, 540, 2)["alerts"], confirmed["alerts"])
        self.assertNotIn("announcedResetAt", widget.usage_file(confirmed)["providers"][0]["windows"][0])
        self.assertFalse(self.read(confirmed, 7500, 3)["alerts"])

    def test_codex_sliding_week_with_clock_skew_then_stable(self):
        names = ("Codex",)
        start = self.read({}, 0, 35, NOW + 6 * DAY - 20, names)
        low = self.read(start, 180, 0, NOW + 180 + WEEK + 5, names)
        self.assertFalse(low["alerts"])
        for offset, used in ((360, 0), (1500, 0), (1500, 2)):
            with self.subTest(offset=offset, used=used):
                reset = NOW + offset + WEEK + 3
                confirmed = self.read(low, offset, used, reset, names)
                row, = confirmed["alerts"]
                self.assertIn("35.0% → 0.0%", row["text"])
                self.assertNotIn("deadline unchanged", row["text"])
                self.assertEqual(self.read(confirmed, offset + 180, 3, reset, names)["alerts"], [row])

    def test_simultaneous_drops_stay_separate_and_notify_once(self):
        names = ("Codex", "Claude", "Gemini · AG", "Copilot")
        start = self.read({}, 0, 55, names=names)
        low = self.read(start, 180, 2, names=names)
        duplicate = self.read(low, 180, 2, names=names)
        missed = self.read(duplicate, 360, None, names=names)
        self.assertFalse(duplicate["alerts"] or missed["alerts"])
        confirmed = self.read(missed, 540, 5, names=names)
        self.assertFalse(confirmed["news"])
        self.assertEqual(len({r["id"] for r in confirmed["alerts"]}), 4)
        self.assertIn("Copilot Premium: monthly", confirmed["alerts"][-1]["title"])
        self.assertFalse(any("scheduled" in row for row in confirmed["alerts"]))
        self.assertNotIn("announcedResetAt", json.dumps(widget.usage_file(confirmed)))
        with tempfile.TemporaryDirectory() as d, mock.patch.object(widget, "SEEN", Path(d)/"seen"), \
                mock.patch.object(widget, "deliver", return_value=True) as deliver:
            widget.notify([])
            widget.notify(confirmed["alerts"])
            widget.notify(self.read(confirmed, 720, None, names=names)["alerts"])
            self.assertEqual(deliver.call_count, 4)

    def test_restarts_must_precede_original_deadline_on_both_polls(self):
        for name, period in (("Claude", WEEK), ("Gemini · AG", WEEK), ("Copilot", 30 * DAY)):
            with self.subTest(name=name):
                start = self.read({}, 0, 80, NOW + 360, (name,))
                for offset in (180, 360, 540):
                    low = self.read(start, offset, 0, NOW + offset + period, (name,))
                    self.assertFalse(self.read(low, offset + 180, 1, NOW + offset + period, (name,))["alerts"])
                early = self.read(start, 120, 0, NOW + 120 + period, (name,))
                self.assertFalse(self.read(early, 240, 1, NOW + 120 + period, (name,))["alerts"])
                start = self.read({}, 0, 80, NOW + 3600, (name,))
                early = self.read(start, 120, 0, NOW + 120 + period, (name,))
                fast = self.read(early, 121, 1, NOW + 120 + period, (name,))
                self.assertFalse(fast["alerts"])
                self.assertTrue(self.read(fast, 240, 1, NOW + 120 + period, (name,))["alerts"])

    def test_reject_stale_noise_and_unrelated_deadlines(self):
        start = self.read({}, 0, 20)
        for offset, used, reset in ((0, 0, NOW + DAY * 4), (6 * 3600 + 1, 0, NOW + DAY * 4),
                                    (180, 6, NOW + DAY * 4), (180, 0, None), (180, 0, NOW + 3 * DAY),
                                    (180, 0, NOW + 5 * DAY), (180, 0, NOW + WEEK + 3600)):
            self.assertFalse(self.read(start, offset, used, reset).get("usageDrops"))
        low = self.read(start, 180, 5)
        for offset, used, reset in ((180 + widget.POST_TTL, 5, NOW + DAY * 4), (360, 11, NOW + DAY * 4),
                                    (360, 1, None), (360, 1, NOW + 5 * DAY)):
            self.assertFalse(self.read(low, offset, used, reset)["alerts"])
        self.assertTrue(self.read(low, 360, 10, NOW + DAY * 4 + 30)["alerts"])

    def test_legacy_gemini_pending_and_confirmed_keep_original_id(self):
        low = self.read({}, 180, 0)
        low["geminiDrop"] = {"at": NOW + 180, "from": 51, "to": 0,
                             "reset": NOW + 4 * DAY, "confirmed": False}
        for confirmed in (False, True):
            low["geminiDrop"]["confirmed"] = confirmed
            data = self.read(low, 360, 1)
            self.assertEqual(data["alerts"][0]["id"], f"gemini-drop-{NOW + 180}")
            self.assertNotIn("geminiDrop", data)

    def test_real_future_announcement_survives_account_signal(self):
        start = self.read({}, 0, 35, names=("Codex",))
        low = self.read(start, 180, 0, names=("Codex",))
        feeds = {"Codex": {"data": {"scheduled_reset": {"scheduled_for": "2027-01-15T09:00:00Z"}}}}
        data = self.read(low, 360, 1, names=("Codex",), feeds=feeds)
        self.assertEqual(len(data["news"]), 1)
        self.assertEqual(len(data["alerts"]), 1)
        self.assertEqual(data["subs"][0]["earlyReset"], data["news"][0]["scheduled"])

    def test_rollout_stays_until_confirmation_even_if_already_in_history(self):
        for name, author, handle in (("Codex", "Tibo", "thsottiaux"), ("Gemini · AG", "Mohan", "_mohansolo")):
            with self.subTest(name=name):
                provider = name.split(" · ")[0]
                post = dict(Tibo.post, id="123", created_timestamp=NOW+60, text="Resetting Gemini and Codex limits",
                            author={"id": widget.PROFILES[author][1], "screen_name": handle})
                feed = {"code": 200, "results": [post]}
                url = widget.profile_posts(feed, NOW+120, author)[0]["url"]
                status = {"data": {"latest_reset": {"kind": "reset", "announced": True,
                          "announced_at": widget.datetime.fromtimestamp(NOW+60, widget.UTC).isoformat(),
                          "source": {"url": url, "type": "x_post"}, "text": "Rollout started"}}}
                history = [{"name": provider, "url": url, "id": "123"}]
                start = self.read({}, 0, 99, names=(name,))
                high = self.read(start, 120, 99, names=(name,))
                widget.add_profile(high, start, None, author, history, status)
                self.assertEqual([r["level"] for r in high["news"]], ["hint"])
                low = self.read(high, 180, 0, names=(name,))
                widget.add_profile(low, high, feed, author, history)
                self.assertEqual(low["news"], high["news"])
                confirmed = self.read(low, 360, 0, names=(name,))
                widget.add_profile(confirmed, low, None, author, history, status)
                self.assertFalse(confirmed["news"])
                self.assertEqual(len(confirmed["alerts"]), 1)
                self.assertTrue(confirmed["usageDrops"][name]["confirmed"])
                again = self.read(confirmed, 540, 1, names=(name,))
                widget.add_profile(again, confirmed, feed, author, history, status)
                self.assertFalse(again["news"])
                self.assertEqual(again["alerts"], confirmed["alerts"])


class GeminiReset(unittest.TestCase):
    def test_mohan_and_latest_reset_without_schedule(self):
        post = dict(Tibo.post, id="100002", text="Resetting Gemini quota again",
                    author={"id": widget.PROFILES["Mohan"][1], "screen_name": "_mohansolo"})
        feed = {"code": 200, "results": [post, Tibo.post, dict(post, id="42", text="reset a password")]}
        old = {"updated": NOW-180}
        data = widget.build(old, [], {}, {}, None, {}, NOW)
        widget.add_profile(data, old, feed, "Mohan")
        row, = data["news"]
        self.assertEqual(row["url"], "https://x.com/_mohansolo/status/" + post["id"])
        status = {"data": {"latest_reset": {"kind": "reset", "announced": True,
                  "announced_at": widget.datetime.fromtimestamp(NOW-60, widget.UTC).isoformat(),
                  "source": {"url": row["url"], "type": "x_post"}, "text": post["text"]}}}
        more = widget.build(data, [], {}, {}, None, {}, NOW+60)
        widget.add_profile(more, data, None, "Mohan", status=status)
        self.assertEqual([r["id"] for r in more["news"]], [row["id"]])
        self.assertIn("reset reported", more["news"][0]["title"])
        codex_status = {"data": {"latest_reset": {"reset_type": "regular",
                        "announced_at": widget.datetime.fromtimestamp(NOW-60, widget.UTC).isoformat(),
                        "source": {"url": row["url"].replace("_mohansolo", "thsottiaux").replace(post["id"], "100003"), "type": "x_post"},
                        "text": "OK. We're going, will be propagated by 6pm PST."}}}
        codex = widget.build(old, [], {}, {}, None, {}, NOW)
        widget.add_profile(codex, old, None, "Tibo", status=codex_status)
        self.assertEqual([r["id"] for r in codex["news"]], ["tibo-100003"])
        self.assertEqual(codex["news"][0]["title"], "Codex: quota reset reported")


if __name__ == "__main__":
    unittest.main()
