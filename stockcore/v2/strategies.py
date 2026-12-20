"""V2 三大策略（A 波動率擠壓突破／B 超跌反彈／C A/D 多頭背離）。

設計：
  - 每個條件都是 {id,label,status(pass|fail|na),value,threshold}；全部 pass 才 TRIGGERED（正式訊號）。
  - 有任何必要條件資料不足（na）且沒有明確失敗 → ABSTAIN，不推估。
  - 只失敗 1 條且其餘通過 → NEAR（只更新內部狀態，不通知）；其餘 → WATCH。
  - 兩種模式：daily（盤後，以最後一根日 K 為「今日」）與 intraday（盤中，帶 live 報價；只覆蓋價格與量比條件，
    需要今日 OHLC 的條件在沒有提供時為 na）。盤中量比必須是「同時段歷史量比」，由呼叫端提供，否則該條件 na。
  - 風險計畫（停損／目標／風報比）依固定規則計算，規則文字附在結果內。
  - 不下單：本模組沒有任何對外動作。
"""
import statistics

from . import features as F
from .params import ORIGIN, params_hash
from .patterns import prepare

PASS, FAIL, NA = "pass", "fail", "na"
RANK = {"TRIGGERED": 4, "NEAR": 3, "WATCH": 2, "ABSTAIN": 1, "DISABLED": 0}


def cond(cid, label, ok, value=None, threshold=None, note=None):
    st = NA if ok is None else (PASS if ok else FAIL)
    return {"id": cid, "label": label, "status": st, "value": value, "threshold": threshold, "note": note}


def _r(x, n=2):
    return None if x is None else round(x, n)


def status_of(conds):
    fails = [c for c in conds if c["status"] == FAIL]
    nas = [c for c in conds if c["status"] == NA]
    if not fails and not nas:
        return "TRIGGERED"
    if nas and not fails:
        return "ABSTAIN"
    if len(fails) == 1 and not nas:
        return "NEAR"
    return "WATCH"


def make_env(bars, params, live=None, ctx=None, s=None):
    """live：{price, relVol, open, high, low, asOf, isRealtime}；沒有 live 就是 daily 模式。"""
    ctx = ctx or {}
    intraday = bool(live) and live.get("price") is not None
    s = s or prepare(bars)
    env = {"bars": bars, "s": s, "ctx": ctx, "live": live, "mode": "intraday" if intraday else "daily"}
    if intraday:
        env.update(px=live["price"], level_bars=bars, rel_vol=live.get("relVol"),
                   today={"open": live.get("open"), "high": live.get("high"), "low": live.get("low"), "close": live["price"]})
    else:
        env.update(px=bars[-1]["close"], level_bars=bars[:-1], rel_vol=F.rel_volume(bars, 20), today=bars[-1])
    return env


def _plan(entry, stop, target, rule):
    if None in (entry, stop) or entry <= stop:
        return {"entry": _r(entry), "stop": _r(stop), "target": _r(target), "rr": None, "rule": rule}
    rr = None if target is None else (target - entry) / (entry - stop)
    return {"entry": _r(entry), "stop": _r(stop), "target": _r(target), "rr": _r(rr), "rule": rule}


def _rr_cond(plan, min_rr):
    rr = plan["rr"]
    return cond("rr", "風險報酬比 ≥ %.1f" % min_rr, None if rr is None else rr >= min_rr, rr, min_rr)


def _finish(sid, P, conds, plan, extra=None, invalidation=None, mode="daily"):
    sp = P["strategies"][sid]
    return {"strategy": sid, "name": sp["name"], "version": sp["version"], "paramsHash": params_hash(sp), "origin": ORIGIN,
            "mode": mode, "status": status_of(conds), "conditions": conds,
            "failed": [c["id"] for c in conds if c["status"] == FAIL], "missing": [c["id"] for c in conds if c["status"] == NA],
            "plan": plan, "invalidation": invalidation or [], "extra": extra or {}}


