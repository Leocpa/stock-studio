import json
import os
import sys
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "web"))
import fake_backend  # noqa: E402
from v2_seed import seeded  # noqa: E402

from stockcore.v2 import db as V2DB  # noqa: E402
from stockcore.v2 import views as V  # noqa: E402


def get(base, path, origin=None):
    req = urllib.request.Request(base + path, headers={"Origin": origin} if origin else {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


class Views(unittest.TestCase):
    db = None

    @classmethod
    def setUpClass(cls):
        cls.db = seeded()
        import datetime as dt
        cls.now = dt.datetime(2026, 12, 21, 9, 30)

    def test_radar_filters_by_min_but_keeps_abstain_visible(self):
        r = V.radar(self.db, {"min": "99"})
        ids = {x["id"]: x for x in r["rows"]}
        self.assertNotIn("2330", ids)                                  # 分數不到門檻被篩掉
        self.assertEqual(ids["2303"]["status"], "ABSTAIN")             # 資料不足的不會被當成低分隱藏
        self.assertIn("universe", r["scope"])

    def test_monitor_and_status_are_read_only_and_flag_orders_disabled(self):
        m = V.monitor(self.db, self.now)
        self.assertEqual({(s["stock_id"], s["state"]) for s in m["states"]}, {("2330", "TRIGGERED"), ("2303", "ABSTAIN")})
        s = V.status(self.db, self.now, env={})
        self.assertFalse(s["ordersEnabled"])
        self.assertEqual(s["telegram"], "dry_run")
        self.assertEqual(V.status(self.db, self.now, env={"TELEGRAM_MODE": "live", "TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "1"})["telegram"], "live")
        n = V.notifications(self.db, self.now, env={})
        self.assertEqual(n["mode"], "dry_run")
        self.assertNotIn("TELEGRAM_BOT_TOKEN", json.dumps(n))          # 不洩漏任何金鑰內容

    def test_backtest_list_and_detail_match_db(self):
        lst = V.backtests(self.db, {})
        self.assertEqual(len(lst["runs"]), 1)
        d = V.backtests(self.db, {"run": str(lst["runs"][0]["runId"])})
        self.assertEqual(d["run"]["dataHash"], json.loads(self.db.execute("SELECT result_json FROM backtest_runs").fetchone()[0])["dataHash"])
        self.assertEqual(len(d["run"]["trades"]), 1)
        self.assertIn("error", V.backtests(self.db, {"run": "999"}))

    def test_health_flags_short_snapshot_history(self):
        h = V.health(self.db, self.now)
        row = [x for x in h["freshness"] if x["id"] == "2330"][0]
        self.assertLess(row["snapshotDays"], h["minSnapshotDays"])
        self.assertTrue(any(not j["ok"] for j in h["jobs"]))

    def test_picks_empty_message(self):
        db = V2DB.connect(":memory:")
        V2DB.migrate(db)
        self.assertTrue(V.picks(db, {})["empty"])


class Http(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api, cls.page, cls.stop = fake_backend.start(v2_db=seeded())

    @classmethod
    def tearDownClass(cls):
        cls.stop()

    def test_routes(self):
        code, j = get(self.api, "/api/v2/status")
        self.assertEqual((code, j["ok"], j["data"]["initialized"]), (200, True, True))
        self.assertFalse(j["data"]["ordersEnabled"])
        self.assertEqual(get(self.api, "/api/v2/nope")[0], 404)
        self.assertEqual(get(self.api, "/api/v2/status", origin="http://evil.example")[0], 403)
        self.assertEqual(get(self.api, "/api/v2/radar?min=abc")[0], 400)          # 壞參數：400，不是 500
        code, j = get(self.api, "/api/v2/radar?min=abc")
        self.assertNotIn("Traceback", json.dumps(j))

    def test_post_not_allowed(self):
        req = urllib.request.Request(self.api + "/api/v2/status", data=b"{}", method="POST")
        with self.assertRaises(urllib.error.HTTPError) as c:
            urllib.request.urlopen(req, timeout=10)
        self.assertIn(c.exception.code, (404, 405))


class NoDb(unittest.TestCase):
    def test_missing_db_file_is_explained(self):
        old = os.environ.get("STOCK_V2_DB")
        os.environ["STOCK_V2_DB"] = "/nonexistent/dir/v2.sqlite"
        api, page, stop = fake_backend.start()
        try:
            code, j = get(api, "/api/v2/health")
            self.assertEqual(code, 200)
            self.assertFalse(j["data"]["initialized"])
            self.assertIn("migrate", j["data"]["message"])
            self.assertFalse(os.path.exists("/nonexistent"))
        finally:
            stop()
            os.environ.pop("STOCK_V2_DB", None) if old is None else os.environ.__setitem__("STOCK_V2_DB", old)


if __name__ == "__main__":
    unittest.main()
