"""盤中監控引擎：每次 tick 取一批即時報價、評估策略條件、更新狀態機、記錄事件並（選擇性）通知。

狀態：WATCH／NEAR／TRIGGERED／INVALIDATED／ABSTAIN／EXPIRED
  - TRIGGERED 只在「進場階段」（09:15–10:30，且早於 13:00）產生；其他時段即使條件成立也只維持 WATCH（不追價）。
  - NEAR（只差一條）只更新狀態，不通知。
  - 報價無效（非即時、過舊、非今日、無成交、停牌）→ ABSTAIN，不評估、不產生訊號。
  - 同時段量比由 intraday_snapshots 累積；歷史天數不足 → 不可計算 → 相關策略 ABSTAIN（不推估）。
  - TRIGGERED 之後現價跌破停損 → INVALIDATED（當日不再觸發），並通知一次。
  - 依賴注入：bars_fn、quote_fn、ctx_fn、notifier 都可替換，所以可用歷史回放與假資料測試。
  - 本模組沒有任何下單動作。
"""
import datetime as dt
import statistics

from . import db as V2DB
from . import notify as N
from . import risk as R
from . import strategies as S
from .calendar import may_signal_new_entry, phase_of
from .watchlist import active_entries

BATCH = 50   # FinMind 即時快照 2027-02 起每次最多 50 檔


def _parse_ts(s):
    return dt.datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")


def check_quote(q, now, max_age_sec):
    """回傳 (ok, reason)。不信任來源自己的旗標：同時檢查日期、時間差與價格。"""
    if not q:
        return False, "沒有取得報價"
    if not q.get("isRealtime"):
        return False, "報價非即時（%s）" % (q.get("label") or "收盤或延遲資料")
    px = q.get("price")
    if not isinstance(px, (int, float)) or px <= 0:
        return False, "尚無有效成交價（可能停牌或未開盤）"
    try:
        qt = _parse_ts(q["asOf"])
    except (KeyError, TypeError, ValueError):
        return False, "報價缺少成交時間"
    if qt.date() != now.date():
        return False, "報價不是今日資料"
    age = (now - qt).total_seconds()
    if age > max_age_sec:
        return False, "報價已 %d 秒未更新（上限 %d 秒）" % (age, max_age_sec)
    if age < -60:
        return False, "報價時間晚於系統時間（時鐘或資料異常）"
    return True, None


def same_time_rel_volume(db, stock_id, now, mon):
    """今日累計量 ÷ 過去各日「同一時間」累計量的平均。回傳 (值或 None, 說明)。
    歷史天數 < relvol_min_days → None（不可計算）。累計量一律來自本系統累積的即時快照。"""
    today = now.date().isoformat()
    cur = db.execute("SELECT cum_volume_lots FROM intraday_snapshots WHERE stock_id=? AND trade_date=? AND is_realtime=1 AND ts<=? "
                     "AND cum_volume_lots IS NOT NULL ORDER BY ts DESC LIMIT 1", (stock_id, today, now.strftime("%Y-%m-%d %H:%M:%S"))).fetchone()
    if not cur:
        return None, "今日沒有累計量快照"
    days = [r[0] for r in db.execute("SELECT DISTINCT trade_date FROM intraday_snapshots WHERE stock_id=? AND trade_date<? AND is_realtime=1 "
                                     "ORDER BY trade_date DESC LIMIT ?", (stock_id, today, mon["relvol_lookback_days"]))]
    tol = mon["relvol_tolerance_min"] * 60
    vals = []
    for d in days:
        target = dt.datetime.combine(dt.date.fromisoformat(d), now.time())
        best = None
        for r in db.execute("SELECT ts, cum_volume_lots FROM intraday_snapshots WHERE stock_id=? AND trade_date=? AND is_realtime=1 AND cum_volume_lots IS NOT NULL",
                            (stock_id, d)):
            gap = abs((_parse_ts(r["ts"]) - target).total_seconds())
            if gap <= tol and (best is None or gap < best[0]):
                best = (gap, r["cum_volume_lots"])
        if best and best[1] > 0:
            vals.append(best[1])
    if len(vals) < mon["relvol_min_days"]:
        return None, "同時段歷史快照只有 %d 日，少於 %d 日，不可計算" % (len(vals), mon["relvol_min_days"])
    return cur["cum_volume_lots"] / statistics.mean(vals), "樣本 %d 日" % len(vals)