def eval_A(env, P):
    a = P["strategies"]["A"]
    bars, s, px = env["bars"], env["s"], env["px"]
    lb = env["level_bars"]
    bb = s["bb"]
    ref = len(lb) - 1          # 「收斂」看突破前最後一根已完成日 K：突破當日的大陽線會把帶寬撐開，不能拿來判斷擠壓
    if ref < 0:
        ref = 0
    bw = bb["bandwidthPct"][ref]
    win = [v for v in bb["bandwidthPct"][max(0, ref + 1 - a["bw_pctl_lookback"]):ref + 1] if v is not None]
    rank = F.percentile_rank(bw, win) if len(win) >= 60 else None
    if bw is None:
        c1 = cond("squeeze", "布林帶寬收斂", None, None, a["bw_max_pct"], "資料不足")
    elif rank is None:
        c1 = cond("squeeze", "布林帶寬收斂", None, {"bwPct": _r(bw)}, {"max": a["bw_max_pct"], "pctl": a["bw_pctl_max"]}, "帶寬歷史不足 60 根，無法算百分位")
    else:
        c1 = cond("squeeze", "布林帶寬收斂", bw <= a["bw_max_pct"] and rank <= a["bw_pctl_max"],
                  {"bwPct": _r(bw), "percentile": _r(rank, 1)}, {"max": a["bw_max_pct"], "pctl": a["bw_pctl_max"]})
    slope = F.pct_change(bb["mid"], ref, a["mid_slope_bars"])
    c2 = cond("mid_slope", "中軌走平或上升", None if slope is None else slope >= a["mid_slope_min_pct"], _r(slope, 3), a["mid_slope_min_pct"])
    box = lb[-a["box_lookback"]:]
    if len(box) < a["box_lookback"]:
        c3 = cond("near_box_top", "靠近箱型上緣", None, None, a["box_near_pct"], "箱型資料不足")
        c4 = cond("breakout", "突破壓力價", None, None, None, "箱型資料不足")
        box_hi = box_lo = lvl = None
    else:
        box_hi, box_lo = max(b["high"] for b in box), min(b["low"] for b in box)
        c3 = cond("near_box_top", "靠近箱型上緣", px >= box_hi * (1 - a["box_near_pct"] / 100), {"px": _r(px), "boxTop": _r(box_hi)}, a["box_near_pct"])
        lvl = env["ctx"].get("resistance") or box_hi
        c4 = cond("breakout", "突破壓力價", px > lvl * (1 + a["breakout_buffer_pct"] / 100), {"px": _r(px), "level": _r(lvl)},
                  a["breakout_buffer_pct"], "壓力價來源：" + ("指定" if env["ctx"].get("resistance") else "箱型上緣"))
    rv = env["rel_vol"]
    c5 = cond("rel_vol", "相對成交量達標", None if rv is None else rv >= a["rel_vol_min"], _r(rv), a["rel_vol_min"],
              "盤中需同時段歷史量比，未提供即不可計算" if rv is None and env["mode"] == "intraday" else None)
    s5 = s["sma5"]
    c6 = cond("sma5_momentum", "SMA5 動量轉強", None if s5[-1] is None or s5[-2] is None else (s5[-1] > s5[-2] and px > s5[-1]),
              {"sma5": _r(s5[-1]), "prev": _r(s5[-2]), "px": _r(px)}, None)
    conds = [c1, c2, c3, c4, c5, c6]
    if a["require_chips"]:
        ch = env["ctx"].get("chips") or {}
        v = ch.get("inst_net_5d")
        conds.append(cond("chips", "籌碼：法人近 5 日淨買", None if v is None else v > 0, v, 0))
    atr = s["atr14"][-1]
    stop = None if atr is None else px - a["stop_atr_mult"] * atr
    target = None if lvl is None or atr is None else lvl + max(box_hi - box_lo, a["target_atr_mult"] * atr)
    plan = _plan(px, stop, target, "停損＝進場價−%.1f×ATR14；目標＝壓力價＋max(箱型高度, %.1f×ATR14)" % (a["stop_atr_mult"], a["target_atr_mult"]))
    conds.append(_rr_cond(plan, a["min_rr"]))
    return _finish("A", P, conds, plan, {"boxTop": _r(box_hi), "boxBottom": _r(box_lo), "level": _r(lvl)},
                   ["收盤跌回壓力價下方且量縮（假突破）", "跌破停損價 %s" % plan["stop"]], env["mode"])


