"""結構化分析報告：所有數字由程式算出，AI 只負責敘述；沒有來源、期間、關鍵價位、多空情境或風險的報告一律不放行。

流程：service 取得資料 → indicators／structure／fibonacci／elliott／fundamentals 計算 → build_report 組裝 →
validate_report 檢查 → render_markdown 輸出（可再附 AI 敘述，並用 audit_numbers 檢查 AI 有沒有編造數字）。
"""
import datetime as dt
import json
import re

from . import indicators as ind
from .elliott import elliott_candidates
from .fibonacci import fibonacci
from .fundamentals import analyze_fundamentals
from .structure import analyze_structure

DISCLAIMER = "本報告由程式依公開資料計算，僅供研究參考，不構成投資建議；價格為未還原價；艾略特與型態為規則偵測的候選，非預測。"
REQUIRED = ("symbol", "generatedAt", "period", "sources", "indicators", "keyLevels", "bullCase", "bearCase", "risks",
            "dataQuality", "disclaimer")


def _r(x, d=2):
    return round(x, d) if isinstance(x, (int, float)) else None


def _source_entry(name, env):
    m = env.get("meta", {}) if env else {}
    return {"dataset": name, "source": m.get("source"), "period": m.get("period"), "fetchedAt": m.get("fetchedAt"),
            "cached": m.get("cached"), "stale": m.get("stale", False), "ok": bool(env and env.get("ok")),
            "error": (env or {}).get("error")}


def chips_summary(rows):
    """FinMind 三大法人（股）。回傳近 5／20 日合計與外資連續買賣超天數。"""
    if not rows:
        return None
    rows = sorted(rows, key=lambda r: r["date"])
    s = lambda k, n: sum(r[k] for r in rows[-n:])  # noqa: E731
    streak, sign = 0, 0
    for r in reversed(rows):
        v = r["foreign"]
        sg = 1 if v > 0 else -1 if v < 0 else 0
        if streak == 0:
            sign, streak = sg, (1 if sg else 0)
        elif sg == sign and sg != 0:
            streak += 1
        else:
            break
    return {"asOf": rows[-1]["date"], "days": len(rows), "unit": "shares",
            "sum5": {k: s(k, 5) for k in ("foreign", "trust", "dealer", "total")},
            "sum20": {k: s(k, 20) for k in ("foreign", "trust", "dealer", "total")},
            "foreignStreakDays": streak * sign if sign else 0}


def key_levels(bars, tech, struct, fib):
    last = bars[-1]["close"]
    L = tech["latest"]
    out = {"close": _r(last), "asOf": bars[-1]["date"], "movingAverages": {}, "bollinger": {}, "support": [], "resistance": [],
           "fibonacci": None, "atrStop": None}
    for n in (5, 20, 60, 120):
        out["movingAverages"]["sma%d" % n] = _r(L.get("sma%d" % n))
    out["bollinger"] = {"upper": _r(L.get("bb.upper")), "mid": _r(L.get("bb.mid")), "lower": _r(L.get("bb.lower"))}
    out["vwap20"], out["vwap60"] = _r(L.get("vwap20")), _r(L.get("vwap60"))
    out["support"] = [{"price": x["price"], "basis": "轉折價位帶（%d 次觸及）" % x["touches"]} for x in struct["levels"]["support"]]
    out["resistance"] = [{"price": x["price"], "basis": "轉折價位帶（%d 次觸及）" % x["touches"]} for x in struct["levels"]["resistance"]]
    for name in ("sma20", "sma60", "sma120"):
        v = L.get(name)
        if v:
            (out["support"] if v < last else out["resistance"]).append({"price": _r(v), "basis": name.upper()})
    if fib:
        out["fibonacci"] = {"direction": fib["direction"], "from": fib["from"], "to": fib["to"],
                            "retracement": fib["retracement"], "extension": fib["extension"],
                            "currentRetracementPct": fib["currentRetracementPct"]}
        for lv in fib["retracement"]:
            (out["support"] if lv["price"] < last else out["resistance"]).append({"price": lv["price"], "basis": "費波那契 %.1f%%" % (lv["ratio"] * 100)})
    out["support"] = sorted({(x["price"], x["basis"]): x for x in out["support"]}.values(), key=lambda x: -x["price"])[:6]
    out["resistance"] = sorted({(x["price"], x["basis"]): x for x in out["resistance"]}.values(), key=lambda x: x["price"])[:6]
    a = L.get("atr14")
    if a:
        out["atrStop"] = {"price": _r(last - 2 * a), "basis": "收盤 − 2×ATR14（%.2f）" % a, "atr14": _r(a)}
    return out


