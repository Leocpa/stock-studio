"""證交所（TWSE）公開資料：個股日成交資訊（STOCK_DAY）、三大法人（T86）、OpenAPI。

STOCK_DAY 一次回一個月；證交所無公告額度，請求之間保持間隔（Http.min_interval）。
"""
import datetime as dt
import re

from ..http import SourceError

SRC = "TWSE"
STOCK_DAY = "https://www.twse.com.tw/exchangeReport/STOCK_DAY"
T86 = "https://www.twse.com.tw/rwd/zh/fund/T86"
OPENAPI = "https://openapi.twse.com.tw/v1"


def num(x):
    if x is None:
        return None
    s = str(x).replace(",", "").strip()
    if s in ("", "-", "--", "X0.00"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def roc_to_iso(s):
    """'115/12/01'（民國）→ '2026-12-01'；已是西元則原樣標準化。"""
    m = re.fullmatch(r"\s*(\d{2,4})[/-](\d{1,2})[/-](\d{1,2})\s*", str(s))
    if not m:
        return None
    y = int(m.group(1))
    y = y + 1911 if y < 1911 else y
    try:
        return dt.date(y, int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return None


def months_between(start, end):
    a, b = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    y, m = a.year, a.month
    while (y, m) <= (b.year, b.month):
        yield y, m
        m += 1
        if m > 12:
            y, m = y + 1, 1


class TWSE:
    name = SRC

    def __init__(self, http):
        self.http = http

    def stock_day(self, sid, year, month):
        """單月日 K（股數、元）。查無資料回 []，格式異常才丟錯。"""
        j = self.http.get(STOCK_DAY, {"response": "json", "date": "%04d%02d01" % (year, month), "stockNo": sid},
                          source=SRC).json()
        if not isinstance(j, dict):
            raise SourceError("format", "TWSE STOCK_DAY 格式不符", source=SRC)
        if str(j.get("stat", "")).upper() != "OK":
            return []  # 「很抱歉，沒有符合條件的資料!」＝該月無資料（未上市、停牌或尚未開始）
        fields, rows = ["".join(str(f).split()) for f in (j.get("fields") or [])], j.get("data") or []
        ix = {name: i for i, name in enumerate(fields)}

        def col(*keys):
            for k in keys:
                for name, i in ix.items():
                    if k in name:
                        return i
            return None
        ci = {"date": col("日期"), "volume": col("成交股數"), "turnover": col("成交金額"), "open": col("開盤"),
              "high": col("最高"), "low": col("最低"), "close": col("收盤"), "trades": col("成交筆數")}
        if any(ci[k] is None for k in ("date", "volume", "open", "high", "low", "close")):
            raise SourceError("format", "TWSE STOCK_DAY 欄位名稱改了：%s" % fields, source=SRC)
        out = []
        for r in rows:
            out.append({"date": roc_to_iso(r[ci["date"]]), "open": num(r[ci["open"]]), "high": num(r[ci["high"]]),
                        "low": num(r[ci["low"]]), "close": num(r[ci["close"]]), "volume": num(r[ci["volume"]]),
                        "turnover": num(r[ci["turnover"]]) if ci["turnover"] is not None else None,
                        "trades": num(r[ci["trades"]]) if ci["trades"] is not None else None, "source": SRC})
        return out

    def price(self, sid, start, end):
        out = []
        for y, m in months_between(start, end):
            out.extend(self.stock_day(sid, y, m))
        return [b for b in out if b["date"] and start <= b["date"] <= end]

    def institutional_day(self, date_iso):
        """某日全部上市股票的三大法人買賣超（股）。回傳 {stock_id: {foreign,trust,dealer,total}}。"""
        j = self.http.get(T86, {"date": date_iso.replace("-", ""), "selectType": "ALL", "response": "json"},
                          source=SRC).json()
        if str(j.get("stat", "")).upper() != "OK":
            return {}
        fields, rows = ["".join(str(f).split()) for f in (j.get("fields") or [])], j.get("data") or []

        def find(*keys, exclude=()):
            for i, f in enumerate(fields):
                if all(k in f for k in keys) and not any(x in f for x in exclude):
                    return i
            return None
        i_id = find("證券代號")
        i_f = find("外陸資買賣超股數")          # 外陸資（不含外資自營商）
        i_fd = find("外資自營商買賣超股數")      # 外資自營商
        i_t = find("投信買賣超股數")
        i_d = find("自營商買賣超股數", exclude=("自行", "避險", "外資"))
        i_all = find("三大法人買賣超股數")
        if None in (i_id, i_f, i_t, i_d, i_all):
            raise SourceError("format", "TWSE T86 欄位名稱改了：%s" % fields, source=SRC)
        out = {}
        for r in rows:
            fo = (num(r[i_f]) or 0) + ((num(r[i_fd]) or 0) if i_fd is not None else 0)
            out[str(r[i_id]).strip()] = {"foreign": fo, "trust": num(r[i_t]), "dealer": num(r[i_d]),
                                        "total": num(r[i_all])}
        return out

    def openapi(self, path):
        """OpenAPI（JSON 陣列）。例如 /opendata/t187ap05_L（上市公司每月營業收入彙總表）。"""
        j = self.http.get(OPENAPI + path, source=SRC).json()
        if not isinstance(j, list):
            raise SourceError("format", "TWSE OpenAPI %s 格式不符" % path, source=SRC)
        return j
