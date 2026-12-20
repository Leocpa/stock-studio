import datetime as dt
import json
import os
import tempfile
import unittest

from helpers import INFO_ROWS, FakeFetch, bars, fm_price_rows, mkhttp, twse_month_json

from stockcore import config
from stockcore.cache import Cache
from stockcore.http import Http, SourceError
from stockcore.service import DataService
from stockcore.session import classify_quote, expected_last_trading_date, session_of
from stockcore.sources.finmind import FinMind
from stockcore.sources.mis import MIS
from stockcore.sources.tpex import TPEx
from stockcore.sources.twse import TWSE, roc_to_iso
from stockcore.symbols import Resolver, classify
from stockcore.validate import clean_bars, reconcile

TW = lambda s: dt.datetime.strptime(s, "%Y-%m-%d %H:%M:%S" if s.count(":") == 2 else "%Y-%m-%d %H:%M")  # noqa: E731


class Symbols(unittest.TestCase):
    def test_classify(self):
        for code, cat in [("2330", "stock"), ("0050", "etf"), ("00878", "etf"), ("00679B", "etf"), ("2882A", "preferred"),
                          ("020000", "etn"), ("037123", "warrant"), ("9103", "tdr"), ("TX", "futures"), ("TAIEX", "index"),
                          ("ABC$", "unknown")]:
            self.assertEqual(classify(code), cat, code)

    def test_resolve_with_info(self):
        r = Resolver(INFO_ROWS)
        self.assertEqual(r.resolve("2330")["market"], "twse")
        self.assertEqual(r.resolve("6488")["market"], "tpex")
        self.assertEqual(r.resolve("0050")["category"], "etf")
        self.assertEqual(r.resolve("台積電")["id"], "2330")
        self.assertEqual(r.resolve(" ２３３０ ")["id"], "2330")  # 全形
        self.assertEqual(r.resolve("6488.TWO")["market"], "tpex")
        self.assertEqual(r.resolve("2330.TW")["confidence"], "suffix")
        self.assertEqual(r.resolve("環球")["id"], "6488")  # 唯一模糊比對
        self.assertEqual(r.resolve("金")["confidence"], "ambiguous")
        self.assertEqual(len(r.resolve("金")["candidates"]), 2)
        self.assertIsNone(r.resolve(""))

    def test_resolve_without_info_uses_format(self):
        r = Resolver([]).resolve("2330")
        self.assertEqual((r["market"], r["category"], r["confidence"]), (None, "stock", "format"))


class Config(unittest.TestCase):
    def test_token_file_and_redact(self):
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJ1c2VyIjoidGVzdCJ9.abcdefghijklmnop"
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "Finmind api金鑰.txt"), "w", encoding="utf-8").write("我的金鑰：\n" + jwt + "\n")
            os.environ.pop("FINMIND_TOKEN", None)
            self.assertEqual(config.get_secret("FINMIND_TOKEN", (d,)), jwt)
        os.environ["FINMIND_TOKEN"] = jwt
        try:
            out = config.redact("GET /x?token=%s Bearer %s %s" % (jwt, jwt, jwt))
            self.assertNotIn(jwt, out)
        finally:
            del os.environ["FINMIND_TOKEN"]

    def test_env_file_does_not_override(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, ".env")
            open(p, "w").write("# c\nFOO_X=1\nBAR_X='two'\n")
            os.environ["FOO_X"] = "keep"
            self.assertEqual(config.load_env(p), 1)
            self.assertEqual((os.environ["FOO_X"], os.environ["BAR_X"]), ("keep", "two"))


class HttpCache(unittest.TestCase):
    def test_no_retry_on_4xx_retry_on_5xx(self):
        f = FakeFetch().add("a.test/x", {}, 404)
        with self.assertRaises(SourceError):
            mkhttp(f).get("https://a.test/x")
        self.assertEqual(len(f.calls), 1)
        f2 = FakeFetch().add("b.test/x", {}, 503)
        with self.assertRaises(SourceError):
            mkhttp(f2).get("https://b.test/x")
        self.assertEqual(len(f2.calls), 2)

    def test_limit_and_network(self):
        with self.assertRaises(SourceError) as c:
            mkhttp(FakeFetch().add("c.test", {}, 402)).get("https://c.test/")
        self.assertEqual(c.exception.code, "limit")
        with self.assertRaises(SourceError) as c:
            mkhttp(FakeFetch().add("d.test", exc=OSError("boom"))).get("https://d.test/")
        self.assertEqual(c.exception.code, "network")

    def test_cache_ttl_and_stale(self):
        t = [1000.0]
        c = Cache(clock=lambda: t[0])
        c.set("k", {"a": 1})
        self.assertTrue(c.get("k", 60)[2])
        t[0] += 120
        self.assertEqual(c.get("k", 60)[0], None)
        v, age, fresh = c.get("k", 60, allow_stale=True)
        self.assertEqual((v, fresh, int(age)), ({"a": 1}, False, 120))


