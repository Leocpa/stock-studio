"""證交所 MIS 即時報價（上市 tse／上櫃 otc 自動判斷）。

重點：只回傳「真的有成交」的價格。不再用買賣中間價或昨收冒充現價；
是否即時由 session.classify_quote 依時段、日期、資料新舊決定。
"""
import http.cookiejar as cj
import time
import urllib.parse
import urllib.request

from ..http import Response, SourceError
from ..session import classify_quote, now_tw
from .twse import num

SRC = "TWSE MIS"
BASE = "https://mis.twse.com.tw"


def _first(x):
    return num(str(x).split("_")[0]) if x else None


class MIS:
    name = SRC

    def __init__(self, client=None, clock=now_tw):
        """client：測試時注入有 .get(url, source=) 的物件；正式執行用內建 cookie opener。"""
        self.clock = clock
        self._client = client
        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj.CookieJar()))
        self._warm_at = 0

    def _get(self, url):
        if self._client is not None:
            return self._client.get(url, source=SRC)
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124 Safari/537.36",
            "Referer": BASE + "/stock/index?lang=zhHant"})
        try:
            with self._opener.open(req, timeout=10) as r:
                return Response(r.status, r.read())
        except Exception as e:
            raise SourceError("network", "連不上證交所 MIS：%s" % e, source=SRC)

    def quotes(self, ids):
        if self._client is None and time.time() - self._warm_at > 600:
            try:
                self._get(BASE + "/stock/index?lang=zhHant")
            except SourceError:
                pass
            self._warm_at = time.time()
        ex = "|".join("%s_%s.tw" % (m, i) for i in ids for m in ("tse", "otc"))
        url = "%s/stock/api/getStockInfo.jsp?ex_ch=%s&json=1&delay=0&_=%d" % (
            BASE, urllib.parse.quote(ex, safe="|_."), int(time.time() * 1000))
        j = self._get(url).json()
        t = self.clock()
        out = []
        for m in j.get("msgArray") or []:
            if not m.get("c"):
                continue  # tse／otc 各查一次，不存在的那邊會回空列
            last, prev = num(m.get("z")), num(m.get("y"))
            c = classify_quote(m.get("d"), m.get("t"), last, t)
            chg = round(last - prev, 2) if last is not None and prev else None
            out.append({
                "id": m.get("c"), "name": m.get("n"), "market": "twse" if m.get("ex") == "tse" else "tpex",
                "price": last, "prevClose": prev, "change": chg,
                "changePct": round(chg / prev * 100, 2) if chg is not None and prev else None,
                "open": num(m.get("o")), "high": num(m.get("h")), "low": num(m.get("l")),
                "volume": num(m.get("v")), "bid": _first(m.get("b")), "ask": _first(m.get("a")),
                "upper": num(m.get("u")), "lower": num(m.get("w")),
                "asOf": (m.get("d") or "") + " " + (m.get("t") or ""), **c, "source": SRC})
        return out
