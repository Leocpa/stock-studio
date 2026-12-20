import copy
import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import INFO_ROWS, FakeFetch, fm_price_rows, mkhttp  # noqa: E402
from test_fundamentals import Q, build, per_rows  # noqa: E402
from test_structure import from_path  # noqa: E402

from stockcore.cache import Cache  # noqa: E402
from stockcore.report import audit_numbers, build_ai_prompt, build_report, render_markdown, validate_report  # noqa: E402
from stockcore.service import DataService  # noqa: E402

NOW = dt.datetime(2026, 12, 21, 16, 0)


def redate(bars, end="2026-12-18"):
    d, out = dt.date.fromisoformat(end), []
    for b in reversed(bars):
        while d.weekday() >= 5:
            d -= dt.timedelta(days=1)
        out.append(dict(b, date=d.isoformat()))
        d -= dt.timedelta(days=1)
    return list(reversed(out))


def fm_fetch(category="stock", is_empty=False):
    path = [100, 130, 115, 175, 150, 190, 170, 185]
    bars = redate(from_path(path, per_leg=34))
    f = FakeFetch()
    f.add("TaiwanStockInfo", {"status": 200, "data": INFO_ROWS})
    f.add("TaiwanStockPrice", {"status": 200, "data": fm_price_rows(bars)})
    chips = [{"date": b["date"], "name": n, "buy": 1000 if n == "Foreign_Investor" else 100, "sell": 100} for b in bars[-30:]
             for n in ("Foreign_Investor", "Investment_Trust", "Dealer_self")]
    f.add("InstitutionalInvestorsBuySell", {"status": 200, "data": chips})
    i, b, c = build()
    rd = lambda rows: [dict(x, stock_id="2330", origin_name="") for x in rows]  # noqa: E731
    f.add("TaiwanStockFinancialStatements", {"status": 200, "data": [] if is_empty else rd(i)})
    f.add("TaiwanStockBalanceSheet", {"status": 200, "data": rd(b)})
    f.add("TaiwanStockCashFlowsStatement", {"status": 200, "data": rd(c)})
    pr = [dict(r, date=(dt.date(2026, 12, 18) - dt.timedelta(days=300 - k)).isoformat()) for k, r in enumerate(per_rows(300, 22.0))]
    f.add("TaiwanStockPER", {"status": 200, "data": pr})
    rv = [{"date": "x", "revenue_year": 2026, "revenue_month": m, "revenue": 100.0 + m} for m in range(1, 11)] + \
         [{"date": "x", "revenue_year": 2025, "revenue_month": m, "revenue": 90.0 + m} for m in range(1, 13)]
    f.add("TaiwanStockMonthRevenue", {"status": 200, "data": rv})
    f.add("TaiwanStockDividend", {"status": 200, "data": [{"year": "2025", "CashEarningsDistribution": 4.0, "CashStatutorySurplus": 0.5}]})
    return f, bars


def svc_for(f):
    return DataService(http=mkhttp(f), cache=Cache(), clock=lambda: NOW)