class Validate(unittest.TestCase):
    def test_clean_basic(self):
        bs = bars(30)
        good, rep = clean_bars(bs, TW("2026-12-20 12:00"))
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["stats"]["rows"], 30)

    def test_drops_bad_rows(self):
        bs = bars(10)
        bs[2]["high"] = bs[2]["low"] - 1  # ohlc 不一致
        bs[3].update(open=0, high=0, low=0, volume=0)  # 無成交（停牌）
        bs[4]["volume"] = -5
        bs[5] = dict(bs[5], date="2026-13-40")
        good, rep = clean_bars(bs)
        reasons = sorted(d["reason"] for d in rep["dropped"])
        self.assertEqual(reasons, ["bad_date", "bad_volume", "no_trade", "ohlc_inconsistent"])
        self.assertEqual(len(good), 6)

    def test_duplicates_gap_jump(self):
        bs = bars(5) + [dict(bars(5)[-1])]
        far = dict(bars(1)[0], date="2027-02-01", close=300.0, open=299.0, high=301.0, low=298.0)
        _, rep = clean_bars(bs + [far])
        codes = {w["code"] for w in rep["warnings"]}
        self.assertIn("duplicate_date", codes)
        self.assertIn("gap", codes)
        b2 = bars(3)
        b2.append(dict(b2[-1], date="2026-11-09", open=130.0, high=131.0, low=129.0, close=130.0))
        _, rep2 = clean_bars(b2)
        self.assertIn("jump_over_limit", {w["code"] for w in rep2["warnings"]})

    def test_stale_and_provisional(self):
        bs = bars(10, "2026-10-01")
        _, rep = clean_bars(bs, TW("2026-12-20 12:00"))
        self.assertIn("stale", {w["code"] for w in rep["warnings"]})
        today = dt.date(2026, 12, 18)  # 週五
        bs = bars(3, "2026-12-16") + [dict(bars(1)[0], date=today.isoformat())]
        good, rep = clean_bars(bs, TW("2026-12-18 11:00"))
        self.assertTrue(good[-1].get("provisional"))
        self.assertTrue(rep["stats"]["provisional"])
        good, _ = clean_bars(bs, TW("2026-12-18 15:00"))
        self.assertFalse(good[-1].get("provisional"))

    def test_no_rows_is_error(self):
        _, rep = clean_bars([])
        self.assertFalse(rep["ok"])

    def test_reconcile(self):
        a, b = bars(10), bars(10, source="TWSE")
        self.assertTrue(reconcile(a, b)["ok"])
        b[3]["close"] *= 1.05
        r = reconcile(a, b)
        self.assertFalse(r["ok"])
        self.assertEqual(r["mismatchCount"], 1)


class Session(unittest.TestCase):
    def test_sessions(self):
        self.assertEqual(session_of(TW("2026-12-21 09:30")), "open")
        self.assertEqual(session_of(TW("2026-12-21 08:45")), "preopen")
        self.assertEqual(session_of(TW("2026-12-21 14:00")), "closed")
        self.assertEqual(session_of(TW("2026-12-20 10:00")), "weekend")

    def test_quote_classification(self):
        now = TW("2026-12-21 10:00")
        live = classify_quote("20261221", "09:59:50", 100.0, now)
        self.assertTrue(live["isRealtime"])
        self.assertEqual(live["label"], "即時")
        old = classify_quote("20261221", "09:50:00", 100.0, now)
        self.assertFalse(old["isRealtime"])
        self.assertIn("延遲", old["label"])
        after = classify_quote("20261221", "13:30:00", 100.0, TW("2026-12-21 15:00"))
        self.assertFalse(after["isRealtime"])
        self.assertEqual(after["label"], "收盤價（非即時）")
        yday = classify_quote("20261218", "13:30:00", 100.0, now)
        self.assertFalse(yday["isRealtime"])
        self.assertIn("前一交易日", yday["label"])
        self.assertEqual(classify_quote("20261221", "09:59:59", None, now)["label"], "尚無成交")

    def test_expected_last(self):
        self.assertEqual(expected_last_trading_date(TW("2026-12-21 10:00")), dt.date(2026, 12, 18))  # 週一盤中→上週五
        self.assertEqual(expected_last_trading_date(TW("2026-12-21 15:00")), dt.date(2026, 12, 21))


