"""V2 型態偵測：每個型態都有可量化條件（寫在 details），不由 AI 主觀宣稱。

回傳項目：{name, label, direction(bull|bear|neutral), confirmed(bool), level(關鍵價), details{...}}
這些是「依固定規則偵測到的候選」，不是預測；資料不足時不產出該型態（不補數）。
"""
from . import features as F
from .. import structure as st


def prepare(bars, periods=None):
    from .. import indicators as ind
    return ind.compute_all(bars, periods)["series"]


def _last(x):
    return x[-1] if x else None


def trend_state(s, close):
    s20, s60 = _last(s["sma20"]), _last(s["sma60"])
    if s20 is None or s60 is None or len(s["sma60"]) < 6 or s["sma60"][-6] is None:
        return None
    up60 = s["sma60"][-1] > s["sma60"][-6]
    dn60 = s["sma60"][-1] < s["sma60"][-6]
    if close > s20 > s60 and up60:
        return "bull"
    if close < s20 < s60 and dn60:
        return "bear"
    return "range"


TREND_LABEL = {"bull": "多頭趨勢", "bear": "空頭趨勢", "range": "盤整"}


def head_shoulders(bars, pivots, p):
    out = []
    if len(pivots) < 5:
        return out
    c = bars[-1]["close"]
    wins = [pivots[-5:]] + ([pivots[-6:-1]] if len(pivots) >= 6 else [])   # 突破頸線後最後一個樞紐會變成新低，所以也看往前一格
    seen = set()
    for last5 in wins:
        types = "".join(x["type"] for x in last5)
        for pat, kind in (("HLHLH", "top"), ("LHLHL", "bottom")):
            if types != pat or (kind, last5[2]["i"]) in seen:
                continue
            a, t1, h, t2, b = [x["price"] for x in last5]
            neck = (t1 + t2) / 2
            if kind == "top":
                ok = h >= max(a, b) * (1 + p["hs_head_min_pct"] / 100) and abs(a - b) / max(a, b) * 100 <= p["hs_shoulder_tol_pct"]
                conf = c < neck
            else:
                ok = h <= min(a, b) * (1 - p["hs_head_min_pct"] / 100) and abs(a - b) / max(a, b) * 100 <= p["hs_shoulder_tol_pct"]
                conf = c > neck
            if ok:
                seen.add((kind, last5[2]["i"]))
                out.append({"name": "head_shoulders_" + kind, "label": "頭肩頂" if kind == "top" else "頭肩底",
                            "direction": "bear" if kind == "top" else "bull", "confirmed": conf, "level": round(neck, 2),
                            "details": {"leftShoulder": a, "head": h, "rightShoulder": b, "neckline": round(neck, 2),
                                        "rightShoulderConfirmed": bool(last5[-1]["confirmed"]),
                                        "rule": "頭高於兩肩 ≥%.1f%%、兩肩差 ≤%.1f%%；收盤越過頸線才算確認" % (p["hs_head_min_pct"], p["hs_shoulder_tol_pct"])}})
    return out


def box_range(bars, p):
    n = p["box_bars"]
    if len(bars) < n + 1:
        return []
    w = bars[-n - 1:-1]          # 箱型不含今日，今日用來判斷是否突破
    hh, ll = max(b["high"] for b in w), min(b["low"] for b in w)
    if ll <= 0 or (hh - ll) / ll * 100 > p["box_max_range_pct"]:
        return []
    tol = p["box_touch_tol_pct"] / 100

    def touches(vals, test):
        cnt, last = 0, -9
        for i, v in enumerate(vals):
            if test(v) and i - last >= 3:
                cnt += 1
                last = i
        return cnt
    tt = touches([b["high"] for b in w], lambda v: v >= hh * (1 - tol))
    tb = touches([b["low"] for b in w], lambda v: v <= ll * (1 + tol))
    if tt < 2 or tb < 2:
        return []
    c = bars[-1]["close"]
    state = "突破箱型上緣" if c > hh else "跌破箱型下緣" if c < ll else "箱型內"
    return [{"name": "box", "label": "箱型整理", "direction": "bull" if c > hh else "bear" if c < ll else "neutral",
             "confirmed": c > hh or c < ll, "level": round(hh if c >= (hh + ll) / 2 else ll, 2),
             "details": {"top": hh, "bottom": ll, "rangePct": round((hh - ll) / ll * 100, 2), "topTouches": tt,
                         "bottomTouches": tb, "state": state,
                         "rule": "近 %d 根高低差 ≤%.0f%%，上下緣各觸及 ≥2 次" % (n, p["box_max_range_pct"])}}]