def _conditions(bars, L, chips):
    c = bars[-1]["close"]
    bull, bear = [], []

    def add(cond_bull, cond_bear, tb, tr):
        if cond_bull:
            bull.append(tb)
        if cond_bear:
            bear.append(tr)
    s20, s60 = L.get("sma20"), L.get("sma60")
    if s20 and s60:
        add(c > s20 > s60, c < s20 < s60, "收盤 %.2f > SMA20 %.2f > SMA60 %.2f（多頭排列）" % (c, s20, s60),
            "收盤 %.2f < SMA20 %.2f < SMA60 %.2f（空頭排列）" % (c, s20, s60))
    h, d, sg = L.get("macd.hist"), L.get("macd.dif"), L.get("macd.signal")
    if h is not None:
        add(h > 0 and d > sg, h < 0 and d < sg, "MACD 柱狀體 %.2f 為正（DIF 在訊號線上）" % h, "MACD 柱狀體 %.2f 為負（DIF 在訊號線下）" % h)
    a, p, m = L.get("adx"), L.get("plusDI"), L.get("minusDI")
    if a is not None and a >= 25:
        add(p > m, m > p, "ADX %.1f ≥ 25 且 +DI %.1f > −DI %.1f（上升趨勢有強度）" % (a, p, m), "ADX %.1f ≥ 25 且 −DI %.1f > +DI %.1f（下降趨勢有強度）" % (a, m, p))
    r = L.get("rsi14")
    if r is not None:
        add(50 <= r < 70, 30 < r < 50, "RSI14 %.1f 位於 50–70（動能偏強、未過熱）" % r, "RSI14 %.1f 位於 30–50（動能偏弱）" % r)
    v = L.get("vwap20")
    if v:
        add(c > v, c < v, "收盤高於近 20 日 VWAP %.2f" % v, "收盤低於近 20 日 VWAP %.2f" % v)
    if chips:
        f = chips["sum5"]["foreign"] + chips["sum5"]["trust"]
        add(f > 0, f < 0, "近 5 日外資＋投信合計買超 %s 股" % format(int(f), ","), "近 5 日外資＋投信合計賣超 %s 股" % format(int(-f), ","))
    return bull, bear


