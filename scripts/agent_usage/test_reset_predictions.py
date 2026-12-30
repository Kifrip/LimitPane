"""Forward-only reset verification against synthetic quota observations."""

import tempfile
import unittest
from pathlib import Path

import reset_predictions as predict
from reset_predictions import HOUR, DAY
import widget

NOW = 1800000000


def event(ts, **kwargs):
    return {"ts": ts, "resetType": "regular", "verification": "curated"} | kwargs


def watch(key="1"):
    return {"name": "Codex", "id": f"watch-{key}", "text": "Possible reset", "level": "hint"}


class Predictions(unittest.TestCase):
    def test_prior_signal_labels_are_rebuilt_without_changing_the_journal(self):
        previous = {"name": "Codex", "from": NOW, "until": NOW + DAY, "outcome": "pending",
                    "evidence": ["hint/1", "interval/2"], "reason": "old label"}
        report = predict.summary({"since": NOW, "observed": [], "forecasts": [previous]})
        self.assertEqual(report["forecasts"][0]["reason"], "Hint on X · Reset intervals")
        self.assertEqual(previous["reason"], "old label")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "predictions.json"

    def step(self, elapsed, news=(), history=(), drop=None, fresh=True, live=True, used=38, deadline=NOW+6*DAY):
        now = NOW + elapsed
        data = {"updated": now, "news": list(news),
                "subs": [{"name": "Codex", "ts": now if fresh else NOW,
                          "week": {"used": used, "reset": deadline}, "short": None}]}
        if drop:
            data["usageDrops"] = {"Codex": drop}
        routing = widget.usage_file(data)
        predict.update(data, {"Codex": history}, {"Codex"} if live else set(), self.path)
        self.assertEqual(widget.usage_file(data), routing)
        self.assertEqual(data["news"], list(news))
        return data["predictions"]

    def test_future_catalog_gifts_conditional_partial_duplicate_not_evidence(self):
        entries = [event(NOW+1), event(NOW-1, resetType="banked"),
                   event(NOW-3, scope="some"), event(NOW-4, resetCoverage="fable"),
                   event(NOW-5, conditions=["eligible"]), event(NOW-7, verification="provisional"),
                   event(NOW-10), event(NOW-1000)]
        self.assertEqual(predict.times(entries, [{"name":"Codex","at":NOW-5}], "Codex", NOW), [NOW-1000])
        self.assertEqual(self.step(0, history=entries)["forecasts"], [])

    def test_starting_point_not_retroactive_and_drop_counted_only_once(self):
        self.step(0, drop={"at": NOW-180, "confirmed": True})
        earlier = self.step(180, drop={"at": NOW-180, "confirmed": True})
        self.assertEqual(earlier["stats"][0]["unpredicted"], 0)
        for t in (360, 540):
            result = self.step(t, drop={"at": NOW+180, "confirmed": True})
            self.assertEqual(result["stats"][0]["unpredicted"], 1)
            self.assertFalse(result["forecasts"])

    def test_scheduled_news_counts_once_with_lead_to_first_confirmed_low(self):
        scheduled = {
            "name": "Codex",
            "id": "scheduled-1",
            "announcedAt": NOW-3600,
            "scheduled": NOW+3600,
        }
        self.step(0, [scheduled])

        drop = {"at": NOW+3300, "confirmed": True}
        self.step(3300, drop=drop | {"confirmed": False})
        report = self.step(3450, drop=drop)
        stats = report["stats"][0]
        self.assertEqual(stats["observed"], 1)
        self.assertEqual(stats["announced"], 1)
        self.assertEqual(stats["leadSeconds"], 6900)

        for elapsed in (3600, 3900):
            repeated = self.step(elapsed, drop=drop)
            stats = repeated["stats"][0]
            self.assertEqual(stats["observed"], 1)
            self.assertEqual(stats["announced"], 1)
            self.assertEqual(stats["leadSeconds"], 6900)

    def test_watch_hint_alone_do_not_add_lead(self):
        hint = {
            "name": "Tibo",
            "id": "tibo-hint",
            "posted": NOW,
            "text": "thinking about resetting",
        }
        for news in ([watch()], [hint]):
            report = self.step(0, news)
            stats = report["stats"][0]
            self.assertEqual(stats["observed"], 0)
            self.assertEqual(stats["announced"], 0)
            self.assertEqual(stats["leadSeconds"], 0)

    def test_expired_unrelated_announcement_does_not_add_lead(self):
        expired = {
            "name": "Codex",
            "id": "scheduled-expired",
            "announcedAt": NOW-3600,
            "scheduled": NOW+3600,
        }
        self.step(0, [expired])
        report = self.step(25201, drop={"at": NOW+25201, "confirmed": True})
        stats = report["stats"][0]
        self.assertEqual(stats["observed"], 1)
        self.assertEqual(stats["announced"], 0)
        self.assertEqual(stats["leadSeconds"], 0)

    def test_unconfirmed_dip_does_not_add_lead(self):
        scheduled = {
            "name": "Codex",
            "id": "scheduled-unconfirmed",
            "announcedAt": NOW-3600,
            "scheduled": NOW+3600,
        }
        report = self.step(3300, [scheduled], drop={"at": NOW+3300, "confirmed": False})
        stats = report["stats"][0]
        self.assertEqual(stats["observed"], 0)
        self.assertEqual(stats["announced"], 0)
        self.assertEqual(stats["leadSeconds"], 0)

    def test_legacy_observations_and_missing_dates_do_not_dilute_lead(self):
        state = {"observed": [{"name": "Codex", "at": NOW}], "forecasts": [], "since": NOW-1}
        stats = predict.summary(state)["stats"][0]
        self.assertEqual((stats["observed"], stats["untracked"]), (1, 1))
        self.step(0, [{"name":"Codex", "id":"scheduled-10", "scheduled":NOW+600}])
        first = self.step(810, drop={"at": NOW+630, "confirmed":True})["stats"][0]
        self.assertEqual((first["announced"], first["timed"]), (1, 0))
        self.step(900, [{"name":"Codex", "id":"scheduled-11", "scheduled":NOW+DAY, "announcedAt":NOW+800}])
        second = self.step(DAY+60, drop={"at":NOW+DAY, "confirmed":True})["stats"][0]
        self.assertEqual((second["observed"], second["announced"], second["timed"]), (2, 2, 1))
        self.assertEqual(second["leadSeconds"], DAY - 800)

    def test_late_notice_and_other_service_do_not_match_prior_drop(self):
        row = {"name":"Codex", "id":"scheduled-12", "scheduled":NOW+1200, "announcedAt":NOW-60}
        self.step(0, [row | {"name": "Gemini"}])
        self.step(180, [row], drop={"at":NOW+180, "confirmed":False})
        report = self.step(360, drop={"at":NOW+180,"confirmed":True})
        self.assertEqual(report["stats"][0]["announced"], 0)
        self.assertEqual(report["stats"][2]["observed"], 0)

    def test_estimated_deadline_can_be_later_than_rollout(self):
        self.step(0, [{"name":"Codex", "id":"scheduled-early", "scheduled":NOW+8*HOUR,
                       "announcedAt":NOW-DAY}])
        row = self.step(HOUR+120, drop={"at":NOW+HOUR, "confirmed":True})["stats"][0]
        self.assertEqual((row["announced"], row["leadSeconds"]), (1, DAY+HOUR))
        self.step(2*HOUR, [{"name":"Codex", "id":"scheduled-next", "scheduled":NOW+2*DAY}])
        row = self.step(DAY, drop={"at":NOW+DAY-60, "confirmed":True})["stats"][0]
        self.assertEqual((row["observed"], row["announced"]), (2, 1))

    def test_overlapping_windows_match_nearest_notice_only_once(self):
        earlier = {"name":"Codex", "id":"scheduled-1", "scheduled":NOW+HOUR, "announcedAt":NOW-60}
        later = earlier | {"id":"scheduled-2", "scheduled":NOW+5*HOUR, "announcedAt":NOW}
        self.step(0, [earlier])
        self.step(60, [later])
        self.step(HOUR+60, drop={"at":NOW+HOUR, "confirmed":True})
        self.step(5*HOUR+60, drop={"at":NOW+5*HOUR, "confirmed":True})
        third = self.step(8*HOUR, drop={"at":NOW+8*HOUR-60, "confirmed":True})["stats"][0]
        self.assertEqual((third["observed"], third["announced"], third["leadSeconds"]), (3, 2, 6*HOUR+60))

    def test_announcement_blocks_prediction_but_is_never_an_outcome(self):
        scheduled = {"name":"Codex", "id":"scheduled-123", "scheduled": NOW+7200}
        self.assertFalse(self.step(0, [scheduled, watch()])["forecasts"])
        self.assertFalse(self.step(600, [watch()])["forecasts"])
        issued = self.step(10800, [watch()])["forecasts"][0]
        self.assertEqual(issued["from"], NOW+10800)
        report = self.step(11000, [scheduled | {"scheduled": NOW+24000}])
        self.assertEqual(report["forecasts"][0], issued)
        self.assertEqual(report["stats"][0]["hits"], 0)

    def test_tentative_not_past_or_committed_or_stale(self):
        post = {"id":"tibo-21","name":"Tibo","posted":NOW, "text":"How about I reset again?"}
        for text in ("Already done", "Maybe I will reset tomorrow", "We will reset again", "I just reset"):
            self.assertFalse(list(predict.signals([], [post | {"text":text}], NOW)))
        self.assertFalse(list(predict.signals([], [post], NOW+DAY)))
        self.assertEqual(list(predict.signals([], [post], NOW))[0][0], "hint")

    def test_in_progress_post_blocks_even_a_separate_signal(self):
        notice = {"name":"Tibo","id":"tibo-1","text":"Resetting Codex now", "posted":NOW}
        past = [event(NOW - 18*HOUR), event(NOW - 42*HOUR)]
        self.assertFalse(self.step(0, [notice, watch()], past)["forecasts"])
        self.assertFalse(self.step(600, [watch()], past)["forecasts"])

    def test_delayed_announcement_earlier_than_prediction_gets_no_credit(self):
        self.step(0, [watch()])
        news = {"name":"Codex", "id":"scheduled-12", "announcedAt": NOW-30, "scheduled": NOW+HOUR}
        report = self.step(180, [news], drop={"at":NOW+120,"confirmed":True})
        self.assertEqual(report["forecasts"][0]["outcome"], "unknown")

    def test_same_reset_reported_earlier_by_catalog_is_not_new_evidence(self):
        used = {f"interval/{NOW}"}
        self.assertTrue(predict.repeated("interval", str(NOW-1800), used))
        self.assertFalse(predict.repeated("interval", str(NOW+DAY), used))

    def test_transient_dip_does_not_create_a_monitoring_gap(self):
        self.step(0, [watch()])
        self.step(HOUR, drop={"at":NOW+HOUR, "confirmed":False})
        for h in range(2, 25):
            report = self.step(h*HOUR)
        self.assertEqual(report["stats"][0]["misses"], 1)

    def test_combines_signals_without_extending_or_repeating(self):
        history = [event(NOW-18*HOUR-k*DAY) for k in range(10)]
        report = self.step(0, [watch()], history)
        self.assertEqual(len(report["forecasts"]), 1)
        initial = report["forecasts"][0]
        self.assertEqual(initial["until"], NOW+DAY)
        self.assertIn("9 of 9", initial["reason"])
        self.assertEqual(self.step(HOUR, [watch()], history)["forecasts"][0], initial)
        for h in range(2, 26):
            report = self.step(h*HOUR, [watch()], history)
        self.assertEqual(len(report["forecasts"]), 1)
        self.assertEqual(report["stats"][0]["misses"], 1)
        self.assertEqual(sum(r["misses"] for r in report["signals"]), 3)

    def test_confirm_after_expiry_counts_only_if_first_low_was_in_window(self):
        self.step(0, [watch()])
        first = {"at": NOW+DAY-60, "confirmed": False}
        self.step(DAY-60, drop=first)
        waiting = self.step(DAY+60, drop=first)
        self.assertEqual(waiting["forecasts"][0]["outcome"], "pending")
        for t in (DAY+180, DAY+360):
            report = self.step(t, drop=first | {"confirmed": True})
            self.assertEqual(report["stats"][0]["hits"], 1)
            self.assertEqual(report["stats"][0]["unpredicted"], 0)
            self.assertEqual(report["forecasts"][0]["outcome"], "hit")

    def test_no_false_success_after_expiry_or_missed_readings(self):
        self.step(0, [watch()])
        report = self.step(DAY+180, drop={"at": NOW+DAY+60, "confirmed": True})
        self.assertEqual(report["stats"][0]["hits"], 0)
        self.assertEqual(report["stats"][0]["unknown"], 1)
        self.assertEqual(report["stats"][0]["unpredicted"], 1)

    def test_insufficient_evidence_is_not_a_miss(self):
        self.step(0, [watch()], used=4)
        for h in range(1, 25):
            report = self.step(h*HOUR, used=5)
        self.assertEqual(report["stats"][0]["unknown"], 1)
        self.assertEqual(report["stats"][0]["misses"], 0)

    def test_no_forecast_with_stale_inputs_or_regular_reset_inside_window(self):
        self.assertFalse(self.step(0, [watch()], live=False)["forecasts"])
        self.assertFalse(self.step(60, [watch()], fresh=False)["forecasts"])
        self.assertFalse(self.step(120, [watch()], deadline=NOW+DAY)["forecasts"])

    def test_never_overwrite_an_unreadable_log(self):
        self.path.write_text("invalid")
        data = {"updated":NOW}
        predict.update(data, {}, set(), self.path)
        self.assertIn("prediction log", data["warning"])
        self.assertEqual(self.path.read_text(), "invalid")
