#!/usr/bin/env python3
"""本機即時報價小服務（只用 Python 內建模組，不需 pip install）。

為什麼需要它：證交所 MIS、期交所 MIS 的即時報價不允許網頁（瀏覽器）直接跨網域讀取，
所以網頁改問這支只在你電腦上執行的小程式，再由它去向證交所／期交所拿報價。

用法：
    python realtime_proxy.py              # 預設只監聽 127.0.0.1:8765（只有你自己的電腦連得到）
    python realtime_proxy.py --port 8800

介面（網頁會自己呼叫）：
    GET /health
    GET /stock?ids=2330,6488          上市（tse）與上櫃（otc）自動判斷
    GET /futures?id=TX                台指期 TX、小型 MTX、電子 TE、金融 TF、微型 TMF、櫃買 GTF、非金電 XIF

資料來源：臺灣證券交易所基本市況報導網站（mis.twse.com.tw）、臺灣期貨交易所行情資訊網（mis.taifex.com.tw）。
報價僅供參考，可能有延遲，非投資建議。
"""
import argparse
import http.cookiejar
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TWSE_BASE = os.environ.get("RT_TWSE_BASE", "https://mis.twse.com.tw")
TAIFEX_BASE = os.environ.get("RT_TAIFEX_BASE", "https://mis.taifex.com.tw")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
CACHE_SECONDS = 3  # 同一組查詢 3 秒內直接回舊結果，避免把上游打爆

# FinMind 期貨代號 → 期交所 MIS 的商品代號（CID）
FUT_CID = {"TX": "TXF", "MTX": "MXF", "TMF": "TMF", "TE": "EXF", "TF": "FXF", "GTF": "GTF", "XIF": "XIF"}

_lock = threading.Lock()
_cache = {}
_jar = http.cookiejar.CookieJar()
_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_jar))
_twse_warm = [0.0]


class Upstream(Exception):
    pass