def scenarios(bars, tech, struct, levels, fib, ell, chips):
    L, c = tech["latest"], bars[-1]["close"]
    bull_c, bear_c = _conditions(bars, L, chips)
    res, sup = levels["resistance"], levels["support"]
    pat = struct["patterns"]
    up_t = [x["price"] for x in res if x["price"] > c][:2]
    ext = [x["price"] for x in (fib["extension"] if fib else []) if x["price"] > c][:1] if fib and fib["direction"] == "up_leg" else []
    for p in pat:
        mt = p["keyLevels"].get("measuredTarget")
        if p["bias"] == "bull" and mt and mt > c:
            up_t.append(mt)
    dn_t = [x["price"] for x in sup if x["price"] < c][:2]
    for p in pat:
        mt = p["keyLevels"].get("measuredTarget")
        if p["bias"] == "bear" and mt and mt < c:
            dn_t.append(mt)
    bull_inv = sup[0]["price"] if sup else (levels["atrStop"]["price"] if levels["atrStop"] else None)
    bear_inv = res[0]["price"] if res else None
    trig_up = res[0]["price"] if res else None
    trig_dn = sup[0]["price"] if sup else None
    n_b, n_r = len(bull_c), len(bear_c)
    lean = "偏多" if n_b - n_r >= 2 else "偏空" if n_r - n_b >= 2 else "中性／分歧"
    elc = [e for e in ell["candidates"] if e["type"] == "impulse"]
    return {
        "lean": {"label": lean, "bullConditions": n_b, "bearConditions": n_r,
                 "note": "只是依上列條件成立的數量歸納現況，不是預測"},
        "bull": {"conditions": bull_c, "trigger": ({"price": trig_up, "rule": "收盤站上最近壓力並放量"} if trig_up else None),
                 "targets": sorted(set(up_t + ext))[:3], "invalidation": ({"price": bull_inv, "rule": "收盤跌破此價，偏多情境失效"} if bull_inv else None),
                 "patterns": [p["name"] for p in pat if p["bias"] == "bull"],
                 "elliott": [{"direction": e["direction"], "complete": e["complete"], "confidence": e["confidence"], "invalidation": e["invalidation"]["price"]} for e in elc if e["direction"] == "bull"]},
        "bear": {"conditions": bear_c, "trigger": ({"price": trig_dn, "rule": "收盤跌破最近支撐並放量"} if trig_dn else None),
                 "targets": sorted(set(dn_t), reverse=True)[:3], "invalidation": ({"price": bear_inv, "rule": "收盤站上此價，偏空情境失效"} if bear_inv else None),
                 "patterns": [p["name"] for p in pat if p["bias"] == "bear"],
                 "elliott": [{"direction": e["direction"], "complete": e["complete"], "confidence": e["confidence"], "invalidation": e["invalidation"]["price"]} for e in elc if e["direction"] == "bear"]},
    }


def risks(bars, tech, chips, fund, quality, struct):
    L, c, out = tech["latest"], bars[-1]["close"], []

    def add(sev, text, basis=None):
        out.append({"severity": sev, "text": text, "basis": basis})
    r = L.get("rsi14")
    if r is not None and r >= 70:
        add("medium", "RSI14 %.1f ≥ 70，短線過熱，追價風險升高" % r, {"rsi14": _r(r, 1)})
    if r is not None and r <= 30:
        add("medium", "RSI14 %.1f ≤ 30，超賣但下跌動能可能延續" % r, {"rsi14": _r(r, 1)})
    s60 = L.get("sma60")
    if s60:
        dev = (c / s60 - 1) * 100
        if abs(dev) >= 20:
            add("medium", "收盤與 SMA60 乖離 %.1f%%，均值回歸或趨勢加速皆可能" % dev, {"deviationPct": _r(dev, 1)})
    u, lo = L.get("bb.upper"), L.get("bb.lower")
    if u and c > u:
        add("low", "收盤在布林上軌 %.2f 之上，波動擴大" % u)
    if lo and c < lo:
        add("low", "收盤在布林下軌 %.2f 之下，波動擴大" % lo)
    a = L.get("atr14")
    if a and c and a / c * 100 >= 4:
        add("medium", "ATR14 為股價的 %.1f%%，日內波動大，停損距離需放寬並降低部位" % (a / c * 100), {"atrPct": _r(a / c * 100, 1)})
    vs = L.get("volSma20")
    if vs and bars[-1]["volume"] < vs * 0.5:
        add("low", "最新成交量僅 20 日均量的 %.0f%%，量縮時突破／跌破的可信度較低" % (bars[-1]["volume"] / vs * 100))
    if chips and chips["foreignStreakDays"] <= -5:
        add("medium", "外資連續 %d 日賣超" % -chips["foreignStreakDays"], {"streak": chips["foreignStreakDays"]})
    if fund and fund.get("ok"):
        v = fund["valuation"]
        if v.get("perPercentile") is not None and v["perPercentile"] >= 80:
            add("medium", "本益比 %.1f 位於自身歷史 %.0f 百分位，評價偏高" % (v["per"], v["perPercentile"]), {"per": v["per"]})
        q = fund["quarters"][-1]
        if q["epsYoyPct"] is not None and q["epsYoyPct"] < 0:
            add("medium", "最新一季 EPS 年減 %.1f%%" % -q["epsYoyPct"], {"quarter": q["date"]})
        if fund["cashflow"]["fcfTtm"] is not None and fund["cashflow"]["fcfTtm"] < 0:
            add("medium", "近四季自由現金流為負", {"fcfTtm": fund["cashflow"]["fcfTtm"]})
        if fund["monthlyRevenue"]["yoyPct"] is not None and fund["monthlyRevenue"]["yoyPct"] < 0:
            add("medium", "%s 月營收年減 %.1f%%" % (fund["monthlyRevenue"]["latestMonth"], -fund["monthlyRevenue"]["yoyPct"]))
        for w in fund["quality"]["warnings"]:
            add("low", "基本面資料：" + w["message"])
    for w in quality["warnings"]:
        add("low", "資料品質：" + w.get("message", w["code"]), {"code": w["code"]})
    add("info", "價格為未還原價，除權息日前後的均線與型態可能失真")
    add("info", "艾略特計數與型態辨識為規則偵測的候選，具主觀性，需以失效價控管風險")
    return out


