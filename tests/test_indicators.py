import math
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers  # noqa: F401,E402

from stockcore import indicators as ind  # noqa: E402

try:
    import numpy as np
    import pandas as pd
except ImportError:  # CI 的離線測試環境沒有 pandas 時略過對帳（本機與開發環境有）
    pd = None


def walk(n=400, seed=7, start=100.0):
    r, p, out = random.Random(seed), start, []
    import datetime as dt
    d = dt.date(2025, 1, 2)
    while len(out) < n:
        if d.weekday() < 5:
            o = p * (1 + r.uniform(-0.01, 0.01))
            c = o * (1 + r.uniform(-0.03, 0.03))
            h, l = max(o, c) * (1 + r.uniform(0, 0.015)), min(o, c) * (1 - r.uniform(0, 0.015))
            v = r.randint(1_000_000, 9_000_000)
            out.append({"date": d.isoformat(), "open": o, "high": h, "low": l, "close": c, "volume": float(v),
                        "turnover": float(v) * (h + l + c) / 3})
            p = c
        d += dt.timedelta(days=1)
    return out


def close_to(a, b, tol):
    return a is not None and b is not None and abs(a - b) <= tol


@unittest.skipIf(pd is None, "需要 pandas 做對帳")
class VsPandas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bars = walk()
        cls.df = pd.DataFrame(cls.bars)
        cls.c = [b["close"] for b in cls.bars]

    def test_sma_exact(self):
        for n in (5, 20, 60, 120):
            ref = self.df["close"].rolling(n).mean().tolist()
            mine = ind.sma(self.c, n)
            for a, b in zip(mine, ref):
                if math.isnan(b):
                    self.assertIsNone(a)
                else:
                    self.assertAlmostEqual(a, b, places=9)

    def test_ema_converges_to_ewm(self):
        for n in (12, 26):
            ref = self.df["close"].ewm(span=n, adjust=False).mean().tolist()
            mine = ind.ema(self.c, n)
            self.assertIsNone(mine[n - 2])
            self.assertAlmostEqual(mine[-1], ref[-1], places=6)

    def test_rsi_wilder(self):
        d = self.df["close"].diff()
        g, l = d.clip(lower=0), (-d).clip(lower=0)
        ag, al = g.ewm(alpha=1 / 14, adjust=False).mean(), l.ewm(alpha=1 / 14, adjust=False).mean()
        ref = (100 - 100 / (1 + ag / al)).tolist()
        mine = ind.rsi(self.c, 14)
        self.assertIsNone(mine[13])
        self.assertIsNotNone(mine[14])
        self.assertAlmostEqual(mine[-1], ref[-1], places=6)
        self.assertAlmostEqual(mine[-50], ref[-50], places=5)

    def test_macd(self):
        e12, e26 = self.df["close"].ewm(span=12, adjust=False).mean(), self.df["close"].ewm(span=26, adjust=False).mean()
        dif = e12 - e26
        sig = dif.ewm(span=9, adjust=False).mean()
        m = ind.macd(self.c)
        self.assertAlmostEqual(m["dif"][-1], dif.iloc[-1], places=6)
        self.assertAlmostEqual(m["signal"][-1], sig.iloc[-1], places=6)
        self.assertAlmostEqual(m["hist"][-1], (dif - sig).iloc[-1], places=6)
        self.assertIsNone(m["dif"][24])
        self.assertIsNotNone(m["dif"][25])
        self.assertIsNone(m["signal"][32])
        self.assertIsNotNone(m["signal"][33])

    def test_bollinger_population_std(self):
        b = ind.bollinger(self.c, 20, 2.0)
        mid = self.df["close"].rolling(20).mean()
        sd = self.df["close"].rolling(20).std(ddof=0)
        for i in (19, 100, 399):
            self.assertAlmostEqual(b["upper"][i], (mid + 2 * sd).iloc[i], places=9)
            self.assertAlmostEqual(b["lower"][i], (mid - 2 * sd).iloc[i], places=9)

    def test_adx_wilder(self):
        df, n = self.df, 14
        up, dn = df["high"].diff(), -df["low"].diff()
        pdm = up.where((up > dn) & (up > 0), 0.0)
        mdm = dn.where((dn > up) & (dn > 0), 0.0)
        pc = df["close"].shift()
        tr = pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)
        w = lambda x: x.iloc[1:].ewm(alpha=1 / n, adjust=False).mean()  # noqa: E731
        pdi, mdi = 100 * w(pdm) / w(tr), 100 * w(mdm) / w(tr)
        dx = 100 * (pdi - mdi).abs() / (pdi + mdi)
        adx = dx.ewm(alpha=1 / n, adjust=False).mean()
        r = ind.adx(self.bars, n)
        self.assertAlmostEqual(r["plus_di"][-1], pdi.iloc[-1], places=5)
        self.assertAlmostEqual(r["minus_di"][-1], mdi.iloc[-1], places=5)
        self.assertAlmostEqual(r["adx"][-1], adx.iloc[-1], places=4)

    def test_atr(self):
        df = self.df
        pc = df["close"].shift()
        tr = pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)
        ref = tr.iloc[1:].ewm(alpha=1 / 14, adjust=False).mean().iloc[-1]
        self.assertAlmostEqual(ind.atr(self.bars, 14)[-1], ref, places=5)

    def test_kd_matches_reference_loop(self):
        k = d = 50.0
        for i in range(8, len(self.bars)):
            w = self.df.iloc[i - 8:i + 1]
            rsv = (w["close"].iloc[-1] - w["low"].min()) / (w["high"].max() - w["low"].min()) * 100
            k, d = k * 2 / 3 + rsv / 3, d * 2 / 3 + (k * 2 / 3 + rsv / 3) / 3
        r = ind.kd(self.bars)
        self.assertAlmostEqual(r["k"][-1], k, places=9)
        self.assertAlmostEqual(r["d"][-1], d, places=9)

    def test_vwap_rolling(self):
        ref = (self.df["turnover"].rolling(20).sum() / self.df["volume"].rolling(20).sum()).iloc[-1]
        self.assertAlmostEqual(ind.rolling_vwap(self.bars, 20)[-1], ref, places=6)


