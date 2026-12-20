import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers  # noqa: F401,E402

from stockcore.elliott import elliott_candidates  # noqa: E402
from stockcore.fibonacci import fibonacci  # noqa: E402
from stockcore.structure import analyze_structure, detect_patterns, support_resistance, zigzag  # noqa: E402


def from_path(points, per_leg=8, vol=1_000_000.0):
    """依轉折價位序列造 K 線（線性插值）：用來驗證演算法，不是市場資料。"""
    closes = [points[0]]
    for a, b in zip(points, points[1:]):
        for k in range(1, per_leg + 1):
            closes.append(a + (b - a) * k / per_leg)
    bars, d = [], dt.date(2026, 1, 5)
    for c in closes:
        while d.weekday() >= 5:
            d += dt.timedelta(days=1)
        bars.append({"date": d.isoformat(), "open": c, "high": c * 1.001, "low": c * 0.999, "close": c, "volume": vol,
                     "turnover": vol * c})
        d += dt.timedelta(days=1)
    return bars


def pv(*pairs):
    out = []
    for i, (t, p) in enumerate(pairs):
        out.append({"i": i * 10, "date": "2026-01-%02d" % (i + 1), "price": p, "type": t, "confirmed": True})
    return out


class Zigzag(unittest.TestCase):
    def test_finds_alternating_pivots(self):
        bars = from_path([100, 120, 105, 130, 110])
        z = zigzag(bars, 0.05)
        self.assertEqual([p["type"] for p in z], ["L", "H", "L", "H", "L"])
        self.assertAlmostEqual(z[1]["price"], 120 * 1.001, places=3)
        self.assertFalse(z[-1]["confirmed"])
        for a, b in zip(z, z[1:]):
            self.assertNotEqual(a["type"], b["type"])

    def test_small_moves_ignored(self):
        z = zigzag(from_path([100, 102, 99, 103, 100]), 0.05)
        self.assertLessEqual(len(z), 2)

    def test_too_short(self):
        self.assertEqual(zigzag(from_path([100, 110])[:2], 0.05), [])


class Patterns(unittest.TestCase):
    def test_double_bottom_forming_then_confirmed(self):
        bars = from_path([120, 100, 118, 101, 112], per_leg=10)
        z = zigzag(bars, 0.05)
        names = [p["name"] for p in detect_patterns(bars, z)]
        self.assertIn("雙重底（W 底）", names)
        w = [p for p in detect_patterns(bars, z) if p["name"].startswith("雙重底")][0]
        self.assertEqual(w["status"], "forming")
        bars2 = from_path([120, 100, 118, 101, 125], per_leg=10)
        w2 = [p for p in detect_patterns(bars2, zigzag(bars2, 0.05)) if p["name"].startswith("雙重底")][0]
        self.assertEqual(w2["status"], "confirmed")
        self.assertGreater(w2["keyLevels"]["measuredTarget"], w2["keyLevels"]["neckline"])

    def test_double_top(self):
        bars = from_path([100, 130, 112, 129, 115], per_leg=10)
        names = [p["name"] for p in detect_patterns(bars, zigzag(bars, 0.05))]
        self.assertIn("雙重頂（M 頭）", names)

    def test_triangle_symmetrical(self):
        bars = from_path([100, 130, 105, 125, 110, 120, 113], per_leg=8)
        res = [p["name"] for p in detect_patterns(bars, zigzag(bars, 0.04))]
        self.assertTrue(any("三角" in n for n in res), res)

    def test_no_pattern_on_flat(self):
        bars = from_path([100, 100.5, 100.2, 100.4, 100.1, 100.3], per_leg=10)
        self.assertEqual([p for p in detect_patterns(bars, zigzag(bars, 0.05)) if "雙重" in p["name"]], [])

    def test_breakout_needs_volume(self):
        bars = from_path([100, 101, 100, 101, 100, 101], per_leg=8)
        bars[-1].update(close=104, high=104.1)
        r = [p for p in detect_patterns(bars, []) if "突破" in p["name"]][0]
        self.assertEqual(r["status"], "weak_volume")
        bars[-1]["volume"] = 3_000_000.0
        r = [p for p in detect_patterns(bars, []) if "突破" in p["name"]][0]
        self.assertEqual(r["status"], "confirmed")

    def test_support_resistance_clusters(self):
        piv = pv(("L", 100), ("H", 120), ("L", 101), ("H", 121), ("L", 110))
        r = support_resistance(piv, 112)
        self.assertEqual(max(l["touches"] for l in r["support"]), 2)
        self.assertEqual(max(l["touches"] for l in r["resistance"]), 2)


