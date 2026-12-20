import json
import os
import unittest

from v2_data import squeeze_breakout

from stockcore.v2 import backtest as BT
from stockcore.v2 import db as V2DB
from stockcore.v2 import risk as R
from stockcore.v2.params import load_params

P = load_params("/nonexistent/none.json")
LAST = squeeze_breakout()[-1]["close"]
UP = [LAST * (1 + 0.015 * i) for i in range(1, 8)]
DN = [LAST * (1 - 0.015 * i) for i in range(1, 8)]


def run(tail, ids=("AAA",), bt=None, strategies=("A",)):
    return BT.run_backtest({i: squeeze_breakout(tail=tail) for i in ids}, P, strategies=strategies, bt=bt)


class Engine(unittest.TestCase):
    def test_winner_and_loser_paths_with_costs(self):
        w = run(UP)
        self.assertEqual([(t["reason"], t["pnl"] > 0) for t in w["trades"]], [("目標", True)])
        l = run(DN)
        self.assertEqual([(t["reason"], t["pnl"] < 0) for t in l["trades"]], [("停損", True)])
        t = w["trades"][0]
        gross = (t["exit"] - t["entry"]) * t["shares"]
        self.assertLess(t["pnl"], gross)                                  # 手續費、證交稅、滑價都被扣掉
        self.assertEqual(t["shares"] % 1000, 0)                           # 整張
        free = run(UP, bt={"commission_rate": 0, "min_commission": 0, "tax_rate": 0, "slippage_bps": 0})
        self.assertGreater(free["trades"][0]["pnl"], t["pnl"])

    def test_no_lookahead_entry_is_next_open_and_independent_of_future(self):
        a, b = run(UP), run(DN)
        ta, tb = a["trades"][0], b["trades"][0]
        self.assertEqual((ta["entryDate"], ta["entry"]), (tb["entryDate"], tb["entry"]))     # 進場只由訊號日之前的資料決定
        self.assertNotEqual(ta["exit"], tb["exit"])
        bars = squeeze_breakout(tail=UP)
        sig_date = bars[120]["date"]
        self.assertGreater(ta["entryDate"], sig_date)                                          # 訊號日收盤後才產生，隔日才成交
        cut = BT.run_backtest({"AAA": bars[:121]}, P, strategies=("A",), bt={"warmup": 100})                       # 訊號出現在資料最後一天：沒有隔日可成交
        self.assertEqual(cut["trades"], [])

    def test_reproducible_and_hash_sensitive(self):
        r1, r2 = run(UP), run(UP)
        self.assertEqual(json.dumps(r1, sort_keys=True, default=str), json.dumps(r2, sort_keys=True, default=str))
        self.assertNotEqual(run(UP)["dataHash"], run(DN)["dataHash"])
        self.assertNotEqual(run(UP, bt={"slippage_bps": 50})["paramsHash"], r1["paramsHash"])

    def test_insufficient_data_produces_no_numbers(self):
        r = BT.run_backtest({"AAA": squeeze_breakout()[:60]}, P)
        self.assertFalse(r["ok"])
        self.assertIn("不產生績效數字", r["error"])

    def test_small_capital_skips_instead_of_odd_lot(self):
        r = run(UP, bt={"capital": 20000})
        self.assertEqual(r["trades"], [])
        self.assertIn("風險金額或資金不足 1 張", r["skipped"])
        self.assertEqual(r["overall"]["trades"], 0)
        self.assertIn("不產生績效數字", r["overall"]["note"])

    def test_max_open_plans_limit(self):
        r = run(UP, ids=("AAA", "BBB", "CCC"))
        self.assertEqual(len(r["trades"]), 2)
        self.assertEqual(r["skipped"].get("同時計畫已滿"), 1)

    def test_warnings_state_limits_honestly(self):
        w = " ".join(run(UP)["warnings"])
        for key in ("盤中規則", "存活者偏誤", "V2 初始值", "停損", "過度擬合"):
            self.assertIn(key, w)
        self.assertFalse(run(UP)["overall"]["sampleOk"])

    def test_split_is_chronological_and_trials_recorded(self):
        r = run(UP)
        self.assertEqual(r["trials"], 1)
        self.assertEqual(r["inSample"]["trades"] + r["outOfSample"]["trades"], len(r["trades"]))
        for t in r["trades"]:
            side = r["inSample"] if t["entryDate"] < r["period"]["split"] else r["outOfSample"]
            self.assertGreaterEqual(side["trades"], 1)

    def test_save_run(self):
        db = V2DB.connect(":memory:")
        V2DB.migrate(db)
        r = run(UP)
        rid = BT.save_run(db, r)
        self.assertEqual(db.execute("SELECT COUNT(*) c FROM backtest_trades WHERE run_id=?", (rid,)).fetchone()["c"], 1)
        row = db.execute("SELECT result_json, code_ver FROM backtest_runs WHERE run_id=?", (rid,)).fetchone()
        self.assertEqual(json.loads(row["result_json"])["dataHash"], r["dataHash"])