class Sources(unittest.TestCase):
    def test_roc(self):
        self.assertEqual(roc_to_iso("115/12/01"), "2026-12-01")
        self.assertEqual(roc_to_iso("2026/12/01"), "2026-12-01")
        self.assertIsNone(roc_to_iso("abc"))

    def test_twse_stock_day(self):
        bs = bars(5, "2026-12-01")
        f = FakeFetch().add("STOCK_DAY", twse_month_json(bs))
        rows = TWSE(mkhttp(f)).price("2330", "2026-12-01", "2026-12-31")
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[0]["date"], "2026-12-01")
        self.assertAlmostEqual(rows[0]["close"], bs[0]["close"])
        self.assertEqual(rows[0]["volume"], 1_000_000.0)

    def test_twse_no_data_is_empty_not_error(self):
        f = FakeFetch().add("STOCK_DAY", {"stat": "很抱歉，沒有符合條件的資料!"})
        self.assertEqual(TWSE(mkhttp(f)).price("9999", "2026-12-01", "2026-12-31"), [])

    def test_twse_field_rename_is_format_error(self):
        f = FakeFetch().add("STOCK_DAY", {"stat": "OK", "fields": ["X", "Y"], "data": [["1", "2"]]})
        with self.assertRaises(SourceError) as c:
            TWSE(mkhttp(f)).stock_day("2330", 2026, 12)
        self.assertEqual(c.exception.code, "format")

    def test_tpex_new_and_old(self):
        new = {"stat": "ok", "tables": [{"fields": ["日期", "成交仟股", "成交仟元", "開盤", "最高", "最低", "收盤", "漲跌", "成交筆數"],
                                         "data": [["115/12/01", "1,000", "100,000", "100.0", "101.0", "99.0", "100.5", "+0.5", "800"]]}]}
        r = TPEx(mkhttp(FakeFetch().add("tradingStock", new))).price("6488", "2026-12-01", "2026-12-31")
        self.assertEqual((r[0]["volume"], r[0]["turnover"], r[0]["close"]), (1_000_000.0, 100_000_000.0, 100.5))
        lots = {"stat": "ok", "tables": [{"fields": ["日 期", "成交張數", "成交仟元", "開盤", "最高", "最低", "收盤", "漲跌", "成交筆數"],
                                          "data": [["115/12/01", "8,977", "5,456,109", "618.00", "618.00", "584.00", "618.00", "56.00", "12,314"]]}]}
        r = TPEx(mkhttp(FakeFetch().add("tradingStock", lots))).price("6488", "2026-12-01", "2026-12-31")
        self.assertEqual((r[0]["volume"], r[0]["turnover"], r[0]["trades"]), (8_977_000.0, 5_456_109_000.0, 12314.0))
        old = {"aaData": [["115/12/02", "2,000", "300,000", "150.0", "152.0", "149.0", "151.0", "+1.0", "1,500"]]}
        f = FakeFetch().add("tradingStock", {}, 404).add("st43_result", old)
        r = TPEx(mkhttp(f)).price("6488", "2026-12-01", "2026-12-31")
        self.assertEqual((r[0]["date"], r[0]["volume"], r[0]["trades"]), ("2026-12-02", 2_000_000.0, 1500.0))

    def test_finmind_price_and_auth_header(self):
        bs = bars(3)
        f = FakeFetch().add("TaiwanStockPrice", {"status": 200, "msg": "success", "data": fm_price_rows(bs)})
        fm = FinMind(mkhttp(f), token="SECRETTOKEN123456")
        rows = fm.price("2330", "2026-11-01")
        self.assertEqual(rows[0]["volume"], 1_000_000.0)
        self.assertEqual(f.calls[0]["headers"]["Authorization"], "Bearer SECRETTOKEN123456")
        self.assertNotIn("SECRETTOKEN", f.calls[0]["url"])  # token 不進網址

    def test_finmind_limit_error(self):
        f = FakeFetch().add("finmind", {"status": 402, "msg": "Requests reach the upper limit", "data": []})
        with self.assertRaises(SourceError) as c:
            FinMind(mkhttp(f)).price("2330", "2026-01-01")
        self.assertEqual(c.exception.code, "limit")

    def test_finmind_institutional_and_revenue(self):
        rows = [{"date": "2026-12-01", "name": n, "buy": b, "sell": s} for n, b, s in
                [("Foreign_Investor", 500, 200), ("Foreign_Dealer_Self", 10, 0), ("Investment_Trust", 100, 300),
                 ("Dealer_self", 50, 10), ("Dealer_Hedging", 5, 15)]]
        f = FakeFetch().add("InstitutionalInvestorsBuySell", {"status": 200, "data": rows})
        r = FinMind(mkhttp(f)).institutional("2330", "2026-12-01")
        self.assertEqual((r[0]["foreign"], r[0]["trust"], r[0]["dealer"], r[0]["total"]), (310, -200, 30, 140))
        rev = [{"date": "2025-11-01", "revenue_year": 2025, "revenue_month": 10, "revenue": 100.0},
               {"date": "2026-11-01", "revenue_year": 2026, "revenue_month": 10, "revenue": 130.0}]
        f = FakeFetch().add("MonthRevenue", {"status": 200, "data": rev})
        r = FinMind(mkhttp(f)).revenue("2330", "2025-01-01")
        self.assertEqual(r[1]["yoyPct"], 30.0)
        self.assertIsNone(r[0]["yoyPct"])

    def test_t86_real_field_names(self):
        fields = ["證券代號", "證券名稱", "外陸資買進股數(不含外資自營商)", "外陸資賣出股數(不含外資自營商)",
                  "外陸資買賣超股數(不含外資自營商)", "外資自營商買進股數", "外資自營商賣出股數", "外資自營商買賣超股數",
                  "投信買進股數", "投信賣出股數", "投信買賣超股數", "自營商買賣超股數", "自營商買進股數(自行買賣)",
                  "自營商賣出股數(自行買賣)", "自營商買賣超股數(自行買賣)", "自營商買進股數(避險)", "自營商賣出股數(避險)",
                  "自營商買賣超股數(避險)", "三大法人買賣超股數"]
        row = ["2330", "台積電"] + ["0"] * 17
        row[4], row[7], row[10], row[11], row[18] = "1,000", "50", "-200", "30", "880"
        f = FakeFetch().add("T86", {"stat": "OK", "fields": fields, "data": [row]})
        r = TWSE(mkhttp(f)).institutional_day("2026-12-18")["2330"]
        self.assertEqual((r["foreign"], r["trust"], r["dealer"], r["total"]), (1050, -200, 30, 880))

    def test_mis_skips_empty_rows(self):
        j = {"msgArray": [{"c": "2330", "ex": "tse", "z": "1.0", "y": "1.0", "d": "20261218", "t": "13:30:00"}, {}, {"c": ""}]}
        m = MIS(client=mkhttp(FakeFetch().add("getStockInfo", j)), clock=lambda: TW("2026-12-21 10:00"))
        self.assertEqual([q["id"] for q in m.quotes(["2330"])], ["2330"])

    def test_mis_never_substitutes_prev_for_price(self):
        j = {"msgArray": [{"c": "2330", "n": "台積電", "ex": "tse", "z": "-", "y": "1000.0000", "o": "-", "h": "-", "l": "-",
                           "v": "0", "b": "999.0000_998.0000_", "a": "1001.0000_", "d": "20261221", "t": "08:59:00",
                           "u": "1100.0000", "w": "900.0000"}]}
        f = FakeFetch().add("getStockInfo", j)
        m = MIS(client=mkhttp(f), clock=lambda: TW("2026-12-21 08:59"))
        q = m.quotes(["2330"])[0]
        self.assertIsNone(q["price"])  # 不用昨收或中間價
        self.assertFalse(q["isRealtime"])
        self.assertEqual(q["prevClose"], 1000.0)


