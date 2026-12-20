"""基本面分析：EPS、毛利／營益／淨利率、ROE、現金流、估值（相對自身歷史）、月營收動能。

資料來源是 FinMind 的財報長表（科目名稱已用真實資料確認，見 scripts/probe_fin.py）：
  損益表（單季）：Revenue、GrossProfit、OperatingIncome、IncomeAfterTaxes（金融業為 IncomeAfterTax）、
                  EquityAttributableToOwnersOfParent＝歸屬母公司淨利、EPS
  資產負債表（期末）：TotalAssets、Liabilities、Equity、EquityAttributableToOwnersOfParent＝母公司權益、CurrentAssets、CurrentLiabilities
  現金流量表（年初至今累計，需轉為單季）：CashFlowsFromOperatingActivities／NetCashInflowFromOperatingActivities、PropertyAndPlantAndEquipment（資本支出，負值）
缺科目就回 None 並寫進 quality.missing；金融業沒有毛利、營益率是正常的。不補數、不估算。
"""
import datetime as dt

NI_PARENT = ("EquityAttributableToOwnersOfParent",)
NI_TOTAL = ("IncomeAfterTaxes", "IncomeAfterTax")
CFO_KEYS = ("CashFlowsFromOperatingActivities", "NetCashInflowFromOperatingActivities")
CAPEX_KEYS = ("PropertyAndPlantAndEquipment",)


def _pivot(rows):
    out = {}
    for r in rows:
        if r.get("value") is None:
            continue
        out.setdefault(r["type"], {})[r["date"]] = float(r["value"])
    return out


def _pick(piv, keys):
    for k in keys:
        if k in piv:
            return piv[k], k
    return {}, None


def _prev_year(d):
    y, m, dd = d.split("-")
    return "%04d-%s-%s" % (int(y) - 1, m, dd)


def _pct(a, b):
    return round((a / b - 1) * 100, 2) if a is not None and b not in (None, 0) and b > 0 else None


def _ratio(a, b):
    return round(a / b * 100, 2) if a is not None and b else None


def _consecutive_quarters(dates, k=4):
    """最後 k 個日期是否為連續季度（相鄰 80–100 天）。"""
    if len(dates) < k:
        return False
    tail = [dt.date.fromisoformat(d) for d in dates[-k:]]
    return all(75 <= (b - a).days <= 105 for a, b in zip(tail, tail[1:]))


def decumulate(ytd):
    """年初至今累計 → 單季。同年第 1 季原值；之後為與前一季的差。缺前一季則該季為 None。"""
    out = {}
    for d in sorted(ytd):
        y, m = d[:4], int(d[5:7])
        if m <= 3:
            out[d] = ytd[d]
        else:
            prev = [x for x in ytd if x[:4] == y and int(x[5:7]) == m - 3]
            out[d] = ytd[d] - ytd[prev[0]] if prev else None
    return out


def _r1(x):
    return round(x, 1) if isinstance(x, (int, float)) else None


