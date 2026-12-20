"""V2 測試用的人工價格序列（可手算驗證的形狀），不是任何真實股票的資料。"""
import datetime as dt
import math


def dates(n, start="2026-01-05"):
    out, d = [], dt.date.fromisoformat(start)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


def bar(date, c, v=1_000_000.0, pos=0.5, rng=0.02, o=None):
    """c 收盤；pos 收盤在日內區間的位置（0=最低,1=最高）；rng 日內區間占收盤比。"""
    lo = c * (1 - pos * rng)
    hi = c * (1 + (1 - pos) * rng)
    op = c if o is None else o
    hi, lo = max(hi, op, c), min(lo, op, c)
    return {"date": date, "open": op, "high": hi, "low": lo, "close": c, "volume": v, "turnover": c * v, "trades": 1000.0, "source": "TEST"}


def from_closes(closes, vols=None, pos=None, rng=0.012, start="2026-01-05"):
    ds = dates(len(closes), start)
    out, prev = [], closes[0]
    for i, c in enumerate(closes):
        out.append(bar(ds[i], c, (vols[i] if vols else 1_000_000.0), (pos[i] if pos else 0.5), rng, o=prev))
        prev = c
    return out


def squeeze_breakout(volume_today=2_500_000.0, gap=False, tail=()):
    """A 策略：80 根大幅震盪（歷史帶寬高）→ 40 根緩升窄幅（擠壓）→ 突破今日。"""
    wild = [100 + 6 * math.sin(i / 3.0) for i in range(80)]
    tight = [100 + 0.02 * i + 0.4 * math.sin(i * 1.3) for i in range(40)]
    box_hi = max(tight[-20:]) * 1.006      # 日 K 高點＝收盤×(1+rng/2)；箱型上緣就是它
    last = box_hi * 1.002
    closes = wild + tight + [last]
    vols = [1_000_000.0] * 120 + [volume_today]
    pos = [0.5] * 120 + [0.9]
    if tail:                                   # 突破日之後的走勢（回測用）：tail＝收盤價清單
        closes, vols, pos = closes + list(tail), vols + [1_200_000.0] * len(tail), pos + [0.7] * len(tail)
    b = from_closes(closes, vols, pos)
    if gap:
        b[120]["open"] = b[119]["close"] * 1.08
        b[120]["high"] = max(b[120]["high"], b[120]["open"])
    return b


def oversold_rebound():
    """B 策略：100 → 約 70 的急跌（量先大後縮），底部築底 4 根，再反彈並以放量紅 K 站上 SMA5。"""
    closes, vols = [], []
    for i in range(30):                                  # 盤整打底前
        closes.append(100 + 0.3 * math.sin(i))
        vols.append(1_000_000.0)
    for i in range(1, 31):                               # 急跌 30 根，約 -30%
        closes.append(100 - i)
        vols.append(1_800_000.0 if i < 22 else 700_000.0)
    low = closes[-1]
    closes += [low + 0.3, low + 0.1, low + 0.4, low + 0.2, low + 1.5, low + 3.0, low + 5.0]   # 築底與反彈
    vols += [600_000.0] * 5 + [900_000.0, 2_200_000.0]
    return from_closes(closes, vols, rng=0.015)


def ad_divergence(final_volume=2_000_000.0, final_pos=0.9, breakout=True):
    """C 策略：兩個價格低點，第二個價格更低但 A/D 較高；最後一根突破兩低點間高點。"""
    closes, vols, pos = [], [], []

    def leg(a, b, n, v, p):
        for i in range(1, n + 1):
            closes.append(a + (b - a) * i / n)
            vols.append(v)
            pos.append(p)
    for _ in range(25):                                   # 起始平盤
        closes.append(100.0)
        vols.append(1_000_000.0)
        pos.append(0.5)
    leg(100, 80, 12, 2_500_000.0, 0.05)                   # 第一波殺低：收在最低、量大 → A/D 大幅下降
    leg(80, 92, 8, 1_000_000.0, 0.7)
    leg(92, 79, 10, 700_000.0, 0.8)                       # 第二波破前低但收在高檔、量小 → A/D 相對較高
    leg(79, 84, 5, 900_000.0, 0.7)
    closes.append(93.5 if breakout else 85.0)
    vols.append(final_volume)
    pos.append(final_pos)
    return from_closes(closes, vols, pos, rng=0.03)
