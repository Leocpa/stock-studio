"""費波那契回檔／延伸：以 ZigZag 轉折點決定「波段」，不是固定近 N 日高低點。"""
RETR = (0.236, 0.382, 0.5, 0.618, 0.786)
EXT = (1.0, 1.272, 1.618)


def fibonacci(pivots, price, min_leg_pct=0.08):
    """在最近 3 段波段裡選幅度最大且 ≥ min_leg_pct 者；回傳 None 表示近期沒有夠大的波段。"""
    if len(pivots) < 2:
        return None
    legs = []
    seg = pivots[-4:]
    for a, b in zip(seg, seg[1:]):
        lo, hi = (a, b) if a["type"] == "L" else (b, a)
        amp = hi["price"] / lo["price"] - 1
        legs.append((amp, a, b))
    legs = [l for l in legs if l[0] >= min_leg_pct]
    if not legs:
        return None
    amp, a, b = max(legs, key=lambda l: l[0])
    up = b["type"] == "H"  # 低→高的上升波段，回檔往下找支撐
    lo, hi = (a["price"], b["price"]) if up else (b["price"], a["price"])
    rng = hi - lo
    retr = [{"ratio": r, "price": round(hi - rng * r if up else lo + rng * r, 2)} for r in RETR]
    ext = [{"ratio": e, "price": round(lo + rng * e if up else hi - rng * e, 2)} for e in EXT]
    return {"direction": "up_leg" if up else "down_leg", "from": {"date": a["date"], "price": a["price"]},
            "to": {"date": b["date"], "price": b["price"]}, "amplitudePct": round(amp * 100, 2),
            "retracement": retr, "extension": ext,
            "currentRetracementPct": round((hi - price) / rng * 100, 1) if up else round((price - lo) / rng * 100, 1),
            "note": "上升波段的回檔位為潛在支撐；下降波段的反彈位為潛在壓力；延伸位為目標參考，不是保證"}
