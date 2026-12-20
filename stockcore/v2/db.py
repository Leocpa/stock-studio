"""V2 資料庫（SQLite，標準函式庫）：版本化遷移、來源／時間欄位、事件與通知去重。

不碰既有快取表 kv，不刪 CSV。路徑：環境變數 STOCK_V2_DB，預設 data/v2.sqlite。
遷移冪等（重複執行無害）；套用前若檔案已存在會先複製備份 <db>.bak-<version>。
"""
import json
import os
import shutil
import sqlite3
import time

PROV = "source TEXT NOT NULL, trade_date TEXT, fetched_at TEXT NOT NULL, available_at TEXT, data_status TEXT NOT NULL DEFAULT 'ok'"

MIGRATIONS = [
    (1, [
        "CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)",
        "CREATE TABLE stocks(stock_id TEXT PRIMARY KEY, name TEXT, market TEXT, category TEXT, industry TEXT, listed_at TEXT, halted INTEGER DEFAULT 0, disposition INTEGER DEFAULT 0, %s)" % PROV,
        "CREATE TABLE bars_daily(stock_id TEXT NOT NULL, d TEXT NOT NULL, open REAL, high REAL, low REAL, close REAL, volume REAL, turnover REAL, adjusted INTEGER DEFAULT 0, %s, PRIMARY KEY(stock_id,d))" % PROV,
        "CREATE TABLE bars_weekly(stock_id TEXT NOT NULL, d TEXT NOT NULL, open REAL, high REAL, low REAL, close REAL, volume REAL, %s, PRIMARY KEY(stock_id,d))" % PROV,
        "CREATE TABLE intraday_snapshots(stock_id TEXT NOT NULL, ts TEXT NOT NULL, price REAL, cum_volume_lots REAL, bid REAL, ask REAL, is_realtime INTEGER NOT NULL, quote_time TEXT, %s, PRIMARY KEY(stock_id,ts))" % PROV,
        "CREATE TABLE indicators(stock_id TEXT NOT NULL, d TEXT NOT NULL, name TEXT NOT NULL, value REAL, params_hash TEXT, engine_ver TEXT, %s, PRIMARY KEY(stock_id,d,name))" % PROV,
        "CREATE TABLE chips_inst(stock_id TEXT NOT NULL, d TEXT NOT NULL, foreign_net REAL, trust_net REAL, dealer_net REAL, %s, PRIMARY KEY(stock_id,d))" % PROV,
        "CREATE TABLE chips_margin(stock_id TEXT NOT NULL, d TEXT NOT NULL, margin_balance REAL, short_balance REAL, %s, PRIMARY KEY(stock_id,d))" % PROV,
        "CREATE TABLE scores(stock_id TEXT NOT NULL, d TEXT NOT NULL, model_ver TEXT NOT NULL, total REAL, status TEXT, detail TEXT, params_hash TEXT, origin TEXT, %s, PRIMARY KEY(stock_id,d,model_ver))" % PROV,
        "CREATE TABLE strategy_defs(strategy_id TEXT NOT NULL, version TEXT NOT NULL, enabled INTEGER NOT NULL, params TEXT NOT NULL, origin TEXT, created_at TEXT NOT NULL, PRIMARY KEY(strategy_id,version))",
        "CREATE TABLE strategy_state(stock_id TEXT NOT NULL, strategy_id TEXT NOT NULL, d TEXT NOT NULL, state TEXT NOT NULL, conditions TEXT, plan TEXT, updated_at TEXT NOT NULL, %s, PRIMARY KEY(stock_id,strategy_id,d))" % PROV,
        "CREATE TABLE signal_events(event_id INTEGER PRIMARY KEY AUTOINCREMENT, dedupe_key TEXT NOT NULL UNIQUE, stock_id TEXT NOT NULL, strategy_id TEXT NOT NULL, d TEXT NOT NULL, event_type TEXT NOT NULL, triggered_at TEXT NOT NULL, price REAL, quote_time TEXT, stop REAL, target REAL, rr REAL, payload TEXT, simulated INTEGER NOT NULL DEFAULT 1)",
        "CREATE TABLE notifications(event_id INTEGER NOT NULL, channel TEXT NOT NULL, state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT, sent_at TEXT, message TEXT, PRIMARY KEY(event_id,channel))",
        "CREATE TABLE backtest_runs(run_id INTEGER PRIMARY KEY AUTOINCREMENT, strategy_id TEXT, strategy_ver TEXT, params_hash TEXT, started_at TEXT, data_from TEXT, data_to TEXT, cost_json TEXT, result_json TEXT, code_ver TEXT)",
        "CREATE TABLE backtest_trades(run_id INTEGER NOT NULL, stock_id TEXT NOT NULL, entry_d TEXT, exit_d TEXT, entry REAL, exit REAL, ret_pct REAL, net_ret_pct REAL, side TEXT, regime TEXT)",
        "CREATE TABLE system_health(job TEXT NOT NULL, ts TEXT NOT NULL, ok INTEGER NOT NULL, duration_ms INTEGER, error TEXT, PRIMARY KEY(job,ts))",
    ]),
    (2, [
        "CREATE TABLE notify_throttle(key TEXT PRIMARY KEY, last_at REAL NOT NULL, count INTEGER NOT NULL DEFAULT 1)",
        "CREATE INDEX idx_snap_day ON intraday_snapshots(stock_id, trade_date)",
        "CREATE INDEX idx_state_day ON strategy_state(d, state)",
    ]),
]


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() + 8 * 3600)) + "+08:00"


