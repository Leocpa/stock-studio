"""V2 排程工作。排程器（Windows 工作排程器）只負責「在某時間叫起 python -m stockcore.v2.cli job <名稱>」，
是否執行、做什麼全部由本模組依交易日曆與時段決定，所以排程表與邏輯不會各寫一份。

工作與時間（台北時間，僅交易日）：
  premarket 07:00 盤前檢查｜scan 08:00 日 K 掃描與評分｜cards 08:20 3 主攻＋3 備選卡片｜
  tick 09:00–13:30 盤中監控（每 10 分鐘叫一次，階段由 phase_of 決定）｜
  update_prices 18:00 更新日 K｜report 20:00 盤後報告｜chips 22:00 更新法人籌碼。
每個工作：檔案鎖（避免重疊執行）→ 交易日檢查 → 執行 → 寫 system_health；例外 → 限流的系統錯誤通知。
沒有任何下單動作。
"""
import datetime as dt
import json
import os
import time

from . import db as V2DB
from . import monitor as M
from . import notify as N
from . import scoring as SC
from . import strategies as S

TRADING_ONLY = {"premarket", "scan", "cards", "tick", "update_prices", "report", "chips"}
LOCK_STALE_SEC = 20 * 60


class Lock:
    def __init__(self, path):
        self.path, self.fd = path, None

    def __enter__(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        if os.path.exists(self.path) and time.time() - os.path.getmtime(self.path) > LOCK_STALE_SEC:
            os.unlink(self.path)                                          # 上次當掉遺留的過期鎖
        try:
            self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise Busy(self.path)
        os.write(self.fd, str(os.getpid()).encode())
        return self

    def __exit__(self, *a):
        if self.fd is not None:
            os.close(self.fd)
            try:
                os.unlink(self.path)
            except OSError:
                pass


class Busy(Exception):
    pass


# ---- 資料存取 ----
def bars_from_db(db, stock_id, limit=400):
    rows = db.execute("SELECT d,open,high,low,close,volume,turnover FROM bars_daily WHERE stock_id=? ORDER BY d DESC LIMIT ?", (stock_id, limit)).fetchall()
    return [{"date": r["d"], "open": r["open"], "high": r["high"], "low": r["low"], "close": r["close"], "volume": r["volume"],
             "turnover": r["turnover"]} for r in reversed(rows)]


def store_bars(db, stock_id, bars, source, now):
    ts = now.strftime("%Y-%m-%d %H:%M:%S") + "+08:00"
    with db:
        for b in bars:
            db.execute("INSERT OR REPLACE INTO bars_daily(stock_id,d,open,high,low,close,volume,turnover,adjusted,source,trade_date,fetched_at,available_at,data_status) "
                       "VALUES(?,?,?,?,?,?,?,?,0,?,?,?,?,'ok')",
                       (stock_id, b["date"], b.get("open"), b.get("high"), b.get("low"), b.get("close"), b.get("volume"), b.get("turnover"),
                        source, b["date"], ts, ts))


def chips_ctx(db, stock_id):
    rows = db.execute("SELECT foreign_net,trust_net,dealer_net FROM chips_inst WHERE stock_id=? ORDER BY d DESC LIMIT 5", (stock_id,)).fetchall()
    if len(rows) < 5:
        return {}
    f = sum(r["foreign_net"] or 0 for r in rows)
    t = sum(r["trust_net"] or 0 for r in rows)
    d = sum(r["dealer_net"] or 0 for r in rows)
    return {"chips": {"inst_net_5d": f + t + d, "foreign_5d": f, "trust_5d": t}}


class Context:
    def __init__(self, db, params, cal, wl, svc, notifier, lock_dir="data"):
        self.db, self.P, self.cal, self.wl, self.svc, self.notifier, self.lock_dir = db, params, cal, wl, svc, notifier, lock_dir

    def quote_fn(self, ids):
        r = self.svc.quote(list(ids))
        if not r["ok"]:
            raise RuntimeError("%s：%s" % (r["error"]["code"], r["error"]["message"]))
        return {x["id"]: {**x, "label": x.get("label")} for x in r["data"]}

    def monitor(self):
        return M.Monitor(self.db, self.P, self.cal, self.wl, lambda i: bars_from_db(self.db, i),
                         self.quote_fn, self.notifier, lambda i: chips_ctx(self.db, i))


# ---- 各工作 ----
def job_premarket(c, now):
    today = now.date().isoformat()
    probs = []
    for sid in c.wl["universe"]:
        last = c.db.execute("SELECT MAX(d) m FROM bars_daily WHERE stock_id=?", (sid,)).fetchone()["m"]
        if not last:
            probs.append("%s 沒有日 K（請先執行 update_prices）" % sid)
        elif (dt.date.fromisoformat(today) - dt.date.fromisoformat(last)).days > 5:
            probs.append("%s 日 K 最新只到 %s，資料偏舊" % (sid, last))
    probs += c.wl["errors"]
    probs += ["追蹤名單為空"] if not c.wl["stocks"] else []
    return {"ok": not probs, "problems": probs, "tradingDay": True, "orders": "disabled"}


def job_update_prices(c, now):
    done, fail = 0, []
    for sid in c.wl["universe"]:
        last = c.db.execute("SELECT MAX(d) m FROM bars_daily WHERE stock_id=?", (sid,)).fetchone()["m"]
        start = (dt.date.fromisoformat(last) - dt.timedelta(days=7)).isoformat() if last else (now.date() - dt.timedelta(days=400)).isoformat()
        r = c.svc.history(sid, start, now.date().isoformat())
        if not r["ok"] or not r["data"]["bars"]:
            fail.append("%s：%s" % (sid, (r.get("error") or {}).get("message", "沒有資料")))
            continue
        store_bars(c.db, sid, r["data"]["bars"], r["meta"].get("source") or "unknown", now)
        done += 1
    if fail and not done:
        raise RuntimeError("全部更新失敗：" + "；".join(fail[:3]))
    return {"ok": not fail, "updated": done, "failed": fail}


def job_chips(c, now):
    done, fail = 0, []
    start = (now.date() - dt.timedelta(days=30)).isoformat()
    ts = now.strftime("%Y-%m-%d %H:%M:%S") + "+08:00"
    for sid in c.wl["universe"]:
        r = c.svc.chips(sid, start)
        if not r["ok"] or not r["data"]["rows"]:
            fail.append("%s：%s" % (sid, (r.get("error") or {}).get("message", "沒有資料")))
            continue
        with c.db:
            for x in r["data"]["rows"]:
                c.db.execute("INSERT OR REPLACE INTO chips_inst(stock_id,d,foreign_net,trust_net,dealer_net,source,trade_date,fetched_at,available_at,data_status) VALUES(?,?,?,?,?,?,?,?,?,'ok')",
                             (sid, x["date"], x["foreign"], x["trust"], x["dealer"], x.get("source") or "FinMind", x["date"], ts, ts))
        done += 1
    if fail and not done:
        raise RuntimeError("全部更新失敗：" + "；".join(fail[:3]))
    return {"ok": not fail, "updated": done, "failed": fail}


def job_scan(c, now):
    """以資料庫內最後一根「已完成日 K」評分並做日線模式策略評估；結果存入 scores 與 strategy_state（d＝該日 K 日期）。"""
    rows, abst = [], []
    for sid in c.wl["universe"]:
        bars = bars_from_db(c.db, sid)
        bars = [b for b in bars if b["date"] < now.date().isoformat()]
        if not bars:
            abst.append(sid)
            continue
        sc = SC.score_stock(bars, c.P, chips_ctx(c.db, sid))
        d = bars[-1]["date"]
        sc["asOf"] = sc.get("asOf") or d
        V2DB.save_score(c.db, sid, d, sc)
        res = S.evaluate_all(bars, c.P, ctx=chips_ctx(c.db, sid))
        rs = S.resolve(res, c.P, sid, d)
        for r in res:
            if r["status"] != "DISABLED":
                V2DB.set_state(c.db, sid, r["strategy"], d, r["status"], r["conditions"], r["plan"], source="stockcore.v2.scan")
        rows.append({"id": sid, "asOf": d, "score": sc, "resolve": rs})
        if sc["status"] == "ABSTAIN":
            abst.append(sid)
    return {"ok": True, "scanned": len(rows), "abstain": abst, "rows": [{"id": r["id"], "asOf": r["asOf"], "status": r["score"]["status"],
                                                                        "total": r["score"].get("total"), "strategy": r["resolve"]["status"]} for r in rows]}


def job_cards(c, now):
    today = now.date().isoformat()
    latest = c.db.execute("SELECT MAX(d) m FROM scores WHERE d<?", (today,)).fetchone()["m"]
    if not latest:
        raise RuntimeError("沒有評分資料（請先執行 scan）")
    items = []
    for r in c.db.execute("SELECT stock_id, detail FROM scores WHERE d=?", (latest,)):
        sc = json.loads(r["detail"])
        st = c.db.execute("SELECT strategy_id,state FROM strategy_state WHERE stock_id=? AND d=? AND source='stockcore.v2.scan'", (r["stock_id"], latest)).fetchall()
        best = "WATCH"
        for x in st:
            if S.RANK.get(x["state"], 0) > S.RANK.get(best, 0):
                best = x["state"]
        name = (c.svc.symbol(r["stock_id"]).get("data") or {}).get("name") if hasattr(c.svc, "symbol") else None
        items.append({"id": r["stock_id"], "name": name, "score": sc, "status": best})
    picks = SC.select_picks(items, c.P, {i["id"]: {"status": i["status"]} for i in items})
    notes = ["資料日：%s；%s" % (latest, picks["note"])]
    top, ns = None, None
    text = N.format_cards(today, picks, [s["id"] for s in c.wl["stocks"]], top, ns,
                          notes + ["成交金額前十與新增強勢需全市場資料，尚未接入（顯示為空）"])
    eid, new = V2DB.record_signal(c.db, "ALL", "PICKS", today, "cards", None, None, None,
                                  {"attack": [r["id"] for r in picks["attack"]], "backup": [r["id"] for r in picks["backup"]]}, True)
    if new and c.notifier:
        c.notifier.send_event(eid, text)
    return {"ok": True, "new": new, "attack": [r["id"] for r in picks["attack"]], "backup": [r["id"] for r in picks["backup"]], "text": text}


def job_tick(c, now):
    out = c.monitor().tick(now)
    return {"ok": not out["errors"], **out}


def job_report(c, now):
    today = now.date().isoformat()
    mon = c.monitor()
    n_exp = mon.expire_day(today)
    ev = c.db.execute("SELECT strategy_id, event_type, stock_id FROM signal_events WHERE d=? AND strategy_id!='PICKS'", (today,)).fetchall()
    trig = [e for e in ev if e["event_type"] == "trigger"]
    inv = [e for e in ev if e["event_type"] == "invalidated"]
    text = "\n".join(["📊 %s 盤後報告" % today,
                      "今日觸發 %d 筆：%s" % (len(trig), "、".join("%s/%s" % (e["stock_id"], e["strategy_id"]) for e in trig) or "無"),
                      "停損失效 %d 筆：%s" % (len(inv), "、".join("%s/%s" % (e["stock_id"], e["strategy_id"]) for e in inv) or "無"),
                      "未觸發的觀察狀態已標為 EXPIRED：%d 筆" % n_exp, N.DISCLAIMER])
    eid, new = V2DB.record_signal(c.db, "ALL", "REPORT", today, "report", None, None, None, {"text": text}, True)
    if new and c.notifier:
        c.notifier.send_event(eid, text)
    return {"ok": True, "triggers": len(trig), "invalidated": len(inv), "expired": n_exp, "text": text}


JOBS = {"premarket": job_premarket, "scan": job_scan, "cards": job_cards, "tick": job_tick,
        "update_prices": job_update_prices, "report": job_report, "chips": job_chips}


def run_job(name, c, now):
    """執行一個工作；永遠回傳 dict（不丟例外）。"""
    if name not in JOBS:
        return {"ok": False, "error": "未知工作：%s" % name}
    t0 = time.time()
    if name in TRADING_ONLY and c.cal.is_trading_day(now.date()) is not True:
        return {"ok": True, "job": name, "skipped": "非交易日或交易日未確認：" + c.cal.reason(now.date())}
    try:
        with Lock(os.path.join(c.lock_dir, "v2_%s.lock" % name)):
            res = JOBS[name](c, now)
    except Busy:
        return {"ok": True, "job": name, "skipped": "上一次執行尚未結束（鎖檔存在），本次略過"}
    except Exception as ex:
        msg = "%s: %s" % (type(ex).__name__, str(ex)[:300])
        V2DB.record_health(c.db, name, False, (time.time() - t0) * 1000, msg)
        if c.notifier:
            c.notifier.system_error(name, msg)
        return {"ok": False, "job": name, "error": msg}
    V2DB.record_health(c.db, name, bool(res.get("ok", True)), (time.time() - t0) * 1000, None if res.get("ok", True) else "部分失敗")
    return {"job": name, **res}
