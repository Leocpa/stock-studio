"""V2 綜合評分（100 分原始分，再扣 0–30 分風險折減）與每日 3 主攻＋3 備選挑選。

重要：這是依你的規格第二章要求的「技術面、籌碼面、基本面、量價結構、風險」五類建立的 V2 初始評分，
權重與門檻全在 params["score"]，標示 origin=V2_DEFAULT，**不是沿用舊系統的四象限權重**（舊規則尚未提供）。
資料缺漏：因子沒有資料 → 該因子 na，不給分、不補數；有資料因子的權重占比低於 min_coverage → ABSTAIN。
"""
import statistics

from . import features as F
from .params import ORIGIN, params_hash
from .patterns import prepare, trend_state


def _pts(items):
    return sum(p for _, p, _ in items), sum(m for _, _, m in items)


def _item(label, got, mx, note=None):
    return {"label": label, "points": got, "max": mx, "note": note}


def technical(bars, s, c):
    it = []
    t = trend_state(s, c)
    it.append(_item("趨勢（多頭 10／盤整 5／空頭 0）", None if t is None else {"bull": 10, "range": 5, "bear": 0}[t], 10, t))
    s5, s10, s20 = s["sma5"][-1], s["sma10"][-1], s["sma20"][-1]
    it.append(_item("收盤站上 SMA20", None if s20 is None else (5 if c > s20 else 0), 5))
    it.append(_item("SMA5>SMA10>SMA20", None if None in (s5, s10, s20) else (5 if s5 > s10 > s20 else 0), 5))
    h = s["macd"]["hist"][-1]
    it.append(_item("MACD 柱狀體 > 0", None if h is None else (3 if h > 0 else 0), 3))
    r = s["rsi14"][-1]
    it.append(_item("RSI 位於 50–70 最佳", None if r is None else (4 if 50 <= r <= 70 else 2 if (40 <= r < 50 or 70 < r <= 80) else 0), 4, r and round(r, 1)))
    adx, pdi, mdi = s["adx"][-1], s["plusDI"][-1], s["minusDI"][-1]
    it.append(_item("ADX>20 且 +DI>−DI", None if None in (adx, pdi, mdi) else (3 if adx > 20 and pdi > mdi else 0), 3))
    return it


def chips(ctx):
    ch = (ctx or {}).get("chips") or {}
    it = []
    v = ch.get("inst_net_5d")
    it.append(_item("法人近 5 日淨買超", None if v is None else (8 if v > 0 else 0), 8, v))
    f, tr = ch.get("foreign_5d"), ch.get("trust_5d")
    it.append(_item("外資與投信同步買超", None if f is None or tr is None else (6 if f > 0 and tr > 0 else 0), 6))
    m = ch.get("margin_chg_5d_pct")
    it.append(_item("融資餘額近 5 日未暴增（≤+3%）", None if m is None else (6 if m <= 3 else 0), 6, m))
    return it


def fundamental(ctx):
    f = (ctx or {}).get("fundamental") or {}
    it = []
    y = f.get("revenue_yoy_3m")
    it.append(_item("近 3 月營收年增", None if y is None else (8 if y >= 10 else 4 if y > 0 else 0), 8, y))
    e = f.get("eps_ttm")
    it.append(_item("近四季 EPS 為正", None if e is None else (6 if e > 0 else 0), 6, e))
    p = f.get("per_percentile")
    it.append(_item("本益比位於自身歷史 ≤50 分位", None if p is None else (6 if p <= 50 else 3 if p <= 80 else 0), 6, p))
    return it


def volume_price(bars, s, c):
    it = []
    rv = F.rel_volume(bars, 20)
    up = len(bars) >= 2 and c > bars[-2]["close"]
    it.append(_item("量增價漲（相對量 ≥1.2 且收紅）", None if rv is None else (10 if rv >= 1.2 and up else 0), 10, rv and round(rv, 2)))
    if len(bars) >= 21:
        hh = max(b["high"] for b in bars[-21:-1])
        it.append(_item("收盤位於近 20 日高點 3% 內", 8 if c >= hh * 0.97 else 0, 8))
    else:
        it.append(_item("收盤位於近 20 日高點 3% 內", None, 8))
    ad = F.ad_line(bars)
    it.append(_item("A/D 線 10 日上升", None if len(ad) < 11 else (6 if ad[-1] > ad[-11] else 0), 6))
    b = bars[-1]
    rg = b["high"] - b["low"]
    it.append(_item("收盤在當日區間上半", None if rg <= 0 else (6 if (b["close"] - b["low"]) / rg >= 0.5 else 0), 6))
    return it