class Conn(sqlite3.Connection):
    path = ":memory:"


def connect(path=None):
    path = path or os.environ.get("STOCK_V2_DB") or "data/v2.sqlite"
    if path != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    db = sqlite3.connect(path, check_same_thread=False, factory=Conn)
    db.row_factory = sqlite3.Row
    db.path = path
    return db


def current_version(db):
    try:
        r = db.execute("SELECT MAX(version) v FROM schema_migrations").fetchone()
        return r["v"] or 0
    except sqlite3.OperationalError:
        return 0


def migrate(db, backup=True):
    """依序套用尚未套用的遷移；回傳已套用的版本清單。"""
    cur, applied = current_version(db), []
    pending = [m for m in MIGRATIONS if m[0] > cur]
    if pending and backup and db.path != ":memory:" and os.path.exists(db.path) and os.path.getsize(db.path) > 0:
        shutil.copyfile(db.path, "%s.bak-v%d" % (db.path, cur))      # 只在第一個待套用遷移之前備份一次
    for ver, stmts in MIGRATIONS:
        if ver <= cur:
            continue
        with db:
            for s in stmts:
                db.execute(s)
            db.execute("INSERT INTO schema_migrations(version,applied_at) VALUES(?,?)", (ver, _now()))
        applied.append(ver)
    return applied


def save_score(db, stock_id, d, score, source="stockcore.v2", model_ver=None):
    db.execute("INSERT OR REPLACE INTO scores(stock_id,d,model_ver,total,status,detail,params_hash,origin,source,trade_date,fetched_at,available_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (stock_id, d, model_ver or score.get("modelVer"), score.get("total"), score.get("status"),
                json.dumps(score, ensure_ascii=False, default=str), score.get("paramsHash"), score.get("origin"),
                source, d, _now(), _now()))
    db.commit()


