import datetime as dt
import json
import os
import tempfile
import unittest

from v2_data import squeeze_breakout

from stockcore.v2 import calendar as CAL
from stockcore.v2 import cli as V2CLI
from stockcore.v2 import db as V2DB
from stockcore.v2 import jobs as J
from stockcore.v2 import monitor as M
from stockcore.v2 import notify as N
from stockcore.v2 import strategies as S
from stockcore.v2.params import load_params
from stockcore.v2.watchlist import load_watchlist

P = load_params("/nonexistent/none.json")
CAL26 = CAL.TradingCalendar(["2026-12-25"], [2026])
MON = "2026-12-21"      # 星期一
T = lambda hm, d=MON: dt.datetime.strptime("%s %s" % (d, hm), "%Y-%m-%d %H:%M")  # noqa: E731


def weekdays_back(end_excl, n):
    out, d = [], dt.date.fromisoformat(end_excl)
    while len(out) < n:
        d -= dt.timedelta(days=1)
        if d.weekday() < 5:
            out.append(d.isoformat())
    return list(reversed(out))


def base_bars(today=MON):
    b = squeeze_breakout()[:-1]                        # 120 根，皆為「已完成」日 K
    for x, d in zip(b, weekdays_back(today, len(b))):
        x["date"] = d
    return b


BARS = base_bars()
LEVEL_PX = max(b["high"] for b in BARS[-20:]) * 1.002          # 剛好突破箱型上緣
PREV_CLOSE = BARS[-1]["close"]


def mins(hm):
    return int(hm[:2]) * 60 + int(hm[3:5]) - 9 * 60


def quote(sid="2330", price=LEVEL_PX, hm="09:20", d=MON, vol=None, rt=True, **kw):
    vol = 125.0 * mins(hm) if vol is None else vol          # 09:20 → 2500 張；歷史同時段為 1000 張 → 量比 2.5
    q = {"id": sid, "name": "測試股" + sid, "price": price, "open": PREV_CLOSE, "high": max(price or 0, PREV_CLOSE), "low": PREV_CLOSE * 0.999,
         "volume": vol, "bid": (price or 0) - 0.05, "ask": price, "asOf": "%s %s:05" % (d, hm), "isRealtime": rt, "label": "即時" if rt else "收盤價（非即時）",
         "source": "FinMind"}
    q.update(kw)
    return q


def seed_history(db, sid="2330", days=6, at=None, cum=None):
    """at 省略＝整天每 10 分鐘一筆（累計量 50 張/分鐘 → 09:20 為 1000 張）。"""
    marks = [at] if at else ["%02d:%02d" % divmod(9 * 60 + m, 60) for m in range(0, 271, 10)]
    for d in weekdays_back(MON, days):
        for hm in marks:
            V2DB.save_snapshot(db, sid, "%s %s:10" % (d, hm), 100.0, cum if cum is not None else 50.0 * mins(hm), 99.9, 100.0, True, "%s %s:05" % (d, hm), "TEST")


class Rig:
    def __init__(self, ids=("2330",), strategies=("A", "B", "C"), expires=None, env=None, transport=None):
        self.db = V2DB.connect(":memory:")
        V2DB.migrate(self.db)
        self.sent = []
        self.tg = N.Telegram(self.db, P, env=env or {}, transport=transport or (lambda t, c, x: (self.sent.append(x) or True, None)))
        self.wl = {"stocks": [{"id": i, "strategies": list(strategies), "expires": expires, "note": ""} for i in ids], "universe": list(ids), "errors": []}
        self.calls, self.quotes, self.boom = [], {}, None
        for i in ids:
            seed_history(self.db, i)
        self.mon = M.Monitor(self.db, P, CAL26, self.wl, lambda i: BARS, self.quote_fn, self.tg)

    def quote_fn(self, ids):
        self.calls.append(list(ids))
        if self.boom:
            raise RuntimeError(self.boom)
        return {i: self.quotes[i] for i in ids if i in self.quotes}

    def events(self, typ=None):
        r = self.db.execute("SELECT * FROM signal_events WHERE strategy_id NOT IN ('PICKS','REPORT')").fetchall()
        return [x for x in r if typ is None or x["event_type"] == typ]

    def state(self, sid="2330", s="A", d=MON):
        r = V2DB.get_state(self.db, sid, s, d)
        return r and r["state"]


