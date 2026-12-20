"""技術指標（純 Python，標準函式庫）。所有數值由程式計算，AI 只能引用，不得自行估算。

約定：
  - 輸入是 bars（validate.clean_bars 的輸出，依日期升序、價格為未還原價）。
  - 序列與輸入等長；資料不足的位置是 None，不補數、不外插。
  - EMA 以前 n 根的 SMA 當種子（與 TradingView 等常見看盤軟體一致）。
  - RSI／ATR／ADX 用 Wilder 平滑（alpha = 1/n）。
  - 布林通道用母體標準差（ddof=0），與一般看盤軟體一致。
  - VWAP：日 K 只能算「滾動 VWAP」＝期間成交金額 ÷ 期間成交股數，不是盤中 VWAP。
"""
import math

DEFAULT_PERIODS = {"sma": (5, 10, 20, 60, 120), "rsi": 14, "adx": 14, "bb": (20, 2.0), "macd": (12, 26, 9),
                   "kd": (9, 3, 3), "vwap": (20, 60)}


def _ok(x):
    return x is not None and not (isinstance(x, float) and math.isnan(x))


def sma(vals, n):
    out, s, q = [None] * len(vals), 0.0, 0
    for i, v in enumerate(vals):
        s += v
        q += 1
        if q > n:
            s -= vals[i - n]
            q -= 1
        if q == n:
            out[i] = s / n
    return out


def ema(vals, n):
    """vals 允許前段為 None（例如 MACD 的 signal）：從第一段連續有效值開始，以前 n 個的平均當種子。"""
    out = [None] * len(vals)
    k = 2.0 / (n + 1)
    first = next((i for i, v in enumerate(vals) if _ok(v)), None)
    if first is None or len(vals) - first < n:
        return out
    seed_end = first + n - 1
    prev = sum(vals[first:seed_end + 1]) / n
    out[seed_end] = prev
    for i in range(seed_end + 1, len(vals)):
        prev = vals[i] * k + prev * (1 - k)
        out[i] = prev
    return out


def _wilder(vals, n):
    """Wilder 平滑：種子＝前 n 個的平均，之後 prev + (v - prev)/n。vals 從 index 0 起皆有效。"""
    out = [None] * len(vals)
    if len(vals) < n:
        return out
    prev = sum(vals[:n]) / n
    out[n - 1] = prev
    for i in range(n, len(vals)):
        prev = prev + (vals[i] - prev) / n
        out[i] = prev
    return out


def rsi(closes, n=14):
    out = [None] * len(closes)
    if len(closes) <= n:
        return out
    gains = [max(closes[i] - closes[i - 1], 0.0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0.0) for i in range(1, len(closes))]
    ag, al = _wilder(gains, n), _wilder(losses, n)
    for j in range(n - 1, len(gains)):
        a, b = ag[j], al[j]
        out[j + 1] = 100.0 if b == 0 and a > 0 else (50.0 if b == 0 else 100.0 - 100.0 / (1.0 + a / b))
    return out


def macd(closes, fast=12, slow=26, sig=9):
    ef, es = ema(closes, fast), ema(closes, slow)
    dif = [a - b if _ok(a) and _ok(b) else None for a, b in zip(ef, es)]
    sg = ema(dif, sig)
    hist = [d - s if _ok(d) and _ok(s) else None for d, s in zip(dif, sg)]
    return {"dif": dif, "signal": sg, "hist": hist}


def true_range(bars):
    tr = [bars[0]["high"] - bars[0]["low"]] if bars else []
    for i in range(1, len(bars)):
        h, l, pc = bars[i]["high"], bars[i]["low"], bars[i - 1]["close"]
        tr.append(max(h - l, abs(h - pc), abs(l - pc)))
    return tr


def atr(bars, n=14):
    tr = true_range(bars)[1:]  # 第一根沒有前收，從第二根起
    sm = _wilder(tr, n) if len(tr) >= n else [None] * len(tr)
    return [None] + sm


def adx(bars, n=14):
    """回傳 {adx, plus_di, minus_di}。需要至少 2n 根才有 ADX。"""
    m = len(bars)
    res = {"adx": [None] * m, "plus_di": [None] * m, "minus_di": [None] * m}
    if m < n + 1:
        return res
    pdm, mdm, tr = [], [], []
    for i in range(1, m):
        up, dn = bars[i]["high"] - bars[i - 1]["high"], bars[i - 1]["low"] - bars[i]["low"]
        pdm.append(up if up > dn and up > 0 else 0.0)
        mdm.append(dn if dn > up and dn > 0 else 0.0)
        h, l, pc = bars[i]["high"], bars[i]["low"], bars[i - 1]["close"]
        tr.append(max(h - l, abs(h - pc), abs(l - pc)))
    # Wilder 累計版（與原始定義一致）：先累加 n 期，再 prev - prev/n + cur
    def smooth_sum(x):
        out = [None] * len(x)
        if len(x) < n:
            return out
        s = sum(x[:n])
        out[n - 1] = s
        for i in range(n, len(x)):
            s = s - s / n + x[i]
            out[i] = s
        return out
    str_, sp, sm = smooth_sum(tr), smooth_sum(pdm), smooth_sum(mdm)
    dx = [None] * len(tr)
    for i in range(len(tr)):
        if str_[i]:
            p, q = 100 * sp[i] / str_[i], 100 * sm[i] / str_[i]
            res["plus_di"][i + 1], res["minus_di"][i + 1] = p, q
            dx[i] = 100 * abs(p - q) / (p + q) if p + q else 0.0
    valid = [i for i, v in enumerate(dx) if v is not None]
    if len(valid) >= n:
        a0 = valid[0] + n - 1
        prev = sum(dx[valid[0]:a0 + 1]) / n
        res["adx"][a0 + 1] = prev
        for i in range(a0 + 1, len(dx)):
            prev = (prev * (n - 1) + dx[i]) / n
            res["adx"][i + 1] = prev
    return res