def record_signal(db, stock_id, strategy_id, d, event_type, price, quote_time, plan, payload=None, simulated=True):
    """寫入訊號事件；dedupe_key＝股票|策略|交易日|事件類型。已存在 → 回 (event_id, False)，呼叫端不得再通知。"""
    key = "%s|%s|%s|%s" % (stock_id, strategy_id, d, event_type)
    try:
        cur = db.execute("INSERT INTO signal_events(dedupe_key,stock_id,strategy_id,d,event_type,triggered_at,price,quote_time,stop,target,rr,payload,simulated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (key, stock_id, strategy_id, d, event_type, _now(), price, quote_time, (plan or {}).get("stop"), (plan or {}).get("target"),
                          (plan or {}).get("rr"), json.dumps(payload or {}, ensure_ascii=False, default=str), 1 if simulated else 0))
        db.commit()
        return cur.lastrowid, True
    except sqlite3.IntegrityError:
        r = db.execute("SELECT event_id FROM signal_events WHERE dedupe_key=?", (key,)).fetchone()
        return r["event_id"], False


def record_notification(db, event_id, channel, state, message=None, error=None):
    """notifications 以 (event_id, channel) 為主鍵：同一事件同一通道只會有一列，SENT 之後不可再改成 SENT/重送。"""
    r = db.execute("SELECT state, attempts FROM notifications WHERE event_id=? AND channel=?", (event_id, channel)).fetchone()
    if r and r["state"] == "SENT":
        return False
    att = (r["attempts"] if r else 0) + 1
    db.execute("INSERT OR REPLACE INTO notifications(event_id,channel,state,attempts,last_error,sent_at,message) VALUES(?,?,?,?,?,?,?)",
               (event_id, channel, state, att, error, _now() if state == "SENT" else None, message))
    db.commit()
    return True


# ---- 盤中監控用的存取 ----
def save_snapshot(db, stock_id, ts, price, cum_volume_lots, bid, ask, is_realtime, quote_time, source):
    """只在報價有效且為即時時才應呼叫。ts＝本機收到時間（台北），quote_time＝報價自帶時間。"""
    db.execute("INSERT OR REPLACE INTO intraday_snapshots(stock_id,ts,price,cum_volume_lots,bid,ask,is_realtime,quote_time,source,trade_date,fetched_at,available_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (stock_id, ts, price, cum_volume_lots, bid, ask, 1 if is_realtime else 0, quote_time, source, ts[:10], _now(), quote_time))
    db.commit()


def get_state(db, stock_id, strategy_id, d):
    r = db.execute("SELECT state, conditions, plan FROM strategy_state WHERE stock_id=? AND strategy_id=? AND d=?", (stock_id, strategy_id, d)).fetchone()
    if not r:
        return None
    return {"state": r["state"], "conditions": json.loads(r["conditions"] or "[]"), "plan": json.loads(r["plan"] or "null")}


def set_state(db, stock_id, strategy_id, d, state, conditions=None, plan=None, source="stockcore.v2.monitor", data_status="ok"):
    db.execute("INSERT OR REPLACE INTO strategy_state(stock_id,strategy_id,d,state,conditions,plan,updated_at,source,trade_date,fetched_at,available_at,data_status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (stock_id, strategy_id, d, state, json.dumps(conditions or [], ensure_ascii=False, default=str),
                json.dumps(plan, ensure_ascii=False, default=str), _now(), source, d, _now(), _now(), data_status))
    db.commit()


def record_health(db, job, ok, duration_ms=0, error=None):
    db.execute("INSERT OR REPLACE INTO system_health(job,ts,ok,duration_ms,error) VALUES(?,?,?,?,?)",
               (job, _now(), 1 if ok else 0, int(duration_ms), (error or "")[:500] or None))
    db.commit()


def throttle(db, key, minutes, now_ts=None):
    """同一 key 在 minutes 內只放行一次。回傳 True＝可以送。"""
    t = now_ts if now_ts is not None else time.time()
    r = db.execute("SELECT last_at, count FROM notify_throttle WHERE key=?", (key,)).fetchone()
    if r and t - r["last_at"] < minutes * 60:
        db.execute("UPDATE notify_throttle SET count=count+1 WHERE key=?", (key,))
        db.commit()
        return False
    db.execute("INSERT OR REPLACE INTO notify_throttle(key,last_at,count) VALUES(?,?,1)", (key, t))
    db.commit()
    return True
