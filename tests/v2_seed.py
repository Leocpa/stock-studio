"""測試用：建立一份有內容的 V2 資料庫（全部是人工構造資料，不是真實行情）。"""
import datetime as dt

from v2_data import squeeze_breakout

from stockcore.v2 import backtest as BT
from stockcore.v2 import db as V2DB
from stockcore.v2 import jobs as J
from stockcore.v2 import notify as N
from stockcore.v2 import scoring as SC
from stockcore.v2.params import load_params

P = load_params("/nonexistent/none.json")
TODAY = "2026-12-21"


def seeded():
    db = V2DB.connect(":memory:")
    V2DB.migrate(db)
    bars = squeeze_breakout()
    now = dt.datetime(2026, 12, 18, 18, 0)
    J.store_bars(db, "2330", bars, "TEST", now)
    ctx = {"chips": {"inst_net_5d": 5, "foreign_5d": 3, "trust_5d": 2, "margin_chg_5d_pct": 0}, "fundamental": {"revenue_yoy_3m": 20, "eps_ttm": 5, "per_percentile": 40}}
    sc = SC.score_stock(bars, P, ctx)
    V2DB.save_score(db, "2330", bars[-1]["date"], sc)
    V2DB.save_score(db, "2303", bars[-1]["date"], SC.score_stock(bars[:40], P, {}))
    V2DB.set_state(db, "2330", "A", bars[-1]["date"], "NEAR", [], None, source="stockcore.v2.scan")
    conds = [{"id": "squeeze", "label": "帶寬壓縮", "status": "pass", "value": 3.1, "threshold": 5.0}, {"id": "rel_vol", "label": "同時段量比", "status": "na", "value": None, "threshold": 1.5, "note": "同時段歷史快照只有 0 日"}]
    V2DB.set_state(db, "2330", "A", TODAY, "TRIGGERED", conds, {"entry": 101.9, "stop": 100.0, "target": 105.5, "rr": 1.89})
    V2DB.set_state(db, "2303", "A", TODAY, "ABSTAIN", [], None)
    eid, _ = V2DB.record_signal(db, "2330", "A", TODAY, "trigger", 101.9, TODAY + " 09:20:05", {"stop": 100.0, "target": 105.5, "rr": 1.89})
    V2DB.record_notification(db, eid, "telegram", "DRY_RUN", message="🔔 2330 觸發（測試訊息）")
    V2DB.record_signal(db, "ALL", "PICKS", TODAY, "cards", None, None, None, {"attack": ["2330"], "backup": []})
    V2DB.save_snapshot(db, "2330", TODAY + " 09:20:10", 101.9, 2500.0, 101.8, 101.9, True, TODAY + " 09:20:05", "TEST")
    V2DB.record_health(db, "update_prices", True, 1200)
    V2DB.record_health(db, "chips", False, 300, "全部更新失敗：測試")
    last = bars[-1]["close"]
    res = BT.run_backtest({"2330": squeeze_breakout(tail=[last * (1 + 0.015 * i) for i in range(1, 8)])}, P, strategies=("A",))
    BT.save_run(db, res)
    return db
