"""日線策略回測（只回測可由日 K 重現的規則）。

重要限制（結果內一律附上 warnings）：
  - 盤中規則（09:15–10:30、VWAP、同時段量比）無法用日 K 回測，這裡不假裝回測它們。
  - 只回測呼叫端提供的股票；若名單不含已下市股票，就有存活者偏誤，結果無法代表全市場。
  - 成本、滑價、成交假設都是 V2 初始值，可調。樣本少於 min_trades 時標示「樣本不足」。
無前視：第 i 日收盤後只用 bars[:i+1] 評估；成交在第 i+1 日開盤。同一天同時碰到停損與目標，一律先算停損（保守）。
風控：同時最多 max_open_plans 筆、單日虧損上限（以前一日已實現虧損判斷，因為開盤時還不知道當天結果）、連續虧損後暫停 pause_days 個交易日。
結果可重現：相同資料＋相同參數＝相同結果；結果內含資料雜湊與參數雜湊。
"""
import hashlib
import json
import math
import statistics

from . import V2_VERSION
from . import db as V2DB
from . import patterns as PT
from . import strategies as S
from .params import ORIGIN, params_hash


def _r(x, n=4):
    return None if x is None else round(x, n)


def data_hash(data):
    h = hashlib.sha256()
    for sid in sorted(data):
        for b in data[sid]:
            h.update(("%s|%s|%s|%s|%s|%s|%s\n" % (sid, b["date"], b.get("open"), b.get("high"), b.get("low"), b.get("close"), b.get("volume"))).encode())
    return h.hexdigest()[:16]


def _buy_cost(px, shares, bt):
    gross = px * shares
    fee = max(gross * bt["commission_rate"] * bt["commission_discount"], bt["min_commission"])
    return gross + fee, fee


def _sell_net(px, shares, bt):
    gross = px * shares
    fee = max(gross * bt["commission_rate"] * bt["commission_discount"], bt["min_commission"])
    tax = gross * bt["tax_rate"]
    return gross - fee - tax, fee, tax


def metrics(trades, curve, bt):
    """trades：已平倉交易；curve：[(date, equity)]。"""
    n = len(trades)
    if n == 0:
        return {"trades": 0, "note": "沒有任何交易，不產生績效數字", "sampleOk": False}
    rets = [t["netRetPct"] for t in trades]
    wins = [x for x in rets if x > 0]
    losses = [x for x in rets if x <= 0]
    gp = sum(t["pnl"] for t in trades if t["pnl"] > 0)
    gl = -sum(t["pnl"] for t in trades if t["pnl"] <= 0)
    m = {"trades": n, "sampleOk": n >= bt["min_trades"],
         "winRatePct": _r(len(wins) / n * 100, 2), "avgRetPct": _r(statistics.mean(rets), 3),
         "avgWinPct": _r(statistics.mean(wins), 3) if wins else None, "avgLossPct": _r(statistics.mean(losses), 3) if losses else None,
         "profitFactor": _r(gp / gl, 3) if gl > 0 else None, "netPnl": _r(sum(t["pnl"] for t in trades), 0),
         "avgHoldDays": _r(statistics.mean(t["holdDays"] for t in trades), 2)}
    if gl == 0:
        m["profitFactorNote"] = "沒有虧損交易，無法計算 Profit Factor"
    if not m["sampleOk"]:
        m["note"] = "樣本不足（%d < %d 筆），統計不具代表性" % (n, bt["min_trades"])
    if len(curve) >= 3:
        eq = [e for _, e in curve]
        rs = [eq[i] / eq[i - 1] - 1 for i in range(1, len(eq)) if eq[i - 1] > 0]
        sd = statistics.pstdev(rs) if len(rs) > 1 else 0
        daily_rf = bt["risk_free_annual"] / bt["days_per_year"]
        m["sharpe"] = _r((statistics.mean(rs) - daily_rf) / sd * math.sqrt(bt["days_per_year"]), 3) if sd > 0 else None
        peak, mdd = eq[0], 0.0
        for e in eq:
            peak = max(peak, e)
            mdd = max(mdd, (peak - e) / peak if peak else 0)
        m["maxDrawdownPct"] = _r(mdd * 100, 2)
        yrs = len(rs) / bt["days_per_year"]
        m["annualizedPct"] = _r(((eq[-1] / eq[0]) ** (1 / yrs) - 1) * 100, 2) if yrs > 0 and eq[0] > 0 and eq[-1] > 0 else None
        m["totalRetPct"] = _r((eq[-1] / eq[0] - 1) * 100, 2)
    return m


