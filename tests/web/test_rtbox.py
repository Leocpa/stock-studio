"""主頁「即時報價」方塊：盤後（isRealtime=false）要顯示後端給的標籤，不可出現「即時」徽章。"""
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


@unittest.skipUnless(HAVE, "需要 playwright 與 /usr/bin/google-chrome")
class RtBox(unittest.TestCase):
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

    def box(self, live, source=None):
        ctx = self.br.new_context(viewport={"width": 1400, "height": 1000})
        ctx.add_init_script("window.__rtOverride=%r" % self.api)
        pg = ctx.new_page()
        q = {"id": "2330", "name": "台積電", "price": 2125, "prev": 2090, "change": 35, "changePct": 1.67, "open": 2100, "high": 2130, "low": 2090,
             "volume": 100, "date": "2026-12-18", "time": "13:30:00", "isRealtime": live, "session": "open" if live else "weekend",
             "label": "即時成交價" if live else "前一交易日收盤價（非即時）"}
        if source:
            q["source"] = source
        pg.route("**/stock?ids=*", lambda r: r.fulfill(status=200, content_type="application/json",
                                                       headers={"Access-Control-Allow-Origin": "*"}, body=json.dumps({"ok": True, "data": [q], "asOf": "x"})))
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(self.page + "/dev/index.html")
        pg.wait_for_selector("#liveBox", state="visible", timeout=20000)
        self.assertEqual(errs, [])
        return pg.inner_text("#liveBox"), pg.inner_html("#liveBox")

    def test_off_session_not_marked_live(self):
        txt, _ = self.box(False)
        self.assertIn("前一交易日收盤價（非即時）", txt)
        self.assertNotIn("● 即時", txt)

    def test_live_when_flag_true(self):
        txt, _ = self.box(True)
        self.assertIn("即時", txt)

    def test_source_label_shown(self):
        txt, _ = self.box(True, "FinMind")
        self.assertIn("資料來源：FinMind 即時快照", txt)
        txt2, _ = self.box(True)
        self.assertNotIn("資料來源", txt2)


if __name__ == "__main__":
    unittest.main()