def _num(x):
    """'1,234.50' / '2330.0000' → float；'-'、空字串 → None"""
    if x is None:
        return None
    s = str(x).replace(",", "").strip()
    if s in ("", "-", "--"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _first(x):
    """MIS 五檔欄位 '2050.0000_2055.0000_' → 2050.0"""
    if not x:
        return None
    return _num(str(x).split("_")[0])


def _cached(key, fn, ttl=None):
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < (CACHE_SECONDS if ttl is None else ttl):
            return hit[1]
    val = fn()
    with _lock:
        _cache[key] = (now, val)
    return val


def _open(req, timeout=10):
    try:
        with _opener.open(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        raise Upstream(f"上游 HTTP {e.code}")
    except Exception as e:  # 網路、逾時
        raise Upstream(f"連不上上游：{e}")


def _tw_now():
    return time.gmtime(time.time() + 8 * 3600)  # 台北 UTC+8


def _rt_flags(d, t, last_price):
    """是否即時：盤中時段、報價日期為今天、有真實成交價、資料不超過 180 秒。其餘一律不是即時。
    （與 stockcore/session.py 規則相同；這支檔案要能單獨放在使用者電腦上，所以內建一份。）"""
    n = _tw_now()
    today = time.strftime("%Y%m%d", n)
    hm = n.tm_hour * 60 + n.tm_min
    if n.tm_wday >= 5:
        sess = "weekend"
    elif hm < 510 or hm >= 815:
        sess = "closed"
    elif hm < 540:
        sess = "preopen"
    else:
        sess = "open"
    age = None
    try:
        q = time.strptime((d or "") + (t or ""), "%Y%m%d%H:%M:%S")
        age = max(0, int(time.mktime(n) - time.mktime(q)))
    except (ValueError, TypeError):
        pass
    live = sess == "open" and d == today and last_price is not None and age is not None and age <= 180
    if live:
        label = "即時"
    elif last_price is None:
        label = "尚無成交（顯示的是昨收或買賣價參考，非即時）"
    elif d == today:
        label = "收盤價（非即時）" if sess in ("closed", "weekend") else "延遲報價"
    else:
        label = "前一交易日收盤價（非即時）"
    return {"isRealtime": bool(live), "session": sess, "ageSec": age, "label": label}


def _warm_twse():
    """證交所 MIS 要先有 session cookie，每 10 分鐘更新一次。"""
    if time.time() - _twse_warm[0] < 600:
        return
    req = urllib.request.Request(TWSE_BASE + "/stock/index?lang=zhHant", headers={"User-Agent": UA})
    try:
        _open(req)
    except Upstream:
        pass  # 沒拿到 cookie 也先試試看
    _twse_warm[0] = time.time()


def get_stocks(ids):
    ex = "|".join(f"{m}_{i}.tw" for i in ids for m in ("tse", "otc"))
    url = f"{TWSE_BASE}/stock/api/getStockInfo.jsp?ex_ch={urllib.parse.quote(ex, safe='|_.')}&json=1&delay=0&_={int(time.time()*1000)}"
    _warm_twse()
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": TWSE_BASE + "/stock/index?lang=zhHant"})
    j = json.loads(_open(req).decode("utf-8", "replace"))
    out = []
    for m in j.get("msgArray") or []:
        last, prev = _num(m.get("z")), _num(m.get("y"))
        bid, ask = _first(m.get("b")), _first(m.get("a"))
        src = "last"
        price = last
        if price is None:  # 剛好這一刻沒有新成交：用買賣價中間值，再不行用昨收
            if bid is not None and ask is not None:
                price, src = round((bid + ask) / 2, 2), "mid"
            elif prev is not None:
                price, src = prev, "prev"
        chg = round(price - prev, 2) if price is not None and prev else None
        out.append({
            "id": m.get("c"), "name": m.get("n"), "market": m.get("ex"),
            "price": price, "priceSrc": src, "prev": prev, "change": chg,
            "changePct": round(chg / prev * 100, 2) if chg is not None and prev else None,
            "open": _num(m.get("o")), "high": _num(m.get("h")), "low": _num(m.get("l")),
            "volume": _num(m.get("v")),  # 累計成交量（張；指數則無）
            "bid": bid, "ask": ask, "upper": _num(m.get("u")), "lower": _num(m.get("w")),
            "date": m.get("d"), "time": m.get("t"),
            **_rt_flags(m.get("d"), m.get("t"), last),
        })
    return {"ok": True, "source": "TWSE MIS", "data": out, "serverTime": time.strftime("%H:%M:%S")}


def _fut_row(x):
    price, prev = _num(x.get("CLastPrice")), _num(x.get("CRefPrice"))
    return {
        "symbol": x.get("SymbolID"), "name": x.get("DispCName"),
        "price": price, "prev": prev,
        "change": _num(x.get("CDiff")), "changePct": _num(x.get("CDiffRate")),
        "open": _num(x.get("COpenPrice")), "high": _num(x.get("CHighPrice")), "low": _num(x.get("CLowPrice")),
        "volume": _num(x.get("CTotalVolume")), "openInterest": _num(x.get("OpenInterest")),
        "bid": _num(x.get("CBestBidPrice")), "ask": _num(x.get("CBestAskPrice")),
        "date": x.get("CDate"), "time": x.get("CTime"),
    }


def get_futures(fid):
    cid = FUT_CID.get(fid.upper())
    if not cid:
        raise Upstream(f"不認得的期貨代碼 {fid}；支援 " + "、".join(FUT_CID))
    body = json.dumps({
        "MarketType": "0", "SymbolType": "F", "KindID": "1", "CID": cid,
        "ExpireMonth": "", "RowSize": "全部", "PageNo": "", "SortColumn": "", "AscDesc": "A",
    }).encode()
    req = urllib.request.Request(TAIFEX_BASE + "/futures/api/getQuoteList", data=body, method="POST", headers={
        "User-Agent": UA, "Content-Type": "application/json",
        "Origin": TAIFEX_BASE, "Referer": TAIFEX_BASE + "/futures/",
    })
    j = json.loads(_open(req).decode("utf-8", "replace"))
    rows = (j.get("RtData") or {}).get("QuoteList") or []
    spot = next((_fut_row(x) for x in rows if str(x.get("SymbolID", "")).endswith("-S")), None)
    # 單一月份合約（排除價差單，其代號含 "/"），期交所依到期月由近到遠排序
    cons = [_fut_row(x) for x in rows if str(x.get("SymbolID", "")).endswith("-F") and "/" not in str(x.get("SymbolID", ""))]
    if not cons:
        raise Upstream("期交所沒有回傳合約（可能是非交易時段或代碼錯誤）")
    near = next((c for c in cons if c["price"] is not None), cons[0])
    return {"ok": True, "source": "TAIFEX MIS", "id": fid.upper(), "spot": spot, "near": near,
            "contracts": cons[:6], "serverTime": time.strftime("%H:%M:%S")}


# ---- 重大訊息（證交所＋櫃買開放資料；網頁無法直接讀，需經本中繼）----
TWSE_OPEN = os.environ.get("RT_TWSE_OPEN", "https://openapi.twse.com.tw/v1/opendata/t187ap04_L")
TPEX_OPEN = os.environ.get("RT_TPEX_OPEN", "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O")


def _roc(d):
    """'1151129' → '2026-11-29'"""
    d = re.sub(r"\D", "", str(d or ""))
    if len(d) != 7:
        return ""
    return f"{int(d[:3]) + 1911}-{d[3:5]}-{d[5:7]}"


def _hms(t):
    t = re.sub(r"\D", "", str(t or "")).zfill(6)[-6:]
    return f"{t[:2]}:{t[2:4]}:{t[4:6]}"


def _mops_one(row, market):
    g = {str(k).strip(): v for k, v in row.items()}
    return {
        "market": market,
        "date": _roc(g.get("發言日期")),
        "time": _hms(g.get("發言時間")),
        "id": str(g.get("公司代號") or g.get("SecuritiesCompanyCode") or "").strip(),
        "name": str(g.get("公司名稱") or g.get("CompanyName") or "").strip(),
        "subject": re.sub(r"\s+", " ", str(g.get("主旨") or "")).strip(),
        "clause": str(g.get("符合條款") or "").strip(),
        "factDate": _roc(g.get("事實發生日")),
        "body": str(g.get("說明") or "").strip()[:800],
    }


def get_mops():
    rows, errs = [], []
    for url, market in ((TWSE_OPEN, "TWSE"), (TPEX_OPEN, "TPEX")):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            data = json.loads(_open(req, timeout=15).decode("utf-8-sig"))
            rows += [_mops_one(x, market) for x in data if isinstance(x, dict)]
        except Upstream as e:
            errs.append(f"{market}: {e}")
        except ValueError:
            errs.append(f"{market}: 回傳不是 JSON")
    if not rows and errs:
        raise Upstream("；".join(errs))
    rows.sort(key=lambda r: (r["date"], r["time"]), reverse=True)
    return {"ok": True, "source": "TWSE/TPEx OpenAPI t187ap04", "count": len(rows), "errors": errs, "data": rows}


# ---- Google 新聞 RSS（網頁無法直連；經本中繼查詢）----
GNEWS_BASE = os.environ.get("RT_GNEWS_BASE", "https://news.google.com")
_GN_LANG = {"zh": "hl=zh-TW&gl=TW&ceid=TW:zh-Hant", "en": "hl=en-US&gl=US&ceid=US:en"}


def _summary(it, title):
    """從 RSS 的 description／content:encoded 取摘要：去 HTML、去與標題相同的部分；沒有就回傳空字串（不編造）。"""
    import html
    raw = it.findtext("description") or it.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or ""
    txt = html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(raw)))
    txt = re.sub(r"\s+", " ", txt.replace("\xa0", " ")).strip()
    if not txt or len(txt) < 25:
        return ""
    t = re.sub(r"\s+", "", title)
    if t and (re.sub(r"\s+", "", txt).startswith(t) and len(re.sub(r"\s+", "", txt)) < len(t) + 40):
        return ""  # Google 新聞的 description 只是標題＋媒體名
    return txt[:220]


