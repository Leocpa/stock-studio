"""艾略特波浪「候選」辨識。

艾略特浪型本質上是主觀的；這裡只做「規則可檢查」的部分：
  硬規則（任一不成立就不輸出）：浪 2 不跌破浪 1 起點、浪 3 不是 1／3／5 中最短、浪 4 不進入浪 1 價格區間、浪 3 越過浪 1 終點。
  參考準則（用來算 confidence）：浪 2 回檔 38.2–78.6%、浪 3 ≥ 浪 1（理想 1.618 倍）、浪 4 回檔 23.6–50%、
  浪 5 為浪 1 的 0.618–1.618 倍、浪 2 與浪 4 呈交替（浪 2 較深）。
每個候選附「失效價」：價格收盤越過它，這個計數就不成立。輸出是候選，不是判定或預測。
"""
DISCLAIMER = "艾略特計數具主觀性，以下僅為依規則檢查通過的候選；請以失效價作風控，不宜單獨作為進出依據。"


def _impulse(pv, sign):
    """pv：交替轉折（每個含 price,type,date）。sign=+1 找上升推動浪，-1 找下降（價格取負後套同一套規則）。
    回傳 dict 或 None。支援 6 點（完整 1-5）與 5 點（浪 5 進行中）。"""
    P = [sign * p["price"] for p in pv]
    k = len(P)
    if k not in (5, 6):
        return None
    p0, p1, p2, p3, p4 = P[:5]
    hard = {"wave2_not_below_wave1_start": p2 > p0, "wave3_beyond_wave1_end": p3 > p1, "wave4_no_overlap_wave1": p4 > p1}
    w1, w3 = p1 - p0, p3 - p2
    r2, r4 = (p1 - p2) / w1 if w1 > 0 else None, (p3 - p4) / w3 if w3 > 0 else None
    w5 = None
    if k == 6:
        w5 = P[5] - p4
        hard["wave3_not_shortest"] = not (w3 < w1 and w3 < w5)
        hard["wave5_extends_beyond_wave3_or_truncated"] = True  # 浪 5 失敗（截斷）仍可能是有效計數，不當硬規則
    else:
        hard["wave3_not_shortest"] = w3 >= w1  # 浪 5 尚未完成：至少 3 不比 1 短
    if w1 <= 0 or w3 <= 0 or not all(hard.values()):
        return None
    guide = {
        "wave2_retrace_38_79": r2 is not None and 0.382 <= r2 <= 0.786,
        "wave3_at_least_wave1": w3 >= w1,
        "wave3_near_1.618": 1.382 <= w3 / w1 <= 1.9,
        "wave4_retrace_24_50": r4 is not None and 0.236 <= r4 <= 0.5,
        "alternation_wave2_deeper": r2 is not None and r4 is not None and r2 > r4,
    }
    if w5 is not None:
        guide["wave5_0.618_1.618_of_wave1"] = 0.618 <= w5 / w1 <= 1.618
    conf = round(sum(guide.values()) / len(guide), 2)
    direction = "bull" if sign > 0 else "bear"
    out = {"type": "impulse", "direction": direction, "complete": k == 6, "confidence": conf,
           "points": [{"wave": str(i), "date": pv[i]["date"], "price": pv[i]["price"]} for i in range(k)],
           "invalidation": {"price": pv[0]["price"] if k == 6 else pv[1]["price"],
                            "rule": "收盤越過此價則此計數不成立" + ("（浪 5 完成後，越過浪 1 起點代表整個推動浪被否定）" if k == 6
                                                                else "（越過浪 1 終點＝浪 4 與浪 1 重疊，違反規則）")},
           "guidelines": guide, "ratios": {"wave2Retrace": round(r2, 3), "wave3OverWave1": round(w3 / w1, 3),
                                           "wave4Retrace": round(r4, 3), "wave5OverWave1": round(w5 / w1, 3) if w5 else None}}
    if k == 5:  # 浪 5 目標（價格換回原方向）
        t1 = p4 + w1
        t2 = p4 + 0.618 * (p3 - p0)
        out["wave5Targets"] = [{"basis": "浪 5 = 浪 1", "price": round(sign * t1, 2)},
                               {"basis": "浪 5 = 浪 0→3 的 0.618", "price": round(sign * t2, 2)}]
        out["note"] = "目前處於候選的浪 5；轉折 %s 尚未被確認前，計數可能改變" % pv[-1]["date"]
    return out


def _abc(pv):
    """4 點（起點、A 終點、B 終點、C 終點）的修正浪候選：B 回檔 A 的 38.2–88.6% 且不超過 A 起點；C 越過 A 終點。
    起點是高點＝向下修正；起點是低點＝向上修正（價格轉號後共用同一套判斷）。"""
    if len(pv) != 4:
        return None
    sg = -1 if pv[0]["type"] == "H" else 1
    s0, a, b, c = [sg * p["price"] for p in pv]
    la = a - s0
    if la <= 0:
        return None
    rb, rc = (a - b) / la, (c - a) / la
    if not (0.382 <= rb <= 0.886 and b > s0 and c > a):
        return None
    return {"type": "abc_correction", "direction": "down_correction" if pv[0]["type"] == "H" else "up_correction",
            "complete": True, "confidence": round(0.5 + (0.25 if 0.5 <= rb <= 0.786 else 0) + (0.25 if rc >= 0.618 else 0), 2),
            "points": [{"wave": w, "date": pv[i]["date"], "price": pv[i]["price"]} for i, w in enumerate(("start", "A", "B", "C"))],
            "invalidation": {"price": pv[0]["price"], "rule": "收盤越過起點（B 浪超過 A 起點）則不是單純 ABC 修正"},
            "ratios": {"bRetraceOfA": round(rb, 3), "cOverA": round(rc, 3)}}


def elliott_candidates(pivots, max_candidates=4):
    """對最近的轉折點滑動視窗檢查。回傳 {candidates, disclaimer, pivotsUsed}。"""
    cands = []
    n = len(pivots)
    for k in (6, 5):
        for end in range(n, max(k - 1, n - 3), -1):  # 只看最後 2 個結尾位置
            win = pivots[end - k:end]
            if len(win) < k:
                continue
            first = win[0]["type"]
            sign = 1 if first == "L" else -1  # 起點是低點→上升推動浪；高點→下降推動浪
            c = _impulse(win, sign)
            if c:
                c["endsAtLastPivot"] = end == n
                cands.append(c)
    # ABC 修正：最後 4 個轉折
    if n >= 4:
        win = pivots[-4:]
        c = _abc(win)
        if c:
            cands.append(c)
    # 同一組點可能以 5 點／6 點重複命中：保留信心高者
    seen, uniq = set(), []
    for c in sorted(cands, key=lambda c: (-c["complete"], -c["confidence"])):
        key = (c["type"], c["direction"], c["points"][0]["date"])
        if key in seen:
            continue
        seen.add(key)
        uniq.append(c)
    return {"candidates": uniq[:max_candidates], "disclaimer": DISCLAIMER, "pivotsUsed": len(pivots)}