def chart_payload(bars, tech, n=250):
    """給前端 K 線用的欄位式資料：K 棒與所有指標序列皆為 Python 算出，前端只負責畫。"""
    n = min(n, len(bars))
    sl = lambda arr: [(_r(v, 4) if isinstance(v, float) else v) for v in arr[-n:]]  # noqa: E731
    S = tech["series"]
    ser = {}
    for k, v in S.items():
        ser[k] = {kk: sl(vv) for kk, vv in v.items()} if isinstance(v, dict) else sl(v)
    b = bars[-n:]
    return {"n": n, "dates": [x["date"] for x in b], "open": [x["open"] for x in b], "high": [x["high"] for x in b],
            "low": [x["low"] for x in b], "close": [x["close"] for x in b], "volume": [x["volume"] for x in b],
            "series": ser, "unit": {"volume": "shares"}, "adjusted": False}


def build_report(svc, q, today=None, with_series=False):
    """從 DataService 取資料並組成報告。回傳 service 風格 envelope。"""
    from .service import _err, _ok  # 避免循環匯入
    today = today or svc.clock().date()
    sym_env = svc.symbol(q)
    if not sym_env["ok"]:
        return sym_env
    sym = sym_env["data"]
    d = lambda n: (today - dt.timedelta(days=n)).isoformat()  # noqa: E731
    hist = svc.history(q, d(430), today.isoformat())
    if not hist["ok"]:
        return _err("no_data", "取不到日 K，無法分析：" + hist["error"]["message"], symbol=sym, attempts=hist["meta"].get("attempts"))
    bars = hist["data"]["bars"]
    if len(bars) < 30:
        return _err("insufficient", "日 K 只有 %d 根（至少需要 30 根）" % len(bars), symbol=sym)
    sources = [_source_entry("日 K", hist)]
    tech = ind.compute_all(bars)
    struct = analyze_structure(bars)
    last = bars[-1]["close"]
    fib = fibonacci(struct["pivots"], last)
    ell = elliott_candidates(struct["pivots"])

    chips_env = svc.chips(q, d(45), today.isoformat())
    sources.append(_source_entry("三大法人買賣超", chips_env))
    chips = chips_summary(chips_env["data"]["rows"]) if chips_env["ok"] else None

    fund = None
    if sym["category"] in ("stock", "preferred"):
        envs = {"is": svc.financials(q, d(1000)), "bs": svc.balance_sheet(q, d(1000)), "cf": svc.cashflow(q, d(1000)),
                "per": svc.per(q, d(1100)), "rev": svc.revenue(q, d(700)), "div": svc.dividend(q, d(1500))}
        for k, name in (("is", "綜合損益表"), ("bs", "資產負債表"), ("cf", "現金流量表"), ("per", "本益比／股價淨值比"), ("rev", "月營收"), ("div", "股利")):
            sources.append(_source_entry(name, envs[k]))
        rows = lambda k: envs[k]["data"]["rows"] if envs[k]["ok"] else []  # noqa: E731
        fund = analyze_fundamentals(rows("is"), rows("bs"), rows("cf"), rows("per"), rows("rev"), rows("div"), price=last)
        if not fund.get("ok"):
            fund = None
    levels = key_levels(bars, tech, struct, fib)
    sc = scenarios(bars, tech, struct, levels, fib, ell, chips)
    qual = hist["meta"]["quality"]
    rk = risks(bars, tech, chips, fund, qual, struct)
    failed = [s["dataset"] for s in sources if not s["ok"]]
    stale = [s["dataset"] for s in sources if s.get("stale")]
    report = {
        "symbol": sym, "generatedAt": svc.clock().strftime("%Y-%m-%d %H:%M") + "+08:00",
        "period": {"start": bars[0]["date"], "end": bars[-1]["date"], "bars": len(bars), "requested": hist["meta"]["period"]},
        "sources": sources,
        "indicators": {"latest": {k: (_r(v, 4) if isinstance(v, float) else v) for k, v in tech["latest"].items()},
                       "insufficient": tech["insufficient"], "notes": tech["meta"]["notes"]},
        "structure": {"patterns": struct["patterns"], "pivots": struct["pivots"][-8:], "zigzagPct": struct["zigzagPct"]},
        "elliott": ell, "chips": chips, "fundamentals": fund,
        "keyLevels": levels, "bullCase": sc["bull"], "bearCase": sc["bear"], "lean": sc["lean"], "risks": rk,
        "dataQuality": {"ok": qual["ok"] and not failed, "price": qual["stats"], "priceWarnings": qual["warnings"],
                        "datasetsFailed": failed, "datasetsStale": stale,
                        "provisionalLastBar": qual["stats"].get("provisional", False)},
        "disclaimer": DISCLAIMER,
    }
    if with_series:
        report["chart"] = chart_payload(bars, tech)
    validate_report(report)
    return _ok(report, source="stockcore.report", period=report["period"])


