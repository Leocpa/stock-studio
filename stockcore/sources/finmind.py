"""FinMind v4 資料源（https://api.finmindtrade.com/api/v4/data）。

token 一律放在 Authorization 標頭（不進網址、不進日誌）。
使用 FinMind 資料請標示來源「FinMind」；商業用途請先確認其授權方案。
"""
import datetime as dt

from ..http import SourceError
from ..session import classify_quote

BASE = "https://api.finmindtrade.com/api/v4/data"
SNAPSHOT = "https://api.finmindtrade.com/api/v4/taiwan_stock_tick_snapshot"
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

    # ---------- 即時資訊（需 Sponsor 以上；官方文件：taiwan_stock_tick_snapshot） ----------
    def tick_snapshot(self, ids, clock):
        """個股／指數即時快照。成交時間 date 一律交給 classify_quote 判斷是否即時，
        不信任任何「已收盤／即時」字樣；方案不足時丟出 SourceError(auth/http)，由呼叫端改用其他來源。"""
        if not self.token:
            raise SourceError("auth", "FinMind 即時資訊需要 token（Sponsor 以上方案）", source=SRC)
        out, seen = [], set()

        def fetch(data_id):
            r = self.http.get(SNAPSHOT, {"data_id": data_id},
                              headers={"Authorization": "Bearer " + self.token}, source=SRC)
            j = r.json()
            if not isinstance(j, dict):
                raise SourceError("format", "FinMind 即時回應格式不符", source=SRC)
            st = j.get("status")
            if st not in (200, None):
                msg = str(j.get("msg") or "")
                code = "limit" if st in (402, 429) else ("auth" if st in (400, 401, 403) else "http")
                raise SourceError(code, "FinMind 即時：%s（status %s）" % (msg, st), st, SRC)
            data = j.get("data")
            if not isinstance(data, list):
                raise SourceError("format", "FinMind 即時回應缺少 data 陣列", source=SRC)
            return data

        rows = fetch(",".join(ids))
        got = {str(r.get("stock_id")) for r in rows}
        for i in ids:  # 多代號寫法若不被接受，逐檔補查（文件未給多代號的分隔格式，不猜）
            if i not in got and len(ids) > 1:
                try:
                    rows += fetch(i)
                except SourceError:
                    pass
        t = clock()
        for r in rows:
            sid = str(r.get("stock_id") or "")
            if not sid or sid in seen:
                continue
            seen.add(sid)
            last = _f(r.get("close"))
            d, tm = _split_dt(r.get("date"))
            c = classify_quote(d, tm, last, t)
            chg = _f(r.get("change_price"))
            prev = _f(r.get("yesterday_close"))
            if prev is None and last is not None and chg is not None:
                prev = round(last - chg, 2)
            out.append({
                "id": sid, "name": r.get("name") or None, "market": None,
                "price": last, "prevClose": prev, "change": chg,
                "changePct": _f(r.get("change_rate")),
                "open": _f(r.get("open")), "high": _f(r.get("high")), "low": _f(r.get("low")),
                "volume": _f(r.get("total_volume")),  # 上市櫃單位：張
                "bid": _f(r.get("buy_price")), "ask": _f(r.get("sell_price")),
                "upper": _f(r.get("limit_up")), "lower": _f(r.get("limit_down")),
                "asOf": "%s %s" % (d, tm) if d else None, **c, "source": SRC})
        return out


def _split_dt(v):
    """'2026-11-27 13:30:00.000000' → ('20261127', '13:30:00')；格式不符回 (None, None)。"""
    try:
        x = dt.datetime.strptime(str(v)[:19], "%Y-%m-%d %H:%M:%S")
        return x.strftime("%Y%m%d"), x.strftime("%H:%M:%S")
    except ValueError:
        return None, None
