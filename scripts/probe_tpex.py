#!/usr/bin/env python3
"""除錯用：印出櫃買中心各端點的原始回應開頭，用來確認格式（在 Actions 上跑）。"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from stockcore.http import Http
h = Http(retries=0)
urls = [
 ("new/slash", "https://www.tpex.org.tw/www/zh-tw/afterTrading/tradingStock?code=6488&date=2026/12/01&response=json"),
 ("new/dash", "https://www.tpex.org.tw/www/zh-tw/afterTrading/tradingStock?code=6488&date=2026-12-01&response=json"),
 ("new/id", "https://www.tpex.org.tw/www/zh-tw/afterTrading/tradingStock?code=6488&date=2026%2F12%2F01&id=&response=json"),
 ("old", "https://www.tpex.org.tw/web/stock/aftertrading/daily_trading_info/st43_result.php?l=zh-tw&d=115/12&stkno=6488&_=1"),
 ("old/roc-slash-enc", "https://www.tpex.org.tw/web/stock/aftertrading/daily_trading_info/st43_result.php?l=zh-tw&d=115%2F12&stkno=6488"),
 ("openapi-daily", "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes"),
]
for name, u in urls:
    try:
        r = h.get(u, source="probe")
        print("==", name, r.status, len(r.body)); print(r.text()[:300].replace("\n", " "))
        try:
            import json; j = json.loads(r.text()); t = (j.get("tables") or [{}])[0]; print("KEYS", list(j), "FIELDS", t.get("fields"), "TABLEKEYS", list(t))
        except Exception:
            pass
    except Exception as e:
        print("==", name, "ERR", e)
