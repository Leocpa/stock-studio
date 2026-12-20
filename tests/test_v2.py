import datetime as dt
import json
import os
import re
import sqlite3
import tempfile
import unittest

from v2_data import ad_divergence, bar, dates, from_closes, oversold_rebound, squeeze_breakout

from stockcore.v2 import calendar as CAL
from stockcore.v2 import db as V2DB
from stockcore.v2 import features as F
from stockcore.v2 import patterns as PT
from stockcore.v2 import scoring as SC
from stockcore.v2 import strategies as ST
from stockcore.v2.params import DEFAULTS, load_params, params_hash

P = load_params("/nonexistent/none.json")
T = lambda s: dt.datetime.strptime(s, "%Y-%m-%d %H:%M")  # noqa: E731


def strat(res, sid):
    return [r for r in res if r["strategy"] == sid][0]


class Params(unittest.TestCase):
    def test_orders_always_disabled_even_if_config_enables(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            json.dump({"execution": {"orders_enabled": True}, "strategies": {"A": {"bw_max_pct": 4.0}}}, f)
        try:
            p = load_params(f.name)
        finally:
            os.unlink(f.name)
        self.assertFalse(p["execution"]["orders_enabled"])
        self.assertEqual(p["strategies"]["A"]["bw_max_pct"], 4.0)        # 其他覆寫有效
        self.assertEqual(p["strategies"]["A"]["rel_vol_min"], 1.5)       # 未覆寫的保留預設
        self.assertNotEqual(params_hash(p["strategies"]["A"]), params_hash(P["strategies"]["A"]))

    def test_defaults_are_labelled_not_inherited(self):
        self.assertEqual(P["origin"], "V2_DEFAULT")
        self.assertEqual(P["score"]["weights"]["technical"] + P["score"]["weights"]["chips"] + P["score"]["weights"]["fundamental"]
                         + P["score"]["weights"]["volume_price"], 100)

    def test_no_order_or_broker_code_in_repo(self):
        root = os.path.join(os.path.dirname(__file__), "..")
        bad = re.compile(r"place_order|submit_order|send_order|broker|shioaji|fubon|下單 ?API", re.I)
        hits = []
        for base in ("stockcore", "scripts", "realtime_proxy.py", "web"):
            path = os.path.join(root, base)
            files = [path] if os.path.isfile(path) else [os.path.join(d, f) for d, _, fs in os.walk(path) for f in fs if f.endswith((".py", ".js", ".html"))]
            for fp in files:
                if fp.endswith("scan_secrets.py"):
                    continue
                with open(fp, encoding="utf-8", errors="ignore") as fh:
                    txt = fh.read()
                if bad.search(txt):
                    hits.append(fp)
        self.assertEqual(hits, [])


class Calendar(unittest.TestCase):
    cal = CAL.TradingCalendar(["2026-12-25"], [2026])

    def test_trading_day_three_valued(self):
        self.assertTrue(self.cal.is_trading_day("2026-12-21"))
        self.assertFalse(self.cal.is_trading_day("2026-12-19"))   # 週六
        self.assertFalse(self.cal.is_trading_day("2026-12-25"))   # 休市
        self.assertIsNone(self.cal.is_trading_day("2027-01-04"))  # 休市表未載入 → 無法確認
        self.assertFalse(self.cal.is_trading_day("2027-01-02"))   # 週末不需要表

    def test_phase_boundaries(self):
        ph = lambda s: CAL.phase_of(T(s), self.cal, P)  # noqa: E731
        self.assertEqual(ph("2026-12-21 08:59"), "preopen")
        self.assertEqual(ph("2026-12-21 09:00"), "observe")
        self.assertEqual(ph("2026-12-21 09:14"), "observe")
        self.assertEqual(ph("2026-12-21 09:15"), "entry")
        self.assertEqual(ph("2026-12-21 10:29"), "entry")
        self.assertEqual(ph("2026-12-21 10:30"), "risk_only")
        self.assertEqual(ph("2026-12-21 13:19"), "risk_only")
        self.assertEqual(ph("2026-12-21 13:20"), "close_check")
        self.assertEqual(ph("2026-12-21 13:30"), "after")
        self.assertEqual(ph("2026-12-25 09:30"), "non_trading")
        self.assertEqual(ph("2027-01-04 09:30"), "unknown_day")

    def test_new_entry_only_in_entry_window(self):
        ok = lambda s: CAL.may_signal_new_entry(T(s), self.cal, P)  # noqa: E731
        self.assertFalse(ok("2026-12-21 09:14"))
        self.assertTrue(ok("2026-12-21 09:15"))
        self.assertTrue(ok("2026-12-21 10:29"))
        self.assertFalse(ok("2026-12-21 10:30"))
        self.assertFalse(ok("2026-12-21 13:05"))
        self.assertFalse(ok("2026-12-25 09:30"))
        self.assertFalse(ok("2027-01-04 09:30"))

    def test_parse_twse_holidays_formats(self):
        days, unsure = CAL.parse_twse_holidays([
            {"Date": "1150101", "Name": "開國紀念日", "Description": "市場無交易，股市交割系統停止作業。"},
            {"Date": "20260216", "Name": "農曆春節", "Description": "市場無交易"},
            {"Date": "1150211", "Name": "農曆春節前最後交易日", "Description": "僅有部分交易，最後交易日"},
            {"Date": "bad"}])
        self.assertEqual(sorted(d.isoformat() for d in days), ["2026-01-01", "2026-02-16"])
        self.assertEqual(unsure, [])


class Features(unittest.TestCase):
    def test_ad_line_hand_checked(self):
        bs = [{"high": 12, "low": 10, "close": 12, "volume": 100},     # mfm = (2-0)/2 = 1 → +100
              {"high": 12, "low": 10, "close": 10, "volume": 200},     # mfm = -1 → -200
              {"high": 10, "low": 10, "close": 10, "volume": 300},     # 高=低 → 0
              {"high": 12, "low": 10, "close": 11, "volume": 400}]     # mfm = 0
        self.assertEqual(F.ad_line(bs), [100.0, -100.0, -100.0, -100.0])

    def test_pivots_and_divergence(self):
        low = [10, 9, 8, 7, 8, 9, 10, 9, 8, 6.5, 8, 9, 10]
        self.assertEqual(F.pivot_lows(low, 2), [3, 9])
        ind = [50, 45, 40, 30, 40, 45, 50, 45, 40, 35, 40, 45, 50]   # 第二低點指標 35 > 30
        st, info = F.divergence(low, ind, "bull", k=2, lookback=20, min_gap=3)
        self.assertEqual((st, info["i1"], info["i2"]), ("yes", 3, 9))
        ind2 = [50, 45, 40, 30, 40, 45, 50, 45, 40, 25, 40, 45, 50]  # 指標同步創低 → 不是背離
        self.assertEqual(F.divergence(low, ind2, "bull", k=2, lookback=20, min_gap=3)[0], "no")
        ind3 = ind[:3] + [None] + ind[4:]
        self.assertEqual(F.divergence(low, ind3, "bull", k=2, lookback=20, min_gap=3)[0], "na")

    def test_rel_volume_excludes_today(self):
        bs = [bar(d, 100, 1000.0) for d in dates(21)]
        bs[-1]["volume"] = 3000.0
        self.assertAlmostEqual(F.rel_volume(bs, 20), 3.0)
        self.assertIsNone(F.rel_volume(bs[:10], 20))


class Patterns(unittest.TestCase):
    def path(self, pts, per=6):
        out = [pts[0]]
        for a, b in zip(pts, pts[1:]):
            out += [a + (b - a) * i / per for i in range(1, per + 1)]
        return out

    def test_head_shoulders_top_unconfirmed_then_confirmed(self):
        base = self.path([90, 110, 100, 125, 100, 111, 108])
        pre = [90.0] * 40
        res = PT.detect_all(from_closes(pre + base), P)
        hs = [x for x in res["patterns"] if x["name"] == "head_shoulders_top"]
        self.assertEqual(len(hs), 1)
        self.assertFalse(hs[0]["confirmed"])
        self.assertAlmostEqual(hs[0]["details"]["neckline"], 100.0, delta=2.5)   # 兩谷底高低點平均
        broken = self.path([90, 110, 100, 125, 100, 111, 94])
        res2 = PT.detect_all(from_closes(pre + broken), P)
        self.assertTrue([x for x in res2["patterns"] if x["name"] == "head_shoulders_top"][0]["confirmed"])

    def test_head_shoulders_rejected_when_shoulders_uneven(self):
        res = PT.detect_all(from_closes([90.0] * 40 + self.path([90, 110, 100, 125, 100, 118, 114])), P)
        self.assertFalse([x for x in res["patterns"] if x["name"] == "head_shoulders_top"])

    def test_inverse_head_shoulders(self):
        res = PT.detect_all(from_closes([130.0] * 40 + self.path([130, 110, 120, 95, 120, 109, 112])), P)
        self.assertTrue([x for x in res["patterns"] if x["name"] == "head_shoulders_bottom"])

    def test_box_needs_touches_and_reports_breakout(self):
        wave = [100, 104, 108, 104, 100, 104, 108, 104] * 5
        inside = PT.box_range(from_closes(wave + [105.0]), P["patterns"])
        self.assertEqual(inside[0]["details"]["state"], "箱型內")
        self.assertGreaterEqual(inside[0]["details"]["topTouches"], 2)
        out = PT.box_range(from_closes(wave + [112.0]), P["patterns"])
        self.assertEqual(out[0]["details"]["state"], "突破箱型上緣")
        wide = [100 + i * 2 for i in range(41)]
        self.assertEqual(PT.box_range(from_closes(wide), P["patterns"]), [])   # 單邊上漲不是箱型

    def test_bull_flag(self):
        closes = [100.0] * 20 + [100 + 2.5 * i for i in range(1, 11)] + [125 - 0.5 * i for i in range(1, 9)]
        names = [x["name"] for x in PT.flag(from_closes(closes), P["patterns"])]
        self.assertIn("bull_flag", names)
        self.assertNotIn("bear_flag", names)
        deep = [100.0] * 20 + [100 + 2.5 * i for i in range(1, 11)] + [125 - 3 * i for i in range(1, 9)]   # 回檔過深
        self.assertEqual(PT.flag(from_closes(deep), P["patterns"]), [])

    def test_wedge_rising(self):
        pv = [{"i": 0, "type": "L", "price": 100.0}, {"i": 5, "type": "H", "price": 110.0}, {"i": 15, "type": "L", "price": 104.0},
              {"i": 25, "type": "H", "price": 112.0}, {"i": 35, "type": "L", "price": 107.0}, {"i": 45, "type": "H", "price": 113.0}]
        w = PT.wedge(pv, P["patterns"])
        self.assertEqual(w[0]["name"], "rising_wedge")
        flat = [{"i": 0, "type": "L", "price": 100.0}, {"i": 5, "type": "H", "price": 110.0}, {"i": 15, "type": "L", "price": 100.0},
                {"i": 25, "type": "H", "price": 110.0}, {"i": 35, "type": "L", "price": 100.0}, {"i": 45, "type": "H", "price": 110.0}]
        self.assertEqual(PT.wedge(flat, P["patterns"]), [])      # 平行通道不是楔形

    def test_spring_and_false_breakout(self):
        rng = [100 + 2 * ((i % 4) / 3.0) for i in range(30)]                       # 100~102 窄幅
        sp = PT.spring_and_false_break(from_closes(rng + [97.0, 100.5, 101.0]), P["patterns"])
        self.assertEqual([x["name"] for x in sp], ["spring"])
        fb = PT.spring_and_false_break(from_closes(rng + [105.0, 101.0, 101.0]), P["patterns"])
        self.assertEqual([x["name"] for x in fb], ["false_breakout"])
        hold = PT.spring_and_false_break(from_closes(rng + [105.0, 106.0, 107.0]), P["patterns"])
        self.assertEqual(hold, [])                                                  # 突破後守住不是假突破

    def test_trend_state(self):
        up = PT.detect_all(from_closes([100 + 0.5 * i for i in range(100)]), P)
        down = PT.detect_all(from_closes([150 - 0.5 * i for i in range(100)]), P)
        flat = PT.detect_all(from_closes([100 + (i % 2) for i in range(100)]), P)
        self.assertEqual((up["trend"], down["trend"], flat["trend"]), ("bull", "bear", "range"))
        self.assertEqual(up["trendLabel"], "多頭趨勢")

    def test_squeeze_and_xiaoge_params_are_reported(self):
        res = PT.detect_all(squeeze_breakout()[:-1], P)
        names = {x["name"] for x in res["patterns"]}
        self.assertIn("bollinger_squeeze", names)
        self.assertIn("xiaoge_bollinger", names)
        xg = [x for x in res["patterns"] if x["name"] == "xiaoge_bollinger"][0]
        self.assertIn("V2 初始值", xg["details"]["rule"])

    def test_too_few_bars_returns_nothing(self):
        r = PT.detect_all(from_closes([100.0] * 10), P)
        self.assertEqual(r["patterns"], [])
        self.assertTrue(r["insufficient"])


class Strategies(unittest.TestCase):
    def test_A_triggers_only_when_all_conditions_pass(self):
        a = strat(ST.evaluate_all(squeeze_breakout(), P), "A")
        self.assertEqual(a["status"], "TRIGGERED", a["failed"])
        self.assertGreaterEqual(a["plan"]["rr"], 1.5)
        self.assertLess(a["plan"]["stop"], a["plan"]["entry"])
        self.assertTrue(all(c["status"] == "pass" for c in a["conditions"]))

    def test_A_each_condition_can_block(self):
        low_vol = strat(ST.evaluate_all(squeeze_breakout(volume_today=1_100_000.0), P), "A")
        self.assertIn("rel_vol", low_vol["failed"])
        self.assertEqual(low_vol["status"], "NEAR")                      # 只差一條 → NEAR，不是 TRIGGERED
        P2 = load_params("/none")
        P2["strategies"]["A"]["bw_max_pct"] = 0.5                        # 參數可調：更嚴格就不成立
        tight = strat(ST.evaluate_all(squeeze_breakout(), P2), "A")
        self.assertIn("squeeze", tight["failed"])
        self.assertNotEqual(tight["status"], "TRIGGERED")

    def test_A_squeeze_judged_before_breakout_bar(self):
        b = squeeze_breakout()
        b[-1]["close"] = b[-1]["high"] = b[-2]["close"] * 1.08           # 突破日大陽線
        self.assertGreater(PT.prepare(b)["bb"]["bandwidthPct"][-1], P["strategies"]["A"]["bw_max_pct"])  # 當日帶寬已被撐開
        self.assertEqual(strat(ST.evaluate_all(b, P), "A")["conditions"][0]["status"], "pass")           # 仍用突破前一根判斷

    def test_B_triggers_and_volume_split_into_two_conditions(self):
        b = strat(ST.evaluate_all(oversold_rebound(), P), "B")
        self.assertEqual(b["status"], "TRIGGERED", (b["failed"], b["missing"]))
        ids = [c["id"] for c in b["conditions"]]
        self.assertIn("bottom_shrink", ids)
        self.assertIn("rebound_expand", ids)
        bs = oversold_rebound()
        bs[-1]["volume"] = 500_000.0                                     # 反彈沒有放量
        weak = strat(ST.evaluate_all(bs, P), "B")
        self.assertIn("rebound_expand", weak["failed"])
        self.assertNotEqual(weak["status"], "TRIGGERED")

    def test_B_not_triggered_without_deep_drop(self):
        b = strat(ST.evaluate_all(from_closes([100 + 0.1 * (i % 5) for i in range(120)]), P), "B")
        self.assertIn("deep_drop", b["failed"])
        self.assertNotEqual(b["status"], "TRIGGERED")

    def test_C_confirmed_vs_watch(self):
        c = strat(ST.evaluate_all(ad_divergence(), P), "C")
        self.assertEqual(c["status"], "TRIGGERED", c["failed"])
        self.assertTrue(c["extra"]["divergenceConfirmed"])
        self.assertEqual(c["extra"]["signalType"], "已確認多頭背離")
        w = strat(ST.evaluate_all(ad_divergence(breakout=False), P), "C")
        self.assertNotEqual(w["status"], "TRIGGERED")
        self.assertFalse(w["extra"]["divergenceConfirmed"])
        self.assertIn("觀察訊號", w["extra"]["signalType"])
        self.assertEqual(w["status"], "NEAR")

    def test_C_no_divergence_when_ad_makes_new_low(self):
        bs = ad_divergence()
        for i in range(len(bs) - 20, len(bs) - 6):                       # 第二段也放大量收最低 → A/D 同步創低
            bs[i]["volume"] = 3_500_000.0
            bs[i]["close"] = bs[i]["low"]
        c = strat(ST.evaluate_all(bs, P), "C")
        self.assertNotEqual(c["status"], "TRIGGERED")

    def test_insufficient_data_is_abstain_not_guess(self):
        res = ST.evaluate_all(squeeze_breakout()[:30], P)
        self.assertTrue(all(r["status"] == "ABSTAIN" for r in res))
        self.assertIsNone(res[0]["plan"])

    def test_missing_volume_ratio_in_intraday_is_abstain(self):
        bars = squeeze_breakout()[:-1]
        live = {"price": 102.5, "relVol": None, "open": 101.5, "high": 102.6, "low": 101.4}
        a = strat(ST.evaluate_all(bars, P, live=live), "A")
        self.assertIn("rel_vol", a["missing"])
        self.assertEqual(a["status"], "ABSTAIN")                          # 沒有同時段量比 → 不可計算 → ABSTAIN
        live["relVol"] = 2.0
        self.assertEqual(strat(ST.evaluate_all(bars, P, live=live), "A")["mode"], "intraday")

    def test_intraday_trigger_with_same_time_volume_ratio(self):
        bars = squeeze_breakout()[:-1]
        px = max(b["high"] for b in bars[-20:]) * 1.002
        live = {"price": px, "relVol": 2.0, "open": bars[-1]["close"], "high": px, "low": bars[-1]["close"]}
        a = strat(ST.evaluate_all(bars, P, live=live), "A")
        self.assertEqual(a["status"], "TRIGGERED", (a["failed"], a["missing"]))

    def test_non_trading_day_never_signals(self):
        res = ST.evaluate_all(squeeze_breakout(), P, trading_ok=False)
        self.assertTrue(all(r["status"] == "ABSTAIN" for r in res))
        self.assertIn("不產生訊號", res[0]["extra"]["reason"])

    def test_risk_gate_blocks_large_gap(self):
        a = strat(ST.evaluate_all(squeeze_breakout(gap=True), P), "A")
        self.assertNotEqual(a["status"], "TRIGGERED")
        self.assertIn("gap", a["blockedBy"])

    def test_disabled_strategy_not_evaluated(self):
        P2 = load_params("/none")
        P2["strategies"]["B"]["enabled"] = False
        res = ST.evaluate_all(oversold_rebound(), P2)
        self.assertEqual(strat(res, "B")["status"], "DISABLED")

    def test_multi_strategy_resolution(self):
        fake = [{"strategy": "A", "status": "TRIGGERED", "plan": {"rr": 1.8}}, {"strategy": "C", "status": "TRIGGERED", "plan": {"rr": 2.4}},
                {"strategy": "B", "status": "NEAR", "plan": {"rr": 3.0}}]
        r = ST.resolve(fake, P, "2330", "2026-12-21")
        self.assertEqual((r["status"], r["primary"], r["strategies"]), ("TRIGGERED", "C", ["C", "A"]))
        self.assertEqual(len(r["eventKeys"]), 2)                           # 每個策略各自一個去重鍵
        tie = [{"strategy": "A", "status": "TRIGGERED", "plan": {"rr": 2.0}}, {"strategy": "B", "status": "TRIGGERED", "plan": {"rr": 2.0}}]
        self.assertEqual(ST.resolve(tie, P)["primary"], "A")               # 同風報比依優先序
        none = ST.resolve([{"strategy": "A", "status": "WATCH", "plan": None}, {"strategy": "B", "status": "NEAR", "plan": None}], P)
        self.assertEqual((none["status"], none["strategies"]), ("NEAR", []))


class Scoring(unittest.TestCase):
    def good_ctx(self):
        return {"chips": {"inst_net_5d": 5000, "foreign_5d": 3000, "trust_5d": 2000, "margin_chg_5d_pct": -1.0},
                "fundamental": {"revenue_yoy_3m": 25.0, "eps_ttm": 12.0, "per_percentile": 40.0}}

    def test_score_is_bounded_explained_and_labelled(self):
        s = SC.score_stock(squeeze_breakout(), P, self.good_ctx())
        self.assertEqual(s["status"], "OK")
        self.assertTrue(0 <= s["total"] <= 100)
        self.assertEqual(s["origin"], "V2_DEFAULT")
        self.assertEqual(set(s["factors"]), {"technical", "chips", "fundamental", "volume_price"})
        for f in s["factors"].values():
            self.assertLessEqual(f["score"], f["weight"])
        self.assertEqual(s["asOf"], squeeze_breakout()[-1]["date"])

    def test_missing_chips_not_filled_in(self):
        full = SC.score_stock(squeeze_breakout(), P, self.good_ctx())
        none = SC.score_stock(squeeze_breakout(), P, {"fundamental": self.good_ctx()["fundamental"]})
        self.assertLess(none["total"], full["total"])                      # 缺資料不灌水，也不當成中性分
        self.assertLess(none["coverage"], full["coverage"])
        self.assertIsNone(none["factors"]["chips"]["score"])

    def test_low_coverage_is_abstain(self):
        s = SC.score_stock(squeeze_breakout(), P, {})
        self.assertEqual(s["status"], "ABSTAIN")
        self.assertIn("涵蓋率", s["reason"])

    def test_too_few_bars_abstain(self):
        self.assertEqual(SC.score_stock(squeeze_breakout()[:40], P, self.good_ctx())["status"], "ABSTAIN")

    def test_risk_deduction_capped_and_listed(self):
        hot = from_closes([100 + 3 * i for i in range(70)], pos=[0.9] * 70)      # 暴衝：RSI 過熱、乖離大
        s = SC.score_stock(hot, P, self.good_ctx())
        self.assertGreater(s["deduction"], 0)
        self.assertLessEqual(s["deduction"], P["score"]["risk_deduction_max"])
        self.assertTrue(any("RSI" in d["reason"] or "乖離" in d["reason"] for d in s["deductions"]))

    def test_select_picks_no_padding(self):
        mk = lambda i, t, st="OK": {"id": i, "name": i, "score": {"status": st, "total": t}}  # noqa: E731
        rows = [mk("1", 91), mk("2", 85), mk("3", 80), mk("4", 78), mk("5", 72), mk("6", 65), mk("7", 61), mk("8", 40), mk("9", 99, "ABSTAIN")]
        pk = SC.select_picks(rows, P, {"4": {"status": "TRIGGERED"}})
        self.assertEqual([r["id"] for r in pk["attack"]], ["4", "1", "2"])   # 有策略訊號者優先，再依分數
        self.assertEqual([r["id"] for r in pk["backup"]], ["3", "5", "6"])
        few = SC.select_picks([mk("1", 91), mk("2", 40)], P)
        self.assertEqual((len(few["attack"]), len(few["backup"])), (1, 0))   # 不湊數
        self.assertNotIn("9", [r["id"] for r in pk["attack"] + pk["backup"]])  # ABSTAIN 不入選

    def test_top_volume_and_new_strong(self):
        rows = [{"id": "a", "turnover": 5}, {"id": "b", "turnover": None}, {"id": "c", "turnover": 9}]
        self.assertEqual([r["id"] for r in SC.top_volume(rows, 2)], ["c", "a"])
        ns = SC.new_strong([{"id": "x", "score": {"status": "OK", "total": 80}}, {"id": "y", "score": {"status": "OK", "total": 90}}], ["y"], 70)
        self.assertEqual([r["id"] for r in ns], ["x"])


class Database(unittest.TestCase):
    def test_migration_idempotent_with_backup(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "v2.sqlite")
            db = V2DB.connect(path)
            self.assertEqual(V2DB.migrate(db), [1, 2])
            self.assertEqual(V2DB.migrate(db), [])
            self.assertEqual(V2DB.current_version(db), 2)
            tables = {r[0] for r in db.execute("select name from sqlite_master where type='table'")}
            for t in ("stocks", "bars_daily", "bars_weekly", "intraday_snapshots", "indicators", "chips_inst", "chips_margin", "scores",
                      "strategy_state", "signal_events", "notifications", "backtest_runs"):
                self.assertIn(t, tables)
            for t in ("bars_daily", "scores", "intraday_snapshots"):                      # 每張資料表都有來源與時間欄位
                cols = {r[1] for r in db.execute("pragma table_info(%s)" % t)}
                self.assertTrue({"source", "trade_date", "fetched_at", "available_at", "data_status"} <= cols, t)
            db.close()

    def test_existing_tables_and_cache_untouched(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "x.sqlite")
            raw = sqlite3.connect(path)
            raw.execute("CREATE TABLE kv(k TEXT PRIMARY KEY, t REAL, v TEXT)")
            raw.execute("INSERT INTO kv VALUES('a',1,'keep')")
            raw.commit()
            raw.close()
            db = V2DB.connect(path)
            V2DB.migrate(db)
            self.assertEqual(db.execute("select v from kv where k='a'").fetchone()[0], "keep")
            self.assertTrue(os.path.exists(path + ".bak-v0"))
            db.close()

    def test_signal_dedupe_and_notification_once(self):
        db = V2DB.connect(":memory:")
        V2DB.migrate(db)
        plan = {"stop": 90.0, "target": 110.0, "rr": 2.0}
        e1, new1 = V2DB.record_signal(db, "2330", "A", "2026-12-21", "trigger", 100.0, "2026-12-21 09:30:00", plan)
        e2, new2 = V2DB.record_signal(db, "2330", "A", "2026-12-21", "trigger", 100.5, "2026-12-21 09:40:00", plan)
        self.assertTrue(new1)
        self.assertFalse(new2)
        self.assertEqual(e1, e2)
        e3, new3 = V2DB.record_signal(db, "2330", "B", "2026-12-21", "trigger", 100.0, None, plan)   # 不同策略是不同事件
        self.assertTrue(new3)
        self.assertTrue(V2DB.record_notification(db, e1, "telegram", "DRY_RUN", "m"))
        self.assertTrue(V2DB.record_notification(db, e1, "telegram", "SENT", "m"))
        self.assertFalse(V2DB.record_notification(db, e1, "telegram", "SENT", "m"))      # 已送出不得重送
        self.assertEqual(db.execute("select count(*) from notifications").fetchone()[0], 1)
        self.assertEqual(db.execute("select simulated from signal_events where event_id=?", (e1,)).fetchone()[0], 1)

    def test_save_score(self):
        db = V2DB.connect(":memory:")
        V2DB.migrate(db)
        s = SC.score_stock(squeeze_breakout(), P, {"chips": {"inst_net_5d": 1, "foreign_5d": 1, "trust_5d": 1, "margin_chg_5d_pct": 0},
                                                    "fundamental": {"revenue_yoy_3m": 5, "eps_ttm": 1, "per_percentile": 30}})
        V2DB.save_score(db, "2330", s["asOf"], s)
        r = db.execute("select total, origin, source, fetched_at from scores").fetchone()
        self.assertEqual((r["total"], r["origin"], r["source"]), (s["total"], "V2_DEFAULT", "stockcore.v2"))
        self.assertTrue(r["fetched_at"].endswith("+08:00"))


if __name__ == "__main__":
    unittest.main()