def _candle(t, prev):
    """回傳 (ok or None, 說明)。t 需有 open/high/low/close。"""
    if t is None or any(t.get(k) is None for k in ("open", "high", "low", "close")):
        return None, "缺少今日 OHLC"
    return {"o": t["open"], "h": t["high"], "l": t["low"], "c": t["close"]}, None


def eval_B(env, P):
    b = P["strategies"]["B"]
    bars, s, px, lb = env["bars"], env["s"], env["px"], env["level_bars"]
    n = len(bars)
    closes = [x["close"] for x in lb][-b["drop_lookback"]:]
    if len(closes) < b["drop_lookback"] // 2:
        c1 = cond("deep_drop", "股價跌深", None, None, b["drop_min_pct"], "歷史不足")
    else:
        hh, tr = max(closes), min(closes + [px])
        depth = (hh - tr) / hh * 100
        c1 = cond("deep_drop", "股價跌深", depth >= b["drop_min_pct"], {"depthPct": _r(depth, 1), "high": _r(hh), "trough": _r(tr)}, b["drop_min_pct"])
    w = b["oversold_window"]
    rs = [v for v in s["rsi14"][-w:] if v is not None]
    ks = [v for v in s["kd"]["k"][-w:] if v is not None]
    if not rs and not ks:
        c2 = cond("oversold", "RSI／KD 進入超賣", None, None, None, "指標資料不足")
    else:
        c2 = cond("oversold", "RSI／KD 進入超賣", (bool(rs) and min(rs) <= b["rsi_oversold"]) or (bool(ks) and min(ks) <= b["kd_oversold"]),
                  {"rsiMin": _r(min(rs), 1) if rs else None, "kMin": _r(min(ks), 1) if ks else None}, {"rsi": b["rsi_oversold"], "k": b["kd_oversold"]})
    low = [x["low"] for x in bars]
    lw = low[-b["low_window"]:]
    j = n - len(lw) + lw.index(min(lw))
    since = n - 1 - j if env["mode"] == "daily" else n - j
    stop_fall = since >= b["no_new_low_bars"] and px > low[j]
    dv, dinfo = F.divergence(low, s["rsi14"], "bull", b["div_pivot_k"], b["div_lookback"])
    ok3 = True if (stop_fall or dv == "yes") else (None if dv == "na" and not stop_fall else False)
    c3 = cond("stop_fall", "止跌或底部背離", ok3, {"daysSinceLow": since, "low": _r(low[j]), "rsiBullDiv": dv == "yes"}, b["no_new_low_bars"])
    ma = s["sma%d" % b["reclaim_ma"]]
    k = len(lb)
    prior_below = any(ma[i] is not None and bars[i]["close"] < ma[i] for i in range(max(0, k - b["reclaim_window"]), k))
    c4 = cond("reclaim_ma", "重新站上 SMA%d" % b["reclaim_ma"], None if ma[-1] is None else (px > ma[-1] and prior_below),
              {"px": _r(px), "sma": _r(ma[-1]), "wasBelow": prior_below}, b["reclaim_ma"])
    t = env["today"]
    if env["mode"] == "daily" and len(bars) >= 2:
        cd, why = _candle(t, bars[-2])
    else:
        cd, why = _candle(t, bars[-1] if bars else None)
    if cd is None:
        c5 = cond("reversal_candle", "紅 K 或底部反轉型態", None, None, None, why)
    else:
        o, h, l, c = cd["o"], cd["h"], cd["l"], cd["c"]
        body = c - o
        red = body > 0 and body / o * 100 >= b["red_body_min_pct"]
        hammer = body > 0 and (min(o, c) - l) >= b["hammer_shadow_ratio"] * body
        prev = lb[-1] if lb else None
        engulf = bool(prev) and prev["close"] < prev["open"] and o <= prev["close"] and c >= prev["open"]
        c5 = cond("reversal_candle", "紅 K 或底部反轉型態", red or hammer or engulf, {"red": red, "hammer": hammer, "engulfing": engulf}, b["red_body_min_pct"])
    # 量價：底部量縮（低點附近）與反彈量增（今日）分開判斷
    if j - 22 < 0:
        c6a = cond("bottom_shrink", "底部量縮", None, None, b["bottom_shrink_ratio"], "低點前資料不足")
    else:
        near = [x["volume"] for x in bars[max(0, j - 2):j + 3]]
        base = [x["volume"] for x in bars[j - 22:j - 2]]
        ratio = statistics.fmean(near) / statistics.fmean(base) if statistics.fmean(base) else None
        c6a = cond("bottom_shrink", "底部量縮", None if ratio is None else ratio <= b["bottom_shrink_ratio"], _r(ratio, 2), b["bottom_shrink_ratio"])
    if env["mode"] == "daily" and len(bars) >= 6:
        base5 = statistics.fmean(x["volume"] for x in bars[-6:-1])
        r5 = bars[-1]["volume"] / base5 if base5 else None
        c6b = cond("rebound_expand", "反彈量增", None if r5 is None else r5 >= b["rebound_vol_ratio"], _r(r5, 2), b["rebound_vol_ratio"])
    else:
        rv = env["rel_vol"]
        c6b = cond("rebound_expand", "反彈量增", None if rv is None else rv >= b["rebound_vol_ratio"], _r(rv, 2), b["rebound_vol_ratio"],
                   "盤中以同時段歷史量比判斷" if env["mode"] == "intraday" else None)
    conds = [c1, c2, c3, c4, c5, c6a, c6b]
    stop = low[j] * (1 - b["stop_buffer_pct"] / 100)
    tg = [v for v in (s["sma20"][-1], s["sma60"][-1]) if v is not None and v > px * 1.005]
    plan = _plan(px, stop, min(tg) if tg else None, "停損＝反彈低點−%.1f%%；目標＝上方最近的 SMA20／SMA60（無則不可計算）" % b["stop_buffer_pct"])
    conds.append(_rr_cond(plan, b["min_rr"]))
    return _finish("B", P, conds, plan, {"bottomLow": _r(low[j]), "bottomDate": bars[j]["date"]},
                   ["跌破反彈低點 %s" % _r(low[j]), "反彈量縮且再度跌回 SMA%d 之下" % b["reclaim_ma"]], env["mode"])


