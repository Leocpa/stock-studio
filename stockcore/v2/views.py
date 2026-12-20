"""V2 分頁用的唯讀資料（/api/v2/*）。只讀 V2 資料庫，不下單、不寫入、不呼叫外部資料源。
資料庫不存在或尚未遷移時回 initialized=False 與說明，不編造內容。"""
import json
import os

from . import calendar as CAL
from . import risk as R
from .params import ORIGIN, load_params, params_hash
from .watchlist import load_watchlist


class BadParam(Exception):
    pass


def _num(q, key, cast=float, default=0):
    try:
        return cast(q.get(key, default) or default)
    except (TypeError, ValueError):
        raise BadParam("參數 %s 格式不正確" % key)


def _j(s, default=None):
    try:
        return json.loads(s) if s else default
    except ValueError:
        return default


def _rows(cur):
    return [dict(r) for r in cur.fetchall()]


def status(db, now, env=None):
    env = os.environ if env is None else env
    P = load_params()
    cal = CAL.TradingCalendar.from_file()
    wl = load_watchlist()
    live = (env.get("TELEGRAM_MODE") or "").lower() == "live" and bool(env.get("TELEGRAM_BOT_TOKEN") and env.get("TELEGRAM_CHAT_ID"))
    from . import db as V2DB
    return {"initialized": True, "dbVersion": V2DB.current_version(db), "origin": ORIGIN, "paramsHash": params_hash(P),
            "ordersEnabled": False, "telegram": "live" if live else "dry_run", "today": now.strftime("%Y-%m-%d"),
            "calendar": cal.reason(now.date()), "phase": CAL.phase_of(now, cal, P), "watchlist": [s["id"] for s in wl["stocks"]],
            "watchlistErrors": wl["errors"], "universe": wl["universe"],
            "risk": R.day_state(db, P, now.strftime("%Y-%m-%d")), "riskParams": P["risk"],
            "notes": ["所有門檻為 V2 初始值（非沿用舊規則）", "下單功能永遠停用；系統只做研究與通知"]}


def radar(db, q):
    mn = _num(q, "min")
    rows = _rows(db.execute("SELECT s.stock_id, s.d, s.total, s.status, s.detail FROM scores s JOIN (SELECT stock_id, MAX(d) m FROM scores GROUP BY stock_id) x "
                            "ON s.stock_id=x.stock_id AND s.d=x.m ORDER BY s.total DESC"))
    out = []
    for r in rows:
        det = _j(r["detail"], {})
        st = _rows(db.execute("SELECT strategy_id, state FROM strategy_state WHERE stock_id=? AND d=? AND source='stockcore.v2.scan'", (r["stock_id"], r["d"])))
        if r["status"] == "OK" and (r["total"] or 0) < mn:
            continue
        out.append({"id": r["stock_id"], "asOf": r["d"], "status": r["status"], "total": r["total"], "coverage": det.get("coverage"),
                    "deduction": det.get("deduction"), "reason": det.get("reason"), "factors": {k: {"score": v.get("score"), "weight": v.get("weight")} for k, v in (det.get("factors") or {}).items()},
                    "strategies": {x["strategy_id"]: x["state"] for x in st}})
    return {"initialized": True, "rows": out, "scope": "掃描範圍＝追蹤名單 universe（尚未接入全市場資料）", "origin": ORIGIN}


def picks(db, q):
    ev = db.execute("SELECT d, payload FROM signal_events WHERE strategy_id='PICKS' ORDER BY d DESC, event_id DESC LIMIT 1").fetchone()
    if not ev:
        return {"initialized": True, "empty": True, "message": "尚未產生今日卡片（08:20 的 cards 工作或手動執行 job cards）"}
    pl = _j(ev["payload"], {})
    sc = {}
    for sid in pl.get("attack", []) + pl.get("backup", []):
        r = db.execute("SELECT total, d, detail FROM scores WHERE stock_id=? ORDER BY d DESC LIMIT 1", (sid,)).fetchone()
        det = _j(r["detail"], {}) if r else {}
        sc[sid] = {"total": r["total"] if r else None, "asOf": r["d"] if r else None, "coverage": det.get("coverage")}
    return {"initialized": True, "date": ev["d"], "attack": [dict(id=i, **sc.get(i, {})) for i in pl.get("attack", [])],
            "backup": [dict(id=i, **sc.get(i, {})) for i in pl.get("backup", [])],
            "note": "名額不足時不湊數；成交金額前十與新增強勢需全市場資料，尚未接入", "origin": ORIGIN}