class Gating(unittest.TestCase):
    def test_non_trading_day_skips_everything(self):
        for d, why in (("2026-12-19", "週末"), ("2026-12-25", "休市"), ("2027-01-04", "未確認")):
            r = Rig()
            r.quotes["2330"] = quote(d=d)
            out = r.mon.tick(T("09:20", d))
            self.assertIn("不產生訊號", out["skipped"], why)
            self.assertEqual((r.calls, r.events(), r.sent), ([], [], []))

    def test_observe_phase_never_triggers_entry_window_does_once(self):
        r = Rig()
        r.quotes["2330"] = quote(hm="09:10")
        r.mon.tick(T("09:10"))
        self.assertEqual((r.state(), r.events()), ("WATCH", []))                    # 09:00–09:15 只觀察
        r.quotes["2330"] = quote(hm="09:20")
        out = r.mon.tick(T("09:20"))
        self.assertEqual(r.state(), "TRIGGERED")
        self.assertEqual([e["type"] for e in out["events"]], ["trigger"])
        r.quotes["2330"] = quote(hm="09:30")
        out2 = r.mon.tick(T("09:30"))
        self.assertEqual(out2["events"], [])                                         # 去重：同一事件不重複
        self.assertEqual((len(r.events("trigger")), r.state()), (1, "TRIGGERED"))
        n = r.db.execute("SELECT COUNT(*) c FROM notifications WHERE state='DRY_RUN'").fetchone()["c"]
        self.assertEqual(n, 1)                                                       # 預設 Dry Run：只記錄一則
        self.assertEqual(r.sent, [])                                                 # 沒有任何對外發送

    def test_no_new_entry_after_window_even_if_conditions_hold(self):
        for hm in ("10:30", "11:40", "13:05", "13:25"):
            r = Rig()
            r.quotes["2330"] = quote(hm=hm)
            out = r.mon.tick(T(hm))
            self.assertEqual((r.state(), r.events(), out["events"]), ("WATCH", [], []), hm)
            self.assertIn("不追價", out["states"]["2330"]["A"]["reason"])

    def test_near_is_state_only_no_notification(self):
        r = Rig()
        r.quotes["2330"] = quote(hm="09:20", vol=1700.0)         # 量比約 1.7 → A 仍過；改用只差一條：價格未突破
        r.quotes["2330"]["price"] = LEVEL_PX * 0.99
        r.quotes["2330"]["high"] = LEVEL_PX * 0.99
        r.mon.tick(T("09:20"))
        self.assertIn(r.state(), ("NEAR", "WATCH"))
        self.assertEqual((r.events(), r.db.execute("SELECT COUNT(*) c FROM notifications").fetchone()["c"]), ([], 0))