def validate_report(r):
    """缺任何必要欄位就丟錯（寧可不出報告，也不出一份沒有來源或風險的報告）。"""
    miss = [k for k in REQUIRED if k not in r or r[k] in (None, "", [], {})]
    if r.get("sources") and not any(s.get("ok") for s in r["sources"]):
        miss.append("sources.ok")
    for k in ("start", "end"):
        if not (r.get("period") or {}).get(k):
            miss.append("period." + k)
    kl = r.get("keyLevels") or {}
    if not kl.get("close") or not (kl.get("support") or kl.get("resistance")):
        miss.append("keyLevels.levels")
    for side in ("bullCase", "bearCase"):
        c = r.get(side) or {}
        if "conditions" not in c or "invalidation" not in c:
            miss.append(side + ".conditions/invalidation")
    if miss:
        raise ValueError("報告缺少必要內容：" + ", ".join(sorted(set(miss))))
    return True


def _fmt(x):
    return "—" if x is None else ("%s" % x)


def render_markdown(r, ai_text=None, audit=None):
    s, L = r["symbol"], r["keyLevels"]
    o = ["# %s %s 技術面×基本面報告" % (s["id"], s.get("name", "")),
         "", "產出時間 %s｜資料期間 %s ～ %s（%d 根日 K）｜市場 %s｜類別 %s" % (
             r["generatedAt"], r["period"]["start"], r["period"]["end"], r["period"]["bars"], s.get("market") or "未知", s["category"]),
         "", "> " + r["disclaimer"], "", "## 資料來源"]
    for x in r["sources"]:
        o.append("- %s：%s｜期間 %s｜取得 %s%s%s" % (x["dataset"], x["source"] or "—", json.dumps(x["period"], ensure_ascii=False) if x["period"] else "—",
                                                 x["fetchedAt"] or "—", "｜過期快取" if x.get("stale") else "", "" if x["ok"] else "｜❌ 取得失敗：%s" % (x["error"] or {}).get("message")))
    o += ["", "## 關鍵價位", "- 最新收盤 %s（%s）" % (L["close"], L["asOf"]),
          "- 均線：" + "、".join("%s %s" % (k.upper(), _fmt(v)) for k, v in L["movingAverages"].items()),
          "- 布林通道：上 %s／中 %s／下 %s｜VWAP20 %s｜VWAP60 %s" % (L["bollinger"]["upper"], L["bollinger"]["mid"], L["bollinger"]["lower"], _fmt(L["vwap20"]), _fmt(L["vwap60"]))]
    o.append("- 支撐：" + ("、".join("%s（%s）" % (x["price"], x["basis"]) for x in L["support"]) or "無明確支撐"))
    o.append("- 壓力：" + ("、".join("%s（%s）" % (x["price"], x["basis"]) for x in L["resistance"]) or "無明確壓力（接近波段新高）"))
    if L["atrStop"]:
        o.append("- 波動停損參考：%s（%s）" % (L["atrStop"]["price"], L["atrStop"]["basis"]))
    lean = r["lean"]
    o += ["", "## 多空情境（%s：多方條件 %d 項、空方條件 %d 項）" % (lean["label"], lean["bullConditions"], lean["bearConditions"])]
    for title, c in (("多方情境", r["bullCase"]), ("空方情境", r["bearCase"])):
        o.append("### " + title)
        o += ["- " + t for t in c["conditions"]] or ["- （目前沒有成立的條件）"]
        if c["trigger"]:
            o.append("- 觸發：%s（%s）" % (c["trigger"]["price"], c["trigger"]["rule"]))
        if c["targets"]:
            o.append("- 參考目標：" + "、".join(str(t) for t in c["targets"]))
        if c["invalidation"]:
            o.append("- 失效：%s（%s）" % (c["invalidation"]["price"], c["invalidation"]["rule"]))
        if c["patterns"]:
            o.append("- 型態：" + "、".join(c["patterns"]))
    if r["elliott"]["candidates"]:
        o += ["", "### 艾略特候選（%s）" % r["elliott"]["disclaimer"]]
        for e in r["elliott"]["candidates"]:
            o.append("- %s %s%s｜信心 %s｜失效價 %s" % (e["type"], e["direction"], "（完成）" if e["complete"] else "（進行中）", e["confidence"], e["invalidation"]["price"]))
    if r["chips"]:
        c = r["chips"]
        o += ["", "## 籌碼（三大法人，股，截至 %s）" % c["asOf"],
              "- 近 5 日：外資 %s、投信 %s、自營 %s" % tuple(format(int(c["sum5"][k]), ",") for k in ("foreign", "trust", "dealer")),
              "- 近 20 日：外資 %s、投信 %s、自營 %s｜外資連續 %d 日%s" % (*[format(int(c["sum20"][k]), ",") for k in ("foreign", "trust", "dealer")], abs(c["foreignStreakDays"]), "買超" if c["foreignStreakDays"] > 0 else "賣超" if c["foreignStreakDays"] < 0 else "")]
    f = r["fundamentals"]
    if f:
        q = f["quarters"][-1]
        o += ["", "## 基本面（最新季 %s）" % q["date"],
              "- EPS %s（年增 %s%%）｜近四季 EPS %s｜ROE %s%%" % (q["eps"], _fmt(q["epsYoyPct"]), _fmt(f["ttm"]["eps"]), _fmt(f["roe"]["pct"])),
              "- 毛利率 %s%%｜營益率 %s%%｜淨利率 %s%%｜營收年增 %s%%" % (_fmt(q["grossMarginPct"]), _fmt(q["operatingMarginPct"]), _fmt(q["netMarginPct"]), _fmt(q["revenueYoyPct"])),
              "- 近四季自由現金流 %s｜營業現金流／淨利 %s" % (_fmt(f["cashflow"]["fcfTtm"]), _fmt(f["cashflow"]["cfoToNetIncome"])),
              "- 本益比 %s（歷史百分位 %s）｜股價淨值比 %s｜殖利率 %s%%" % (_fmt(f["valuation"]["per"]), _fmt(f["valuation"]["perPercentile"]), _fmt(f["valuation"]["pbr"]), _fmt(f["valuation"]["dividendYieldPct"])),
              "- %s 月營收年增 %s%%（近 3 月平均 %s%%）" % (f["monthlyRevenue"]["latestMonth"], _fmt(f["monthlyRevenue"]["yoyPct"]), _fmt(f["monthlyRevenue"]["yoy3mAvgPct"]))]
    o += ["", "## 風險"] + ["- [%s] %s" % (x["severity"], x["text"]) for x in r["risks"]]
    dq = r["dataQuality"]
    o += ["", "## 資料品質", "- 日 K %d 根，缺口／跳空警示 %d 項；失敗資料集：%s；%s" % (
        dq["price"]["rows"], len(dq["priceWarnings"]), "、".join(dq["datasetsFailed"]) or "無", "最後一根為未收盤暫時資料" if dq["provisionalLastBar"] else "最後一根已收盤")]
    if ai_text:
        o += ["", "## AI 敘述（只可引用上面的數字）", ai_text]
        if audit is not None:
            o.append("")
            o.append("> 數字稽核：" + ("全部可在上述結構化資料中找到" if not audit["unverified"] else "以下數字無法對應到程式計算結果，請勿採信：" + "、".join(audit["unverified"])))
    return "\n".join(o)


