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


if __name__ == "__main__":
    unittest.main()
