"""V2 六個分頁的端到端測試（Playwright＋本機 Chrome；沒有時整組略過）。"""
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
from v2_seed import seeded  # noqa: E402

from stockcore.v2 import db as V2DB  # noqa: E402

TABS = {"v2radar": "全市場選股雷達", "v2picks": "今日 3 主攻", "v2monitor": "盤中監控中心", "v2bt": "策略回測績效", "v2notify": "Telegram 通知紀錄", "v2health": "資料更新與系統健康"}


@unittest.skipUnless(HAVE, "需要 playwright 與 /usr/bin/google-chrome")
class V2Ui(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api, cls.page, cls.stop = fake_backend.start(v2_db=seeded())
        cls.pw = sync_playwright().start()
        cls.br = cls.pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])

    @classmethod
    def tearDownClass(cls):
        cls.br.close()
        cls.pw.stop()
        cls.stop()

    def new(self, api=None, page=None):
        ctx = self.br.new_context(viewport={"width": 1400, "height": 1000})
        ctx.add_init_script("window.__rtOverride=%r" % (api or self.api))
        pg = ctx.new_page()
        self.errors = []
        pg.on("pageerror", lambda e: self.errors.append(str(e)))
        pg.goto((page or self.page) + "/dev/index.html")
        return pg

    def open(self, pg, name):
        pg.click('.tab[data-tab="%s"]' % name)
        pg.wait_for_function("document.getElementById('%sBody').innerText.indexOf('載入中') < 0" % name, timeout=15000)
        return pg.inner_text("#%sBody" % name)

    def test_six_tabs_exist_and_old_tabs_untouched(self):
        pg = self.new()
        for n, title in TABS.items():
            self.assertEqual(pg.locator('.tab[data-tab="%s"]' % n).count(), 1, n)
            self.assertIn(title, pg.inner_text("#view-%s h3" % n))
        for n in ("analysis", "az", "news", "pf", "pick"):
            self.assertEqual(pg.locator('.tab[data-tab="%s"]' % n).count(), 1, n)

    def test_radar_shows_scores_and_abstain_without_inventing(self):
        pg = self.new()
        t = self.open(pg, "v2radar")
        self.assertIn("2330", t)
        self.assertIn("2303", t)
        self.assertIn("資料不足", t)
        self.assertIn("追蹤名單 universe", t)
        self.assertIn("V2 初始值", t)
        self.assertEqual(self.errors, [])

    def test_picks(self):
        t = self.open(self.new(), "v2picks")
        self.assertIn("主攻", t)
        self.assertIn("2330", t)
        self.assertIn("沒有符合者（不湊數）", t)

    def test_monitor_center_shows_conditions_and_risk(self):
        t = self.open(self.new(), "v2monitor")
        self.assertIn("已觸發", t)
        self.assertIn("不可計算", t)
        self.assertIn("同時段歷史快照只有 0 日", t)
        self.assertIn("資料不足", t)
        self.assertIn("下單永遠停用".replace("下單永遠停用", "永遠停用"), t)
        self.assertIn("風報比 1.89", t)

    def test_backtest_list_and_detail(self):
        pg = self.new()
        t = self.open(pg, "v2bt")
        self.assertIn("盤中規則未回測", t)
        pg.click("#v2btBody tr.click")
        pg.wait_for_selector("#v2btDetail .subhead", timeout=10000)
        d = pg.inner_text("#v2btDetail")
        for k in ("樣本內", "樣本外", "分年", "分趨勢", "存活者偏誤", "樣本不足", "資料雜湊"):
            self.assertIn(k, d)

    def test_notifications_dry_run(self):
        t = self.open(self.new(), "v2notify")
        self.assertIn("Dry Run", t)
        self.assertIn("未送出", t)
        self.assertIn("TELEGRAM_BOT_TOKEN", t)

    def test_health(self):
        t = self.open(self.new(), "v2health")
        self.assertIn("update_prices", t)
        self.assertIn("全部更新失敗：測試", t)
        self.assertIn("量比不可計算", t)                                  # 快照累積日數不足

    def test_no_order_or_send_buttons_in_v2_views(self):
        pg = self.new()
        for n in TABS:
            self.open(pg, n)
        labels = pg.eval_on_selector_all(".v2v button", "els => els.map(e => e.textContent.trim())")
        self.assertTrue(set(labels) <= {"重新載入"}, labels)
        self.assertEqual(pg.locator(".v2v input[type=password]").count(), 0)

    def test_backend_down_shows_message_not_fake_data(self):
        pg = self.new(api="http://127.0.0.1:9")
        t = self.open(pg, "v2radar")
        self.assertIn("無法連到後端", t)
        self.assertNotIn("2330", t)

    def test_uninitialized_db_explains_migrate(self):
        db = V2DB.connect(":memory:")                                     # 沒遷移
        api, page, stop = fake_backend.start(v2_db=db)
        try:
            t = self.open(self.new(api=api, page=page), "v2health")
            self.assertIn("migrate", t)
        finally:
            stop()


if __name__ == "__main__":
    unittest.main()
