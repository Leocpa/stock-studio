"""追蹤名單與條件設定：config/watchlist_conditions.json。

格式：{"version":1,"stocks":[{"id":"2330","strategies":["A","B","C"],"expires":"2026-12-31","note":"…"}],"universe":["2317",…]}
  - strategies 省略＝全部啟用中的策略；expires 省略＝不過期（過了該日期 → EXPIRED，不再評估）。
  - universe：08:00 掃描範圍（預設＝追蹤名單）。全市場掃描需要全市場資料來源，見 docs/V2_PHASE3.md。
無效項目不會被默默忽略：load 會回傳 errors，由呼叫端顯示。
"""
import datetime as dt
import json
import os
import re

IDRE = re.compile(r"^[0-9A-Z]{4,6}$")
ALL = ("A", "B", "C")


def load_watchlist(path=None):
    path = path or os.environ.get("V2_WATCHLIST") or "config/watchlist_conditions.json"
    wl = {"stocks": [], "universe": [], "errors": [], "path": path, "exists": os.path.exists(path)}
    if not wl["exists"]:
        wl["errors"].append("找不到 %s（追蹤名單為空）" % path)
        return wl
    try:
        with open(path, encoding="utf-8") as f:
            j = json.load(f)
    except (OSError, ValueError) as ex:
        wl["errors"].append("無法讀取 %s：%s" % (path, ex))
        return wl
    seen = set()
    for i, s in enumerate(j.get("stocks", [])):
        sid = str(s.get("id", "")).strip().upper()
        if not IDRE.match(sid):
            wl["errors"].append("stocks[%d] 代號無效：%r" % (i, s.get("id")))
            continue
        if sid in seen:
            wl["errors"].append("stocks[%d] 代號重複：%s" % (i, sid))
            continue
        seen.add(sid)
        st = [x for x in s.get("strategies", ALL)]
        bad = [x for x in st if x not in ALL]
        if bad:
            wl["errors"].append("%s 策略代號無效：%s" % (sid, bad))
            st = [x for x in st if x in ALL]
        ex = s.get("expires")
        if ex:
            try:
                dt.date.fromisoformat(ex)
            except ValueError:
                wl["errors"].append("%s expires 格式無效：%r（應為 YYYY-MM-DD）" % (sid, ex))
                ex = None
        wl["stocks"].append({"id": sid, "strategies": st, "expires": ex, "note": s.get("note", "")})
    wl["universe"] = [str(x).upper() for x in j.get("universe", []) if IDRE.match(str(x).upper())] or [s["id"] for s in wl["stocks"]]
    return wl


def active_entries(wl, today):
    """回傳未過期的項目；過期者放在 wl['expired']（每次呼叫重算）。"""
    act, exp = [], []
    for s in wl["stocks"]:
        (exp if s["expires"] and s["expires"] < today else act).append(s)
    wl["expired"] = exp
    return act
