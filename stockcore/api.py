"""HTTP API 服務（標準函式庫；同時相容舊版 realtime_proxy 的 /health /stock /futures /mops /news /rss）。

新版介面：/api/v1/
  GET  health | symbol?q= | history?q=&start=&end=&source= | crosscheck?q=&start=&end=
       chips?q=&start= | revenue?q=&start= | financials?q=&start= | balance?q=&start= | cashflow?q=&start=
       quote?ids=2330,6488
  POST ai/messages         （需要 STOCK_API_KEY；金鑰 ANTHROPIC_API_KEY 只存在伺服器）

安全：
  - 預設只綁 127.0.0.1。要對外開放（0.0.0.0）必須設定 STOCK_API_KEY，否則拒絕啟動。
  - CORS 只允許 ALLOWED_ORIGINS（預設 GitHub Pages 網址與本機）；每個 IP 有請求頻率上限。
  - 機密（FinMind token、Anthropic key）只從環境變數／.env 讀取，絕不出現在回應或日誌。
"""
import argparse
import hmac
import json
import os
import re
import sys
import threading
import time
import urllib.parse
from http.server import ThreadingHTTPServer

import realtime_proxy as legacy

from . import __version__
from .config import env_list, get_secret, redact
from .http import Http, SourceError
from .service import DataService, _err

STARTED = time.time()
DEFAULT_ORIGINS = "https://leocpa.github.io,http://127.0.0.1:8765,http://localhost:8765"
AI_MODELS = {"claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"}
AI_MAX_TOKENS = 8000
RATE_PER_MIN = 120
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


class RateLimiter:
    def __init__(self, per_min=RATE_PER_MIN, clock=time.time):
        self.per_min, self.clock, self.hits, self.lock = per_min, clock, {}, threading.Lock()

    def allow(self, ip):
        now = self.clock()
        with self.lock:
            q = [t for t in self.hits.get(ip, []) if now - t < 60]
            ok = len(q) < self.per_min
            if ok:
                q.append(now)
            self.hits[ip] = q
        return ok


