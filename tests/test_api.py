import datetime as dt
import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from helpers import INFO_ROWS, FakeFetch, bars, fm_price_rows, mkhttp

from stockcore.api import RateLimiter, make_handler
from stockcore.cache import Cache
from stockcore.http import Response
from stockcore.service import DataService
from stockcore.sources.mis import MIS

NOW = dt.datetime(2026, 12, 21, 16, 0)
KEY = "k" * 24
AIKEY = "sk-ant-TESTSECRET-0123456789"


def call(base, path, method="GET", body=None, headers=None):
    req = urllib.request.Request(base + path, method=method, headers=headers or {},
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read()), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}"), dict(e.headers)


class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = (FakeFetch().add("TaiwanStockInfo", {"status": 200, "data": INFO_ROWS})
                 .add("TaiwanStockPrice", {"status": 200, "data": fm_price_rows(bars(40, "2026-10-26"))})
                 .add("api.anthropic.com", {"content": [{"type": "text", "text": "ok"}], "usage": {}}))
        http = mkhttp(cls.f)
        cls.svc = DataService(http=http, cache=Cache(), clock=lambda: NOW, mis=MIS(client=http, clock=lambda: NOW))
        cls.limiter = RateLimiter(per_min=1000)
        H = make_handler(cls.svc, api_key=KEY, anthropic_key=AIKEY, origins=["https://leocpa.github.io"],
                         limiter=cls.limiter)
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:%d" % cls.srv.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def test_health_reports_flags_not_secrets(self):
        c, j, _ = call(self.base, "/api/v1/health")
        self.assertEqual(c, 200)
        self.assertTrue(j["aiProxy"])
        self.assertNotIn(AIKEY, json.dumps(j))
        self.assertNotIn(KEY, json.dumps(j))

    def test_symbol_history(self):
        c, j, _ = call(self.base, "/api/v1/symbol?q=%E5%8F%B0%E7%A9%8D%E9%9B%BB")
        self.assertEqual((c, j["data"]["id"], j["data"]["market"]), (200, "2330", "twse"))
        c, j, _ = call(self.base, "/api/v1/history?q=2330&start=2026-10-01&end=2026-12-21")
        self.assertEqual(c, 200)
        self.assertEqual(j["meta"]["source"], "FinMind")
        self.assertGreater(len(j["data"]["bars"]), 30)

    def test_bad_params(self):
        self.assertEqual(call(self.base, "/api/v1/history")[0], 400)
        self.assertEqual(call(self.base, "/api/v1/history?q=2330&start=2026/01/01")[0], 400)
        self.assertEqual(call(self.base, "/api/v1/chips?q=2330")[0], 400)  # 缺 start
        self.assertEqual(call(self.base, "/api/v1/nope?q=1")[0], 404)
        self.assertEqual(call(self.base, "/api/v1/history?q=%21%21")[0], 404)

    def test_cors_allowlist(self):
        c, _, h = call(self.base, "/api/v1/symbol?q=2330", headers={"Origin": "https://leocpa.github.io"})
        self.assertEqual(h.get("Access-Control-Allow-Origin"), "https://leocpa.github.io")
        c, j, h = call(self.base, "/api/v1/symbol?q=2330", headers={"Origin": "https://evil.example"})
        self.assertEqual(c, 403)
        self.assertNotIn("Access-Control-Allow-Origin", h)

    def test_ai_requires_key_and_hides_it(self):
        body = {"model": "claude-sonnet-5-5", "max_tokens": 99999, "messages": [{"role": "user", "content": "hi"}]}
        self.assertEqual(call(self.base, "/api/v1/ai/messages", "POST", body)[0], 401)
        self.assertEqual(call(self.base, "/api/v1/ai/messages", "POST", body, {"X-API-Key": "wrong" * 5})[0], 401)
        c, j, _ = call(self.base, "/api/v1/ai/messages", "POST", body, {"X-API-Key": KEY})
        self.assertEqual(c, 200)
        sent = [x for x in self.f.calls if "anthropic" in x["url"]][-1]
        self.assertEqual(sent["headers"]["x-api-key"], AIKEY)  # 金鑰只在伺服器對上游
        self.assertEqual(json.loads(sent["data"])["max_tokens"], 8000)  # 上限被壓住
        self.assertNotIn(AIKEY, json.dumps(j))
        bad = dict(body, model="gpt-x")
        self.assertEqual(call(self.base, "/api/v1/ai/messages", "POST", bad, {"X-API-Key": KEY})[0], 400)

    def test_ai_disabled_without_keys(self):
        H = make_handler(self.svc, api_key=None, anthropic_key=None, limiter=RateLimiter(100))
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            c, j, _ = call("http://127.0.0.1:%d" % srv.server_address[1], "/api/v1/ai/messages", "POST", {"model": "x"})
            self.assertEqual((c, j["error"]["code"]), (503, "ai_disabled"))
        finally:
            srv.shutdown()

    def test_rate_limit(self):
        H = make_handler(self.svc, limiter=RateLimiter(per_min=3), origins=[])
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            b = "http://127.0.0.1:%d" % srv.server_address[1]
            codes = [call(b, "/api/v1/symbol?q=2330")[0] for _ in range(5)]
            self.assertEqual(codes[:3], [200, 200, 200])
            self.assertEqual(codes[3], 429)
        finally:
            srv.shutdown()

    def test_require_key_for_data(self):
        H = make_handler(self.svc, api_key=KEY, require_key_for_data=True, limiter=RateLimiter(100), origins=[])
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            b = "http://127.0.0.1:%d" % srv.server_address[1]
            self.assertEqual(call(b, "/api/v1/symbol?q=2330")[0], 401)
            self.assertEqual(call(b, "/api/v1/symbol?q=2330", headers={"Authorization": "Bearer " + KEY})[0], 200)
        finally:
            srv.shutdown()

    def test_legacy_health_still_works(self):
        c, j, _ = call(self.base, "/health")
        self.assertEqual((c, j["service"]), (200, "realtime_proxy"))

