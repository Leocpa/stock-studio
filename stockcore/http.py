"""HTTP 層：逾時、重試、每個網站的最小請求間隔；可注入假的 fetch 以便離線測試。

4xx 不重試（FinMind 對連續 4xx 會暫時封鎖 IP）；5xx／網路錯誤才重試。
"""
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .config import redact

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124 Safari/537.36 stockcore/1.0")


class SourceError(Exception):
    """上游資料源錯誤。code: network | http | format | empty | auth | limit"""

    def __init__(self, code, message, status=None, source=None):
        super().__init__(message)
        self.code, self.status, self.source = code, status, source

    def to_dict(self):
        return {"code": self.code, "message": str(self), "status": self.status, "source": self.source}


class Response:
    def __init__(self, status, body, headers=None):
        self.status, self.body, self.headers = status, body, headers or {}

    def text(self):
        return self.body.decode("utf-8-sig", "replace")

    def json(self):
        try:
            return json.loads(self.text())
        except ValueError as e:
            raise SourceError("format", "上游回應不是 JSON：" + self.text()[:80].replace("\n", " "), self.status) from e


def _default_fetch(url, headers, timeout, data=None):
    req = urllib.request.Request(url, headers=headers, data=data)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return Response(r.status, r.read(), dict(r.headers))
    except urllib.error.HTTPError as e:
        return Response(e.code, e.read() or b"", dict(e.headers or {}))


class Http:
    def __init__(self, fetch=None, retries=2, timeout=15, min_interval=None, sleep=time.sleep):
        self._fetch = fetch or _default_fetch
        self.retries, self.timeout, self._sleep = retries, timeout, sleep
        self.min_interval = min_interval or {}  # {"www.twse.com.tw": 2.5}
        self._last = {}
        self._lock = threading.Lock()

    def _throttle(self, host):
        gap = self.min_interval.get(host, 0)
        if not gap:
            return
        with self._lock:
            wait = self._last.get(host, 0) + gap - time.time()
            self._last[host] = time.time() + max(wait, 0)
        if wait > 0:
            self._sleep(wait)

    def get(self, url, params=None, headers=None, source=None):
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(
                {k: v for k, v in params.items() if v is not None})
        h = {"User-Agent": UA, "Accept": "application/json,text/plain,*/*"}
        h.update(headers or {})
        host = urllib.parse.urlparse(url).netloc
        last_err = None
        for attempt in range(self.retries + 1):
            self._throttle(host)
            try:
                r = self._fetch(url, h, self.timeout)
            except SourceError:
                raise
            except Exception as e:  # 網路、逾時、DNS
                last_err = SourceError("network", "連不上 %s：%s" % (host, redact(e)), source=source)
            else:
                if r.status == 200:
                    return r
                if r.status in (402, 429):
                    raise SourceError("limit", "%s 請求額度已用完或被限流（HTTP %s）" % (host, r.status), r.status, source)
                if r.status in (401, 403):
                    raise SourceError("auth", "%s 拒絕存取（HTTP %s）；請檢查 token 或來源 IP" % (host, r.status), r.status, source)
                if 400 <= r.status < 500:
                    raise SourceError("http", "%s 回應 HTTP %s" % (host, r.status), r.status, source)
                last_err = SourceError("http", "%s 回應 HTTP %s" % (host, r.status), r.status, source)
            if attempt < self.retries:
                self._sleep(0.8 * (attempt + 1))
        raise last_err

    def post_json(self, url, body, headers=None, source=None):
        """POST JSON（不重試：AI 呼叫要計費，重送可能重複扣款）。回傳 Response（含非 200）。"""
        h = {"User-Agent": UA, "Content-Type": "application/json"}
        h.update(headers or {})
        try:
            return self._fetch(url, h, max(self.timeout, 120), json.dumps(body).encode("utf-8"))
        except Exception as e:
            raise SourceError("network", "連不上 %s：%s" % (urllib.parse.urlparse(url).netloc, redact(e)), source=source)