class DataQuality(unittest.TestCase):
    def check(self, q, why):
        r = Rig()
        r.quotes["2330"] = q
        out = r.mon.tick(T("09:20"))
        self.assertEqual((r.state(), r.events()), ("ABSTAIN", []), why)
        self.assertIn(why, out["states"]["2330"]["A"]["reason"])

    def test_bad_quotes_abstain(self):
        self.check(quote(rt=False), "非即時")
        self.check(quote(hm="09:10"), "未更新")                                     # 10 分鐘前
        self.check(quote(d="2026-12-18"), "不是今日")
        self.check(quote(price=None), "尚無有效成交價")
        self.check(quote(price=0), "尚無有效成交價")
        self.check(quote(asOf=None), "缺少成交時間")
        self.check(quote(hm="09:30"), "晚於系統時間")                               # 報價時間在未來

    def test_missing_quote_abstains(self):
        r = Rig()
        r.mon.tick(T("09:20"))
        self.assertEqual((r.state(), r.events()), ("ABSTAIN", []))

    def test_insufficient_same_time_volume_history_is_abstain_not_estimated(self):
        r = Rig()
        r.db.execute("DELETE FROM intraday_snapshots WHERE trade_date < ?", (weekdays_back(MON, 3)[0],))   # 只留 3 日
        r.db.commit()
        r.quotes["2330"] = quote()
        out = r.mon.tick(T("09:20"))
        self.assertEqual((r.state(), r.events()), ("ABSTAIN", []))
        self.assertIn("不可計算", out["states"]["2330"]["A"]["reason"])

    def test_stale_or_short_daily_bars_abstain(self):
        r = Rig()
        r.mon.bars_fn = lambda i: BARS[:30]
        r.quotes["2330"] = quote()
        r.mon.tick(T("09:20"))
        self.assertEqual((r.state(), r.events()), ("ABSTAIN", []))
        r2 = Rig()
        old = [dict(b, date=(dt.date.fromisoformat(b["date"]) - dt.timedelta(days=40)).isoformat()) for b in BARS]
        r2.mon.bars_fn = lambda i: old
        r2.quotes["2330"] = quote()
        out = r2.mon.tick(T("09:20"))
        self.assertEqual((r2.state(), r2.events()), ("ABSTAIN", []))
        self.assertIn("過舊", out["states"]["2330"]["A"]["reason"])

    def test_today_bar_in_history_is_ignored(self):
        r = Rig()
        r.mon.bars_fn = lambda i: BARS + [dict(BARS[-1], date=MON, close=1.0, low=1.0)]     # 假裝有今日未完成 K
        r.quotes["2330"] = quote()
        r.mon.tick(T("09:20"))
        self.assertEqual(r.state(), "TRIGGERED")

    def test_source_failure_is_abstain_and_error_notice_is_throttled(self):
        r = Rig()
        r.boom = "連線逾時"
        o1 = r.mon.tick(T("09:20"))
        self.assertEqual((r.state(), r.events(), len(o1["errors"])), ("ABSTAIN", [], 1))
        self.assertEqual(r.db.execute("SELECT COUNT(*) c FROM notify_throttle").fetchone()["c"], 1)
        before = r.db.execute("SELECT count FROM notify_throttle").fetchone()["count"]
        r.mon.tick(T("09:30"))
        self.assertEqual(r.db.execute("SELECT count FROM notify_throttle").fetchone()["count"], before + 1)   # 第二次被限流，沒有再送
        self.assertEqual(r.sent, [])