class LegacyRelay(unittest.TestCase):
    def test_flags(self):
        import realtime_proxy as rp
        real = rp._tw_now
        try:
            rp._tw_now = lambda: dt.datetime(2026, 12, 21, 10, 0).timetuple()
            self.assertTrue(rp._rt_flags("20261221", "09:59:30", 100.0)["isRealtime"])
            self.assertFalse(rp._rt_flags("20261221", "09:50:00", 100.0)["isRealtime"])
            self.assertFalse(rp._rt_flags("20261218", "13:30:00", 100.0)["isRealtime"])
            self.assertFalse(rp._rt_flags("20261221", "09:59:59", None)["isRealtime"])
            rp._tw_now = lambda: dt.datetime(2026, 12, 21, 15, 0).timetuple()
            f = rp._rt_flags("20261221", "13:30:00", 100.0)
            self.assertEqual((f["isRealtime"], f["label"]), (False, "收盤價（非即時）"))
        finally:
            rp._tw_now = real


class Service(unittest.TestCase):
    def svc(self, f, now="2026-12-21 16:00", token=None):
        return DataService(http=mkhttp(f), cache=Cache(), token=token, clock=lambda: TW(now),
                           mis=MIS(client=mkhttp(f), clock=lambda: TW(now)))

    def base_fetch(self):
        return FakeFetch().add("TaiwanStockInfo", {"status": 200, "data": INFO_ROWS})

    def test_history_finmind_ok_and_cached(self):
        bs = bars(40, "2026-10-26")
        f = self.base_fetch().add("TaiwanStockPrice", {"status": 200, "data": fm_price_rows(bs)})
        s = self.svc(f)
        r = s.history("2330", "2026-10-01", "2026-12-21")
        self.assertTrue(r["ok"])
        self.assertEqual(r["meta"]["source"], "FinMind")
        self.assertEqual(r["data"]["symbol"]["market"], "twse")
        n = len(f.calls)
        r2 = s.history("2330", "2026-10-01", "2026-12-21")
        self.assertTrue(r2["meta"]["cached"])
        self.assertEqual(len(f.calls), n)  # 第二次沒打上游

    def test_history_falls_back_to_official(self):
        bs = bars(10, "2026-12-01")
        f = (self.base_fetch().add("TaiwanStockPrice", {"status": 402, "msg": "limit", "data": []})
             .add("STOCK_DAY", twse_month_json(bs)))
        r = self.svc(f).history("2330", "2026-12-01", "2026-12-21")
        self.assertTrue(r["ok"])
        self.assertEqual(r["meta"]["source"], "TWSE")
        self.assertEqual(r["meta"]["attempts"][0]["error"]["code"], "limit")

    def test_otc_uses_tpex_first(self):
        new = {"stat": "ok", "tables": [{"fields": ["日期", "成交仟股", "成交仟元", "開盤", "最高", "最低", "收盤", "漲跌", "成交筆數"],
                                         "data": [["115/12/01", "1,000", "100,000", "100.0", "101.0", "99.0", "100.5", "+0.5", "800"]]}]}
        f = self.base_fetch().add("TaiwanStockPrice", {"status": 402, "msg": "limit", "data": []}).add("tradingStock", new)
        r = self.svc(f).history("6488", "2026-12-01", "2026-12-21")
        self.assertEqual(r["meta"]["source"], "TPEx")
        self.assertFalse(any("twse.com.tw" in u and "STOCK_DAY" in u for u in f.urls()))

    def test_all_sources_fail_no_fake_data(self):
        f = self.base_fetch().add("TaiwanStockPrice", {"status": 402, "msg": "limit", "data": []}).add(
            "STOCK_DAY", {}, 500).add("tradingStock", {}, 500).add("st43_result", {}, 500)
        r = self.svc(f).history("2330", "2026-12-01", "2026-12-21")
        self.assertFalse(r["ok"])
        self.assertIsNone(r["data"])
        self.assertEqual(r["error"]["code"], "no_data")
        self.assertGreaterEqual(len(r["meta"]["attempts"]), 2)

    def test_stale_cache_served_when_upstream_down(self):
        t = [0.0]
        cache = Cache(clock=lambda: t[0])
        bs = bars(40, "2026-10-26")
        f = self.base_fetch().add("TaiwanStockPrice", {"status": 200, "data": fm_price_rows(bs)})
        s = DataService(http=mkhttp(f), cache=cache, clock=lambda: TW("2026-12-21 16:00"))
        s.history("2330", "2026-10-01", "2026-12-21")
        t[0] += 10 * 3600
        f.routes.insert(0, ("finmind", {}, 500, None))
        f.routes.insert(1, ("STOCK_DAY", {}, 500, None))
        r = s.history("2330", "2026-10-01", "2026-12-21")
        self.assertTrue(r["ok"])
        self.assertTrue(r["meta"]["stale"])

    def test_symbol_ambiguous_and_missing(self):
        s = self.svc(self.base_fetch())
        self.assertEqual(s.symbol("金")["error"]["code"], "ambiguous")
        self.assertEqual(s.symbol("!!")["error"]["code"], "not_found")
        self.assertEqual(s.history("0000000000")["ok"], False)

    def test_futures_not_supported_for_history(self):
        self.assertEqual(self.svc(self.base_fetch()).history("TX")["error"]["code"], "unsupported")

    def test_crosscheck_detects_mismatch(self):
        bs = bars(10, "2026-12-01")
        bad = [dict(b) for b in bs]
        for k in ("open", "high", "low", "close"):
            bad[4][k] *= 1.1
        f = (self.base_fetch().add("TaiwanStockPrice", {"status": 200, "data": fm_price_rows(bad)})
             .add("STOCK_DAY", twse_month_json(bs)))
        r = self.svc(f).crosscheck("2330", "2026-12-01", "2026-12-31")
        self.assertTrue(r["ok"])
        self.assertFalse(r["data"]["ok"])
        self.assertEqual(r["data"]["mismatchCount"], 1)

    def test_crosscheck_tpex_volume_tolerance(self):
        bs = bars(10, "2026-12-01")
        fm = [dict(b, volume=b["volume"] * 1.04) for b in bs]  # FinMind 含零股，略大於官方「張」
        tp = {"stat": "ok", "tables": [{"fields": ["日 期", "成交張數", "成交仟元", "開盤", "最高", "最低", "收盤", "漲跌", "筆數"],
                                        "data": [["%d/%s/%s" % (int(b["date"][:4]) - 1911, b["date"][5:7], b["date"][8:]),
                                                  "1,000", "100,000", str(b["open"]), str(b["high"]), str(b["low"]),
                                                  str(b["close"]), "0", "900"] for b in bs]}]}
        f = (self.base_fetch().add("TaiwanStockPrice", {"status": 200, "data": fm_price_rows(fm)}).add("tradingStock", tp))
        r = self.svc(f).crosscheck("6488", "2026-12-01", "2026-12-31")
        self.assertTrue(r["ok"] and r["data"]["ok"], r)
        self.assertEqual(r["data"]["volumeTolerancePct"], 6.0)

    def test_quote_after_hours_is_not_realtime(self):
        j = {"msgArray": [{"c": "2330", "n": "台積電", "ex": "tse", "z": "1000.0000", "y": "995.0000", "o": "996.0000",
                           "h": "1001.0000", "l": "995.0000", "v": "30000", "b": "1000.0000_", "a": "1001.0000_",
                           "d": "20261221", "t": "13:30:00", "u": "1100.0000", "w": "900.0000"}]}
        f = self.base_fetch().add("getStockInfo", j)
        r = self.svc(f, "2026-12-21 16:00").quote(["2330"])
        self.assertTrue(r["ok"])
        self.assertFalse(r["data"][0]["isRealtime"])
        self.assertFalse(r["meta"]["realtimeAny"])
        self.assertEqual(r["data"][0]["label"], "收盤價（非即時）")
        r2 = self.svc(f, "2026-12-21 13:30").quote(["2330"])  # 剛收盤 (13:30 closing_auction，資料新)
        self.assertTrue(r2["data"][0]["isRealtime"])

    # ---------- FinMind 即時快照（需 Sponsor） ----------
    def _snap(self, close="1000", date="2026-12-21 10:00:00.000000", sid="2330"):
        return {"status": 200, "data": [{"stock_id": sid, "date": date, "open": 996, "high": 1001, "low": 995,
                                         "close": close, "change_price": 5, "change_rate": 0.5, "buy_price": 999,
                                         "sell_price": 1000, "total_volume": 30000, "yesterday_close": 995,
                                         "limit_up": 1090, "limit_down": 900, "TickType": 1}]}

    def test_finmind_snapshot_live_only_when_fresh_in_session(self):
        f = self.base_fetch().add("taiwan_stock_tick_snapshot", self._snap(date="2026-12-21 10:00:00.000000"))
        r = self.svc(f, "2026-12-21 10:00:20", token="T").quote(["2330"])
        q = r["data"][0]
        self.assertTrue(r["ok"] and q["isRealtime"], r)
        self.assertEqual((q["source"], q["price"], q["prevClose"], q["name"], q["market"]),
                         ("FinMind", 1000.0, 995.0, "台積電", "twse"))
        self.assertEqual(r["meta"]["source"], "FinMind")
        self.assertNotIn("getStockInfo", " ".join(f.urls()))
        c = [x for x in f.calls if "taiwan_stock_tick_snapshot" in x["url"]][0]
        self.assertEqual(c["headers"]["Authorization"], "Bearer T")
        self.assertNotIn("token", c["url"].lower())  # token 只放標頭，不進網址

    def test_finmind_snapshot_after_hours_or_stale_is_not_realtime(self):
        f = self.base_fetch().add("taiwan_stock_tick_snapshot", self._snap(date="2026-12-21 13:30:00.000000"))
        q = self.svc(f, "2026-12-21 16:00", token="T").quote(["2330"])["data"][0]
        self.assertFalse(q["isRealtime"])
        self.assertEqual(q["label"], "收盤價（非即時）")
        f2 = self.base_fetch().add("taiwan_stock_tick_snapshot", self._snap(date="2026-12-21 09:30:00.000000"))
        q2 = self.svc(f2, "2026-12-21 10:00:00", token="T").quote(["2330"])["data"][0]
        self.assertFalse(q2["isRealtime"])
        self.assertIn("延遲", q2["label"])

    def test_finmind_snapshot_tier_error_falls_back_to_mis_and_remembers(self):
        j = {"msgArray": [{"c": "2330", "n": "台積電", "ex": "tse", "z": "1000.0000", "y": "995.0000",
                           "d": "20261221", "t": "10:00:00"}]}
        f = (self.base_fetch().add("taiwan_stock_tick_snapshot", {"status": 403, "msg": "need sponsor"})
             .add("getStockInfo", j))
        s = self.svc(f, "2026-12-21 10:00:05", token="T")
        r = s.quote(["2330"])
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["meta"]["source"], "TWSE MIS")
        self.assertTrue(any("FinMind 即時資訊不可用" in n for n in r["meta"]["notes"]))
        n0 = sum("taiwan_stock_tick_snapshot" in u for u in f.urls())
        s.cache.set("quote:2330", None)  # 讓快取失效，再查一次
        import time as _t
        _t.sleep(3.1)
        s.quote(["2330"])
        self.assertEqual(sum("taiwan_stock_tick_snapshot" in u for u in f.urls()), n0, "失敗後 10 分鐘內不應再打 FinMind")

    def test_quote_without_token_uses_mis_and_realtime_source_mis_forces_it(self):
        import os
        j = {"msgArray": [{"c": "2330", "n": "台積電", "ex": "tse", "z": "1000.0000", "y": "995.0000",
                           "d": "20261221", "t": "10:00:00"}]}
        f = self.base_fetch().add("getStockInfo", j).add("taiwan_stock_tick_snapshot", self._snap())
        self.svc(f, "2026-12-21 10:00:05").quote(["2330"])
        os.environ["REALTIME_SOURCE"] = "mis"
        try:
            self.svc(f, "2026-12-21 10:00:05", token="T").quote(["2330"])
        finally:
            del os.environ["REALTIME_SOURCE"]
        self.assertFalse(any("taiwan_stock_tick_snapshot" in u for u in f.urls()))

    def test_chips_requires_start_and_reports_empty(self):
        f = self.base_fetch().add("InstitutionalInvestorsBuySell", {"status": 200, "data": []})
        r = self.svc(f).chips("2330", "2026-12-01")
        self.assertTrue(r["ok"])
        self.assertFalse(r["meta"]["quality"]["ok"])


if __name__ == "__main__":
    unittest.main()