def flag(bars, p):
    out = []
    lo_n, hi_n = p["flag_bars"]
    n = len(bars)
    for sign, name, label in ((1, "bull_flag", "多方旗形"), (-1, "bear_flag", "空方旗形")):
        for fl in range(lo_n, hi_n + 1):
            e = n - 1 - fl                      # 旗桿終點
            if e - p["flag_pole_max_bars"] < 0:
                continue
            pole = bars[e - p["flag_pole_max_bars"]:e + 1]
            if sign == 1:
                base = min(b["low"] for b in pole)
                tip = bars[e]["high"]
                if tip != max(b["high"] for b in bars[e - p["flag_pole_max_bars"]:]):
                    continue
                move = (tip / base - 1) * 100
            else:
                base = max(b["high"] for b in pole)
                tip = bars[e]["low"]
                if tip != min(b["low"] for b in bars[e - p["flag_pole_max_bars"]:]):
                    continue
                move = (base / tip - 1) * 100
            if base <= 0 or move < p["flag_pole_min_pct"]:
                continue
            body = bars[e + 1:]
            if sign == 1:
                retr = (tip - min(b["low"] for b in body)) / (tip - base)
            else:
                retr = (max(b["high"] for b in body) - tip) / (base - tip)
            slope, _ = F.linfit(list(range(len(body))), [b["close"] for b in body])
            if retr <= p["flag_max_retrace"] and slope * sign <= 0:
                out.append({"name": name, "label": label, "direction": "bull" if sign == 1 else "bear", "confirmed": False,
                            "level": round(max(b["high"] for b in body) if sign == 1 else min(b["low"] for b in body), 2),
                            "details": {"polePct": round(move, 2), "flagBars": fl, "retrace": round(retr, 3),
                                        "rule": "旗桿 ≥%.0f%%（≤%d 根）、旗面 %d–%d 根、回檔 ≤%.0f%% 且斜率逆向" % (
                                            p["flag_pole_min_pct"], p["flag_pole_max_bars"], lo_n, hi_n, p["flag_max_retrace"] * 100)}})
                break
    return out


def wedge(pivots, p):
    k = p["wedge_pivots"]
    H = [x for x in pivots if x["type"] == "H"][-k:]
    L = [x for x in pivots if x["type"] == "L"][-k:]
    if len(H) < k or len(L) < k:
        return []
    sh, bh = F.linfit([x["i"] for x in H], [x["price"] for x in H])
    sl, bl = F.linfit([x["i"] for x in L], [x["price"] for x in L])
    i0, i1 = min(H[0]["i"], L[0]["i"]), max(H[-1]["i"], L[-1]["i"])
    w0, w1 = (sh * i0 + bh) - (sl * i0 + bl), (sh * i1 + bh) - (sl * i1 + bl)
    if w0 <= 0 or w1 <= 0 or w1 > w0 * p["wedge_converge"] or sh * sl <= 0:
        return []
    rising = sh > 0
    return [{"name": "rising_wedge" if rising else "falling_wedge", "label": "上升楔形" if rising else "下降楔形",
             "direction": "bear" if rising else "bull", "confirmed": False, "level": round(sl * i1 + bl if rising else sh * i1 + bh, 2),
             "details": {"slopeHigh": round(sh, 4), "slopeLow": round(sl, 4), "widthStart": round(w0, 2), "widthEnd": round(w1, 2),
                         "rule": "最近 %d 高、%d 低的趨勢線同向且寬度收斂至 ≤%.0f%%" % (k, k, p["wedge_converge"] * 100)}}]


