#!/usr/bin/env python3
"""除錯用：印出 FinMind 財報各表的科目名稱與最新數值，用來確認 fundamentals 的科目對照（在 Actions 上跑）。"""
import datetime as dt, os, sys, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from stockcore.config import get_secret
from stockcore.http import Http
from stockcore.sources.finmind import FinMind
fm = FinMind(Http(), get_secret("FINMIND_TOKEN"))
start = (dt.date.today() - dt.timedelta(days=900)).isoformat()
for sid in ("2330", "2882"):
    print("######", sid)
    for name, fn in (("IS", fm.financial_statements), ("BS", fm.balance_sheet), ("CF", fm.cashflow)):
        rows = fn(sid, start)
        dates = sorted({r["date"] for r in rows})
        print("==", name, "rows", len(rows), "dates", dates)
        last = [r for r in rows if r["date"] == dates[-1]]
        for r in last:
            print("  %-60s %20s  %s" % (r["type"], r["value"], r.get("origin_name")))
    per = fm.per(sid, (dt.date.today() - dt.timedelta(days=20)).isoformat())
    print("== PER", per[-2:])
    dv = fm.dividend(sid, "2023-01-01")
    print("== DIV keys", list(dv[-1].keys()) if dv else None, dv[-1:] )