def risk_deductions(bars, s, c, P):
    sp, d = P["score"], []
    r = s["rsi14"][-1]
    if r is not None and r > sp["rsi_hot"]:
        d.append(("RSI 過熱 >%.0f" % sp["rsi_hot"], 8))
    s20 = s["sma20"][-1]
    if s20 and (c / s20 - 1) * 100 > sp["bias_hot_pct"]:
        d.append(("離 SMA20 乖離 >%.0f%%" % sp["bias_hot_pct"], 8))
    s60 = s["sma60"][-1]
    if s60 and c < s60:
        d.append(("收盤在 SMA60 之下", 6))
    atr = s["atr14"][-1]
    if atr and atr / c * 100 > sp["atr_pct_high"]:
        d.append(("ATR 占股價 >%.0f%%（波動大）" % sp["atr_pct_high"], 4))
    if len(bars) >= 20:
        tv = [b.get("turnover") for b in bars[-20:]]
        if all(x is not None for x in tv):
            if statistics.median(tv) < sp["min_turnover_20d"]:
                d.append(("近 20 日成交金額中位數低於 %.0f 萬" % (sp["min_turnover_20d"] / 1e4), 6))
        else:
            d.append(("成交金額資料缺漏，流動性無法確認", 4))
    return d


def score_stock(bars, P, ctx=None, s=None):
    sp = P["score"]
    if len(bars) < 60:
        return {"status": "ABSTAIN", "total": None, "reason": "日 K 少於 60 根", "origin": ORIGIN, "modelVer": sp["model_ver"]}
    s = s or prepare(bars)
    c = bars[-1]["close"]
    groups = {"technical": technical(bars, s, c), "chips": chips(ctx), "fundamental": fundamental(ctx), "volume_price": volume_price(bars, s, c)}
    W = sp["weights"]
    covered_w, raw, out = 0.0, 0.0, {}
    for k, items in groups.items():
        have = [x for x in items if x["points"] is not None]
        mx_all = sum(x["max"] for x in items)
        mx_have = sum(x["max"] for x in have)
        pts = sum(x["points"] for x in have)
        # 沒有資料的項目一律當 0 分（不補數、不灌水）；涵蓋率另外記錄，過低就 ABSTAIN
        fscore = (pts / mx_all * W[k]) if mx_all else 0.0
        cov = mx_have / mx_all if mx_all else 0
        out[k] = {"score": round(fscore, 1) if mx_have else None, "weight": W[k], "coverage": round(cov, 2), "items": items}
        raw += fscore
        covered_w += W[k] * cov
    tot_w = sum(W.values())
    coverage = covered_w / tot_w
    ded = risk_deductions(bars, s, c, P)
    ded_total = min(sum(p for _, p in ded), sp["risk_deduction_max"])
    total = max(0.0, raw - ded_total)
    must = ("technical", "volume_price")
    status = "OK"
    reason = None
    if any(out[k]["score"] is None or out[k]["coverage"] < 0.5 for k in must):
        status, reason = "ABSTAIN", "技術面或量價結構資料不足"
    elif coverage < sp["min_coverage"]:
        status, reason = "ABSTAIN", "有效資料涵蓋率 %.0f%% 低於 %.0f%%" % (coverage * 100, sp["min_coverage"] * 100)
    return {"status": status, "reason": reason, "total": round(total, 1), "raw": round(raw, 1), "deduction": ded_total,
            "deductions": [{"reason": r, "points": p} for r, p in ded], "factors": out, "coverage": round(coverage, 2),
            "origin": ORIGIN, "modelVer": sp["model_ver"], "paramsHash": params_hash(sp), "asOf": bars[-1]["date"]}


def select_picks(rows, P, strategy_status=None):
    """rows：[{id,name,score(score_stock 輸出)}]。strategy_status：{id: resolve() 輸出}。
    主攻＝分數 ≥ attack_min、非 ABSTAIN，且至少有策略達 NEAR 以上者優先；備選＝其後 ≥ backup_min。不足就不湊數。"""
    sp = P["score"]
    strategy_status = strategy_status or {}
    ok = [r for r in rows if r["score"]["status"] == "OK" and r["score"]["total"] is not None]

    def key(r):
        st = strategy_status.get(r["id"], {}).get("status", "WATCH")
        return (-(st in ("TRIGGERED", "NEAR")), -r["score"]["total"], r["id"])
    ok.sort(key=key)
    attack = [r for r in ok if r["score"]["total"] >= sp["attack_min"]][:sp["attack_n"]]
    ids = {r["id"] for r in attack}
    backup = [r for r in ok if r["id"] not in ids and r["score"]["total"] >= sp["backup_min"]][:sp["backup_n"]]
    return {"attack": attack, "backup": backup,
            "note": "名額不足時不湊數：主攻 %d／%d、備選 %d／%d" % (len(attack), sp["attack_n"], len(backup), sp["backup_n"])}


def top_volume(rows, n=10):
    """rows：[{id,name,turnover}]，依成交金額排序（缺值者排除）。"""
    return sorted([r for r in rows if r.get("turnover") is not None], key=lambda r: -r["turnover"])[:n]


def new_strong(today_rows, prev_ids, min_score):
    """今日分數達標、前一日名單沒有的新面孔。"""
    return [r for r in today_rows if r["score"]["status"] == "OK" and r["score"]["total"] >= min_score and r["id"] not in set(prev_ids)]
