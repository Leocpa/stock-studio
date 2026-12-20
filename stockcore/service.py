"""資料服務層：統一代碼解析、多來源備援、快取、完整性驗證，回傳一致的 envelope。

envelope = {"ok", "data", "meta": {source, fetchedAt, period, cached, stale, quality, notes}, "error"}
絕不產生假資料：全部來源失敗就回 ok=False 與具體原因；用過期快取時 meta.stale=True。
"""
import os
import datetime as dt

from .cache import Cache
from .http import Http, SourceError
from .session import now_tw
from .sources.finmind import FinMind
from .sources.mis import MIS
from .sources.tpex import TPEx
from .sources.twse import TWSE
from .symbols import Resolver
from .validate import clean_bars, reconcile

TTL = {"info": 24 * 3600, "price": 600, "price_hist": 6 * 3600, "chips": 1800, "revenue": 6 * 3600,
       "fin": 12 * 3600, "quote": 3}
HOST_GAP = {"www.twse.com.tw": 2.5, "www.tpex.org.tw": 2.5, "openapi.twse.com.tw": 1.0}


def _ok(data, **meta):
    meta.setdefault("fetchedAt", now_tw().strftime("%Y-%m-%d %H:%M:%S") + "+08:00")
    return {"ok": True, "data": data, "meta": meta, "error": None}


def _err(code, message, **meta):
    return {"ok": False, "data": None, "meta": meta, "error": {"code": code, "message": message}}