def eval_C(env, P):
    c = P["strategies"]["C"]
    bars, s, px, lb = env["bars"], env["s"], env["px"], env["level_bars"]
    low, high = [x["low"] for x in bars], [x["high"] for x in bars]
    ad = F.ad_line(bars)
    L, W = c["near_low_lookback"], c["near_low_window"]
    if len(bars) < L + W:
        c1 = cond("near_low", "接近或跌破近期低點", None, None, c["near_low_pct"], "歷史不足")
    else:
        prior = min(low[-(L + W):-W])
        recent = min(low[-W:])
        c1 = cond("near_low", "接近或跌破近期低點", recent <= prior * (1 + c["near_low_pct"] / 100), {"recentLow": _r(recent), "priorLow": _r(prior)}, c["near_low_pct"])
    rng = (max(ad[-c["div_lookback"]:]) - min(ad[-c["div_lookback"]:])) if ad else 0
    dv, info = F.divergence(low, ad, "bull", c["pivot_k"], c["div_lookback"], c["min_gap"], c["price_tol_pct"], c["ad_margin_pct"] / 100 * rng)
    c2 = cond("ad_divergence", "A/D 低點未同步創低", None if dv == "na" else dv == "yes",
              None if not info else {"price1": _r(info["price1"]) if "price1" in info else None, "price2": _r(info["price2"]) if "price2" in info else None,
                                      "ad1": _r(info.get("ind1"), 0), "ad2": _r(info.get("ind2"), 0)}, None,
              None if dv != "no" else "未偵測到：最後兩個確認低點不構成價格新低且 A/D 未新低")
    if dv != "yes":
        c3 = cond("momentum", "RSI 或 MACD 動能改善", False if dv == "no" else None, None, None, "無背離樞紐可比較")
        c4 = cond("breakout_key", "重新突破短期關鍵價", False if dv == "no" else None, None, None, "無背離，沒有關鍵價")
        neck = None
    else:
        i1, i2 = info["i1"], info["i2"]
        rsi, hist = s["rsi14"], s["macd"]["hist"]
        r_ok = rsi[i1] is not None and rsi[i2] is not None and rsi[i2] > rsi[i1]
        m_ok = hist[i1] is not None and hist[i2] is not None and hist[i2] > hist[i1]
        miss = (rsi[i1] is None or rsi[i2] is None) and (hist[i1] is None or hist[i2] is None)
        c3 = cond("momentum", "RSI 或 MACD 動能改善", None if miss else (r_ok or m_ok), {"rsi": [_r(rsi[i1], 1), _r(rsi[i2], 1)], "macdHist": [_r(hist[i1], 3), _r(hist[i2], 3)]}, None)
        neck = max(high[i1:i2 + 1])
        c4 = cond("breakout_key", "重新突破短期關鍵價", px > neck, {"px": _r(px), "neckline": _r(neck)}, None)
    rv = env["rel_vol"]
    c5 = cond("volume_confirm", "成交量確認", None if rv is None else rv >= c["rel_vol_min"], _r(rv), c["rel_vol_min"],
              "盤中需同時段歷史量比" if rv is None and env["mode"] == "intraday" else None)
    t = env["today"]
    if t is None or t.get("high") is None or t.get("low") is None:
        c6 = cond("close_position", "價格結構確認（收在日內上半）", None, None, c["close_pos_min"], "缺少今日高低價")
    else:
        rg = t["high"] - t["low"]
        pos = None if rg <= 0 else (px - t["low"]) / rg
        c6 = cond("close_position", "價格結構確認（收在日內上半）", None if pos is None else pos >= c["close_pos_min"], _r(pos), c["close_pos_min"])
    conds = [c1, c2, c3, c4, c5, c6]
    atr = s["atr14"][-1]
    stop = None if dv != "yes" or atr is None else max(info["price2"], px - c["stop_atr_mult"] * atr)
    target = (neck + (neck - info["price2"])) if dv == "yes" else None
    plan = _plan(px, stop, target, "停損＝max(背離第二低點, 進場價−%.1f×ATR14)；目標＝關鍵價＋（關鍵價−第二低點）量度漲幅" % c["stop_atr_mult"])
    conds.append(_rr_cond(plan, c["min_rr"]))
    res = _finish("C", P, conds, plan, {"neckline": _r(neck), "divergence": dv == "yes"},
                  ["跌破背離第二低點 %s" % plan["stop"], "A/D 再創新低"], env["mode"])
    confirmed = res["status"] == "TRIGGERED"
    res["extra"]["divergenceConfirmed"] = confirmed
    near_neck = neck is not None and px >= neck * (1 - c["near_breakout_pct"] / 100)
    res["extra"]["signalType"] = "已確認多頭背離" if confirmed else ("觀察訊號（背離成立，尚未突破確認）" if dv == "yes" and not near_neck else
                                                                    "觀察訊號（接近關鍵價）" if dv == "yes" else "無背離")
    if not confirmed and dv == "yes" and all(x["status"] != NA for x in (c1, c2, c3)) and c1["status"] == PASS and c3["status"] == PASS and near_neck and res["status"] == "WATCH":
        res["status"] = "NEAR"
    return res


