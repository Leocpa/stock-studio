"""風險管理（只針對「模擬計畫」，不碰任何真實部位；沒有持倉資料就不顯示持倉損益）。

規則（V2 初始值）：單筆風險 0.25%、同時最多 2 筆計畫、單日虧損上限 0.75%、連續 2 次停損後暫停當日新進場。
盤中監控只知道「今天」的觸發與失效事件，所以：
  - 開放中的計畫＝今日已觸發、尚未失效的不同股票數；
  - 單日虧損＝今日失效筆數 × 單筆風險％（以「計畫風險」估算，標示為估算，不是實際損益）；
  - 連續虧損＝今日失效筆數（盤中沒有記錄獲利出場，保守視為連續）。
同一檔股票的多個策略視為同一個計畫（通知本來就會合併）。
"""


def day_state(db, P, today):
    r = P["risk"]
    rows = db.execute("SELECT stock_id, strategy_id, event_type FROM signal_events WHERE d=? AND strategy_id NOT IN ('PICKS','REPORT')", (today,)).fetchall()
    trig = {x["stock_id"] for x in rows if x["event_type"] == "trigger"}
    dead = {(x["stock_id"], x["strategy_id"]) for x in rows if x["event_type"] == "invalidated"}
    trig_pairs = {(x["stock_id"], x["strategy_id"]) for x in rows if x["event_type"] == "trigger"}
    open_ids = {sid for sid, st in trig_pairs if (sid, st) not in dead}
    losses = len({sid for sid, _ in dead})
    return {"openPlans": sorted(open_ids), "triggeredStocks": sorted(trig), "stops": losses,
            "plannedLossPct": round(losses * r["risk_per_trade_pct"], 4), "estimate": True}


def allow_new_entry(db, P, today, stock_id=None):
    """回傳 (允許, 原因)。原因為空字串代表通過。"""
    r = P["risk"]
    st = day_state(db, P, today)
    if stock_id is not None and stock_id in st["triggeredStocks"]:
        return True, ""                       # 同一檔已有計畫：合併，不另佔名額
    if st["stops"] >= r["pause_after_losses"]:
        return False, "風控暫停：今日已 %d 次停損（上限 %d 次）" % (st["stops"], r["pause_after_losses"])
    if st["plannedLossPct"] >= r["daily_loss_limit_pct"]:
        return False, "風控暫停：今日估算計畫風險已達 %.2f%%（上限 %.2f%%）" % (st["plannedLossPct"], r["daily_loss_limit_pct"])
    if len(st["openPlans"]) >= r["max_open_plans"]:
        return False, "風控：同時開放的計畫已達 %d 筆" % r["max_open_plans"]
    return True, ""


def position_size(equity, entry, stop, P, lot=1000):
    """依單筆風險％算張數（整張）。equity 必須由使用者設定；沒有就不計算。回傳 (股數, 說明)。"""
    if equity is None:
        return None, "未設定模擬本金，不計算部位大小"
    if entry is None or stop is None or entry <= stop:
        return None, "進場價／停損價無效"
    risk_amt = equity * P["risk"]["risk_per_trade_pct"] / 100.0
    lots = int(risk_amt / (entry - stop) // lot)
    return lots * lot, ("%d 張（單筆風險 %.2f%% ＝ %.0f 元）" % (lots, P["risk"]["risk_per_trade_pct"], risk_amt)) if lots else "風險金額不足 1 張"
