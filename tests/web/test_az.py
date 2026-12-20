"""一鍵分析分頁的端到端測試（Playwright＋本機 Chrome）。沒有 playwright／Chrome 時整組略過。"""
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
class AzUi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api, cls.page, cls.stop = fake_backend.start(ai=True)
        cls.pw = sync_playwright().start()
        cls.br = cls.pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])

    @classmethod
    def tearDownClass(cls):
        cls.br.close()
        cls.pw.stop()
        cls.stop()

    def new(self, api=None):
        ctx = self.br.new_context(viewport={"width": 1400, "height": 1000}, accept_downloads=True)
        ctx.add_init_script("window.__rtOverride=%r" % (api or self.api))
        pg = ctx.new_page()
        self.errors = []
        pg.on("pageerror", lambda e: self.errors.append(str(e)))
        pg.goto(self.page + "/dev/index.html")
        pg.click('.tab[data-tab="az"]')
        return pg

    def analyse(self, pg, q="2330"):
        pg.fill("#azQ", q)
        pg.click("#azGo")
        pg.wait_for_selector("#azOut", state="visible", timeout=30000)

    def test_one_click_dashboard(self):
        pg = self.new()
        self.analyse(pg)
        self.assertIn("2330", pg.inner_text("#azTitle"))
        self.assertIn("已連線", pg.inner_text("#azBackend"))
        tiles = pg.inner_text("#azTiles")
        for t in ("最新收盤", "RSI14", "ADX14", "本益比", "ROE"):
            self.assertIn(t, tiles)
        self.assertIn("資料 2026-01-20 ～ 2026-12-18", pg.inner_text("#azMeta"))
        for sec in ("多方情境", "空方情境"):
            self.assertIn(sec, pg.inner_text("#azScen"))
        self.assertIn("失效", pg.inner_text("#azScen"))
        self.assertIn("資料集", pg.inner_text("#azSrc"))
        self.assertIn("日 K", pg.inner_text("#azSrc"))
        self.assertIn("不構成投資建議", pg.inner_text("#azDisc"))
        self.assertGreater(pg.locator("#azRisks .az-risk").count(), 2)
        self.assertEqual(self.errors, [])

    def test_chart_toggles_zoom_crosshair(self):
        pg = self.new()
        self.analyse(pg)
        s0 = pg.evaluate("AZ.state.n")
        self.assertEqual(s0, 120)
        h0 = pg.evaluate("document.getElementById('azCv').height")
        pg.check('input[data-t="kd"]')
        pg.check('input[data-t="adx"]')
        self.assertGreater(pg.evaluate("document.getElementById('azCv').height"), h0)
        pg.uncheck('input[data-t="kd"]')
        pg.uncheck('input[data-t="adx"]')
        self.assertEqual(pg.evaluate("document.getElementById('azCv').height"), h0)
        pg.click('button[data-r="60"]')
        self.assertEqual(pg.evaluate("AZ.state.n"), 60)
        pg.wait_for_timeout(1500)  # 同步到 01 會觸發舊版即時報價方塊，等版面穩定再量座標
        cv = pg.locator("#azCv")
        cv.hover(position={"x": 400, "y": 100})  # 會自動捲到可見處，再用捲動後的座標量
        box = cv.bounding_box()
        pg.mouse.move(box["x"] + 400, box["y"] + 100)
        pg.mouse.wheel(0, 300)
        pg.wait_for_timeout(200)
        self.assertGreater(pg.evaluate("AZ.state.n"), 60)
        n = pg.evaluate("AZ.state.n")
        pg.mouse.wheel(0, -300)
        pg.wait_for_timeout(200)
        self.assertLess(pg.evaluate("AZ.state.n"), n)
        # 平移
        e0 = pg.evaluate("AZ.state.end")
        pg.mouse.move(box["x"] + 500, box["y"] + 100)
        pg.mouse.down()
        pg.mouse.move(box["x"] + 700, box["y"] + 100, steps=5)
        pg.mouse.up()
        self.assertLess(pg.evaluate("AZ.state.end"), e0)
        # 十字線
        pg.mouse.move(box["x"] + 400, box["y"] + 120)
        pg.wait_for_timeout(150)
        self.assertIsNotNone(pg.evaluate("AZ.state.hover"))
        pg.screenshot(path="/tmp/az_chart.png", full_page=False)
        self.assertEqual(self.errors, [])

    def test_export_markdown_html_json(self):
        pg = self.new()
        self.analyse(pg)
        with pg.expect_download() as d:
            pg.click("#azMd")
        name = d.value.suggested_filename
        txt = open(d.value.path(), encoding="utf-8").read()
        self.assertTrue(name.endswith(".md") and "2330" in name)
        for h in ("## 資料來源", "## 關鍵價位", "## 多空情境", "## 風險", "資料期間"):
            self.assertIn(h, txt)
        with pg.expect_download() as d:
            pg.click("#azHtml")
        html = open(d.value.path(), encoding="utf-8").read()
        self.assertIn("data:image/png;base64", html)
        self.assertIn("多空情境", html)
        self.assertIn("資料來源與品質", html)
        with pg.expect_download() as d:
            pg.click("#azJson")
        import json
        j = json.load(open(d.value.path(), encoding="utf-8"))
        self.assertIn("sources", j)
        self.assertNotIn("chart", j)

    def test_ai_narrative_is_audited(self):
        pg = self.new()
        self.analyse(pg)
        pg.evaluate("document.documentElement.classList.add('owner')")
        pg.fill("#azKey", "k" * 24)
        pg.click("#azAi")
        pg.wait_for_selector("#azAiOut .az-aud", timeout=30000)
        out = pg.inner_text("#azAiOut")
        self.assertIn("98765.43", out)  # 假 AI 編造的數字必須被抓出來
        self.assertIn("請勿採信", out)
        self.assertTrue(pg.locator("#azAiOut .az-chip.bad").count() == 1)
        self.assertEqual(pg.evaluate("localStorage.getItem('az_key')"), None)

    def test_sync_fills_01_parameters(self):
        import json
        pg = self.new()
        pg.evaluate("localStorage.removeItem('az_sync')")
        pg.fill("#ticker", "9999")
        self.analyse(pg, "2330")
        pg.wait_for_selector("#azSyncNote", state="visible")
        self.assertIn("已同步到 01", pg.inner_text("#azSyncNote"))
        self.assertEqual(pg.input_value("#ticker"), "2330")
        self.assertEqual(pg.input_value("#company"), "台積電")
        self.assertEqual(pg.input_value("#market"), "TWSE")
        self.assertIn(pg.input_value("#fibmode"), ("rise", "fall"))
        fin = json.loads(pg.input_value("#fin"))
        self.assertEqual(fin["symbol"], "2330")
        self.assertEqual(fin["unit"], "億元")
        self.assertTrue(fin["years"])
        for k in ("year", "revenue", "grossMargin", "roe", "debtRatio", "eps"):
            self.assertIn(k, fin["years"][0])
        self.assertIsNone(fin["peerPE"])  # 沒有的資料不推定
        self.assertGreater(fin["pe"], 0)
        wave = [float(x) for x in pg.input_value("#wave").split(",")]
        piv = pg.evaluate("AZ.state.D.structure.pivots.slice(-8).map(p=>+p.price.toFixed(2))")
        self.assertEqual(wave, piv)
        self.assertEqual(self.errors, [])

    def test_sync_keeps_own_notes_only_for_same_symbol(self):
        import json
        pg = self.new()
        self.analyse(pg, "2330")
        d = json.loads(pg.input_value("#fin"))
        d.update(products="我的產品筆記", moat="我的護城河", risks="我的風險")
        pg.evaluate("v=>{const e=document.getElementById('fin');e.value=v}", json.dumps(d, ensure_ascii=False))
        pg.click("#azGo")
        pg.wait_for_function("document.getElementById('azSyncNote').textContent.length>0")
        pg.wait_for_timeout(500)
        again = json.loads(pg.input_value("#fin"))
        self.assertEqual(again["products"], "我的產品筆記")
        self.assertEqual(again["moat"], "我的護城河")
        # 換成另一檔：不可沿用上一檔的文字
        pg.evaluate("v=>{const e=document.getElementById('fin');const o=JSON.parse(e.value);o.symbol='1101';e.value=JSON.stringify(o)}")
        pg.click("#azGo")
        pg.wait_for_timeout(1500)
        self.assertNotIn("products", json.loads(pg.input_value("#fin")))

    def test_sync_off_leaves_01_untouched_and_remembers_choice(self):
        pg = self.new()
        pg.fill("#ticker", "9999")
        pg.fill("#company", "原本的公司")
        pg.uncheck("#azSync")
        self.analyse(pg, "2330")
        self.assertEqual(pg.input_value("#ticker"), "9999")
        self.assertEqual(pg.input_value("#company"), "原本的公司")
        self.assertEqual(pg.input_value("#fin"), "")
        self.assertFalse(pg.is_visible("#azSyncNote"))
        self.assertEqual(pg.evaluate("localStorage.getItem('az_sync')"), "0")
        pg.reload()
        pg.click('.tab[data-tab="az"]')
        self.assertFalse(pg.is_checked("#azSync"))

    def test_changing_01_ticker_updates_analysis_box(self):
        pg = self.new()
        pg.evaluate("document.getElementById('azQ').value=''")
        pg.fill("#ticker", "6488")
        pg.dispatch_event("#ticker", "change")
        self.assertEqual(pg.input_value("#azQ"), "6488")

    def test_unknown_symbol_shows_error_not_fake_data(self):
        pg = self.new()
        pg.fill("#azQ", "不存在的公司XYZ")
        pg.click("#azGo")
        pg.wait_for_selector("#azMsg .az-err", timeout=30000)
        self.assertIn("假資料", pg.inner_text("#azMsg"))
        self.assertFalse(pg.is_visible("#azOut"))

    def test_backend_down_message_and_legacy_fallback(self):
        pg = self.new(api="http://127.0.0.1:9")
        pg.fill("#azQ", "2330")
        pg.click("#azGo")
        pg.wait_for_selector("#azMsg .az-err", timeout=30000)
        txt = pg.inner_text("#azMsg")
        self.assertIn("run_api.bat", txt)
        self.assertIn("不會用假資料", txt)
        self.assertIn("未連線", pg.inner_text("#azBackend"))
        pg.click("#azLegacy")
        self.assertTrue(pg.evaluate("document.getElementById('view-analysis').classList.contains('active')"))

    def test_legacy_demo_report_still_works(self):
        pg = self.new()
        pg.click('.tab[data-tab="analysis"]')
        pg.click("#demoBtn")
        pg.wait_for_function("document.getElementById('priceValue').textContent.trim()!=='—'", timeout=15000)
        pg.click("#previewBtn")
        pg.wait_for_function("document.getElementById('reportPre').textContent.length>200", timeout=15000)
        self.assertNotIn("—", pg.inner_text("#priceValue"))
        self.assertEqual(self.errors, [])

    def test_other_tabs_still_work(self):
        pg = self.new()
        for t in ("analysis", "pf", "pick", "news", "az"):
            if t == "az":
                pg.click("#nwBack")  # 新聞頁是全螢幕模式，先返回
            pg.click('.tab[data-tab="%s"]' % t) if t != "az" else pg.click('.tab[data-tab="az"]')
            self.assertTrue(pg.evaluate("document.getElementById('view-%s').classList.contains('active')" % t), t)
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