# ---------- AI 敘述：只給它結構化資料，並稽核它引用的數字 ----------
def build_ai_prompt(r):
    slim = {k: r[k] for k in ("symbol", "period", "keyLevels", "lean", "bullCase", "bearCase", "risks", "chips", "dataQuality")}
    slim["indicators"] = r["indicators"]["latest"]
    slim["fundamentals"] = r["fundamentals"] and {k: r["fundamentals"][k] for k in ("quarters", "ttm", "roe", "cashflow", "valuation", "monthlyRevenue", "signals")}
    slim["patterns"] = r["structure"]["patterns"]
    slim["elliott"] = r["elliott"]["candidates"]
    rules = ("你是台股研究助理。只能根據下面 JSON 撰寫繁體中文分析，規則：\n"
             "1. 所有價格、比率、指標數值必須逐字取自 JSON，不得自行計算、推估或補充 JSON 沒有的數字；\n"
             "2. 必須包含小節：資料來源與期間、關鍵價位、多方情境、空方情境、風險、結論（結論只能是情境描述，不可給買賣指令）；\n"
             "3. 資料缺漏（null 或 dataQuality 的失敗項目）要明講，不可猜測；\n"
             "4. 艾略特與型態一律稱為「候選」，並附失效價。\n\nJSON：\n")
    return rules + json.dumps(slim, ensure_ascii=False)