def monitor(db, now):
    today = now.strftime("%Y-%m-%d")
    st = _rows(db.execute("SELECT stock_id, strategy_id, state, conditions, plan, updated_at FROM strategy_state WHERE d=? AND source='stockcore.v2.monitor' ORDER BY stock_id, strategy_id", (today,)))
    for r in st:
        r["conditions"] = _j(r["conditions"], [])
        r["plan"] = _j(r["plan"])
    snaps = _rows(db.execute("SELECT stock_id, MAX(ts) ts, price, cum_volume_lots FROM intraday_snapshots WHERE trade_date=? GROUP BY stock_id", (today,)))
    ev = _rows(db.execute("SELECT stock_id, strategy_id, event_type, triggered_at, price, stop, target, rr FROM signal_events WHERE d=? AND strategy_id NOT IN ('PICKS','REPORT') ORDER BY event_id", (today,)))
    return {"initialized": True, "date": today, "states": st, "snapshots": snaps, "events": ev,
            "note": "ABSTAIN＝資料不足或報價無效，不評估；同時段量比累積不足 5 日會顯示不可計算"}


def backtests(db, q):
    rid = _num(q, "run", int, 0) or None
    if rid:
        r = db.execute("SELECT * FROM backtest_runs WHERE run_id=?", (rid,)).fetchone()
        if not r:
            return {"initialized": True, "error": "沒有這個回測"}
        res = _j(r["result_json"], {})
        res["trades"] = _rows(db.execute("SELECT stock_id, entry_d, exit_d, entry, exit, net_ret_pct, regime FROM backtest_trades WHERE run_id=? ORDER BY entry_d", (rid,)))
        return {"initialized": True, "run": res, "runId": r["run_id"]}
    rows = []
    for r in db.execute("SELECT run_id, strategy_id, params_hash, started_at, data_from, data_to, result_json FROM backtest_runs ORDER BY run_id DESC LIMIT 50"):
        res = _j(r["result_json"], {})
        rows.append({"runId": r["run_id"], "strategies": r["strategy_id"], "from": r["data_from"], "to": r["data_to"], "startedAt": r["started_at"],
                     "paramsHash": r["params_hash"], "overall": res.get("overall"), "stocks": len(res.get("stocks", []))})
    return {"initialized": True, "runs": rows, "note": "回測由命令列 python -m stockcore.v2.cli backtest 產生；網頁只讀取結果"}


def notifications(db, now, env=None):
    env = os.environ if env is None else env
    rows = _rows(db.execute("SELECT n.event_id, n.channel, n.state, n.attempts, n.last_error, n.sent_at, n.message, e.stock_id, e.strategy_id, e.event_type, e.d "
                            "FROM notifications n LEFT JOIN signal_events e ON e.event_id=n.event_id ORDER BY n.event_id DESC LIMIT 100"))
    live = (env.get("TELEGRAM_MODE") or "").lower() == "live" and bool(env.get("TELEGRAM_BOT_TOKEN") and env.get("TELEGRAM_CHAT_ID"))
    return {"initialized": True, "mode": "live" if live else "dry_run", "rows": rows,
            "note": "DRY_RUN＝只記錄、沒有送出；MERGED＝已併入同一檔的合併通知"}


def health(db, now):
    jobs = _rows(db.execute("SELECT h.job, h.ts, h.ok, h.duration_ms, h.error FROM system_health h JOIN (SELECT job, MAX(ts) m FROM system_health GROUP BY job) x ON h.job=x.job AND h.ts=x.m ORDER BY h.job"))
    fails = _rows(db.execute("SELECT job, ts, error FROM system_health WHERE ok=0 ORDER BY ts DESC LIMIT 10"))
    ids = sorted({r[0] for r in db.execute("SELECT stock_id FROM bars_daily UNION SELECT stock_id FROM chips_inst UNION SELECT stock_id FROM intraday_snapshots")})
    fresh = []
    for sid in ids:
        g = lambda sql: db.execute(sql, (sid,)).fetchone()[0]  # noqa: E731
        fresh.append({"id": sid, "barsLatest": g("SELECT MAX(d) FROM bars_daily WHERE stock_id=?"), "barsCount": g("SELECT COUNT(*) FROM bars_daily WHERE stock_id=?"),
                      "chipsLatest": g("SELECT MAX(d) FROM chips_inst WHERE stock_id=?"),
                      "snapshotDays": g("SELECT COUNT(DISTINCT trade_date) FROM intraday_snapshots WHERE stock_id=?")})
    P = load_params()
    return {"initialized": True, "jobs": jobs, "recentFailures": fails, "freshness": fresh, "minSnapshotDays": P["monitor"]["relvol_min_days"],
            "note": "snapshotDays 少於 %d 日時，盤中同時段量比不可計算（相關策略 ABSTAIN）" % P["monitor"]["relvol_min_days"]}


ROUTES = {"status": lambda db, now, q: status(db, now), "radar": lambda db, now, q: radar(db, q), "picks": lambda db, now, q: picks(db, q),
          "monitor": lambda db, now, q: monitor(db, now), "backtests": lambda db, now, q: backtests(db, q),
          "notifications": lambda db, now, q: notifications(db, now), "health": lambda db, now, q: health(db, now)}