class Fib(unittest.TestCase):
    def test_up_leg_levels(self):
        piv = pv(("L", 100), ("H", 200), ("L", 150))
        f = fibonacci(piv, 150)
        self.assertEqual(f["direction"], "up_leg")
        lv = {x["ratio"]: x["price"] for x in f["retracement"]}
        self.assertEqual(lv[0.5], 150.0)
        self.assertEqual(lv[0.618], 138.2)
        ex = {x["ratio"]: x["price"] for x in f["extension"]}
        self.assertEqual(ex[1.618], 261.8)
        self.assertEqual(f["currentRetracementPct"], 50.0)

    def test_down_leg(self):
        f = fibonacci(pv(("H", 200), ("L", 100), ("H", 130)), 130)
        self.assertEqual(f["direction"], "down_leg")
        self.assertEqual({x["ratio"]: x["price"] for x in f["retracement"]}[0.382], 138.2)

    def test_small_leg_returns_none(self):
        self.assertIsNone(fibonacci(pv(("L", 100), ("H", 104), ("L", 101)), 102))


class Elliott(unittest.TestCase):
    BULL6 = [("L", 100), ("H", 130), ("L", 115), ("H", 175), ("L", 150), ("H", 190)]

    def test_valid_bull_impulse(self):
        r = elliott_candidates(pv(*self.BULL6))
        c = [x for x in r["candidates"] if x["type"] == "impulse" and x["complete"]][0]
        self.assertEqual(c["direction"], "bull")
        self.assertEqual(c["invalidation"]["price"], 100)
        self.assertGreaterEqual(c["confidence"], 0.6)
        self.assertIn("艾略特計數具主觀性", r["disclaimer"])

    def test_wave4_overlap_rejected(self):
        bad = [("L", 100), ("H", 130), ("L", 115), ("H", 175), ("L", 125), ("H", 190)]  # 浪 4 低點 125 < 浪 1 高點 130
        r = elliott_candidates(pv(*bad))
        self.assertEqual([c for c in r["candidates"] if c["type"] == "impulse"], [])

    def test_wave2_below_start_rejected(self):
        bad = [("L", 100), ("H", 130), ("L", 95), ("H", 175), ("L", 150), ("H", 190)]
        self.assertEqual([c for c in elliott_candidates(pv(*bad))["candidates"] if c["type"] == "impulse"], [])

    def test_wave3_shortest_rejected(self):
        bad = [("L", 100), ("H", 150), ("L", 135), ("H", 160), ("L", 152), ("H", 230)]  # w1=50 w3=25 w5=78
        self.assertEqual([c for c in elliott_candidates(pv(*bad))["candidates"] if c["type"] == "impulse"], [])

    def test_in_progress_wave5_has_targets(self):
        r = elliott_candidates(pv(*self.BULL6[:5]))
        c = [x for x in r["candidates"] if x["type"] == "impulse"][0]
        self.assertFalse(c["complete"])
        self.assertEqual(c["invalidation"]["price"], 130)
        self.assertEqual(c["wave5Targets"][0]["price"], 150 + 30)

    def test_bear_impulse_mirrors(self):
        mirror = [("H" if t == "L" else "L", 300 - p) for t, p in self.BULL6]
        c = [x for x in elliott_candidates(pv(*mirror))["candidates"] if x["type"] == "impulse"][0]
        self.assertEqual(c["direction"], "bear")
        self.assertEqual(c["invalidation"]["price"], 200)

    def test_abc(self):
        r = elliott_candidates(pv(("H", 200), ("L", 150), ("H", 175), ("L", 130)))
        self.assertTrue(any(c["type"] == "abc_correction" and c["direction"] == "down_correction" for c in r["candidates"]))
        r2 = elliott_candidates(pv(("H", 200), ("L", 150), ("H", 205), ("L", 130)))  # B 超過起點
        self.assertFalse(any(c["type"] == "abc_correction" for c in r2["candidates"]))

    def test_random_noise_yields_no_certain_claims(self):
        r = elliott_candidates(pv(("L", 100), ("H", 101), ("L", 100.5)))
        self.assertEqual(r["candidates"], [])


class Integration(unittest.TestCase):
    def test_analyze_on_synthetic_path(self):
        bars = from_path([100, 130, 115, 175, 150, 190, 170], per_leg=12)
        s = analyze_structure(bars, 0.05)
        self.assertGreaterEqual(len(s["pivots"]), 5)
        el = elliott_candidates(s["pivots"])
        self.assertTrue(any(c["type"] == "impulse" for c in el["candidates"]))


if __name__ == "__main__":
    unittest.main()