class Metrics(unittest.TestCase):
    bt = P["backtest"]

    def mk(self, rets):
        return [{"netRetPct": x, "pnl": x * 1000, "holdDays": 3} for x in rets]

    def test_hand_checked_numbers(self):
        curve = [("d%d" % i, 1000.0 + v) for i, v in enumerate([0, 10, 5, 20, 8, 30])]
        m = BT.metrics(self.mk([10.0, 10.0, -5.0, 2.0]), curve, self.bt)
        self.assertEqual(m["trades"], 4)
        self.assertEqual(m["winRatePct"], 75.0)
        self.assertEqual(m["avgWinPct"], round((10 + 10 + 2) / 3, 3))
        self.assertEqual(m["avgLossPct"], -5.0)
        self.assertAlmostEqual(m["profitFactor"], 22000 / 5000, places=3)
        self.assertFalse(m["sampleOk"])
        self.assertAlmostEqual(m["maxDrawdownPct"], round((20 - 8) / 1020 * 100, 2), places=2)
        self.assertAlmostEqual(m["totalRetPct"], 3.0, places=2)

    def test_no_loss_and_no_trade_cases(self):
        m = BT.metrics(self.mk([1.0, 2.0]), [], self.bt)
        self.assertIsNone(m["profitFactor"])
        self.assertIn("無法計算", m["profitFactorNote"])
        self.assertEqual(BT.metrics([], [], self.bt)["trades"], 0)


class Risk(unittest.TestCase):
    def setUp(self):
        self.db = V2DB.connect(":memory:")
        V2DB.migrate(self.db)

    def trig(self, sid, s="A"):
        V2DB.record_signal(self.db, sid, s, "2026-12-21", "trigger", 100, None, {})

    def kill(self, sid, s="A"):
        V2DB.record_signal(self.db, sid, s, "2026-12-21", "invalidated", 99, None, {})

    def test_max_open_plans_and_merge_same_stock(self):
        self.assertEqual(R.allow_new_entry(self.db, P, "2026-12-21")[0], True)
        self.trig("1111")
        self.trig("2222")
        ok, why = R.allow_new_entry(self.db, P, "2026-12-21", "3333")
        self.assertFalse(ok)
        self.assertIn("2 筆", why)
        self.assertTrue(R.allow_new_entry(self.db, P, "2026-12-21", "1111")[0])      # 同一檔的第二個策略不另佔名額

    def test_pause_after_two_stops(self):
        self.trig("1111")
        self.kill("1111")
        self.assertTrue(R.allow_new_entry(self.db, P, "2026-12-21", "3333")[0])
        self.trig("2222")
        self.kill("2222")
        ok, why = R.allow_new_entry(self.db, P, "2026-12-21", "3333")
        self.assertFalse(ok)
        self.assertIn("暫停", why)
        self.assertTrue(R.allow_new_entry(self.db, P, "2026-12-22", "3333")[0])      # 隔日恢復

    def test_daily_loss_limit(self):
        P2 = load_params("/none")
        P2["risk"]["pause_after_losses"] = 99
        P2["risk"]["daily_loss_limit_pct"] = 0.5
        for s in ("1111", "2222"):
            self.trig(s)
            self.kill(s)
        self.assertFalse(R.allow_new_entry(self.db, P2, "2026-12-21", "3333")[0])    # 2×0.25% = 0.5% ≥ 0.5%

    def test_position_size_requires_user_equity(self):
        self.assertIsNone(R.position_size(None, 100, 95, P)[0])
        sh, txt = R.position_size(1_000_000, 100.0, 95.0, P)
        self.assertEqual(sh, 0)                                                      # 風險 2500 元 / 5 元 = 500 股 < 1 張
        sh, _ = R.position_size(10_000_000, 100.0, 95.0, P)
        self.assertEqual(sh, 5000)


class BacktestCli(unittest.TestCase):
    def test_cli_backtest_reads_db_and_saves_run(self):
        import contextlib
        import datetime as dt
        import io
        import tempfile

        from stockcore.v2 import cli as V2CLI
        from stockcore.v2 import jobs as J
        old = os.getcwd()
        with tempfile.TemporaryDirectory() as td:
            os.chdir(td)
            path = os.path.join(td, "v2.sqlite")
            os.environ["STOCK_V2_DB"] = path
            try:
                db = V2DB.connect(path)
                V2DB.migrate(db)
                J.store_bars(db, "2330", squeeze_breakout(tail=UP), "TEST", dt.datetime(2026, 12, 18, 18, 0))
                db.close()
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    code = V2CLI.main(["backtest", "--ids", "2330", "--strategies", "A"])
                out = json.loads(buf.getvalue())
                db = V2DB.connect(path)
                n = db.execute("SELECT COUNT(*) c FROM backtest_trades").fetchone()["c"]
                db.close()
            finally:
                os.chdir(old)
                os.environ.pop("STOCK_V2_DB", None)
        self.assertEqual((code, out["ok"], out["overall"]["trades"], n), (0, True, 1, 1))
        self.assertNotIn("trades", out)


if __name__ == "__main__":
    unittest.main()