class LegacyStockViaFinMind(unittest.TestCase):
    """舊版 /stock（網頁即時報價方塊、持股監控）有 FinMind token 時改走即時快照，並維持舊格式。"""

    def _serve(self, fetch, token, now):
        http = mkhttp(fetch)
        svc = DataService(http=http, cache=Cache(), token=token, clock=lambda: now,
                          mis=MIS(client=http, clock=lambda: now))
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(svc, api_key=KEY, origins=["*"],
                                                                 limiter=RateLimiter(per_min=1000)))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        return "http://127.0.0.1:%d" % srv.server_address[1]

    def _snap(self, date):
        return {"status": 200, "data": [{"stock_id": "2330", "date": date, "open": 996, "high": 1001, "low": 995,
                                         "close": 1000, "change_price": 5, "change_rate": 0.5, "buy_price": 999,
                                         "sell_price": 1000, "total_volume": 30000, "yesterday_close": 995,
                                         "limit_up": 1090, "limit_down": 900}]}

    def test_stock_uses_finmind_snapshot_in_legacy_shape(self):
        f = FakeFetch().add("TaiwanStockInfo", {"status": 200, "data": INFO_ROWS}).add(
            "taiwan_stock_tick_snapshot", self._snap("2026-12-21 10:00:00.000000"))
        base = self._serve(f, "T", dt.datetime(2026, 12, 21, 10, 0, 10))
        c, j, _ = call(base, "/stock?ids=2330")
        q = j["data"][0]
        self.assertEqual((c, j["source"], q["id"], q["price"], q["prev"], q["date"], q["time"]),
                         (200, "FinMind", "2330", 1000.0, 995.0, "20261221", "10:00:00"))
        self.assertTrue(q["isRealtime"])
        self.assertEqual((q["upper"], q["lower"], q["volume"]), (1090.0, 900.0, 30000.0))

    def test_stock_after_hours_snapshot_is_not_realtime(self):
        f = FakeFetch().add("TaiwanStockInfo", {"status": 200, "data": INFO_ROWS}).add(
            "taiwan_stock_tick_snapshot", self._snap("2026-12-21 13:30:00.000000"))
        base = self._serve(f, "T", dt.datetime(2026, 12, 21, 16, 0, 0))
        q = call(base, "/stock?ids=2330")[1]["data"][0]
        self.assertFalse(q["isRealtime"])
        self.assertEqual(q["label"], "收盤價（非即時）")

    def test_stock_without_token_keeps_legacy_path(self):
        f = FakeFetch().add("TaiwanStockInfo", {"status": 200, "data": INFO_ROWS}).add(
            "taiwan_stock_tick_snapshot", self._snap("2026-12-21 10:00:00.000000"))
        base = self._serve(f, None, dt.datetime(2026, 12, 21, 10, 0, 10))
        try:
            call(base, "/stock?ids=2330")
        except Exception:
            pass  # 舊流程會真的去連 MIS（測試環境連不到），這裡只確認沒有呼叫 FinMind 即時端點
        self.assertFalse(any("taiwan_stock_tick_snapshot" in u for u in f.urls()))



if __name__ == "__main__":
    unittest.main()


class AnalysisRoutes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_report import fm_fetch
        cls.f, _ = fm_fetch()
        cls.f.add("api.anthropic.com", {"content": [{"type": "text", "text": "收盤價 2125 元，目標價 98765.43 元"}], "usage": {}})
        http = mkhttp(cls.f)
        svc = DataService(http=http, cache=Cache(), clock=lambda: NOW, mis=MIS(client=http, clock=lambda: NOW))
        H = make_handler(svc, api_key=KEY, anthropic_key=AIKEY, origins=["https://leocpa.github.io"], limiter=RateLimiter(per_min=1000))
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:%d" % cls.srv.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def test_analysis_json(self):
        c, j, _ = call(self.base, "/api/v1/analysis?q=2330")
        self.assertEqual(c, 200, j)
        self.assertIn("keyLevels", j["data"])
        self.assertNotIn("chart", j["data"])

    def test_analysis_with_series(self):
        c, j, _ = call(self.base, "/api/v1/analysis?q=2330&series=1")
        self.assertEqual(c, 200)
        self.assertEqual(len(j["data"]["chart"]["dates"]), j["data"]["chart"]["n"])

    def test_report_markdown(self):
        c, j, _ = call(self.base, "/api/v1/report?q=2330")
        self.assertEqual(c, 200)
        self.assertIn("## 資料來源", j["data"]["markdown"])

    def test_report_ai_needs_key_and_audits_numbers(self):
        c, j, _ = call(self.base, "/api/v1/report?q=2330&ai=1")
        self.assertEqual(c, 401)
        c, j, _ = call(self.base, "/api/v1/report?q=2330&ai=1", headers={"X-API-Key": KEY})
        self.assertEqual(c, 200, j)
        self.assertIn("98765.43", j["data"]["audit"]["unverified"])
        self.assertIn("請勿採信", j["data"]["markdown"])
        self.assertNotIn(AIKEY, json.dumps(j))

    def test_bad_params(self):
        self.assertEqual(call(self.base, "/api/v1/analysis")[0], 400)
        self.assertEqual(call(self.base, "/api/v1/analysis?q=%E4%B8%8D%E5%AD%98%E5%9C%A8%E7%9A%84%E5%85%AC%E5%8F%B8XYZ")[0], 404)
