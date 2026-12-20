"""資料完整性驗證。不「修」資料：有問題的列剔除並列出，可疑處發警告，讓下游知道品質。

Bar 格式（所有來源統一）：
  {"date":"YYYY-MM-DD","open","high","low","close","volume"(股),"turnover"(元,可為 None),"trades"(可為 None),"source"}
"""
import datetime as dt
import math

from .session import expected_last_trading_date

LIMIT_PCT = 10.5     # 台股漲跌幅 10%，超過此值（且不是新上市）視為可疑
MAX_GAP_DAYS = 10    # 連續兩筆相隔超過此天數（春節最長約 9 天）發警告


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _parse_date(s):
    return dt.date.fromisoformat(s)


def clean_bars(bars, tw_now=None, start=None, end=None):
    """回傳 (清理後 bars, report)。report: ok/errors/warnings/dropped/stats。"""
    errors, warnings, dropped = [], [], []
    good, seen = [], {}
    for b in bars:
        try:
            d = _parse_date(b["date"])
        except (KeyError, ValueError, TypeError):
            dropped.append({"row": b, "reason": "bad_date"})
            continue
        o, h, l, c, v = (b.get(k) for k in ("open", "high", "low", "close", "volume"))
        if not all(_num(x) for x in (o, h, l, c)) or min(o, h, l, c) <= 0:
            if _num(c) and c > 0 and (v in (0, None) or v == 0):
                dropped.append({"date": b["date"], "reason": "no_trade"})  # 停牌或無成交
            else:
                dropped.append({"date": b["date"], "reason": "non_positive_or_missing_price"})
            continue
        if h < max(o, c, l) - 1e-9 or l > min(o, c, h) + 1e-9:
            dropped.append({"date": b["date"], "reason": "ohlc_inconsistent"})
            continue
        if not _num(v) or v < 0:
            dropped.append({"date": b["date"], "reason": "bad_volume"})
            continue
        if b["date"] in seen:
            warnings.append({"code": "duplicate_date", "date": b["date"]})
            good[seen[b["date"]]] = b
            continue
        seen[b["date"]] = len(good)
        good.append(b)
    good.sort(key=lambda x: x["date"])
    if [x["date"] for x in good] != sorted(seen):
        pass
    for i in range(1, len(good)):
        gap = (_parse_date(good[i]["date"]) - _parse_date(good[i - 1]["date"])).days
        if gap > MAX_GAP_DAYS:
            warnings.append({"code": "gap", "from": good[i - 1]["date"], "to": good[i]["date"], "days": gap})
        pc = good[i - 1]["close"]
        if i >= 1 and abs(good[i]["close"] / pc - 1) * 100 > LIMIT_PCT and gap <= MAX_GAP_DAYS:
            warnings.append({"code": "jump_over_limit", "date": good[i]["date"],
                             "pct": round((good[i]["close"] / pc - 1) * 100, 2),
                             "hint": "可能是除權息未還原、新上市初期或資料錯誤"})
    stats = {"rows": len(good), "first": good[0]["date"] if good else None,
             "last": good[-1]["date"] if good else None, "dropped": len(dropped)}
    if not good:
        errors.append({"code": "no_rows", "message": "沒有任何可用的日 K"})
    else:
        if tw_now is not None:
            exp = expected_last_trading_date(tw_now)
            lag = (exp - _parse_date(good[-1]["date"])).days
            if lag > 4:
                warnings.append({"code": "stale", "expected": exp.isoformat(), "last": good[-1]["date"],
                                 "message": "最新一筆比預期舊 %d 天（可能是連假、停牌或來源未更新）" % lag})
            if good[-1]["date"] == tw_now.date().isoformat() and tw_now.hour * 60 + tw_now.minute < 14 * 60 + 30:
                good[-1] = dict(good[-1], provisional=True)
                warnings.append({"code": "provisional_last_bar", "date": good[-1]["date"],
                                 "message": "當日資料尚未收盤確認，不可當成完整日 K"})
        if start and good[0]["date"] > start:
            warnings.append({"code": "starts_late", "requested": start, "first": good[0]["date"],
                             "message": "資料起點晚於要求（可能是上市日較晚）"})
        if dropped:
            warnings.append({"code": "rows_dropped", "count": len(dropped)})
    stats["provisional"] = bool(good and good[-1].get("provisional"))
    return good, {"ok": not errors, "errors": errors, "warnings": warnings, "dropped": dropped[:50], "stats": stats}


def reconcile(a, b, tol_pct=0.5, label=("a", "b"), vol_tol_pct=1.0):
    """比對兩個來源重疊日期的收盤價。回傳 {overlap, mismatches, ok}。"""
    mb = {x["date"]: x for x in b}
    mism, vmism, n = [], [], 0
    for x in a:
        y = mb.get(x["date"])
        if not y:
            continue
        n += 1
        diff = abs(x["close"] / y["close"] - 1) * 100
        if diff > tol_pct:
            mism.append({"date": x["date"], label[0]: x["close"], label[1]: y["close"], "diffPct": round(diff, 3)})
        if x.get("volume") and y.get("volume") and abs(x["volume"] / y["volume"] - 1) * 100 > vol_tol_pct:
            vmism.append({"date": x["date"], label[0]: x["volume"], label[1]: y["volume"]})
    return {"overlap": n, "mismatches": mism[:20], "mismatchCount": len(mism), "volumeMismatches": vmism[:20],
            "volumeMismatchCount": len(vmism), "ok": n > 0 and not mism and not vmism}