class Monitor:
    def __init__(self, db, params, cal, watchlist, bars_fn, quote_fn, notifier=None, ctx_fn=None):
        """bars_fn(id)→日 K list（可含今日，會被排除）；quote_fn(ids)→{id: 報價列}（service.quote 的列格式）。"""
        self.db, self.P, self.cal, self.wl = db, params, cal, watchlist
        self.bars_fn, self.quote_fn, self.ctx_fn, self.notifier = bars_fn, quote_fn, ctx_fn, notifier

    # ---- 一次輪詢 ----
    def tick(self, now):
        P, mon = self.P, self.P["monitor"]
        phase = phase_of(now, self.cal, P)
        out = {"phase": phase, "now": now.strftime("%Y-%m-%d %H:%M:%S"), "events": [], "states": {}, "skipped": None, "errors": []}
        if phase in ("non_trading", "unknown_day"):
            out["skipped"] = "非交易日或交易日未確認，不產生訊號（%s）" % self.cal.reason(now.date())
            return out
        if phase in ("preopen", "after"):
            out["skipped"] = "不在盤中時段（%s）" % phase
            return out
        today = now.date().isoformat()
        entries = active_entries(self.wl, today)
        for e in self.wl.get("expired", []):
            for sid in e["strategies"]:
                V2DB.set_state(self.db, e["id"], sid, today, "EXPIRED", [], None)
        ids = [e["id"] for e in entries]
        if not ids:
            out["skipped"] = "追蹤名單為空或全部已過期"
            return out
        quotes, err = self._quotes(ids)
        if err:
            out["errors"].append(err)
            for e in entries:
                for sid in e["strategies"]:
                    self._put(out, e["id"], sid, today, "ABSTAIN", reason="報價來源失敗：" + err)
            if self.notifier:
                self.notifier.system_error("quote_source", "盤中報價取得失敗：" + err)
            return out
        for e in entries:
            self._one(out, e, quotes.get(e["id"]), now, phase, today)
        return out

    def _quotes(self, ids):
        got = {}
        try:
            for i in range(0, len(ids), BATCH):
                part = self.quote_fn(ids[i:i + BATCH]) or {}
                got.update(part)
        except Exception as ex:
            return {}, "%s: %s" % (type(ex).__name__, str(ex)[:200])
        return got, None

    def _put(self, out, sid_stock, strat, today, state, conds=None, plan=None, reason=None):
        V2DB.set_state(self.db, sid_stock, strat, today, state, conds, plan, data_status="ok" if state != "ABSTAIN" else "abstain")
        out["states"].setdefault(sid_stock, {})[strat] = {"state": state, "reason": reason}

    def _one(self, out, e, q, now, phase, today):
        P, mon = self.P, self.P["monitor"]
        sid = e["id"]
        ok, why = check_quote(q, now, mon["max_quote_age_sec"])
        if not ok:
            for s in e["strategies"]:
                self._put(out, sid, s, today, "ABSTAIN", reason=why)
            return
        V2DB.save_snapshot(self.db, sid, now.strftime("%Y-%m-%d %H:%M:%S"), q["price"], q.get("volume"), q.get("bid"), q.get("ask"),
                           True, q["asOf"], q.get("source") or "unknown")
        bars = [b for b in (self.bars_fn(sid) or []) if b["date"] < today]      # 只用已完成的日 K
        if len(bars) < mon["min_bars"]:
            for s in e["strategies"]:
                self._put(out, sid, s, today, "ABSTAIN", reason="日 K 只有 %d 根，少於 %d 根" % (len(bars), mon["min_bars"]))
            return
        age_d = (now.date() - dt.date.fromisoformat(bars[-1]["date"])).days
        if age_d > mon["max_bar_age_days"]:
            for s in e["strategies"]:
                self._put(out, sid, s, today, "ABSTAIN", reason="日 K 最新只到 %s（%d 天前），資料過舊" % (bars[-1]["date"], age_d))
            return
        rv, rv_note = same_time_rel_volume(self.db, sid, now, mon)
        live = {"price": q["price"], "open": q.get("open"), "high": q.get("high"), "low": q.get("low"), "relVol": rv,
                "asOf": q["asOf"], "isRealtime": True}
        ctx = self.ctx_fn(sid) if self.ctx_fn else {}
        results = {r["strategy"]: r for r in S.evaluate_all(bars, P, live=live, ctx=ctx, trading_ok=True)}
        triggered = []
        for s in e["strategies"]:
            r = results.get(s)
            if not r or r["status"] == "DISABLED":
                continue
            prev = V2DB.get_state(self.db, sid, s, today)
            pstate = prev["state"] if prev else None
            if pstate == "INVALIDATED":                                  # 當日已失效，不再翻回
                out["states"].setdefault(sid, {})[s] = {"state": "INVALIDATED", "reason": "當日已失效"}
                continue
            if pstate == "TRIGGERED":
                plan = prev["plan"] or {}
                if plan.get("stop") is not None and q["price"] <= plan["stop"]:
                    eid, new = V2DB.record_signal(self.db, sid, s, today, "invalidated", q["price"], q["asOf"], plan, {"quote": q}, True)
                    self._put(out, sid, s, today, "INVALIDATED", prev["conditions"], plan, reason="跌破停損")
                    if new:
                        out["events"].append({"type": "invalidated", "event_id": eid, "id": sid, "strategy": s})
                        if self.notifier:
                            self.notifier.send_event(eid, N.format_invalidated(sid, q.get("name"), s, plan, q["price"], q))
                else:
                    out["states"].setdefault(sid, {})[s] = {"state": "TRIGGERED", "reason": "已觸發，持續監控停損"}
                continue
            st = r["status"]
            note = None
            if st == "TRIGGERED" and not may_signal_new_entry(now, self.cal, P):
                st, note = "WATCH", "條件成立但不在進場時段（%s），不追價" % phase
            if st == "TRIGGERED":
                ok_r, why_r = R.allow_new_entry(self.db, P, today, sid)
                if not ok_r:
                    st, note = "WATCH", why_r
            if st == "TRIGGERED":
                eid, new = V2DB.record_signal(self.db, sid, s, today, "trigger", q["price"], q["asOf"], r["plan"],
                                              {"conditions": r["conditions"], "extra": r["extra"], "relVolNote": rv_note, "paramsHash": r.get("paramsHash")}, True)
                self._put(out, sid, s, today, "TRIGGERED", r["conditions"], r["plan"])
                if new:
                    triggered.append((r, eid))
            else:
                reason = note or ("同時段量比：" + rv_note if rv is None else None)
                self._put(out, sid, s, today, st, r["conditions"], r["plan"], reason=reason)
        if triggered:
            res = S.resolve([r for r, _ in triggered], P, sid, today)
            for r, eid in triggered:
                out["events"].append({"type": "trigger", "event_id": eid, "id": sid, "strategy": r["strategy"], "primary": res["primary"]})
            if self.notifier:
                text = N.format_trigger(sid, q.get("name"), [r for r, _ in triggered], res["primary"], q)
                if res["notifyMerged"] or len(triggered) == 1:
                    eid0 = [eid for r, eid in triggered if r["strategy"] == res["primary"]][0]
                    self.notifier.send_event(eid0, text)
                    for r, eid in triggered:                              # 其他策略事件標為已合併，不另發
                        if eid != eid0:
                            V2DB.record_notification(self.db, eid, self.notifier.channel, "MERGED", message="已併入事件 %d 的通知" % eid0)
                else:
                    for r, eid in triggered:
                        self.notifier.send_event(eid, N.format_trigger(sid, q.get("name"), [r], r["strategy"], q))

    # ---- 收盤後：把當日未成交的觀察狀態標為 EXPIRED ----
    def expire_day(self, d):
        cur = self.db.execute("UPDATE strategy_state SET state='EXPIRED', updated_at=? WHERE d=? AND state IN ('WATCH','NEAR','ABSTAIN') AND source='stockcore.v2.monitor'",
                              (V2DB._now(), d))
        self.db.commit()
        return cur.rowcount