EVAL = {"A": eval_A, "B": eval_B, "C": eval_C}


def risk_gates(env, P):
    """跳空過大、假突破、量能不足：任一成立就不得觸發；資料缺 → 無法確認 → 同樣不得觸發。"""
    g, out = P["risk"], []
    bars = env["bars"]
    t = env["today"]
    prev_close = (env["level_bars"][-1]["close"] if env["level_bars"] else None)
    op = None if t is None else t.get("open")
    if op is None or not prev_close:
        out.append({"id": "gap", "status": NA, "note": "缺今日開盤或前收，無法確認跳空"})
    else:
        gap = (op / prev_close - 1) * 100
        out.append({"id": "gap", "status": FAIL if abs(gap) > g["max_gap_pct"] else PASS, "value": _r(gap, 2), "threshold": g["max_gap_pct"]})
    rv = env["rel_vol"]
    out.append({"id": "volume", "status": NA if rv is None else (PASS if rv >= g["min_rel_vol"] else FAIL), "value": _r(rv), "threshold": g["min_rel_vol"]})
    from .patterns import spring_and_false_break
    fb = [x for x in spring_and_false_break(bars, P["patterns"]) if x["name"] == "false_breakout"
          and x["details"]["failDate"] >= (bars[-3]["date"] if len(bars) >= 3 else "")]
    out.append({"id": "false_breakout", "status": FAIL if fb else PASS, "note": "近 3 日出現假突破" if fb else None})
    return out