def analyze_fundamentals(is_rows, bs_rows, cf_rows, per_rows=None, rev_rows=None, div_rows=None, price=None,
                         per_history_note_days=None):
    isv, bsv, cfv = _pivot(is_rows), _pivot(bs_rows), _pivot(cf_rows)
    missing, warnings = [], []
    rev, gp, oi = isv.get("Revenue", {}), isv.get("GrossProfit", {}), isv.get("OperatingIncome", {})
    eps = isv.get("EPS", {})
    ni_parent, ni_parent_key = _pick(isv, NI_PARENT)
    ni_total, _ = _pick(isv, NI_TOTAL)
    qdates = sorted(set(rev) | set(eps))
    if not qdates:
        return {"ok": False, "error": "沒有損益表資料", "quality": {"missing": ["income_statement"], "warnings": []}}
    for name, d in (("Revenue", rev), ("EPS", eps), ("GrossProfit", gp), ("OperatingIncome", oi), ("NetIncomeParent", ni_parent)):
        if not d:
            missing.append(name)

    quarters = []
    for d in qdates[-8:]:
        r_, g_, o_, n_ = rev.get(d), gp.get(d), oi.get(d), ni_parent.get(d)
        pd_ = _prev_year(d)
        quarters.append({
            "date": d, "revenue": r_, "eps": eps.get(d), "netIncomeParent": n_,
            "grossMarginPct": _ratio(g_, r_), "operatingMarginPct": _ratio(o_, r_), "netMarginPct": _ratio(n_, r_),
            "revenueYoyPct": _pct(r_, rev.get(pd_)), "epsYoyPct": _pct(eps.get(d), eps.get(pd_)),
        })

    # TTM（需連續 4 季）
    ttm = {"eps": None, "netIncomeParent": None, "revenue": None, "period": None}
    ed = sorted(eps)
    if _consecutive_quarters(ed, 4):
        last4 = ed[-4:]
        ttm["eps"] = round(sum(eps[d] for d in last4), 2)
        ttm["period"] = [last4[0], last4[-1]]
        if all(d in ni_parent for d in last4):
            ttm["netIncomeParent"] = sum(ni_parent[d] for d in last4)
        if all(d in rev for d in last4):
            ttm["revenue"] = sum(rev[d] for d in last4)
    else:
        warnings.append({"code": "ttm_unavailable", "message": "EPS 不足連續 4 季，無法計算近四季 EPS"})

    # ROE：近四季歸屬母公司淨利 ÷ 平均母公司權益（期末與四季前；缺四季前就用期末並註明）
    eq = bsv.get("EquityAttributableToOwnersOfParent", {})
    roe = {"pct": None, "basis": None}
    if ttm["netIncomeParent"] is not None and eq:
        e_last = eq.get(ttm["period"][1])
        e_first = eq.get(_prev_year(ttm["period"][1]))
        if e_last and e_first:
            roe = {"pct": round(ttm["netIncomeParent"] / ((e_last + e_first) / 2) * 100, 2), "basis": "近四季淨利 ÷ 平均母公司權益（期末與一年前）"}
        elif e_last:
            roe = {"pct": round(ttm["netIncomeParent"] / e_last * 100, 2), "basis": "近四季淨利 ÷ 期末母公司權益（缺一年前權益，未取平均）"}
            warnings.append({"code": "roe_end_equity", "message": "缺一年前權益，ROE 以期末權益計算"})
    else:
        missing.append("ROE inputs")

    # 資負結構
    bs_last = max(bsv.get("TotalAssets", {"": 0}), default=None) if bsv.get("TotalAssets") else None
    bal = {"date": bs_last}
    if bs_last:
        ta, li = bsv["TotalAssets"].get(bs_last), bsv.get("Liabilities", {}).get(bs_last)
        ca, cl = bsv.get("CurrentAssets", {}).get(bs_last), bsv.get("CurrentLiabilities", {}).get(bs_last)
        bal.update({"debtRatioPct": _ratio(li, ta), "currentRatio": round(ca / cl, 2) if ca and cl else None,
                    "totalAssets": ta, "equityParent": eq.get(bs_last)})

    # 年度（四季齊全才算；供「01 分析參數」財報 JSON 使用，營收單位：億元）
    annual = []
    liab, ta_all = bsv.get("Liabilities", {}), bsv.get("TotalAssets", {})
    for y in sorted({d[:4] for d in qdates}):
        ds = [y + z for z in ("-03-31", "-06-30", "-09-30", "-12-31")]
        if not all(d in rev and d in eps for d in ds):
            continue
        S = lambda dct: sum(dct[d] for d in ds) if all(d in dct for d in ds) else None  # noqa: E731
        R, G, O, N, E = S(rev), S(gp), S(oi), S(ni_parent), round(sum(eps[d] for d in ds), 2)
        e1, e0 = eq.get(y + "-12-31"), eq.get("%04d-12-31" % (int(y) - 1))
        d1 = y + "-12-31"
        annual.append({"year": int(y), "revenue": round(R / 1e8, 1) if R else None,
                       "grossMargin": _r1(_ratio(G, R)), "opMargin": _r1(_ratio(O, R)), "netMargin": _r1(_ratio(N, R)),
                       "roe": _r1(N / ((e1 + e0) / 2) * 100) if (N is not None and e1 and e0) else None,
                       "debtRatio": _r1(_ratio(liab.get(d1), ta_all.get(d1))), "eps": E})
    annual = annual[-3:]

    # 現金流（累計→單季）
    cfo_y, cfo_key = _pick(cfv, CFO_KEYS)
    cap_y, cap_key = _pick(cfv, CAPEX_KEYS)
    cash = {"cfoTtm": None, "capexTtm": None, "fcfTtm": None, "cfoToNetIncome": None, "period": None}
    if cfo_y:
        cq = decumulate(cfo_y)
        d4 = sorted(d for d, v in cq.items() if v is not None)
        if _consecutive_quarters(d4, 4):
            last4 = d4[-4:]
            cash["cfoTtm"] = sum(cq[d] for d in last4)
            cash["period"] = [last4[0], last4[-1]]
            if cap_y:
                pq = decumulate(cap_y)
                if all(pq.get(d) is not None for d in last4):
                    cash["capexTtm"] = sum(pq[d] for d in last4)
                    cash["fcfTtm"] = cash["cfoTtm"] + cash["capexTtm"]  # 資本支出在現金流量表為負值
            base = sum(ni_total[d] for d in last4) if all(d in ni_total for d in last4) else ttm["netIncomeParent"]
            cash["cfoToNetIncome"] = round(cash["cfoTtm"] / base, 2) if base and base > 0 else None
        else:
            warnings.append({"code": "cf_ttm_unavailable", "message": "現金流量表不足連續 4 季（累計值需前一季才能還原單季）"})
    else:
        missing.append("CashFlowsFromOperatingActivities")

    # 估值：本益比／股價淨值比與自身歷史分位
    val = {"per": None, "pbr": None, "dividendYieldPct": None, "perPercentile": None, "pbrPercentile": None,
           "historyDays": None, "date": None, "impliedEpsFromPer": None, "epsTtmCheck": None}
    pr = [r for r in (per_rows or []) if r.get("PER") is not None]
    if pr:
        last = pr[-1]
        val.update(per=last["PER"], pbr=last.get("PBR"), dividendYieldPct=last.get("dividend_yield"), date=last["date"],
                   historyDays=len(pr))
        pers = [r["PER"] for r in pr if r["PER"] and r["PER"] > 0]
        pbrs = [r["PBR"] for r in pr if r.get("PBR") and r["PBR"] > 0]
        if len(pers) >= 120 and last["PER"] > 0:
            val["perPercentile"] = round(sum(1 for x in pers if x <= last["PER"]) / len(pers) * 100, 1)
        if len(pbrs) >= 120 and last.get("PBR"):
            val["pbrPercentile"] = round(sum(1 for x in pbrs if x <= last["PBR"]) / len(pbrs) * 100, 1)
        if len(pers) < 120:
            warnings.append({"code": "per_history_short", "message": "本益比歷史不足 120 個交易日，不計算分位"})
        if price and last["PER"] and last["PER"] > 0:
            implied = price / last["PER"]
            val["impliedEpsFromPer"] = round(implied, 2)
            if ttm["eps"]:
                diff = (ttm["eps"] / implied - 1) * 100
                val["epsTtmCheck"] = {"diffPct": round(diff, 1), "ok": abs(diff) <= 15}
                if abs(diff) > 15:
                    warnings.append({"code": "eps_per_mismatch", "message": "近四季 EPS 與「股價÷本益比」相差 %.1f%%，請核對（可能含一次性損益或財報尚未更新）" % diff})
    else:
        missing.append("PER")

    # 月營收動能
    rv = {"latestMonth": None, "yoyPct": None, "yoy3mAvgPct": None, "ytdYoyPct": None}
    rr = sorted((r for r in (rev_rows or []) if r.get("revenue") is not None and r.get("year") and r.get("month")),
                key=lambda r: (r["year"], r["month"]))
    if rr:
        idx = {(r["year"], r["month"]): r["revenue"] for r in rr}
        y, m = rr[-1]["year"], rr[-1]["month"]
        rv["latestMonth"] = "%04d-%02d" % (y, m)
        rv["yoyPct"] = _pct(idx[(y, m)], idx.get((y - 1, m)))
        ys = []
        for k in range(3):
            yy, mm = (y, m - k) if m - k >= 1 else (y - 1, m - k + 12)
            v = _pct(idx.get((yy, mm)), idx.get((yy - 1, mm)))
            if v is not None:
                ys.append(v)
        rv["yoy3mAvgPct"] = round(sum(ys) / len(ys), 2) if len(ys) == 3 else None
        cur = [idx.get((y, k)) for k in range(1, m + 1)]
        old = [idx.get((y - 1, k)) for k in range(1, m + 1)]
        if all(v is not None for v in cur + old):
            rv["ytdYoyPct"] = _pct(sum(cur), sum(old))
    else:
        missing.append("MonthRevenue")

    # 股利（最近 3 筆現金股利）
    divs = []
    for r in (div_rows or [])[-3:]:
        cash_div = (r.get("CashEarningsDistribution") or 0) + (r.get("CashStatutorySurplus") or 0)
        divs.append({"year": r.get("year"), "cashDividendPerShare": round(cash_div, 4), "exDate": r.get("CashExDividendTradingDate")})

    # 事實性訊號（附依據數字；不是買賣建議）
    sig = []
    q = quarters[-1]
    if q["epsYoyPct"] is not None:
        sig.append({"tag": "bull" if q["epsYoyPct"] > 0 else "bear", "text": "最新一季 EPS 年增 %.1f%%" % q["epsYoyPct"], "basis": {"quarter": q["date"], "eps": q["eps"]}})
    if roe["pct"] is not None:
        sig.append({"tag": "bull" if roe["pct"] >= 15 else "neutral" if roe["pct"] >= 8 else "bear", "text": "ROE %.1f%%（%s）" % (roe["pct"], roe["basis"]), "basis": {"roe": roe["pct"]}})
    if cash["fcfTtm"] is not None:
        sig.append({"tag": "bull" if cash["fcfTtm"] > 0 else "bear", "text": "近四季自由現金流%s" % ("為正" if cash["fcfTtm"] > 0 else "為負"), "basis": {"fcfTtm": cash["fcfTtm"]}})
    if val["perPercentile"] is not None:
        sig.append({"tag": "bear" if val["perPercentile"] >= 80 else "bull" if val["perPercentile"] <= 20 else "neutral",
                    "text": "本益比位於自身近 %d 個交易日的 %.0f 百分位" % (val["historyDays"], val["perPercentile"]), "basis": {"per": val["per"]}})
    if rv["yoyPct"] is not None:
        sig.append({"tag": "bull" if rv["yoyPct"] > 0 else "bear", "text": "%s 月營收年增 %.1f%%" % (rv["latestMonth"], rv["yoyPct"]), "basis": {"yoyPct": rv["yoyPct"]}})

    return {"ok": True, "annual": annual, "quarters": quarters, "ttm": ttm, "roe": roe, "balance": bal, "cashflow": cash, "valuation": val,
            "monthlyRevenue": rv, "dividends": divs, "signals": sig,
            "quality": {"missing": missing, "warnings": warnings,
                        "notes": ["損益表為單季值；現金流量表由年初累計還原單季；ROE 為近四季歸屬母公司淨利／平均母公司權益",
                                  "金融業沒有毛利、營益率屬正常；估值分位只與該股自己的歷史比較"]},
            "sourceKeys": {"netIncomeParent": ni_parent_key, "cfo": cfo_key, "capex": cap_key}}
