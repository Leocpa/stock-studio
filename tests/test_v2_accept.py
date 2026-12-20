"""驗收測試：指標正確性、無下單／無外部請求、舊功能不被改動。"""
import datetime as dt
import statistics
import sys
import os
import unittest
import urllib.request

from v2_data import from_closes, squeeze_breakout

from stockcore import indicators as IND
from stockcore.v2 import patterns as PT
from stockcore.v2.params import load_params

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_v2_monitor as TM  # noqa: E402

P = load_params("/nonexistent/none.json")


class Indicators(unittest.TestCase):
    def test_sma_set_present_and_sma5_is_simple_average(self):
        closes = [100 + (i * 7 % 11) for i in range(80)]
        s = PT.prepare(from_closes(closes))
        for n in (5, 10, 20, 60):
            self.assertIn("sma%d" % n, s, n)
        self.assertAlmostEqual(s["sma5"][-1], statistics.mean(closes[-5:]), places=6)
        self.assertAlmostEqual(s["sma10"][-1], statistics.mean(closes[-10:]), places=6)
        alpha, ema = 2 / 6, closes[0]
        for c in closes[1:]:
            ema = alpha * c + (1 - alpha) * ema
        self.assertNotAlmostEqual(s["sma5"][-1], ema, places=3)             # SMA5 沒有被 EMA5 取代

    def test_bollinger_matches_hand_calculation(self):
        closes = [100 + (i * 3 % 7) for i in range(60)]
        s = PT.prepare(from_closes(closes))
        w = closes[-20:]
        mid, sd = statistics.mean(w), statistics.pstdev(w)
        self.assertAlmostEqual(s["bb"]["mid"][-1], mid, places=6)
        self.assertAlmostEqual(s["bb"]["upper"][-1], mid + 2 * sd, places=4)
        self.assertAlmostEqual(s["bb"]["bandwidthPct"][-1], 4 * sd / mid * 100, places=3)

    def test_default_periods_untouched_by_v2(self):
        self.assertTrue({5, 10, 20, 60}.issubset(set(IND.DEFAULT_PERIODS["sma"])))
        self.assertEqual((IND.DEFAULT_PERIODS["rsi"], IND.DEFAULT_PERIODS["macd"], IND.DEFAULT_PERIODS["adx"]), (14, (12, 26, 9), 14))


class NoOrdersNoStrayNetwork(unittest.TestCase):
    def test_full_replay_day_with_live_telegram_makes_only_injected_transport_calls(self):
        calls = []
        orig = urllib.request.urlopen
        urllib.request.urlopen = lambda *a, **k: (_ for _ in ()).throw(AssertionError("不應有任何對外請求：%r" % (a[:1],)))
        try:
            env = {"TELEGRAM_MODE": "live", "TELEGRAM_BOT_TOKEN": "TOK", "TELEGRAM_CHAT_ID": "1"}
            r = TM.Rig(env=env, transport=lambda t, c, x: (calls.append(x) or True, None))
            t = TM.T("09:00")
            while t <= TM.T("13:25"):
                hm = t.strftime("%H:%M")
                r.quotes["2330"] = TM.quote(hm=hm, price=TM.LEVEL_PX if hm >= "09:20" else TM.PREV_CLOSE * 1.001)
                r.mon.tick(t)
                t += dt.timedelta(minutes=10)
        finally:
            urllib.request.urlopen = orig
        self.assertEqual(len(calls), 1)                                      # 整天只有一則觸發通知
        self.assertIn("非下單指令", calls[0])
        self.assertFalse(P["execution"]["orders_enabled"])

    def test_params_cannot_enable_orders_via_env(self):
        os.environ["V2_PARAMS"] = '{"execution":{"orders_enabled":true}}'
        try:
            self.assertFalse(load_params()["execution"]["orders_enabled"])
        finally:
            os.environ.pop("V2_PARAMS", None)


class OldFeaturesUnchanged(unittest.TestCase):
    def test_v1_modules_do_not_import_v2(self):
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "stockcore")
        for fn in os.listdir(root):
            if fn.endswith(".py") and fn not in ("api.py",):
                with open(os.path.join(root, fn), encoding="utf-8") as f:
                    self.assertNotIn("from .v2", f.read(), fn)             # V1 核心不依賴 V2（api.py 只在 /api/v2 路由內延遲匯入）

    def test_squeeze_fixture_unaffected(self):
        self.assertEqual(len(squeeze_breakout()), 121)


if __name__ == "__main__":
    unittest.main()
