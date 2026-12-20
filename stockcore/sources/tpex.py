"""櫃買中心（TPEx）公開資料：個股日成交資訊、OpenAPI。

TPEx 網站曾改版，端點有新舊兩種：先試新版 www/zh-tw 路徑，失敗再試舊版 st43_result.php。
成交量原始單位為「仟股」、成交金額「仟元」，這裡統一換成股／元。
"""
import datetime as dt

from ..http import SourceError
from .twse import months_between, num, roc_to_iso

SRC = "TPEx"
NEW = "https://www.tpex.org.tw/www/zh-tw/afterTrading/tradingStock"
OLD = "https://www.tpex.org.tw/web/stock/aftertrading/daily_trading_info/st43_result.php"
OPENAPI = "https://www.tpex.org.tw/openapi/v1"


def _row(date, vol_k, amt_k, o, h, l, c, trades):
    v, a = num(vol_k), num(amt_k)
    return {"date": roc_to_iso(date) or date, "open": num(o), "high": num(h), "low": num(l), "close": num(c),
            "volume": v * 1000 if v is not None else None, "turnover": a * 1000 if a is not None else None,
            "trades": num(trades), "source": SRC}


class TPEx:
    name = SRC

    def __init__(self, http):
        self.http = http

    def _new(self, sid, year, month):
        j = self.http.get(NEW, {"code": sid, "date": "%04d/%02d/01" % (year, month), "response": "json"},
                          source=SRC).json()
        if not isinstance(j, dict):
            raise SourceError("format", "TPEx 新版端點格式不符", source=SRC)
        tables = j.get("tables") or []
        if not tables or str(j.get("stat", "ok")).lower() not in ("ok", ""):
            return []
        t = tables[0]
        fields = ["".join(str(f).split()) for f in (t.get("fields") or [])]  # 實測欄名是「日 期」（含空格）
        rows = t.get("data") or []

        def col(*keys):
            for k in keys:
                for i, f in enumerate(fields):
                    if k in f:
                        return i
            return None
        ix = [col("日期"), col("成交股數", "成交仟股", "成交張數", "成交量"), col("成交金額", "成交仟元"), col("開盤"),
              col("最高"), col("最低"), col("收盤"), col("成交筆數", "筆數")]
        if None in ix[:2] + ix[3:7]:
            raise SourceError("format", "TPEx 新版欄位名稱改了：%s" % fields, source=SRC)
        vname = fields[ix[1]]
        vmul = 1 if "股數" in vname and "仟" not in vname else 1000  # 仟股、張都是 ×1000 才是股
        amul = 1000 if ix[2] is not None and "仟" in fields[ix[2]] else 1
        out = []
        for r in rows:
            v, a = num(r[ix[1]]), (num(r[ix[2]]) if ix[2] is not None else None)
            out.append({"date": roc_to_iso(r[ix[0]]) or r[ix[0]], "open": num(r[ix[3]]), "high": num(r[ix[4]]),
                        "low": num(r[ix[5]]), "close": num(r[ix[6]]),
                        "volume": v * vmul if v is not None else None, "turnover": a * amul if a is not None else None,
                        "trades": num(r[ix[7]]) if ix[7] is not None else None, "source": SRC})
        return out

    def _old(self, sid, year, month):
        j = self.http.get(OLD, {"l": "zh-tw", "d": "%d/%02d" % (year - 1911, month), "stkno": sid, "_": 1},
                          source=SRC).json()
        rows = (j or {}).get("aaData") or []
        return [_row(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[8] if len(r) > 8 else None) for r in rows]

    def stock_day(self, sid, year, month):
        try:
            return self._new(sid, year, month)
        except SourceError as e:
            if e.code in ("limit", "auth"):
                raise
            return self._old(sid, year, month)

    def price(self, sid, start, end):
        out = []
        for y, m in months_between(start, end):
            out.extend(self.stock_day(sid, y, m))
        return [b for b in out if b["date"] and start <= b["date"] <= end]

    def openapi(self, path):
        j = self.http.get(OPENAPI + path, source=SRC).json()
        if not isinstance(j, list):
            raise SourceError("format", "TPEx OpenAPI %s 格式不符" % path, source=SRC)
        return j
