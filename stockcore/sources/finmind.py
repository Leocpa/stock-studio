"""FinMind v4 資料源（https://api.finmindtrade.com/api/v4/data）。

token 一律放在 Authorization 標頭（不進網址、不進日誌）。
使用 FinMind 資料請標示來源「FinMind」；商業用途請先確認其授權方案。
"""
from ..http import SourceError

BASE = "https://api.finmindtrade.com/api/v4/data"
SRC = "FinMind"


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


class FinMind:
    name = SRC

    def __init__(self, http, token=None, base=BASE):
        self.http, self.token, self.base = http, token, base

    def _get(self, dataset, data_id=None, start=None, end=None):
        headers = {"Authorization": "Bearer " + self.token} if self.token else {}
        r = self.http.get(self.base, {"dataset": dataset, "data_id": data_id, "start_date": start, "end_date": end},
                          headers=headers, source=SRC)
        j = r.json()
        if not isinstance(j, dict):
            raise SourceError("format", "FinMind 回應格式不符", source=SRC)
        st = j.get("status")
        if st not in (200, None):
            msg = str(j.get("msg") or "")
            code = "limit" if st in (402, 429) or "limit" in msg.lower() else ("auth" if st in (401, 403) else "http")
            raise SourceError(code, "FinMind：%s（status %s）" % (msg, st), st, SRC)
        data = j.get("data")
        if not isinstance(data, list):
            raise SourceError("format", "FinMind 回應缺少 data 陣列", source=SRC)
        return data

    # 證券基本資料（含 type=twse/tpex、產業別）
    def info(self):
        return self._get("TaiwanStockInfo")

    def price(self, sid, start, end=None):
        rows = self._get("TaiwanStockPrice", sid, start, end)
        out = []
        for r in rows:
            out.append({"date": r.get("date"), "open": _f(r.get("open")), "high": _f(r.get("max")),
                        "low": _f(r.get("min")), "close": _f(r.get("close")),
                        "volume": _f(r.get("Trading_Volume")), "turnover": _f(r.get("Trading_money")),
                        "trades": _f(r.get("Trading_turnover")), "source": SRC})
        return out

    def per(self, sid, start, end=None):
        return self._get("TaiwanStockPER", sid, start, end)

    def institutional(self, sid, start, end=None):
        """三大法人買賣超（股）。回傳依日期彙整：{date, foreign, trust, dealer, total}（買-賣）。"""
        rows = self._get("TaiwanStockInstitutionalInvestorsBuySell", sid, start, end)
        by = {}
        for r in rows:
            d = by.setdefault(r["date"], {"date": r["date"], "foreign": 0.0, "trust": 0.0, "dealer": 0.0})
            net = (_f(r.get("buy")) or 0) - (_f(r.get("sell")) or 0)
            n = str(r.get("name") or "")
            if n.startswith("Foreign"):
                d["foreign"] += net
            elif n == "Investment_Trust":
                d["trust"] += net
            elif n.startswith("Dealer"):
                d["dealer"] += net
        out = []
        for d in sorted(by):
            x = by[d]
            x["total"] = x["foreign"] + x["trust"] + x["dealer"]
            x["source"] = SRC
            out.append(x)
        return out

    def margin(self, sid, start, end=None):
        return self._get("TaiwanStockMarginPurchaseShortSale", sid, start, end)

    def revenue(self, sid, start, end=None):
        rows = self._get("TaiwanStockMonthRevenue", sid, start, end)
        out = []
        for r in rows:
            out.append({"date": r.get("date"), "year": r.get("revenue_year"), "month": r.get("revenue_month"),
                        "revenue": _f(r.get("revenue")), "source": SRC})
        # 年增率：與去年同月比（資料需涵蓋去年同月）
        idx = {(x["year"], x["month"]): x["revenue"] for x in out}
        for x in out:
            ly = idx.get((x["year"] - 1, x["month"])) if isinstance(x["year"], int) else None
            x["yoyPct"] = round((x["revenue"] / ly - 1) * 100, 2) if ly and x["revenue"] is not None else None
        return out

    def financial_statements(self, sid, start, end=None):
        """綜合損益表（長表：date, type, value, origin_name）。"""
        return self._get("TaiwanStockFinancialStatements", sid, start, end)

    def balance_sheet(self, sid, start, end=None):
        return self._get("TaiwanStockBalanceSheet", sid, start, end)

    def cashflow(self, sid, start, end=None):
        return self._get("TaiwanStockCashFlowsStatement", sid, start, end)

    def dividend(self, sid, start, end=None):
        return self._get("TaiwanStockDividend", sid, start, end)