def evaluate_all(bars, params, live=None, ctx=None, trading_ok=True):
    """回傳 list[result]。trading_ok=False（非交易日、休市、日曆未知、報價無效）→ 全部 ABSTAIN，不評估。"""
    res = []
    need = 40
    env = None
    for sid, fn in EVAL.items():
        sp = params["strategies"][sid]
        base = {"strategy": sid, "name": sp["name"], "version": sp["version"], "origin": ORIGIN}
        if not sp["enabled"]:
            res.append({**base, "status": "DISABLED", "conditions": [], "failed": [], "missing": [], "plan": None, "invalidation": [], "extra": {}})
            continue
        if not trading_ok or len(bars) < need:
            why = "非交易日、休市或交易日未確認，不產生訊號" if not trading_ok else "日 K 少於 %d 根，資料不足" % need
            res.append({**base, "status": "ABSTAIN", "conditions": [], "failed": [], "missing": ["data"], "plan": None, "invalidation": [], "extra": {"reason": why}})
            continue
        env = env or make_env(bars, params, live, ctx)
        r = fn(env, params)
        if r["status"] == "TRIGGERED":
            gates = risk_gates(env, params)
            r["gates"] = gates
            bad = [x["id"] for x in gates if x["status"] == FAIL]
            unk = [x["id"] for x in gates if x["status"] == NA]
            if bad:
                r["status"], r["blockedBy"] = "WATCH", bad
            elif unk:
                r["status"], r["blockedBy"] = "ABSTAIN", unk
        res.append(r)
    return res


def resolve(results, params, stock_id=None, trade_date=None):
    """同一檔多策略同時成立：主策略＝風報比最高者（相同則依 multi_strategy.priority）；通知合併成一則。"""
    pri = params["multi_strategy"]["priority"]
    trig = [r for r in results if r["status"] == "TRIGGERED"]
    if trig:
        trig.sort(key=lambda r: (-(r["plan"]["rr"] or 0), pri.index(r["strategy"]) if r["strategy"] in pri else 99))
        prim = trig[0]
        return {"status": "TRIGGERED", "primary": prim["strategy"], "strategies": [r["strategy"] for r in trig],
                "eventKeys": ["%s|%s|%s|trigger" % (stock_id, r["strategy"], trade_date) for r in trig],
                "notifyMerged": params["multi_strategy"]["merge_notify"]}
    live = [r for r in results if r["status"] != "DISABLED"]
    best = max(live, key=lambda r: RANK[r["status"]]) if live else None
    return {"status": best["status"] if best else "DISABLED", "primary": best["strategy"] if best else None, "strategies": [], "eventKeys": [], "notifyMerged": False}