def bollinger(closes, n=20, k=2.0):
    mid = sma(closes, n)
    up, lo, bw = [None] * len(closes), [None] * len(closes), [None] * len(closes)
    for i in range(n - 1, len(closes)):
        w = closes[i - n + 1:i + 1]
        sd = math.sqrt(sum((x - mid[i]) ** 2 for x in w) / n)
        up[i], lo[i] = mid[i] + k * sd, mid[i] - k * sd
        bw[i] = (up[i] - lo[i]) / mid[i] * 100 if mid[i] else None
    return {"mid": mid, "upper": up, "lower": lo, "bandwidthPct": bw}


def kd(bars, n=9, k_n=3, d_n=3):
    """台灣常用 KD：RSV＝(收-近n日最低)/(近n日最高-最低)；K＝前K×(1-1/3)+RSV/3；D 同理；初值 50。"""
    m = len(bars)
    K, D = [None] * m, [None] * m
    pk = pd = 50.0
    for i in range(n - 1, m):
        w = bars[i - n + 1:i + 1]
        hh, ll = max(b["high"] for b in w), min(b["low"] for b in w)
        rsv = 50.0 if hh == ll else (bars[i]["close"] - ll) / (hh - ll) * 100
        pk = pk * (k_n - 1) / k_n + rsv / k_n
        pd = pd * (d_n - 1) / d_n + pk / d_n
        K[i], D[i] = pk, pd
    return {"k": K, "d": D}


def rolling_vwap(bars, n):
    """滾動 VWAP＝近 n 日成交金額 ÷ 近 n 日成交股數。缺成交金額的日子會讓該窗口回 None。"""
    m = len(bars)
    out = [None] * m
    for i in range(n - 1, m):
        w = bars[i - n + 1:i + 1]
        if any(not _ok(b.get("turnover")) or not b.get("volume") for b in w):
            continue
        out[i] = sum(b["turnover"] for b in w) / sum(b["volume"] for b in w)
    return out


def anchored_vwap(bars, from_date):
    s_t = s_v = 0.0
    out = [None] * len(bars)
    for i, b in enumerate(bars):
        if b["date"] < from_date:
            continue
        if not _ok(b.get("turnover")) or not b.get("volume"):
            return [None] * len(bars)
        s_t += b["turnover"]
        s_v += b["volume"]
        out[i] = s_t / s_v
    return out


def _last(x):
    return x[-1] if x else None


def compute_all(bars, periods=None):
    """回傳 {series, latest, insufficient, meta}。latest 是最後一根的數值快照，資料不足的指標為 None。"""
    p = dict(DEFAULT_PERIODS, **(periods or {}))
    c = [b["close"] for b in bars]
    vol = [b["volume"] for b in bars]
    s = {}
    for n in p["sma"]:
        s["sma%d" % n] = sma(c, n)
    s["rsi%d" % p["rsi"]] = rsi(c, p["rsi"])
    s["macd"] = macd(c, *p["macd"])
    a = adx(bars, p["adx"])
    s["adx"] = a["adx"]
    s["plusDI"], s["minusDI"] = a["plus_di"], a["minus_di"]
    s["atr14"] = atr(bars, 14)
    s["bb"] = bollinger(c, *p["bb"])
    s["kd"] = kd(bars, *p["kd"])
    for n in p["vwap"]:
        s["vwap%d" % n] = rolling_vwap(bars, n)
    s["volSma20"] = sma(vol, 20)
    latest, insufficient = {"date": bars[-1]["date"] if bars else None, "close": _last(c)}, []

    def put(name, series):
        v = _last(series) if series else None
        latest[name] = v
        if v is None:
            insufficient.append(name)
    for k, v in s.items():
        if isinstance(v, dict):
            for kk, vv in v.items():
                put("%s.%s" % (k, kk), vv)
        else:
            put(k, v)
    return {"series": s, "latest": latest, "insufficient": insufficient,
            "meta": {"bars": len(bars), "periods": {k: v for k, v in p.items()},
                     "notes": ["EMA 以前 n 根 SMA 為種子；RSI/ATR/ADX 為 Wilder 平滑；布林為母體標準差",
                               "VWAP 為日 K 滾動近似（成交金額/成交股數），不是盤中 VWAP",
                               "價格為未還原價，除權息日附近均線會有缺口"]}}