class Report(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f, cls.bars = fm_fetch()
        cls.env = build_report(svc_for(cls.f), "2330")

    def test_report_ok_and_complete(self):
        self.assertTrue(self.env["ok"], self.env["error"])
        r = self.env["data"]
        validate_report(r)
        self.assertEqual(r["symbol"]["id"], "2330")
        self.assertEqual(r["period"]["end"], "2026-12-18")
        self.assertEqual(len(r["sources"]), 8)
        self.assertTrue(all(s["ok"] for s in r["sources"]))
        self.assertTrue(r["keyLevels"]["support"] or r["keyLevels"]["resistance"])
        self.assertIn("conditions", r["bullCase"])
        self.assertGreater(len(r["risks"]), 2)
        self.assertIsNotNone(r["fundamentals"])
        self.assertEqual(r["fundamentals"]["ttm"]["eps"], 5.8)

    def test_indicators_come_from_python_not_ai(self):
        r = self.env["data"]
        L = r["indicators"]["latest"]
        for k in ("sma5", "sma20", "sma60", "sma120", "rsi14", "adx", "macd.dif", "bb.upper", "vwap20"):
            self.assertIsNotNone(L[k], k)
        closes = [b["close"] for b in self.bars]
        self.assertAlmostEqual(L["sma20"], sum(closes[-20:]) / 20, places=3)

    def test_structure_detects_wave_candidates(self):
        r = self.env["data"]
        self.assertTrue(r["elliott"]["candidates"])
        self.assertIn("艾略特計數具主觀性", r["elliott"]["disclaimer"])
        for c in r["elliott"]["candidates"]:
            self.assertIn("price", c["invalidation"])

    def test_markdown_has_required_sections(self):
        md = render_markdown(self.env["data"])
        for h in ("## 資料來源", "## 關鍵價位", "## 多空情境", "### 多方情境", "### 空方情境", "## 風險", "## 資料品質", "資料期間"):
            self.assertIn(h, md)
        self.assertIn("不構成投資建議", md)

    def test_validate_rejects_incomplete(self):
        for key in ("sources", "keyLevels", "risks", "bullCase", "bearCase", "period", "dataQuality"):
            bad = copy.deepcopy(self.env["data"])
            bad[key] = None
            with self.assertRaises(ValueError, msg=key):
                validate_report(bad)
        bad = copy.deepcopy(self.env["data"])
        bad["bullCase"].pop("invalidation")
        with self.assertRaises(ValueError):
            validate_report(bad)
        bad = copy.deepcopy(self.env["data"])
        for s in bad["sources"]:
            s["ok"] = False
        with self.assertRaises(ValueError):
            validate_report(bad)

    def test_audit_numbers(self):
        r = self.env["data"]
        close = r["keyLevels"]["close"]
        good = "收盤價為 %s，本益比 %s。" % (close, r["fundamentals"]["valuation"]["per"])
        self.assertEqual(audit_numbers(r, good)["unverified"], [])
        bad = good + " 目標價 98765.43 元，預估 EPS 777.77。"
        a = audit_numbers(r, bad)
        self.assertEqual(sorted(a["unverified"]), ["777.77", "98765.43"])
        self.assertEqual(audit_numbers(r, "2026-12-18 的資料，共 3 項")["unverified"], [])  # 日期、小整數不稽核
        md = render_markdown(r, bad, a)
        self.assertIn("無法對應到程式計算結果", md)

    def test_ai_prompt_contains_rules_and_data_only(self):
        p = build_ai_prompt(self.env["data"])
        self.assertIn("不得自行計算", p)
        self.assertIn("資料來源與期間", p)
        self.assertIn(str(self.env["data"]["keyLevels"]["close"]), p)


class Variants(unittest.TestCase):
    def test_etf_skips_fundamentals(self):
        f, _ = fm_fetch()
        env = build_report(svc_for(f), "0050")
        self.assertTrue(env["ok"], env["error"])
        self.assertIsNone(env["data"]["fundamentals"])
        self.assertEqual(len(env["data"]["sources"]), 2)
        self.assertFalse(any("TaiwanStockFinancialStatements" in u for u in f.urls()))

    def test_failed_dataset_is_reported_not_hidden(self):
        f, _ = fm_fetch()
        f.routes.insert(0, ("TaiwanStockMonthRevenue", {"status": 402, "msg": "limit", "data": []}, 200, None))
        env = build_report(svc_for(f), "2330")
        self.assertTrue(env["ok"])
        dq = env["data"]["dataQuality"]
        self.assertIn("月營收", dq["datasetsFailed"])
        self.assertFalse(dq["ok"])
        self.assertIn("MonthRevenue", env["data"]["fundamentals"]["quality"]["missing"])
        self.assertIn("❌ 取得失敗", render_markdown(env["data"]))

    def test_no_price_no_report(self):
        f, _ = fm_fetch()
        f.routes.insert(0, ("TaiwanStockPrice", {"status": 402, "msg": "limit", "data": []}, 200, None))
        f.routes.insert(1, ("STOCK_DAY", {}, 500, None))
        env = build_report(svc_for(f), "2330")
        self.assertFalse(env["ok"])
        self.assertIsNone(env["data"])

    def test_too_few_bars(self):
        f, bars = fm_fetch()
        f.routes.insert(0, ("TaiwanStockPrice", {"status": 200, "data": fm_price_rows(bars[-10:])}, 200, None))
        env = build_report(svc_for(f), "2330")
        self.assertEqual(env["error"]["code"], "insufficient")

    def test_unknown_symbol(self):
        f, _ = fm_fetch()
        self.assertEqual(build_report(svc_for(f), "!!")["error"]["code"], "not_found")


if __name__ == "__main__":
    unittest.main()


class Chart(unittest.TestCase):
    def test_series_payload_aligned_and_python_computed(self):
        f, bars = fm_fetch()
        env = build_report(svc_for(f), "2330", with_series=True)
        c = env["data"]["chart"]
        n = c["n"]
        for k in ("dates", "open", "high", "low", "close", "volume"):
            self.assertEqual(len(c[k]), n)
        for k in ("sma5", "sma20", "sma60", "sma120", "rsi14", "adx", "vwap20"):
            self.assertEqual(len(c["series"][k]), n, k)
        for k in ("dif", "signal", "hist"):
            self.assertEqual(len(c["series"]["macd"][k]), n)
        for k in ("upper", "mid", "lower"):
            self.assertEqual(len(c["series"]["bb"][k]), n)
        # 序列最後一點必須等於報告的 latest 值
        L = env["data"]["indicators"]["latest"]
        self.assertAlmostEqual(c["series"]["sma20"][-1], L["sma20"], places=3)
        self.assertAlmostEqual(c["series"]["rsi14"][-1], L["rsi14"], places=3)
        self.assertNotIn("chart", build_report(svc_for(f), "2330")["data"])