def get_news(q, lang, days):
    import email.utils
    import datetime
    import xml.etree.ElementTree as ET
    url = f"{GNEWS_BASE}/rss/search?q={urllib.parse.quote(q + f' when:{days}d')}&{_GN_LANG[lang]}"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/rss+xml,text/xml"})
    raw = _open(req, timeout=15)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        raise Upstream("Google 新聞回傳不是有效的 RSS")
    out = []
    tz = datetime.timezone(datetime.timedelta(hours=8))
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        src_el = it.find("source")
        src = (src_el.text or "").strip() if src_el is not None else ""
        src_url = (src_el.get("url") or "") if src_el is not None else ""
        if src and title.endswith(" - " + src):
            title = title[: -len(" - " + src)].strip()
        try:
            dt = email.utils.parsedate_to_datetime(it.findtext("pubDate") or "").astimezone(tz)
            date, tm = dt.strftime("%Y-%m-%d"), dt.strftime("%H:%M:%S")
        except Exception:
            date, tm = "", ""
        if title and date:
            out.append({"title": title, "source": src, "sourceUrl": src_url, "link": (it.findtext("link") or "").strip(), "date": date, "time": tm, "summary": _summary(it, title)})
        if len(out) >= 40:
            break
    return {"ok": True, "source": "Google News RSS", "q": q, "lang": lang, "count": len(out), "data": out}


RSS_HOSTS = {"tw.stock.yahoo.com", "www.cnbc.com", "feeds.content.dowjones.io", "feeds.marketwatch.com", "news.ltn.com.tw", "feeds.bbci.co.uk"}


