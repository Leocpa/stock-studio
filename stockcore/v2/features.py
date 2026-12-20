"""V2 額外指標與工具：A/D 線、樞紐、背離、相對量、百分位、線性擬合。純 Python，資料不足回 None。"""
import statistics


def ad_line(bars):
    """累積／派發線：MFM=((收-低)-(高-收))/(高-低)，乘以成交量後累加；高=低時當日貢獻 0。"""
    out, acc = [], 0.0
    for b in bars:
        rng = b["high"] - b["low"]
        mfm = 0.0 if rng == 0 else ((b["close"] - b["low"]) - (b["high"] - b["close"])) / rng
        acc += mfm * b["volume"]
        out.append(acc)
    return out


def pivot_lows(vals, k):
    """左側 k 根都 ≥ 它、右側 k 根都 > 它者為樞紐低點（右側需已走完 k 根才算確認）。"""
    out = []
    for i in range(k, len(vals) - k):
        v = vals[i]
        if v is None:
            continue
        left, right = vals[i - k:i], vals[i + 1:i + 1 + k]
        if any(x is None for x in left + right):
            continue
        if all(v <= x for x in left) and all(v < x for x in right):
            out.append(i)
    return out


def pivot_highs(vals, k):
    out = []
    for i in range(k, len(vals) - k):
        v = vals[i]
        if v is None:
            continue
        left, right = vals[i - k:i], vals[i + 1:i + 1 + k]
        if any(x is None for x in left + right):
            continue
        if all(v >= x for x in left) and all(v > x for x in right):
            out.append(i)
    return out


def divergence(price_lo, ind, kind="bull", k=3, lookback=40, min_gap=5, price_tol_pct=0.0, ind_margin=0.0):
    """價格與指標背離。回傳 (status, info)：status = yes | no | na。
    bull：最後兩個確認的價格低點，價格後者 ≤ 前者×(1+tol)，指標後者 > 前者+margin。
    bear：最後兩個確認的價格高點，價格後者 ≥ 前者×(1−tol)，指標後者 < 前者−margin（price_lo 傳入 high 序列）。"""
    n = len(price_lo)
    piv = pivot_lows(price_lo, k) if kind == "bull" else pivot_highs(price_lo, k)
    piv = [i for i in piv if i >= n - lookback]
    if len(piv) < 2:
        return "no", None
    i1, i2 = piv[-2], piv[-1]
    if i2 - i1 < min_gap:
        return "no", None
    a, b = ind[i1], ind[i2]
    if a is None or b is None:
        return "na", {"i1": i1, "i2": i2}
    p1, p2 = price_lo[i1], price_lo[i2]
    tol = price_tol_pct / 100.0
    if kind == "bull":
        ok = p2 <= p1 * (1 + tol) and b > a + ind_margin
    else:
        ok = p2 >= p1 * (1 - tol) and b < a - ind_margin
    info = {"i1": i1, "i2": i2, "price1": p1, "price2": p2, "ind1": a, "ind2": b}
    return ("yes", info) if ok else ("no", info)


def rel_volume(bars, n=20):
    """最後一根成交量 ÷ 前 n 根（不含最後一根）平均量；不足回 None。這是「日」相對量，不是盤中同時段量比。"""
    if len(bars) < n + 1:
        return None
    base = statistics.fmean(b["volume"] for b in bars[-n - 1:-1])
    return bars[-1]["volume"] / base if base else None


def percentile_rank(x, window):
    """x 在 window 中的百分位（≤x 的比例×100）。"""
    w = [v for v in window if v is not None]
    if x is None or not w:
        return None
    return sum(1 for v in w if v <= x) / len(w) * 100.0


def pct_change(series, i, n):
    """series[i] 相對 series[i-n] 的漲跌 %；任一為 None 回 None。"""
    if i - n < 0 or series[i] is None or series[i - n] is None or series[i - n] == 0:
        return None
    return (series[i] / series[i - n] - 1.0) * 100.0


def linfit(xs, ys):
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    if den == 0:
        return 0.0, my
    s = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den
    return s, my - s * mx
