"""Offline localization tests. No preferences or tracker requests."""

import json
import subprocess
import unittest
from datetime import datetime
from unittest.mock import patch

import localization as loc
import reset_predictions
import widget


class Localization(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(loc, "language", "en"))
        self.enterContext(patch.object(loc, "translations", {}))

    def test_one_snapshot_keeps_readings_and_localizes_cached_messages(self):
        quote = "100% %1$@"
        news = widget.announced("Codex", {"data": {"scheduled_reset": {
            "id": "1", "scheduled_for": "2026-01-03T10:00:00Z", "text": quote,
        }}})
        sub = {"name": "Codex", "label": "Codex", "week": {"used": 100, "reset": 1000}, "short": None}
        data = widget.build({}, [sub], {}, {"Gemini": None}, None, {}, 123)
        data["news"] = news
        usage = widget.usage_file(data)
        snap = json.loads(json.dumps(loc.snapshot(data)))
        self.assertNotIn("messages", data["subs"][0]["forecast"])
        self.assertEqual(widget.usage_file(snap), usage)
        self.assertEqual(snap["paceHistory"], data["paceHistory"])
        self.assertEqual(snap["subs"][0]["forecast"]["text"], "Quota exhausted")
        loc.language = "xx"
        loc.translations = {"collector_exhausted": "EMPTY", "collector_estimated": "[%1$@]",
                            "collector_history": "HISTORY", "collector_tracker": "TRACKER"}
        self.assertEqual(loc.restore(snap["subs"][0]["forecast"]["messages"]["text"]), "EMPTY")
        self.assertEqual(loc.restore(snap["messages"]["warning"]), "Cannot reach reset feeds: Gemini, HISTORY")
        cached, = widget.cached_news(snap)
        self.assertEqual(cached["text"], "[" + quote + "]")
        self.assertIn("TRACKER", cached["title"])
        self.assertEqual(cached["scheduled"], news[0]["scheduled"])
        self.assertEqual(cached["id"], news[0]["id"])
        self.assertEqual(loc.snapshot({"news": [cached]})["news"][0]["messages"], snap["news"][0]["messages"])

    def test_detailed_prediction_survives_language_change_after_reload(self):
        reason = loc.joined([loc.tr("collector_watch"), loc.tr("collector_interval_reason", 7, 9)])
        record = {"name": "Claude", "from": 1, "until": 20, "reason": reason, "reasonLanguage": "en",
                  "reasonLookup": reason.lookup, "outcome": "pending", "evidence": ["watch/1", "interval/2"]}
        state = json.loads(json.dumps({"since": 0, "observed": [], "forecasts": [record]}))
        loc.language = "xx"
        loc.translations = {"collector_interval_reason": "%2$@ total, %1$@ matches"}
        result = reset_predictions.summary(state)
        self.assertEqual(result["forecasts"][0]["reason"], "Tracker alert · 9 total, 7 matches")
        self.assertEqual(state["forecasts"][0]["reason"], reason)
        self.assertIn("reason", loc.snapshot({"predictions": result})["predictions"]["forecasts"][0]["messages"])

    def test_select_catalog_and_fallback_by_key(self):
        with patch.object(subprocess, "check_output", side_effect=[
            "xx-Test\n", b'{"collector_month_jan":"JAN!", "collector_date":"%2$@ %1$@ %3$@"}',
        ]) as run:
            loc.configure()
            self.assertEqual(run.call_args_list[0].args[0],
                             ["/usr/bin/defaults", "read", "local.agent-usage.panel", "resolvedLanguage"])
            self.assertTrue(run.call_args.args[0][-1].endswith("/xx-Test.lproj/Localizable.strings"))
        self.assertEqual(widget.day(datetime(2026, 1, 3, 10, 5).timestamp()), "3 JAN! 10:05")
        self.assertEqual(widget.day(datetime(2026, 2, 3, 10, 5).timestamp()), "3 Feb 10:05")
        report = widget.build({}, [], {}, {}, None, {}, 123)
        self.assertEqual(report["uiLanguage"], "xx-Test")
        self.assertEqual(report["warning"], "Cannot reach reset feeds: reset history")

    def test_missing_or_invalid_preference(self):
        for result in ("../../outside", "xx/other", "en", subprocess.CalledProcessError(1, "defaults")):
            with self.subTest(result=result), patch.object(subprocess, "check_output", side_effect=[result]) as run:
                loc.configure()
                self.assertEqual(run.call_count, 1)
                self.assertEqual(loc.language, "en")
        with patch.object(subprocess, "check_output", side_effect=["xx", OSError()]):
            loc.configure()
            self.assertEqual(loc.language, "en")

    def test_placeholder_order_percent_and_untrusted_arguments(self):
        loc.translations["collector_drop"] = "%2$@%% / %1$@%%"
        self.assertEqual(loc.tr("collector_drop", "80", "10"), "10% / 80%")
        self.assertEqual(loc.tr("collector_estimated", "100% %1$@ %%"), "Time estimated by tracker. 100% %1$@ %%")
        for broken in ("%1$@", "%1$@ %3$@", "%1$@ %2$@ %s"):
            loc.translations["collector_drop"] = broken
            self.assertEqual(loc.tr("collector_drop", "80", "10"), "80% → 10% · An early reset is likely.")

    def test_cached_post_and_predictions_survive_switch(self):
        quote = "Maybe 20% %1$@"
        news = widget.announced("Codex", {"data": {"scheduled_reset": {
            "id": "1", "scheduled_for": "2026-01-03T10:00:00Z", "text": quote,
        }}})
        loc.language = "xx"
        loc.translations = {"collector_estimated": "[%1$@]", "collector_watch": "WATCH!"}
        row, = widget.cached_news({"uiLanguage": "en", "news": news})
        self.assertEqual(row["text"], f"[{quote}]")
        self.assertEqual(row["scheduled"], news[0]["scheduled"])
        news[0].pop("quote")
        self.assertEqual(list(widget.cached_news({"uiLanguage": "en", "news": news})), [row])
        state = {"since": 10, "observed": [], "forecasts": [], "blocked": {}}
        data = {"updated": 20, "news": [{"name": "Codex", "id": "watch-1"}],
                "subs": [{"name": "Codex", "ts": 20, "week": {"used": 45, "reset": 100000}}]}
        reset_predictions.advance(state, data, {}, {"Codex"})
        record, = state["forecasts"]
        self.assertEqual((record["reasonLanguage"], record["reason"]), ("xx", "WATCH!"))
        loc.language, loc.translations = "en", {}
        self.assertEqual(reset_predictions.summary(state)["forecasts"][0]["reason"], "Tracker alert")
        self.assertEqual(record["reason"], "WATCH!")