def get_rss(feed):
    """白名單內的一般 RSS 2.0 來源（Yahoo 股市、CNBC、MarketWatch…）。"""
    import email.utils
    import datetime
    import xml.etree.ElementTree as ET
    pu = urllib.parse.urlparse(feed)
    if pu.scheme != "https" or pu.hostname not in RSS_HOSTS:
        raise Upstream("不在允許清單內的 RSS 來源")
    req = urllib.request.Request(feed, headers={"User-Agent": UA, "Accept": "application/rss+xml,text/xml,*/*"})
    raw = _open(req, timeout=15)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        raise Upstream("RSS 回傳不是有效的 XML")
    tz = datetime.timezone(datetime.timedelta(hours=8))
    out = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        ds = it.findtext("pubDate") or it.findtext("{http://purl.org/dc/elements/1.1/}date") or ""
        try:
            try:
                dt = email.utils.parsedate_to_datetime(ds)
            except Exception:
                dt = datetime.datetime.fromisoformat(ds.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            dt = dt.astimezone(tz)
            date, tm = dt.strftime("%Y-%m-%d"), dt.strftime("%H:%M:%S")
        except Exception:
            date, tm = "", ""
        if title and date:
            out.append({"title": title, "source": "", "sourceUrl": "", "link": (it.findtext("link") or "").strip(), "date": date, "time": tm, "summary": _summary(it, title)})
        if len(out) >= 40:
            break
    return {"ok": True, "source": pu.hostname, "count": len(out), "data": out}


class Handler(BaseHTTPRequestHandler):
    server_version = "RealtimeProxy/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    def _send(self, code, obj):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(raw)

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Private-Network", "true")  # 讓 https 網頁可連到本機

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        try:
            if u.path == "/health":
                return self._send(200, {"ok": True, "service": "realtime_proxy", "time": time.strftime("%H:%M:%S")})
            if u.path == "/stock":
                ids = [i for i in re.split(r"[,\s]+", (q.get("ids") or [""])[0]) if i]
                if not ids or len(ids) > 20 or not all(re.fullmatch(r"[0-9A-Za-z]{3,6}", i) for i in ids):
                    return self._send(400, {"ok": False, "error": "ids 需為 1–20 個股票代碼"})
                return self._send(200, _cached(("s", tuple(ids)), lambda: get_stocks(ids)))
            if u.path == "/futures":
                fid = (q.get("id") or [""])[0]
                if not re.fullmatch(r"[A-Za-z]{2,4}", fid):
                    return self._send(400, {"ok": False, "error": "id 需為期貨代碼，例如 TX"})
                return self._send(200, _cached(("f", fid.upper()), lambda: get_futures(fid)))
            if u.path == "/news":
                qq = (q.get("q") or [""])[0].strip()
                lang = (q.get("lang") or ["zh"])[0]
                try:
                    days = int((q.get("days") or ["7"])[0])
                except ValueError:
                    days = 7
                if not (1 <= len(qq) <= 80) or re.search(r"[\x00-\x1f]", qq) or lang not in _GN_LANG or not (1 <= days <= 30):
                    return self._send(400, {"ok": False, "error": "q 需為 1–80 字、lang 為 zh/en、days 為 1–30"})
                return self._send(200, _cached(("n", qq, lang, days), lambda: get_news(qq, lang, days), ttl=300))
            if u.path == "/rss":
                feed = (q.get("u") or [""])[0].strip()
                if not (8 <= len(feed) <= 300):
                    return self._send(400, {"ok": False, "error": "缺少 u（RSS 網址）"})
                return self._send(200, _cached(("r", feed), lambda: get_rss(feed), ttl=180))
            if u.path == "/mops":
                return self._send(200, _cached(("m",), get_mops, ttl=60))
            self._send(404, {"ok": False, "error": "not found"})
        except Upstream as e:
            self._send(502, {"ok": False, "error": str(e)})
        except Exception as e:
            self._send(500, {"ok": False, "error": f"{type(e).__name__}: {e}"})


def main(argv=None):
    ap = argparse.ArgumentParser(description="本機即時報價小服務")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1", help="預設只開放本機；不建議改成 0.0.0.0")
    a = ap.parse_args(argv)
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    print(f"即時報價服務已啟動：http://{a.host}:{a.port}  （關閉這個視窗或按 Ctrl+C 即停止）")
    print("網頁會自動連線；盤中約每 5 秒更新一次。資料來源：證交所 MIS、期交所 MIS，僅供參考。")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
