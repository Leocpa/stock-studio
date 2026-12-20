import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers  # noqa: F401,E402

from stockcore.fundamentals import analyze_fundamentals, decumulate  # noqa: E402

Q = ["2024-12-31", "2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]


def rows(type_, d):
    return [{"date": k, "type": type_, "value": v} for k, v in d.items()]


def build(with_cf=True):
    rev = dict(zip(Q, [100, 100, 110, 120, 130, 140, 150, 160]))
    gp = {k: v * 0.5 for k, v in rev.items()}
    oi = {k: v * 0.4 for k, v in rev.items()}
    ni = {k: v * 0.3 for k, v in rev.items()}
    eps = dict(zip(Q, [1.0, 1.0, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6]))
    is_ = rows("Revenue", rev) + rows("GrossProfit", gp) + rows("OperatingIncome", oi) + rows(
        "EquityAttributableToOwnersOfParent", ni) + rows("EPS", eps)
    eq = {k: 1000 + 10 * i for i, k in enumerate(Q)}
    bs = rows("EquityAttributableToOwnersOfParent", eq) + rows("TotalAssets", {k: 2000 for k in Q}) + rows(
        "Liabilities", {k: 800 for k in Q}) + rows("CurrentAssets", {k: 900 for k in Q}) + rows("CurrentLiabilities", {k: 450 for k in Q})
    # 累計現金流：每季 CFO 為 50、資本支出 -20
    cfo_ytd, cap_ytd = {}, {}
    for k in Q:
        qn = (int(k[5:7]) // 3)
        cfo_ytd[k], cap_ytd[k] = 50 * qn, -20 * qn
    cf = rows("CashFlowsFromOperatingActivities", cfo_ytd) + rows("PropertyAndPlantAndEquipment", cap_ytd) if with_cf else []
    return is_, bs, cf


def per_rows(n=300, last=20.0):
    return [{"date": "2025-%03d" % i, "PER": 10 + 10 * i / n if i < n - 1 else last, "PBR": 2.0, "dividend_yield": 2.0} for i in range(n)]


class Fund(unittest.TestCase):
    def test_annual_only_complete_years_and_hand_checked(self):
        i, b, c = build()
        r = analyze_fundamentals(i, b, c, per_rows(), [], [], price=60.0)
        self.assertEqual([a["year"] for a in r["annual"]], [2025])  # 2024 只有 Q4、2026 只有 3 季 → 不列
        a = r["annual"][0]
        self.assertEqual(a["eps"], 4.6)  # 1.0+1.1+1.2+1.3
        self.assertEqual((a["grossMargin"], a["opMargin"], a["netMargin"], a["debtRatio"]), (50.0, 40.0, 30.0, 40.0))
        # ROE = 0.3×(100+110+120+130)=138 ÷ 平均權益 (2025-12-31: 1040, 2024-12-31: 1000 → 1020)
        self.assertEqual(a["roe"], round(138 / 1020 * 100, 1))


    def test_core_numbers(self):
        i, b, c = build()
        rv = [{"year": 2026, "month": m, "revenue": 100.0 + m} for m in range(1, 11)] + [{"year": 2025, "month": m, "revenue": 90.0 + m} for m in range(1, 13)]
        r = analyze_fundamentals(i, b, c, per_rows(), rv, [], price=60.0)
        self.assertTrue(r["ok"])
        self.assertEqual(r["ttm"]["eps"], round(1.3 + 1.4 + 1.5 + 1.6, 2))
        last = r["quarters"][-1]
        self.assertEqual(last["grossMarginPct"], 50.0)
        self.assertEqual(last["operatingMarginPct"], 40.0)
        self.assertEqual(last["netMarginPct"], 30.0)
        self.assertEqual(last["revenueYoyPct"], round((160 / 120 - 1) * 100, 2))
        self.assertEqual(last["epsYoyPct"], round((1.6 / 1.2 - 1) * 100, 2))
        # ROE：近四季淨利 = 0.3×(130+140+150+160)=174；平均權益 = (期末 1070 + 一年前 1030)/2 = 1050
        self.assertEqual(r["roe"]["pct"], round(174 / 1050 * 100, 2))
        self.assertEqual(r["cashflow"]["cfoTtm"], 200)
        self.assertEqual(r["cashflow"]["capexTtm"], -80)
        self.assertEqual(r["cashflow"]["fcfTtm"], 120)
        self.assertEqual(r["balance"]["debtRatioPct"], 40.0)
        self.assertEqual(r["balance"]["currentRatio"], 2.0)
        self.assertEqual(r["monthlyRevenue"]["latestMonth"], "2026-10")
        self.assertEqual(r["monthlyRevenue"]["yoyPct"], round((110 / 100 - 1) * 100, 2))
        self.assertIsNotNone(r["monthlyRevenue"]["ytdYoyPct"])

    def test_valuation_percentile_and_eps_check(self):
        i, b, c = build()
        r = analyze_fundamentals(i, b, c, per_rows(300, last=20.0), None, None, price=60.0)
        v = r["valuation"]
        self.assertEqual(v["per"], 20.0)
        self.assertGreaterEqual(v["perPercentile"], 99)
        self.assertEqual(v["impliedEpsFromPer"], 3.0)
        self.assertFalse(v["epsTtmCheck"]["ok"])  # TTM EPS 5.8 vs 隱含 3.0
        self.assertIn("eps_per_mismatch", [w["code"] for w in r["quality"]["warnings"]])
        r2 = analyze_fundamentals(i, b, c, per_rows(300, last=20.0), None, None, price=116.0)  # 116/20=5.8
        self.assertTrue(r2["valuation"]["epsTtmCheck"]["ok"])

    def test_short_per_history_no_percentile(self):
        i, b, c = build()
        r = analyze_fundamentals(i, b, c, per_rows(50), None, None, price=60)
        self.assertIsNone(r["valuation"]["perPercentile"])
        self.assertIn("per_history_short", [w["code"] for w in r["quality"]["warnings"]])

    def test_missing_cashflow_is_none_not_zero(self):
        i, b, c = build(with_cf=False)
        r = analyze_fundamentals(i, b, c)
        self.assertIsNone(r["cashflow"]["fcfTtm"])
        self.assertIn("CashFlowsFromOperatingActivities", r["quality"]["missing"])

    def test_financial_company_without_gross_profit(self):
        i, b, c = build()
        i = [x for x in i if x["type"] not in ("GrossProfit", "OperatingIncome")]
        r = analyze_fundamentals(i, b, c)
        self.assertTrue(r["ok"])
        self.assertIsNone(r["quarters"][-1]["grossMarginPct"])
        self.assertIn("GrossProfit", r["quality"]["missing"])

    def test_non_consecutive_quarters_no_ttm(self):
        i, b, c = build()
        i = [x for x in i if not (x["type"] == "EPS" and x["date"] == "2026-03-31")]
        r = analyze_fundamentals(i, b, c)
        self.assertIsNone(r["ttm"]["eps"])
        self.assertIn("ttm_unavailable", [w["code"] for w in r["quality"]["warnings"]])

    def test_decumulate(self):
        d = decumulate({"2025-03-31": 10, "2025-06-30": 25, "2025-09-30": 45, "2025-12-31": 70, "2026-06-30": 30})
        self.assertEqual([d[k] for k in ("2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31")], [10, 15, 20, 25])
        self.assertIsNone(d["2026-06-30"])  # 缺 2026-03-31，不能還原

    def test_empty_income_statement(self):
        r = analyze_fundamentals([], [], [])
        self.assertFalse(r["ok"])


if __name__ == "__main__":
    unittest.main()