def spring_and_false_break(bars, p):
    out, n = [], len(bars)
    for t in range(max(21, n - 15), n):
        prior = bars[t - 20:t]
        sup, res = min(b["low"] for b in prior), max(b["high"] for b in prior)
        c = bars[t]["close"]
        if c < sup * (1 - p["spring_break_pct"] / 100):
            for j in range(t + 1, min(n, t + 1 + p["spring_recover_bars"])):
                if bars[j]["close"] > sup:
                    out.append({"name": "spring", "label": "破底翻", "direction": "bull", "confirmed": True, "level": round(sup, 2),
                                "details": {"breakDate": bars[t]["date"], "recoverDate": bars[j]["date"], "support": sup,
                                            "rule": "收盤跌破前 20 根低點 ≥%.1f%%，%d 根內收回" % (p["spring_break_pct"], p["spring_recover_bars"])}})
                    break
        if c > res * (1 + p["false_break_pct"] / 100):
            for j in range(t + 1, min(n, t + 1 + p["false_break_bars"])):
                if bars[j]["close"] < res:
                    out.append({"name": "false_breakout", "label": "假突破", "direction": "bear", "confirmed": True, "level": round(res, 2),
                                "details": {"breakDate": bars[t]["date"], "failDate": bars[j]["date"], "resistance": res,
                                            "rule": "收盤突破前 20 根高點 ≥%.1f%%，%d 根內跌回" % (p["false_break_pct"], p["false_break_bars"])}})
                    break
    seen, uniq = set(), []
    for x in out:       # 同一型態同一日期只留一筆
        key = (x["name"], x["details"].get("breakDate"))
        if key not in seen:
            seen.add(key)
            uniq.append(x)
    return uniq


def divergences(bars, s, p):
    out = []
    low = [b["low"] for b in bars]
    high = [b["high"] for b in bars]
    for ind_name, series in (("RSI", s.get("rsi14")), ("KD", (s.get("kd") or {}).get("k"))):
        if series is None:
            continue
        for kind, price, label in (("bull", low, "底背離"), ("bear", high, "頂背離")):
            stt, info = F.divergence(price, series, kind, p["div_pivot_k"], p["div_lookback"])
            if stt == "yes":
                out.append({"name": "%s_%s_div" % (ind_name.lower(), kind), "label": "%s%s" % (ind_name, label),
                            "direction": kind, "confirmed": True, "level": round(info["price2"], 2),
                            "details": {**{k: (round(v, 2) if isinstance(v, float) else v) for k, v in info.items()},
                                        "rule": "最後兩個價格%s點：價格創%s而 %s 未同步" % ("低" if kind == "bull" else "高", "低" if kind == "bull" else "高", ind_name)}})
    return out


def squeeze(bars, s, p, a_params):
    bw = s["bb"]["bandwidthPct"]
    cur = bw[-1] if bw else None
    if cur is None:
        return []
    window = [v for v in bw[-120:] if v is not None]
    rank = F.percentile_rank(cur, window) if len(window) >= 60 else None
    mid = s["bb"]["mid"]
    slope = F.pct_change(mid, len(mid) - 1, a_params["mid_slope_bars"])
    out = []
    if cur <= p["squeeze_bw_pct"]:
        out.append({"name": "bollinger_squeeze", "label": "布林擠壓", "direction": "neutral", "confirmed": True,
                    "level": None, "details": {"bandwidthPct": round(cur, 2), "percentile": None if rank is None else round(rank, 1),
                                               "rule": "布林帶寬 ≤%.1f%%" % p["squeeze_bw_pct"]}})
    if cur <= a_params["bw_max_pct"] and slope is not None and slope >= a_params["mid_slope_min_pct"]:
        out.append({"name": "xiaoge_bollinger", "label": "小哥布林", "direction": "bull", "confirmed": False, "level": None,
                    "details": {"bandwidthPct": round(cur, 2), "midSlopePct": round(slope, 3), "chips": "未檢查（需法人資料）",
                                "rule": "帶寬 ≤%.1f%% 且中軌 %d 根斜率 ≥%.1f%%（參數為 V2 初始值，非沿用）" % (
                                    a_params["bw_max_pct"], a_params["mid_slope_bars"], a_params["mid_slope_min_pct"])}})
    return out


def detect_all(bars, params, s=None):
    """回傳 {trend, trendLabel, patterns[], insufficient[]}。"""
    p, a = params["patterns"], params["strategies"]["A"]
    if len(bars) < 30:
        return {"trend": None, "trendLabel": None, "patterns": [], "insufficient": ["bars<30"]}
    s = s or prepare(bars)
    pv = st.zigzag(bars, p["zigzag_pct"])
    t = trend_state(s, bars[-1]["close"])
    pats = []
    pats += head_shoulders(bars, pv, p)
    pats += box_range(bars, p)
    pats += flag(bars, p)
    pats += wedge(pv, p)
    pats += spring_and_false_break(bars, p)
    pats += divergences(bars, s, p)
    pats += squeeze(bars, s, p, a)
    return {"trend": t, "trendLabel": TREND_LABEL.get(t), "patterns": pats, "insufficient": [] if t else ["sma60"]}