class Basics(unittest.TestCase):
    def test_sma_hand(self):
        self.assertEqual(ind.sma([1, 2, 3, 4, 5], 3), [None, None, 2.0, 3.0, 4.0])

    def test_ema_hand_seeded_by_sma(self):
        r = ind.ema([1, 2, 3, 4, 5], 3)
        self.assertEqual(r[:2], [None, None])
        self.assertAlmostEqual(r[2], 2.0)
        self.assertAlmostEqual(r[3], 4 * 0.5 + 2.0 * 0.5)  # k=0.5
        self.assertAlmostEqual(r[4], 5 * 0.5 + 3.0 * 0.5)

    def test_rsi_extremes(self):
        up = [float(i) for i in range(1, 40)]
        self.assertEqual(ind.rsi(up)[-1], 100.0)
        self.assertEqual(ind.rsi([10.0] * 40)[-1], 50.0)
        self.assertAlmostEqual(ind.rsi([float(40 - i) for i in range(40)])[-1], 0.0)

    def test_insufficient_data_is_none_not_filled(self):
        r = ind.compute_all(walk(50))
        self.assertIn("sma60", r["insufficient"])
        self.assertIn("sma120", r["insufficient"])
        self.assertIsNone(r["latest"]["sma120"])
        self.assertIsNotNone(r["latest"]["sma20"])
        self.assertIsNone(ind.compute_all(walk(25))["latest"]["adx"])  # ADX 至少要約 2n 根
        r2 = ind.compute_all(walk(5))
        self.assertIsNone(r2["latest"]["rsi14"])

    def test_vwap_none_without_turnover(self):
        bars = walk(30)
        bars[10]["turnover"] = None
        self.assertIsNone(ind.rolling_vwap(bars, 20)[15])
        self.assertIsNotNone(ind.rolling_vwap(bars, 15)[-1])  # 窗口 15..29 不含缺值那天
        self.assertEqual(ind.anchored_vwap(bars, "2025-01-01"), [None] * 30)

    def test_anchored_vwap(self):
        bars = walk(10)
        a = ind.anchored_vwap(bars, bars[3]["date"])
        self.assertIsNone(a[2])
        exp = sum(b["turnover"] for b in bars[3:6]) / sum(b["volume"] for b in bars[3:6])
        self.assertAlmostEqual(a[5], exp)

    def test_compute_all_has_required_set(self):
        r = ind.compute_all(walk(300))
        for k in ("sma5", "sma20", "sma60", "sma120", "rsi14", "adx", "vwap20", "macd.dif", "macd.signal", "bb.upper"):
            self.assertIsNotNone(r["latest"][k], k)
        self.assertEqual(r["insufficient"], [])


if __name__ == "__main__":
    unittest.main()
