"""價格結構：ZigZag 轉折點、支撐壓力、規則式型態辨識。

這裡的每個結果都是「依固定規則偵測到的候選」，附規則說明與關鍵價位，不是預測。
"""
from . import indicators as ind


def zigzag(bars, pct=0.05):
    """反轉幅度 ≥ pct 才確認轉折。回傳 [{i,date,price,type:'H'|'L',confirmed}]，最後一個通常未確認。"""
    n = len(bars)
    if n < 3:
        return []
    piv = []
    hi_i = lo_i = 0
    trend = ext_i = None
    for i in range(1, n):
        if trend is None:
            if bars[i]["high"] > bars[hi_i]["high"]:
                hi_i = i
            if bars[i]["low"] < bars[lo_i]["low"]:
                lo_i = i
            if bars[hi_i]["high"] >= bars[lo_i]["low"] * (1 + pct) and hi_i > lo_i:
                piv.append((lo_i, bars[lo_i]["low"], "L"))
                trend, ext_i = "up", hi_i
            elif bars[lo_i]["low"] <= bars[hi_i]["high"] * (1 - pct) and lo_i > hi_i:
                piv.append((hi_i, bars[hi_i]["high"], "H"))
                trend, ext_i = "down", lo_i
            continue
        if trend == "up":
            if bars[i]["high"] > bars[ext_i]["high"]:
                ext_i = i
            elif bars[i]["low"] <= bars[ext_i]["high"] * (1 - pct):
                piv.append((ext_i, bars[ext_i]["high"], "H"))
                trend, ext_i = "down", i
        else:
            if bars[i]["low"] < bars[ext_i]["low"]:
                ext_i = i
            elif bars[i]["high"] >= bars[ext_i]["low"] * (1 + pct):
                piv.append((ext_i, bars[ext_i]["low"], "L"))
                trend, ext_i = "up", i
    out = [{"i": i, "date": bars[i]["date"], "price": p, "type": t, "confirmed": True} for i, p, t in piv]
    if trend is not None and (not out or out[-1]["i"] != ext_i):
        if trend == "up":
            out.append({"i": ext_i, "date": bars[ext_i]["date"], "price": bars[ext_i]["high"], "type": "H", "confirmed": False})
        else:
            out.append({"i": ext_i, "date": bars[ext_i]["date"], "price": bars[ext_i]["low"], "type": "L", "confirmed": False})
    return out


def support_resistance(pivots, price, tol=0.015, top=3):
    """把相近（tol 內）的轉折價聚成價位帶，觸及次數越多越重要。"""
    levels = []
    for p in sorted(pivots, key=lambda x: x["price"]):
        for lv in levels:
            if abs(p["price"] / lv["price"] - 1) <= tol:
                lv["touches"] += 1
                lv["price"] = (lv["price"] * (lv["touches"] - 1) + p["price"]) / lv["touches"]
                lv["dates"].append(p["date"])
                break
        else:
            levels.append({"price": p["price"], "touches": 1, "dates": [p["date"]]})
    sup = sorted([l for l in levels if l["price"] < price], key=lambda l: -l["price"])[:top]
    res = sorted([l for l in levels if l["price"] >= price], key=lambda l: l["price"])[:top]
    fmt = lambda l, k: {"price": round(l["price"], 2), "touches": l["touches"], "kind": k, "dates": l["dates"][-3:]}  # noqa: E731
    return {"support": [fmt(l, "support") for l in sup], "resistance": [fmt(l, "resistance") for l in res]}