class DataService:
    def __init__(self, http=None, cache=None, token=None, clock=now_tw, mis=None):
        self.http = http or Http(min_interval=HOST_GAP)
        self.cache = cache or Cache()
        self.clock = clock
        self.fm = FinMind(self.http, token)
        self.twse, self.tpex = TWSE(self.http), TPEx(self.http)
        self.mis = mis or MIS(clock=clock)
        self._resolver = None

    # ---------- 代碼解析 ----------
    def resolver(self):
        if self._resolver and self._resolver.loaded:
            return self._resolver
        rows, _, _ = self.cache.get("finmind:info", TTL["info"], allow_stale=True)
        if rows is None:
            try:
                rows = self.fm.info()
                self.cache.set("finmind:info", rows)
            except SourceError:
                rows = []
        self._resolver = Resolver(rows)
        return self._resolver

    def symbol(self, q):
        r = self.resolver().resolve(q)
        if r is None:
            return _err("not_found", "找不到代碼或名稱：%s" % q)
        notes = [] if self._resolver.loaded else ["證券清單（FinMind TaiwanStockInfo）暫時取不到，市場別只能依格式推斷"]
        if r.get("confidence") == "ambiguous":
            return _err("ambiguous", "名稱對應多檔，請指定代碼", candidates=r["candidates"])
        return _ok(r, source="FinMind TaiwanStockInfo" if self._resolver.loaded else "format", notes=notes)

    def _resolve_or_err(self, q):
        r = self.resolver().resolve(q)
        if r is None or r.get("confidence") == "ambiguous":
            return None, _err("not_found", "找不到代碼或名稱：%s" % q)
        return r, None

    # ---------- 日 K ----------
    def history(self, q, start=None, end=None, source="auto"):
        sym, e = self._resolve_or_err(q)
        if e:
            return e
        today = self.clock().date()
        end = end or today.isoformat()
        start = start or (today - dt.timedelta(days=400)).isoformat()
        if sym["category"] in ("futures", "warrant", "unknown", "index") and source == "auto":
            return _err("unsupported", "證券類別「%s」目前不提供日 K 查詢" % sym["category"], symbol=sym)
        key = "hist:%s:%s:%s:%s" % (sym["id"], start, end, source)
        ttl = TTL["price"] if end >= today.isoformat() else TTL["price_hist"]
        hit, age, fresh = self.cache.get(key, ttl)
        if fresh:
            hit["meta"].update(cached=True, cacheAgeSec=int(age))
            return hit
        chain = {"auto": ["finmind", "official"], "finmind": ["finmind"], "official": ["official"]}.get(source)
        if chain is None:
            return _err("bad_param", "source 只能是 auto／finmind／official")
        attempts, got, used = [], None, None
        for step in chain:
            try:
                if step == "finmind":
                    got, used = self.fm.price(sym["id"], start, end), "FinMind"
                else:
                    got, used = self._official_price(sym, start, end)
                if got:
                    break
                attempts.append({"source": step, "error": "empty"})
            except SourceError as ex:
                attempts.append({"source": step, "error": ex.to_dict()})
        if not got:
            stale, sage, _ = self.cache.get(key, ttl, allow_stale=True)
            if stale:
                stale["meta"].update(cached=True, stale=True, cacheAgeSec=int(sage), attempts=attempts)
                return stale
            return _err("no_data", "所有資料源都沒有取得 %s 的日 K" % sym["id"], attempts=attempts, symbol=sym)
        bars, quality = clean_bars(got, self.clock(), start, end)
        res = _ok({"symbol": sym, "bars": bars, "volumeUnit": "shares"}, source=used, period={"start": start, "end": end},
                  cached=False, stale=False, quality=quality, attempts=attempts,
                  notes=["日 K 為未還原價；成交量單位為股（1 張＝1000 股）"])
        if quality["ok"]:
            self.cache.set(key, res)
        return res

    def _official_price(self, sym, start, end):
        order = {"twse": [self.twse, self.tpex], "tpex": [self.tpex, self.twse]}.get(sym["market"], [self.twse, self.tpex])
        last = None
        for src in order:
            try:
                rows = src.price(sym["id"], start, end)
                if rows:
                    return rows, src.name
            except SourceError as ex:
                last = ex
        if last:
            raise last
        return [], None

    def crosscheck(self, q, start, end):
        """FinMind 與官方（證交所／櫃買）收盤價對帳；兩邊都取得才有意義。"""
        a, b = self.history(q, start, end, "finmind"), self.history(q, start, end, "official")
        if not (a["ok"] and b["ok"]):
            return _err("no_data", "對帳需要兩個來源都有資料", finmind=a.get("error"), official=b.get("error"))
        official = b["meta"]["source"]
        # 櫃買官方成交量以「張」為單位且不含零股，FinMind 含零股，所以容許差較大；證交所兩邊應幾乎一致
        vol_tol = 6.0 if official == "TPEx" else 1.0
        res = reconcile(a["data"]["bars"], b["data"]["bars"], label=("finmind", "official"), vol_tol_pct=vol_tol)
        res["volumeTolerancePct"] = vol_tol
        return _ok(res, source="FinMind vs " + official, period={"start": start, "end": end},
                   notes=["收盤價容許 0.5%%；成交量容許 %.0f%%" % vol_tol])

    # ---------- 籌碼／營收／財報 ----------
    def _fm_dataset(self, kind, q, start, end, fn_name, ttl_key):
        sym, e = self._resolve_or_err(q)
        if e:
            return e
        end = end or self.clock().date().isoformat()
        key = "%s:%s:%s:%s" % (kind, sym["id"], start, end)
        hit, age, fresh = self.cache.get(key, TTL[ttl_key])
        if fresh:
            hit["meta"].update(cached=True, cacheAgeSec=int(age))
            return hit
        try:
            rows = getattr(self.fm, fn_name)(sym["id"], start, end)
        except SourceError as ex:
            stale, sage, _ = self.cache.get(key, TTL[ttl_key], allow_stale=True)
            if stale:
                stale["meta"].update(cached=True, stale=True, cacheAgeSec=int(sage), upstreamError=ex.to_dict())
                return stale
            return _err(ex.code, str(ex), symbol=sym, source="FinMind")
        res = _ok({"symbol": sym, "rows": rows}, source="FinMind", period={"start": start, "end": end}, cached=False,
                  stale=False, quality={"ok": bool(rows), "rows": len(rows),
                                        "warnings": [] if rows else [{"code": "empty", "message": "此期間沒有資料"}]})
        if rows:
            self.cache.set(key, res)
        return res

    def chips(self, q, start, end=None):
        return self._fm_dataset("chips", q, start, end, "institutional", "chips")

    def revenue(self, q, start, end=None):
        return self._fm_dataset("rev", q, start, end, "revenue", "revenue")

    def financials(self, q, start, end=None):
        return self._fm_dataset("fin", q, start, end, "financial_statements", "fin")

    def balance_sheet(self, q, start, end=None):
        return self._fm_dataset("bs", q, start, end, "balance_sheet", "fin")

    def cashflow(self, q, start, end=None):
        return self._fm_dataset("cf", q, start, end, "cashflow", "fin")

    def per(self, q, start, end=None):
        return self._fm_dataset("per", q, start, end, "per", "revenue")

    def dividend(self, q, start, end=None):
        return self._fm_dataset("div", q, start, end, "dividend", "fin")

    def analysis(self, q, with_series=False):
        from .report import build_report
        return build_report(self, q, with_series=with_series)

    # ---------- 即時報價 ----------
    def quote(self, ids):
        """來源順序：FinMind 即時快照（有 token 且方案允許）→ 證交所 MIS。
        環境變數 REALTIME_SOURCE=mis 可強制只用 MIS；finmind 則不退回。是否即時一律由成交時間判斷。"""
        ids = [i for i in (s.strip().upper() for s in ids) if i][:30]
        if not ids:
            return _err("bad_param", "請提供 ids")
        key = "quote:" + ",".join(sorted(ids))
        hit, age, fresh = self.cache.get(key, TTL["quote"])
        if fresh:
            return hit
        pref = (os.environ.get("REALTIME_SOURCE") or "auto").lower()
        rows, notes, used = [], [], []
        if pref != "mis" and self.fm.token:
            off, _, off_fresh = self.cache.get("fm_rt_off", 600)
            if off_fresh:
                notes.append("FinMind 即時資訊暫停嘗試（10 分鐘內曾失敗：%s），改用證交所 MIS" % off)
            else:
                try:
                    rows = self.fm.tick_snapshot(ids, self.clock)
                    used.append("FinMind")
                    self._fill_names(rows)
                except SourceError as ex:
                    self.cache.set("fm_rt_off", str(ex)[:120])
                    notes.append("FinMind 即時資訊不可用（%s；需 Sponsor 以上方案），改用證交所 MIS" % ex)
        elif pref != "mis":
            notes.append("未設定 FinMind token，使用證交所 MIS")
        need = [i for i in ids if i not in {r["id"] for r in rows}]
        if need and pref != "finmind":
            try:
                rows += self.mis.quotes(need)
                used.append("TWSE MIS")
            except SourceError as ex:
                if not rows:
                    return _err(ex.code, str(ex), source="TWSE MIS", notes=notes,
                                hint="即時報價需要能連到 mis.twse.com.tw 的後端；請確認後端有啟動且網路可連")
                notes.append("部分代號改查證交所 MIS 失敗：%s" % ex)
        elif need and not rows:
            return _err("empty", "FinMind 查無即時資料", source="FinMind", notes=notes)
        got = {r["id"] for r in rows}
        res = _ok(rows, source=" + ".join(used) or "none", realtimeAny=any(r["isRealtime"] for r in rows),
                  missing=[i for i in ids if i not in got],
                  notes=notes + ["isRealtime=false 的報價一律是收盤價或延遲資料，不是即時報價"])
        self.cache.set(key, res)
        return res

    def _fill_names(self, rows):
        try:
            rs = self.resolver()
            for r in rows:
                info = rs.resolve(r["id"]) or {}
                r["name"] = r["name"] or info.get("name") or None
                r["market"] = r["market"] or info.get("market")
        except Exception:
            pass