_NUM = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?")


def _collect_numbers(o, acc):
    if isinstance(o, bool) or o is None:
        return
    if isinstance(o, (int, float)):
        acc.append(float(o))
    elif isinstance(o, dict):
        for v in o.values():
            _collect_numbers(v, acc)
    elif isinstance(o, list):
        for v in o:
            _collect_numbers(v, acc)
    elif isinstance(o, str):
        for m in _NUM.findall(o):
            try:
                acc.append(float(m.replace(",", "")))
            except ValueError:
                pass


def audit_numbers(report, text):
    """AI 文字中的數字必須能在報告資料裡找到（容許四捨五入、以萬／億／%等單位換算）。回傳 {checked, unverified}。"""
    pool = []
    _collect_numbers(report, pool)
    scaled = set()
    for x in pool:
        for f in (1, 100, 1 / 100, 1e3, 1e-3, 1e4, 1e-4, 1e6, 1e-6, 1e8, 1e-8):
            scaled.add(x * f)
    pool_list = sorted(scaled)
    unverified, checked = [], 0
    clean = re.sub(r"\d{4}-\d{2}-\d{2}|\d{4}/\d{1,2}(/\d{1,2})?", " ", text)  # 日期不稽核
    for m in _NUM.findall(clean):
        raw = m.replace(",", "")
        v = float(raw)
        if abs(v) < 1 or (v == int(v) and abs(v) <= 31 and "." not in raw) or 1900 <= abs(v) <= 2100 and "." not in raw:
            continue  # 序號、小整數、年份
        checked += 1
        dec = len(raw.split(".")[1]) if "." in raw else 0
        tol = 0.5 * 10 ** -dec + 1e-9
        if not any(abs(p - v) <= max(tol, abs(p) * 1e-6) for p in pool_list):
            unverified.append(m)
    return {"checked": checked, "unverified": sorted(set(unverified))}
