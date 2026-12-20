"""持股監控：盤後／非即時報價不可標成「即時」；只有後端明確回 isRealtime=true 才標即時。"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from playwright.sync_api import sync_playwright
    HAVE = os.path.exists("/usr/bin/google-chrome")
except Exception:  # noqa
    HAVE = False

import fake_backend  # noqa: E402

HOLD = {"holdings": [{"id": "2330", "shares": 1000, "cost": 1500, "name": "台積電"}], "dca": [], "px": [], "set": {}, "log": []}


@unittest.skipUnless(HAVE, "需要 playwright 與 /usr/bin/google-chrome")
class PfQuote(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api, cls.page, cls.stop = fake_backend.start()
        cls.pw = sync_playwright().start()
        cls.br = cls.pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])

    @classmethod
    def tearDownClass(cls):
        cls.br.close()
        cls.pw.stop()
        cls.stop()

    def status(self, payload):
        ctx = self.br.new_context(viewport={"width": 1400, "height": 1000})
        ctx.add_init_script("window.__rtOverride=%r;localStorage.setItem('pf_v1',%r)" % (self.api, json.dumps(HOLD)))
        pg = ctx.new_page()
        pg.route("**/stock?ids=*", lambda r: r.fulfill(status=200, content_type="application/json",
                                                       headers={"Access-Control-Allow-Origin": "*"}, body=json.dumps(payload)))
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(self.page + "/dev/index.html")
        pg.click('.tab[data-tab="pf"]')
        pg.wait_for_function("document.getElementById('pfStatus').textContent.includes('檔有價格')", timeout=20000)
        t = pg.inner_text("#pfStatus")
        tbl = pg.inner_text("#pfTable")
        self.assertEqual(errs, [])
        return t, tbl

    def test_after_hours_is_not_live(self):
        t, tbl = self.status({"ok": True, "data": [{"id": "2330", "name": "台積電", "price": 2125, "prev": 2090, "changePct": 1.67,
                                                    "volume": 1, "isRealtime": False, "session": "weekend", "label": "前一交易日收盤價（非即時）", "date": "2026-12-18"}]})
        self.assertNotIn("即時報價", t)
        self.assertIn("非即時", t)
        self.assertIn("收盤 2026-12-18", tbl)

    def test_realtime_flag_true_is_live(self):
        t, _ = self.status({"ok": True, "data": [{"id": "2330", "name": "台積電", "price": 2125, "prev": 2090, "changePct": 1.67,
                                                  "volume": 1, "isRealtime": True, "session": "open", "label": "即時", "date": "2026-12-21"}]})
        self.assertIn("即時報價", t)


if __name__ == "__main__":
    unittest.main()