def detect_patterns(bars, pivots, sma_fast=None, sma_slow=None):
    """規則式型態。sma_fast/slow 為與 bars 等長的 SMA20／SMA60 序列（可省略）。"""
    out = []
    if len(bars) < 30:
        return out
    last = bars[-1]
    close = last["close"]
    pv = pivots

    # 雙重底／雙重頂：檢查「結尾在最後一個轉折」與「結尾在倒數第二個轉折」兩種視窗
    # （第二個底之後的反彈高點通常是最後一個、尚未確認的轉折）
    seen = set()
    for end in (len(pv), len(pv) - 1):
        if end < 3:
            continue
        a, b, c = pv[end - 3:end]
        if a["type"] == "L" and b["type"] == "H" and c["type"] == "L":
            lo = min(a["price"], c["price"])
            if abs(c["price"] / a["price"] - 1) <= 0.03 and b["price"] >= max(a["price"], c["price"]) * 1.06 \
                    and ("W", a["date"]) not in seen:
                seen.add(("W", a["date"]))
                neck = b["price"]
                out.append({"name": "雙重底（W 底）", "bias": "bull",
                            "status": "confirmed" if close > neck else "forming",
                            "dates": [a["date"], b["date"], c["date"]],
                            "keyLevels": {"neckline": round(neck, 2), "bottom": round(lo, 2),
                                          "measuredTarget": round(neck + (neck - lo), 2)},
                            "rule": "兩個低點相差 ≤3%，中間反彈 ≥6%；收盤突破頸線視為確認"})
        if a["type"] == "H" and b["type"] == "L" and c["type"] == "H":
            hi = max(a["price"], c["price"])
            if abs(c["price"] / a["price"] - 1) <= 0.03 and b["price"] <= min(a["price"], c["price"]) * 0.94 \
                    and ("M", a["date"]) not in seen:
                seen.add(("M", a["date"]))
                neck = b["price"]
                out.append({"name": "雙重頂（M 頭）", "bias": "bear",
                            "status": "confirmed" if close < neck else "forming",
                            "dates": [a["date"], b["date"], c["date"]],
                            "keyLevels": {"neckline": round(neck, 2), "top": round(hi, 2),
                                          "measuredTarget": round(neck - (hi - neck), 2)},
                            "rule": "兩個高點相差 ≤3%，中間回檔 ≥6%；收盤跌破頸線視為確認"})

    # 收斂型態（取最近 4 個轉折）
    if len(pv) >= 4:
        q = pv[-4:]
        highs = [p["price"] for p in q if p["type"] == "H"]
        lows = [p["price"] for p in q if p["type"] == "L"]
        if len(highs) == 2 and len(lows) == 2:
            hd, ld = highs[1] / highs[0] - 1, lows[1] / lows[0] - 1
            flat = 0.01
            name = bias = None
            if hd < -flat and ld > flat:
                name, bias = "對稱收斂三角", "neutral"
            elif abs(hd) <= flat and ld > flat:
                name, bias = "上升三角", "bull"
            elif hd < -flat and abs(ld) <= flat:
                name, bias = "下降三角", "bear"
            if name:
                up, dn = max(highs[1], highs[0] if abs(hd) <= flat else highs[1]), min(lows[1], lows[0] if abs(ld) <= flat else lows[1])
                st = "breakout_up" if close > up else "breakdown" if close < dn else "forming"
                out.append({"name": name, "bias": bias, "status": st, "dates": [p["date"] for p in q],
                            "keyLevels": {"upperBoundary": round(up, 2), "lowerBoundary": round(dn, 2)},
                            "rule": "最近 4 個轉折：高點%s、低點%s（平坦＝變動 ≤1%%）" % ("下降" if hd < -flat else "持平", "墊高" if ld > flat else "持平")})

    # 均線交叉（近 5 根內）
    if sma_fast and sma_slow:
        for k in range(1, 6):
            i = len(bars) - k
            if i < 1 or None in (sma_fast[i], sma_slow[i], sma_fast[i - 1], sma_slow[i - 1]):
                continue
            was, now = sma_fast[i - 1] - sma_slow[i - 1], sma_fast[i] - sma_slow[i]
            if was <= 0 < now:
                out.append({"name": "SMA20 上穿 SMA60（黃金交叉）", "bias": "bull", "status": "confirmed",
                            "dates": [bars[i]["date"]], "keyLevels": {"sma20": round(sma_fast[i], 2), "sma60": round(sma_slow[i], 2)},
                            "rule": "近 5 個交易日內發生；均線落後指標，常在趨勢已走一段後才出現"})
                break
            if was >= 0 > now:
                out.append({"name": "SMA20 下穿 SMA60（死亡交叉）", "bias": "bear", "status": "confirmed",
                            "dates": [bars[i]["date"]], "keyLevels": {"sma20": round(sma_fast[i], 2), "sma60": round(sma_slow[i], 2)},
                            "rule": "近 5 個交易日內發生；均線落後指標"})
                break

    # 20 日突破／跌破（量能確認）
    prev = bars[-21:-1]
    vol20 = sum(b["volume"] for b in prev) / len(prev)
    hh, ll = max(b["high"] for b in prev), min(b["low"] for b in prev)
    vr = last["volume"] / vol20 if vol20 else None
    if close > hh:
        out.append({"name": "突破 20 日高點", "bias": "bull", "status": "confirmed" if vr and vr >= 1.5 else "weak_volume",
                    "dates": [last["date"]], "keyLevels": {"prior20High": round(hh, 2), "volumeRatio": round(vr, 2) if vr else None},
                    "rule": "收盤高於前 20 日最高價；量能 ≥1.5 倍 20 日均量才算確認"})
    elif close < ll:
        out.append({"name": "跌破 20 日低點", "bias": "bear", "status": "confirmed" if vr and vr >= 1.5 else "weak_volume",
                    "dates": [last["date"]], "keyLevels": {"prior20Low": round(ll, 2), "volumeRatio": round(vr, 2) if vr else None},
                    "rule": "收盤低於前 20 日最低價；量能 ≥1.5 倍 20 日均量才算確認"})
    return out


def analyze_structure(bars, pct=0.05):
    c = [b["close"] for b in bars]
    pv = zigzag(bars, pct)
    s20, s60 = ind.sma(c, 20), ind.sma(c, 60)
    return {"pivots": pv, "levels": support_resistance(pv, c[-1]) if pv else {"support": [], "resistance": []},
            "patterns": detect_patterns(bars, pv, s20, s60), "zigzagPct": pct}