class Lifecycle(unittest.TestCase):
    def test_invalidation_after_trigger_once_and_no_retrigger(self):
        r = Rig()
        r.quotes["2330"] = quote(hm="09:20")
        r.mon.tick(T("09:20"))
        stop = V2DB.get_state(r.db, "2330", "A", MON)["plan"]["stop"]
        r.quotes["2330"] = quote(hm="09:30", price=stop - 0.01, high=LEVEL_PX)
        out = r.mon.tick(T("09:30"))
        self.assertEqual(r.state(), "INVALIDATED")
        self.assertEqual([e["type"] for e in out["events"]], ["invalidated"])
        r.quotes["2330"] = quote(hm="09:40")                                        # 價格又站回去：不再觸發、不再通知
        out = r.mon.tick(T("09:40"))
        self.assertEqual((r.state(), out["events"], len(r.events("trigger")), len(r.events("invalidated"))), ("INVALIDATED", [], 1, 1))

    def test_expired_watch_entry_is_not_evaluated(self):
        r = Rig(ids=("2330", "2303"), expires=None)
        r.wl["stocks"][1]["expires"] = "2026-12-20"
        r.quotes["2330"] = quote()
        r.mon.tick(T("09:20"))
        self.assertEqual(r.calls, [["2330"]])
        self.assertEqual(r.state("2303", "A"), "EXPIRED")

    def test_expire_day_keeps_triggered(self):
        r = Rig()
        r.quotes["2330"] = quote()
        r.mon.tick(T("09:20"))
        V2DB.set_state(r.db, "2330", "B", MON, "NEAR", [], None, source="stockcore.v2.monitor")
        n = r.mon.expire_day(MON)
        self.assertGreaterEqual(n, 1)
        self.assertEqual((r.state(s="A"), r.state(s="B")), ("TRIGGERED", "EXPIRED"))

    def test_quotes_are_requested_in_batches_of_50(self):
        ids = ["%04d" % (1000 + i) for i in range(120)]
        r = Rig(ids=ids)
        r.mon.tick(T("09:20"))
        self.assertEqual([len(c) for c in r.calls], [50, 50, 20])

    def test_multi_strategy_one_merged_notification_two_events(self):
        r = Rig()
        r.quotes["2330"] = quote()
        mk = lambda sid, rr: {"strategy": sid, "name": "策略" + sid, "version": "t", "paramsHash": "h", "status": "TRIGGERED", "conditions": [],  # noqa: E731
                              "plan": {"entry": 100, "stop": 95, "target": 110, "rr": rr, "rule": "t"}, "extra": {}, "invalidation": []}
        orig = S.evaluate_all
        M.S.evaluate_all = lambda *a, **k: [mk("A", 1.8), mk("C", 2.4), {"strategy": "B", "status": "NEAR", "plan": None, "conditions": [], "extra": {}}]
        try:
            out = r.mon.tick(T("09:20"))
        finally:
            M.S.evaluate_all = orig
        self.assertEqual(len(r.events("trigger")), 2)
        rows = r.db.execute("SELECT state FROM notifications ORDER BY state").fetchall()
        self.assertEqual(sorted(x["state"] for x in rows), ["DRY_RUN", "MERGED"])
        self.assertEqual({e["primary"] for e in out["events"]}, {"C"})
        msg = r.db.execute("SELECT message FROM notifications WHERE state='DRY_RUN'").fetchone()["message"]
        self.assertIn("同時成立", msg)
        self.assertIn("非下單指令", msg)


class RiskWiring(unittest.TestCase):
    def test_third_plan_is_blocked_by_open_plan_limit(self):
        ids = ("1111", "2222", "3333")
        r = Rig(ids=ids)
        for i in ids:
            r.quotes[i] = quote(sid=i)
        out = r.mon.tick(T("09:20"))
        trig = [e["id"] for e in out["events"] if e["type"] == "trigger"]
        self.assertEqual(len(trig), 2)                                              # 最多 2 筆
        blocked = [i for i in ids if i not in trig][0]
        self.assertEqual(r.state(blocked), "WATCH")
        self.assertIn("風控", out["states"][blocked]["A"]["reason"])
        self.assertEqual(len(r.events("trigger")), 2)


class Replay(unittest.TestCase):
    """歷史回放：整個交易日每 10 分鐘一次 tick，腳本化報價；結果必須可重現。"""

    def run_day(self):
        r = Rig()
        outs = []
        t = T("09:00")
        while t <= T("13:25"):
            hm = t.strftime("%H:%M")
            px = LEVEL_PX if hm >= "09:20" else PREV_CLOSE * 1.001           # 09:20 才突破
            r.quotes["2330"] = quote(hm=hm, price=px)
            outs.append(r.mon.tick(t))
            t += dt.timedelta(minutes=10)
        return r, outs

    def test_single_trigger_in_entry_window_and_reproducible(self):
        r1, o1 = self.run_day()
        r2, o2 = self.run_day()
        trig = [(o["now"], e["strategy"]) for o in o1 for e in o["events"] if e["type"] == "trigger"]
        self.assertEqual(trig, [("%s 09:20:00" % MON, "A")])
        self.assertEqual([o["events"] for o in o1], [o["events"] for o in o2])
        self.assertEqual(r1.db.execute("SELECT dedupe_key FROM signal_events").fetchall()[0][0], r2.db.execute("SELECT dedupe_key FROM signal_events").fetchall()[0][0])
        self.assertTrue(all(o["phase"] in ("observe", "entry", "risk_only", "close_check") for o in o1))
        self.assertEqual(r1.db.execute("SELECT COUNT(*) c FROM intraday_snapshots WHERE trade_date=?", (MON,)).fetchone()["c"], len(o1))