def run_backtest(data, P, strategies=("A", "B", "C"), ctx_fn=None, bt=None):
    """data：{股票代號: 日 K list（升冪，欄位 date/open/high/low/close/volume）}。"""
    bt = dict(P["backtest"], **(bt or {}))
    rk = P["risk"]
    warm = bt["warmup"]
    dates = sorted({b["date"] for bars in data.values() for b in bars})
    idx = {sid: {b["date"]: i for i, b in enumerate(bars)} for sid, bars in data.items()}
    if not dates or not any(len(b) > warm + 2 for b in data.values()):
        return {"ok": False, "error": "資料不足：每檔至少需要 %d 根日 K 才能回測，不產生績效數字" % (warm + 3), "version": V2_VERSION, "origin": ORIGIN}
    cash = float(bt["capital"])
    pos, pending, trades, curve = {}, [], [], []
    loss_by_day, consec, pause_until, prev_d = {}, 0, -1, None
    skips = {}

    def skip(why):
        skips[why] = skips.get(why, 0) + 1

    for k, d in enumerate(dates):
        slip = bt["slippage_bps"] / 10000.0
        equity_open = cash + sum(p["shares"] * data[s][idx[s][prev_d]]["close"] for s, p in pos.items() if prev_d in idx[s]) if prev_d else cash
        # 1) 昨日收盤產生的訊號 → 今日開盤進場
        pend_sorted = sorted(pending, key=lambda x: -(x["plan"]["rr"] or 0))
        pending = []
        for pd in pend_sorted:
            sid = pd["id"]
            if d not in idx[sid]:
                skip("無今日 K")
                continue
            b = data[sid][idx[sid][d]]
            plan = pd["plan"]
            if k <= pause_until:
                skip("連續虧損暫停")
                continue
            if prev_d and loss_by_day.get(prev_d, 0) / equity_open * 100 >= rk["daily_loss_limit_pct"]:
                skip("前一日虧損達上限")
                continue
            if len(pos) >= rk["max_open_plans"]:
                skip("同時計畫已滿")
                continue
            if sid in pos:
                skip("已持有")
                continue
            fill = b["open"] * (1 + slip)
            if fill <= plan["stop"]:
                skip("開盤已在停損下方")
                continue
            if plan["target"] is not None and fill >= plan["target"]:
                skip("開盤已達目標價")
                continue
            lots = int(equity_open * rk["risk_per_trade_pct"] / 100.0 / (fill - plan["stop"]) // bt["lot"])
            lots = min(lots, int(cash // (fill * bt["lot"] * (1 + bt["commission_rate"]))))
            if lots < 1:
                skip("風險金額或資金不足 1 張")
                continue
            shares = lots * bt["lot"]
            cost, fee = _buy_cost(fill, shares, bt)
            cash -= cost
            pos[sid] = {"strategy": pd["strategy"], "entryDate": d, "entryIdx": k, "entry": fill, "shares": shares, "stop": plan["stop"],
                        "target": plan["target"], "cost": cost, "regime": pd["regime"], "sigDate": pd["date"], "rr": plan["rr"]}
        # 2) 持倉出場（含今日剛進場者：同日先判停損）
        for sid in sorted(pos):
            p = pos[sid]
            if d not in idx[sid]:
                continue
            b = data[sid][idx[sid][d]]
            px, why = None, None
            if b["low"] <= p["stop"]:
                px, why = min(b["open"], p["stop"]), "停損"
            elif p["target"] is not None and b["high"] >= p["target"]:
                px, why = max(b["open"], p["target"]), "目標"
            elif k - p["entryIdx"] >= bt["max_hold_days"]:
                px, why = b["close"], "持有期滿"
            if px is None:
                continue
            fill = px * (1 - slip)
            net, fee, tax = _sell_net(fill, p["shares"], bt)
            cash += net
            pnl = net - p["cost"]
            trades.append({"id": sid, "strategy": p["strategy"], "entryDate": p["entryDate"], "exitDate": d, "entry": _r(p["entry"], 2), "exit": _r(fill, 2),
                           "shares": p["shares"], "pnl": _r(pnl, 0), "netRetPct": _r(pnl / p["cost"] * 100, 3), "holdDays": k - p["entryIdx"],
                           "reason": why, "regime": p["regime"], "rr": p["rr"]})
            if pnl < 0:
                loss_by_day[d] = loss_by_day.get(d, 0) - pnl
                consec += 1
                if consec >= rk["pause_after_losses"]:
                    pause_until, consec = k + bt["pause_days"], 0
            else:
                consec = 0
            del pos[sid]
        # 3) 收盤：記錄淨值、產生明日進場訊號（只用到今日為止的資料）
        eq = cash + sum(p["shares"] * data[s][idx[s][d]]["close"] for s, p in pos.items() if d in idx[s])
        curve.append((d, eq))
        for sid in sorted(data):
            i = idx[sid].get(d)
            if i is None or i + 1 < warm or sid in pos or any(x["id"] == sid for x in pending) or k + 1 >= len(dates):
                continue
            bars = data[sid][: i + 1]
            res = S.evaluate_all(bars, P, ctx=(ctx_fn(sid, d) if ctx_fn else None))
            res = [r for r in res if r["strategy"] in strategies]
            rs = S.resolve(res, P, sid, d)
            if rs["status"] == "TRIGGERED":
                r = [x for x in res if x["strategy"] == rs["primary"]][0]
                s = PT.prepare(bars)
                pending.append({"id": sid, "strategy": rs["primary"], "plan": r["plan"], "date": d, "regime": PT.trend_state(s, bars[-1]["close"]) or "unknown"})
        prev_d = d
    # 期末未平倉：以最後收盤價估值，不列入已平倉交易統計
    open_n = len(pos)
    split = dates[int(len(dates) * bt["is_ratio"])]
    is_t = [t for t in trades if t["entryDate"] < split]
    oos_t = [t for t in trades if t["entryDate"] >= split]
    is_c = [c for c in curve if c[0] < split]
    oos_c = [c for c in curve if c[0] >= split]
    by_year, by_reg, by_strat = {}, {}, {}
    for t in trades:
        by_year.setdefault(t["exitDate"][:4], []).append(t)
        by_reg.setdefault(t["regime"], []).append(t)
        by_strat.setdefault(t["strategy"], []).append(t)
    grp = lambda g: {k: metrics(v, [], bt) for k, v in sorted(g.items())}  # noqa: E731
    warnings = ["只回測日 K 可重現的規則；盤中規則（09:15–10:30、VWAP、同時段量比）未回測。",
                "只含提供的 %d 檔股票；名單若不含已下市股票，存在存活者偏誤，結果不代表全市場。" % len(data),
                "成本與成交假設為 V2 初始值：手續費 %.4f%%×折扣 %.2f（每邊，最低 %d 元）、證交稅 %.2f%%（賣出）、滑價 %d bp（每邊）、整張交易。"
                % (bt["commission_rate"] * 100, bt["commission_discount"], bt["min_commission"], bt["tax_rate"] * 100, bt["slippage_bps"]),
                "同日同時碰到停損與目標價時，一律先算停損。",
                "樣本內／樣本外只依時間切分（%d%%／%d%%），本引擎不做參數搜尋；若你自行調參並重跑，請在 trials 記錄次數，避免過度擬合。" % (round(bt["is_ratio"] * 100), 100 - round(bt["is_ratio"] * 100))]
    res = {"ok": True, "version": V2_VERSION, "origin": ORIGIN, "strategies": list(strategies), "stocks": sorted(data),
           "period": {"from": dates[0], "to": dates[-1], "split": split}, "paramsHash": params_hash({"s": {k: P["strategies"][k] for k in strategies}, "r": P["risk"], "b": bt}),
           "dataHash": data_hash(data), "costs": {k: bt[k] for k in ("commission_rate", "commission_discount", "min_commission", "tax_rate", "slippage_bps", "lot")},
           "capital": bt["capital"], "trials": 1, "overall": metrics(trades, curve, bt), "inSample": metrics(is_t, is_c, bt), "outOfSample": metrics(oos_t, oos_c, bt),
           "byYear": grp(by_year), "byRegime": grp(by_reg), "byStrategy": grp(by_strat), "openAtEnd": open_n, "skipped": skips,
           "trades": trades, "warnings": warnings}
    return res


def save_run(db, res, started_at=None):
    """寫入 backtest_runs／backtest_trades。回傳 run_id。"""
    cur = db.execute("INSERT INTO backtest_runs(strategy_id,strategy_ver,params_hash,started_at,data_from,data_to,cost_json,result_json,code_ver) VALUES(?,?,?,?,?,?,?,?,?)",
                     (",".join(res["strategies"]), V2_VERSION, res["paramsHash"], started_at or V2DB._now(), res["period"]["from"], res["period"]["to"],
                      json.dumps(res["costs"], ensure_ascii=False), json.dumps({k: v for k, v in res.items() if k != "trades"}, ensure_ascii=False, default=str), V2_VERSION))
    rid = cur.lastrowid
    for t in res["trades"]:
        db.execute("INSERT INTO backtest_trades(run_id,stock_id,entry_d,exit_d,entry,exit,ret_pct,net_ret_pct,side,regime) VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (rid, t["id"], t["entryDate"], t["exitDate"], t["entry"], t["exit"], None, t["netRetPct"], "long", t["regime"]))
    db.commit()
    return rid