def make_handler(service, api_key=None, anthropic_key=None, origins=None, require_key_for_data=False,
                 limiter=None, http=None, v2_db=None):
    origins = origins if origins is not None else env_list("ALLOWED_ORIGINS", DEFAULT_ORIGINS)
    limiter = limiter or RateLimiter()
    http = http or service.http

    class H(legacy.Handler):
        server_version = "StockAPI/1.0"

        def _cors(self):
            o = self.headers.get("Origin", "")
            if o and (o in origins or "*" in origins):
                self.send_header("Access-Control-Allow-Origin", o)
                self.send_header("Vary", "Origin")
            elif not o:
                pass
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-API-Key")
            self.send_header("Access-Control-Allow-Private-Network", "true")

        def _authed(self):
            if not api_key:
                return False
            tok = self.headers.get("X-API-Key") or re.sub(r"^Bearer\s+", "", self.headers.get("Authorization", ""))
            return hmac.compare_digest(tok.encode(), api_key.encode())

        def _origin_ok(self):
            o = self.headers.get("Origin")
            return not o or o in origins or "*" in origins

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            if u.path == "/stock" and service.fm.token and (os.environ.get("REALTIME_SOURCE") or "auto").lower() != "mis":
                if self._stock_via_service(u):
                    return
            if u.path.startswith("/api/v2/"):
                return self._v2(u)
            if not u.path.startswith("/api/v1/"):
                return super().do_GET()
            return self._v1("GET", u)

        def _v2(self, u):
            """V2 分頁的唯讀資料：只讀 V2 資料庫；需通過來源檢查與限流，設定了 API 金鑰時同樣要求。"""
            from .v2 import views as V2V
            route = u.path[len("/api/v2/"):].strip("/")
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            try:
                if not self._origin_ok():
                    return self._send(403, _err("origin", "此來源網址不在 ALLOWED_ORIGINS 內"))
                if not limiter.allow(self.client_address[0]):
                    return self._send(429, _err("rate_limit", "請求太頻繁，請稍後再試"))
                if require_key_for_data and not self._authed():
                    return self._send(401, _err("auth", "需要 X-API-Key"))
                from .v2 import db as V2DB
                if route not in V2V.ROUTES:
                    return self._send(404, _err("not_found", "沒有這個介面：" + route))
                path = os.environ.get("STOCK_V2_DB") or "data/v2.sqlite"
                if v2_db is None and not os.path.exists(path):
                    return self._send(200, {"ok": True, "data": {"initialized": False, "message": "尚未建立 V2 資料庫。請在後端資料夾執行：python -m stockcore.v2.cli migrate"}, "error": None})
                db = v2_db or V2DB.connect(path)
                try:
                    if V2DB.current_version(db) < 1:
                        return self._send(200, {"ok": True, "data": {"initialized": False, "message": "V2 資料庫尚未遷移。請執行：python -m stockcore.v2.cli migrate"}, "error": None})
                    data = V2V.ROUTES[route](db, service.clock(), q)
                finally:
                    if v2_db is None:
                        db.close()
                return self._send(200, {"ok": True, "data": data, "error": None})
            except V2V.BadParam as e:
                return self._send(400, _err("bad_param", str(e)))
            except Exception as e:
                sys.stderr.write("[api] v2 %s %s\n" % (type(e).__name__, redact(e)))
                return self._send(500, _err("internal", "伺服器內部錯誤"))

        def _stock_via_service(self, u):
            """舊版 /stock（網頁的即時報價方塊與持股監控使用）：有 FinMind token 時優先走 service.quote
            （FinMind 即時快照，方案不足自動退回 MIS），輸出維持舊格式。回 False 表示交給舊流程。"""
            ids = [i for i in re.split(r"[,\s]+", (urllib.parse.parse_qs(u.query).get("ids") or [""])[0]) if i]
            if not ids or len(ids) > 20 or not all(re.fullmatch(r"[0-9A-Za-z]{3,6}", i) for i in ids):
                return False
            res = service.quote(ids)
            if not res.get("ok") or not any(r.get("source") == "FinMind" for r in res["data"]):
                return False
            out = []
            for r in res["data"]:
                d, _, t = (r.get("asOf") or "").partition(" ")
                out.append({"id": r["id"], "name": r.get("name"), "market": r.get("market"), "price": r["price"],
                            "priceSrc": "last", "prev": r.get("prevClose"), "change": r.get("change"),
                            "changePct": r.get("changePct"), "open": r.get("open"), "high": r.get("high"),
                            "low": r.get("low"), "volume": r.get("volume"), "bid": r.get("bid"), "ask": r.get("ask"),
                            "upper": r.get("upper"), "lower": r.get("lower"), "date": d or None, "time": t or None,
                            "isRealtime": r["isRealtime"], "session": r["session"], "ageSec": r["ageSec"],
                            "label": r["label"], "source": r["source"]})
            self._send(200, {"ok": True, "source": res["meta"].get("source"), "data": out,
                             "notes": res["meta"].get("notes"), "serverTime": time.strftime("%H:%M:%S")})
            return True

        def do_POST(self):
            u = urllib.parse.urlparse(self.path)
            if not u.path.startswith("/api/v1/"):
                return self._send(404, {"ok": False, "error": "not found"})
            return self._v1("POST", u)

        def _v1(self, method, u):
            route = u.path[len("/api/v1/"):].strip("/")
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            try:
                if route == "health":
                    return self._send(200, {"ok": True, "service": "stockcore-api", "version": __version__,
                                            "uptimeSec": int(time.time() - STARTED), "python": sys.version.split()[0],
                                            "finmindToken": bool(service.fm.token), "aiProxy": bool(anthropic_key and api_key),
                                            "auth": "required" if api_key else "none"})
                if not self._origin_ok():
                    return self._send(403, _err("origin", "此來源網址不在 ALLOWED_ORIGINS 內"))
                if not limiter.allow(self.client_address[0]):
                    return self._send(429, _err("rate_limit", "請求太頻繁，請稍後再試"))
                if route == "ai/messages":
                    return self._ai(method)
                if method != "GET":
                    return self._send(405, _err("method", "此介面只接受 GET"))
                if require_key_for_data and not self._authed():
                    return self._send(401, _err("auth", "需要 X-API-Key"))
                res, code = self._data(route, q)
                return self._send(code, res)
            except Exception as e:  # 不把內部細節與機密回給前端
                sys.stderr.write("[api] %s %s\n" % (type(e).__name__, redact(e)))
                return self._send(500, _err("internal", "伺服器內部錯誤"))

        def _data(self, route, q):
            def need_date(k, required=False):
                v = q.get(k)
                if v is None:
                    return None, None if not required else _err("bad_param", "缺少 %s（YYYY-MM-DD）" % k)
                if not DATE_RE.fullmatch(v):
                    return None, _err("bad_param", "%s 需為 YYYY-MM-DD" % k)
                return v, None
            code_q = q.get("q", "").strip()
            if route in ("analysis", "report"):
                if not (1 <= len(code_q) <= 30):
                    return _err("bad_param", "缺少 q（代碼或名稱）"), 400
                res = service.analysis(code_q, with_series=(q.get("series") == "1" and route == "analysis"))
                if res["ok"] and route == "report":
                    from .report import render_markdown
                    ai_md, audit = None, None
                    if q.get("ai") == "1":
                        if not (api_key and anthropic_key):
                            return _err("ai_disabled", "AI 敘述需要伺服器設定 STOCK_API_KEY 與 ANTHROPIC_API_KEY"), 503
                        if not self._authed():
                            return _err("auth", "AI 敘述需要 X-API-Key"), 401
                        ai_md, audit, err = self._ai_narrative(res["data"], q.get("model", "claude-sonnet-5-5"))
                        if err:
                            return err, 502
                    res = {"ok": True, "data": {"markdown": render_markdown(res["data"], ai_md, audit), "audit": audit},
                           "meta": res["meta"], "error": None}
                if res["ok"]:
                    return res, 200
            elif route == "quote":
                ids = [i for i in re.split(r"[,\s]+", q.get("ids", "")) if re.fullmatch(r"[0-9A-Za-z]{2,8}", i)]
                res = service.quote(ids)
            elif route in ("symbol", "history", "crosscheck", "chips", "revenue", "financials", "balance", "cashflow"):
                if not (1 <= len(code_q) <= 30):
                    return _err("bad_param", "缺少 q（代碼或名稱）"), 400
                s, e1 = need_date("start", required=route in ("crosscheck", "chips", "revenue", "financials", "balance", "cashflow"))
                e, e2 = need_date("end")
                if e1 or e2:
                    return (e1 or e2), 400
                if route == "symbol":
                    res = service.symbol(code_q)
                elif route == "history":
                    res = service.history(code_q, s, e, q.get("source", "auto"))
                elif route == "crosscheck":
                    res = service.crosscheck(code_q, s, e or service.clock().date().isoformat())
                else:
                    fn = {"chips": service.chips, "revenue": service.revenue, "financials": service.financials,
                          "balance": service.balance_sheet, "cashflow": service.cashflow}[route]
                    res = fn(code_q, s, e)
            else:
                return _err("not_found", "沒有這個介面：" + route), 404
            if res["ok"]:
                return res, 200
            c = res["error"]["code"]
            return res, {"not_found": 404, "ambiguous": 404, "bad_param": 400, "unsupported": 422,
                         "limit": 429, "auth": 502, "insufficient": 422}.get(c, 502)

        def _ai_narrative(self, report, model):
            from .report import audit_numbers, build_ai_prompt
            if model not in AI_MODELS:
                return None, None, _err("bad_param", "model 不在允許清單")
            try:
                r = http.post_json("https://api.anthropic.com/v1/messages", {
                    "model": model, "max_tokens": 3000, "messages": [{"role": "user", "content": build_ai_prompt(report)}]},
                    {"x-api-key": anthropic_key, "anthropic-version": "2023-06-01"}, source="Anthropic")
            except SourceError as ex:
                return None, None, _err(ex.code, redact(ex), source="Anthropic")
            if r.status != 200:
                return None, None, _err("ai_upstream", "AI 服務回應 HTTP %s" % r.status, source="Anthropic")
            text = "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")
            return text, audit_numbers(report, text), None

        def _ai(self, method):
            if method != "POST":
                return self._send(405, _err("method", "請用 POST"))
            if not (api_key and anthropic_key):
                return self._send(503, _err("ai_disabled", "伺服器未設定 STOCK_API_KEY 與 ANTHROPIC_API_KEY，AI 代理未啟用"))
            if not self._authed():
                return self._send(401, _err("auth", "需要 X-API-Key"))
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 400_000:
                return self._send(413, _err("bad_param", "請求內容大小不合"))
            try:
                body = json.loads(self.rfile.read(n))
            except ValueError:
                return self._send(400, _err("bad_param", "不是 JSON"))
            if body.get("model") not in AI_MODELS:
                return self._send(400, _err("bad_param", "model 不在允許清單：" + ", ".join(sorted(AI_MODELS))))
            body["max_tokens"] = min(int(body.get("max_tokens") or 1024), AI_MAX_TOKENS)
            body["stream"] = False
            try:
                r = http.post_json("https://api.anthropic.com/v1/messages", body, {
                    "x-api-key": anthropic_key, "anthropic-version": "2023-06-01"}, source="Anthropic")
            except SourceError as ex:
                return self._send(502, _err(ex.code, redact(ex), source="Anthropic"))
            return self._send(r.status, r.json())

    return H


def main(argv=None):
    ap = argparse.ArgumentParser(description="StockCore API 服務")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--require-key", action="store_true", help="資料介面也要求 X-API-Key")
    a = ap.parse_args(argv)
    api_key, ai_key = get_secret("STOCK_API_KEY"), get_secret("ANTHROPIC_API_KEY")
    if a.host not in ("127.0.0.1", "localhost", "::1") and not api_key:
        sys.exit("拒絕啟動：對外開放（--host %s）時必須設定環境變數 STOCK_API_KEY。" % a.host)
    token = get_secret("FINMIND_TOKEN")
    svc = DataService(token=token)
    srv = ThreadingHTTPServer((a.host, a.port), make_handler(svc, api_key, ai_key, require_key_for_data=a.require_key))
    print("StockCore API 已啟動：http://%s:%d/api/v1/health" % (a.host, a.port))
    print("FinMind token：%s；AI 代理：%s；驗證：%s" % ("已載入" if token else "未設定（匿名額度 300 次/小時）",
          "啟用" if (api_key and ai_key) else "未啟用", "需要 X-API-Key" if api_key else "僅限本機"))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")


if __name__ == "__main__":
    main()