class Telegram(unittest.TestCase):
    def mk(self, env, transport):
        db = V2DB.connect(":memory:")
        V2DB.migrate(db)
        return db, N.Telegram(db, P, env=env, transport=transport)

    def test_dry_run_is_default_even_with_credentials(self):
        calls = []
        db, tg = self.mk({"TELEGRAM_BOT_TOKEN": "TOK", "TELEGRAM_CHAT_ID": "1"}, lambda *a: calls.append(a) or (True, None))
        self.assertEqual(tg.mode, "dry_run")
        eid, _ = V2DB.record_signal(db, "2330", "A", MON, "trigger", 1.0, None, {})
        self.assertEqual(tg.send_event(eid, "x"), "DRY_RUN")
        self.assertEqual(calls, [])

    def test_live_needs_all_three(self):
        for env in ({"TELEGRAM_MODE": "live"}, {"TELEGRAM_MODE": "live", "TELEGRAM_BOT_TOKEN": "T"}, {"TELEGRAM_BOT_TOKEN": "T", "TELEGRAM_CHAT_ID": "1"}):
            self.assertEqual(self.mk(env, None)[1].mode, "dry_run", env)
        self.assertEqual(self.mk({"TELEGRAM_MODE": "live", "TELEGRAM_BOT_TOKEN": "T", "TELEGRAM_CHAT_ID": "1"}, None)[1].mode, "live")

    def test_live_sent_once_and_failure_retries_scrub_token(self):
        seq = [(False, "URLError https://api.telegram.org/botSECRET123/sendMessage"), (False, "boom"), (True, None)]
        calls = []
        db, tg = self.mk({"TELEGRAM_MODE": "live", "TELEGRAM_BOT_TOKEN": "SECRET123", "TELEGRAM_CHAT_ID": "9"}, lambda t, c, x: calls.append(x) or seq.pop(0))
        eid, _ = V2DB.record_signal(db, "2330", "A", MON, "trigger", 1.0, None, {})
        self.assertEqual(tg.send_event(eid, "msg"), "FAILED")
        err = db.execute("SELECT last_error FROM notifications").fetchone()[0]
        self.assertNotIn("SECRET123", err)
        self.assertEqual(tg.retry_failed(), 1)                    # 第 2 次仍失敗
        self.assertEqual(tg.retry_failed(), 1)                    # 第 3 次成功
        self.assertEqual(db.execute("SELECT state, attempts FROM notifications").fetchone()[:], ("SENT", 3))
        self.assertEqual(tg.retry_failed(), 0)
        self.assertEqual(tg.send_event(eid, "msg"), "SENT")       # 已送出：不再送
        self.assertEqual(len(calls), 3)

    def test_failed_stops_after_max_attempts(self):
        db, tg = self.mk({"TELEGRAM_MODE": "live", "TELEGRAM_BOT_TOKEN": "T", "TELEGRAM_CHAT_ID": "9"}, lambda *a: (False, "x"))
        eid, _ = V2DB.record_signal(db, "2330", "A", MON, "trigger", 1.0, None, {})
        tg.send_event(eid, "m")
        for _ in range(10):
            tg.retry_failed()
        self.assertEqual(db.execute("SELECT attempts FROM notifications").fetchone()[0], P["notify"]["max_attempts"])

    def test_system_error_throttle(self):
        db, tg = self.mk({}, None)
        self.assertEqual(tg.system_error("quote", "a", now_ts=1000.0), "DRY_RUN")
        self.assertEqual(tg.system_error("quote", "a", now_ts=1000.0 + 60), "THROTTLED")
        self.assertEqual(tg.system_error("other", "a", now_ts=1000.0 + 60), "DRY_RUN")
        self.assertEqual(tg.system_error("quote", "a", now_ts=1000.0 + 31 * 60), "DRY_RUN")

    def test_only_telegram_host_is_ever_contacted(self):
        import inspect
        src = inspect.getsource(N)
        hosts = set(h for h in __import__("re").findall(r"https?://([a-zA-Z0-9.\-]+)", src))
        self.assertEqual(hosts, {"api.telegram.org"})


