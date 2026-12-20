"""測試用：假的 fetch（依網址片段回應預先準備的「格式樣本」）。
這些樣本只用來測解析器與流程；真實資料的正確性由 CI 冒煙測試（scripts/smoke_live.py）對真實網路驗證。"""
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stockcore.http import Http, Response  # noqa: E402


class FakeFetch:
    def __init__(self):
        self.routes, self.calls = [], []

    def add(self, frag, body=None, status=200, exc=None):
        self.routes.append((frag, body, status, exc))
        return self

    def __call__(self, url, headers, timeout, data=None):
        self.calls.append({"url": url, "headers": headers, "data": data})
        for frag, body, status, exc in self.routes:
            if frag in url:
                if exc:
                    raise exc
                raw = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
                return Response(status, raw)
        return Response(404, b"{}")

    def urls(self):
        return [c["url"] for c in self.calls]


def mkhttp(fetch):
    return Http(fetch=fetch, retries=1, sleep=lambda s: None)


def bars(n=30, start="2026-11-02", base=100.0, source="FinMind"):
    out, d, p = [], dt.date.fromisoformat(start), base
    while len(out) < n:
        if d.weekday() < 5:
            p += 0.5
            out.append({"date": d.isoformat(), "open": p - 0.2, "high": p + 1, "low": p - 1, "close": p,
                        "volume": 1_000_000.0, "turnover": p * 1_000_000, "trades": 900.0, "source": source})
        d += dt.timedelta(days=1)
    return out


def fm_price_rows(bs):
    return [{"date": b["date"], "stock_id": "2330", "Trading_Volume": b["volume"], "Trading_money": b["turnover"],
             "open": b["open"], "max": b["high"], "min": b["low"], "close": b["close"], "spread": 0,
             "Trading_turnover": b.get("trades", 900.0)} for b in bs]


def twse_month_json(bs):
    def roc(d):
        y, m, dd = d.split("-")
        return "%d/%s/%s" % (int(y) - 1911, m, dd)
    return {"stat": "OK", "fields": ["日期", "成交股數", "成交金額", "開盤價", "最高價", "最低價", "收盤價", "漲跌價差", "成交筆數", "註記"],
            "data": [[roc(b["date"]), "{:,.0f}".format(b["volume"]), "{:,.0f}".format(b["turnover"]), str(b["open"]),
                      str(b["high"]), str(b["low"]), str(b["close"]), "+0.50", "900", ""] for b in bs]}


INFO_ROWS = [
    {"industry_category": "半導體業", "stock_id": "2330", "stock_name": "台積電", "type": "twse"},
    {"industry_category": "半導體業", "stock_id": "6488", "stock_name": "環球晶", "type": "tpex"},
    {"industry_category": "ETF", "stock_id": "0050", "stock_name": "元大台灣50", "type": "twse"},
    {"industry_category": "半導體業", "stock_id": "2303", "stock_name": "聯電", "type": "twse"},
    {"industry_category": "電子零組件業", "stock_id": "2308", "stock_name": "台達電", "type": "twse"},
    {"industry_category": "金融保險業", "stock_id": "2891", "stock_name": "中信金", "type": "twse"},
    {"industry_category": "金融保險業", "stock_id": "2882", "stock_name": "國泰金", "type": "twse"},
]