class FakeSvc:
    def __init__(self, bars, fail=False):
        self.bars, self.fail = bars, fail

    def history(self, sid, start, end):
        if self.fail:
            return {"ok": False, "data": None, "error": {"code": "no_data", "message": "沒有資料"}}
        return {"ok": True, "data": {"bars": self.bars}, "meta": {"source": "FAKE"}, "error": None}

    def chips(self, sid, start):
        rows = [{"date": d, "foreign": 100.0, "trust": 50.0, "dealer": 10.0, "total": 160.0, "source": "FAKE"} for d in weekdays_back(MON, 8)]
        return {"ok": True, "data": {"rows": rows}, "meta": {}, "error": None}

    def symbol(self, q):
        return {"ok": True, "data": {"name": "測試股"}}

    def quote(self, ids):
        return {"ok": True, "data": [], "meta": {}, "error": None}


class Jobs(unittest.TestCase):
    def ctx(self, svc=None, ids=("2330", "2303")):
        db = V2DB.connect(":memory:")
        V2DB.migrate(db)
        tg = N.Telegram(db, P, env={})
        wl = {"stocks": [{"id": i, "strategies": ["A", "B", "C"], "expires": None, "note": ""} for i in ids], "universe": list(ids), "errors": []}
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        return J.Context(db, P, CAL26, wl, svc or FakeSvc(BARS), tg, lock_dir=self.tmp.name)

    def test_non_trading_day_skips_all_jobs(self):
        c = self.ctx()
        for name in J.TRADING_ONLY:
            r = J.run_job(name, c, T("08:00", "2026-12-25"))
            self.assertIn("skipped", r, name)
        self.assertEqual(c.db.execute("SELECT COUNT(*) c FROM system_health").fetchone()["c"], 0)

    def test_pipeline_update_chips_scan_cards_report_and_idempotence(self):
        c = self.ctx()
        self.assertTrue(J.run_job("update_prices", c, T("18:00", "2026-12-18"))["ok"])
        self.assertEqual(c.db.execute("SELECT COUNT(*) c FROM bars_daily").fetchone()["c"], 2 * len(BARS))
        r = c.db.execute("SELECT source, trade_date, fetched_at, data_status FROM bars_daily LIMIT 1").fetchone()
        self.assertEqual((r["source"], r["data_status"]), ("FAKE", "ok"))
        self.assertTrue(r["fetched_at"].endswith("+08:00"))
        self.assertTrue(J.run_job("chips", c, T("22:00", "2026-12-18"))["ok"])
        sc = J.run_job("scan", c, T("08:00"))
        self.assertTrue(sc["ok"] and sc["scanned"] == 2, sc)
        self.assertEqual(c.db.execute("SELECT COUNT(*) c FROM scores").fetchone()["c"], 2)
        cards = J.run_job("cards", c, T("08:20"))
        self.assertTrue(cards["ok"] and cards["new"])
        self.assertIn("非下單指令", cards["text"])
        self.assertIn("V2 初始值", cards["text"])
        self.assertFalse(J.run_job("cards", c, T("08:25"))["new"])                          # 同日只發一次
        rep = J.run_job("report", c, T("20:00"))
        self.assertTrue(rep["ok"])
        self.assertEqual(c.db.execute("SELECT COUNT(*) c FROM notifications").fetchone()["c"], 2)   # 卡片＋報告，各一則，皆 Dry Run
        self.assertEqual(c.db.execute("SELECT COUNT(*) c FROM notifications WHERE state!='DRY_RUN'").fetchone()["c"], 0)

    def test_job_failure_is_recorded_and_reported_not_raised(self):
        c = self.ctx(FakeSvc(BARS, fail=True))
        r = J.run_job("update_prices", c, T("18:00"))
        self.assertFalse(r["ok"])
        h = c.db.execute("SELECT ok, error FROM system_health WHERE job='update_prices'").fetchone()
        self.assertEqual(h["ok"], 0)
        self.assertEqual(c.db.execute("SELECT COUNT(*) c FROM notify_throttle").fetchone()["c"], 1)

    def test_overlapping_run_is_skipped_by_lock(self):
        c = self.ctx()
        with J.Lock(os.path.join(c.lock_dir, "v2_tick.lock")):
            r = J.run_job("tick", c, T("09:20"))
        self.assertIn("鎖檔", r["skipped"])
        self.assertTrue(J.run_job("tick", c, T("09:30")).get("ok", True))

    def test_stale_lock_is_recovered(self):
        c = self.ctx()
        p = os.path.join(c.lock_dir, "v2_tick.lock")
        open(p, "w").close()
        os.utime(p, (1, 1))
        self.assertNotIn("skipped_busy", J.run_job("tick", c, T("09:30")))
        self.assertFalse(os.path.exists(p))

    def test_premarket_reports_missing_data(self):
        c = self.ctx()
        r = J.run_job("premarket", c, T("07:00"))
        self.assertFalse(r["ok"])
        self.assertTrue(any("沒有日 K" in x for x in r["problems"]))


class Watchlist(unittest.TestCase):
    def test_loader_reports_bad_entries_instead_of_hiding(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "w.json")
            json.dump({"stocks": [{"id": "2330"}, {"id": "2330"}, {"id": "bad id"}, {"id": "2303", "strategies": ["A", "Z"], "expires": "12/31"}]},
                      open(p, "w", encoding="utf-8"))
            wl = load_watchlist(p)
        self.assertEqual([s["id"] for s in wl["stocks"]], ["2330", "2303"])
        self.assertEqual(len(wl["errors"]), 4)
        self.assertEqual(wl["stocks"][1]["strategies"], ["A"])
        self.assertEqual(wl["stocks"][0]["strategies"], ["A", "B", "C"])

    def test_missing_file_is_an_error_not_silent(self):
        wl = load_watchlist("/nonexistent/x.json")
        self.assertEqual(wl["stocks"], [])
        self.assertTrue(wl["errors"])


class RelVol(unittest.TestCase):
    def test_tolerance_and_min_days(self):
        db = V2DB.connect(":memory:")
        V2DB.migrate(db)
        seed_history(db, days=5, at="09:20", cum=1000.0)
        V2DB.save_snapshot(db, "2330", "%s 09:20:10" % MON, 1.0, 3000.0, None, None, True, "%s 09:20:05" % MON, "T")
        rv, note = M.same_time_rel_volume(db, "2330", T("09:21"), P["monitor"])
        self.assertAlmostEqual(rv, 3.0)
        rv2, _ = M.same_time_rel_volume(db, "2330", T("09:40"), P["monitor"])          # 20 分鐘後：歷史快照都在容許 ±5 分之外
        self.assertIsNone(rv2)
        db.execute("DELETE FROM intraday_snapshots WHERE trade_date=?", (weekdays_back(MON, 1)[0],))
        self.assertIsNone(M.same_time_rel_volume(db, "2330", T("09:21"), P["monitor"])[0])   # 只剩 4 日 < 5 日


class Cli(unittest.TestCase):
    def test_migrate_and_status(self):
        old = os.getcwd()
        with tempfile.TemporaryDirectory() as td:
            os.chdir(td)
            os.environ["STOCK_V2_DB"] = os.path.join(td, "v2.sqlite")
            self.addCleanup(lambda: (os.chdir(old), os.environ.pop("STOCK_V2_DB", None)))
            import contextlib
            import io
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(V2CLI.main(["migrate"]), 0)
                self.assertEqual(V2CLI.main(["status"]), 0)
            os.chdir(old)
        out = buf.getvalue()
        self.assertIn('"version": 2', out)
        self.assertIn('"telegram": "dry_run"', out)
        self.assertIn('"ordersEnabled": false', out)


if __name__ == "__main__":
    unittest.main()
