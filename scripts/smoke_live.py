#!/usr/bin/env python3
"""真實網路冒煙測試：對 FinMind／證交所／櫃買中心實際發請求，檢查資料格式與一致性。
（沙盒沒有外網，所以在 GitHub Actions 上跑；本機也能跑：python scripts/smoke_live.py）

每一項獨立執行；任何一項失敗都不會中斷其他項目。報告寫到 smoke_out/report.json。
"""
import datetime as dt
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stockcore.config import get_secret  # noqa: E402
from stockcore.http import SourceError  # noqa: E402
from stockcore.service import DataService  # noqa: E402

R = {"started": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()), "checks": []}


def check(name, fn):
    t = time.time()
    try:
        out = fn()
        ok, detail = (out if isinstance(out, tuple) else (True, out))
    except SourceError as e:
        ok, detail = False, {"sourceError": e.to_dict()}
    except Exception as e:  # noqa
        ok, detail = False, {"exception": "%s: %s" % (type(e).__name__, e)}
    R["checks"].append({"name": name, "ok": ok, "sec": round(time.time() - t, 1), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name, json.dumps(detail, ensure_ascii=False)[:600], flush=True)


def main():
    svc = DataService(token=get_secret("FINMIND_TOKEN"))
    today = dt.date.today()
    start = (today - dt.timedelta(days=75)).isoformat()
    end = today.isoformat()

    def symbols():
        out = {}
        for q in ("2330", "6488", "0050", "台積電", "2330.TW", "6488.TWO"):
            r = svc.symbol(q)
            out[q] = r["data"] and {k: r["data"][k] for k in ("id", "market", "category", "confidence")}
        ok = (out["2330"]["market"] == "twse" and out["6488"]["market"] == "tpex" and out["0050"]["category"] == "etf"
              and out["台積電"]["id"] == "2330")
        return ok, out
    check("symbols(FinMind TaiwanStockInfo)", symbols)

    def hist(q, source):
        def f():
            r = svc.history(q, start, end, source)
            if not r["ok"]:
                return False, r["error"]
            b = r["data"]["bars"]
            return len(b) >= 30 and r["meta"]["quality"]["ok"], {
                "source": r["meta"]["source"], "rows": len(b), "first": b[0], "last": b[-1],
                "warnings": [w["code"] for w in r["meta"]["quality"]["warnings"]], "attempts": r["meta"]["attempts"]}
        return f
    for q in ("2330", "6488", "0050"):
        check("history %s finmind" % q, hist(q, "finmind"))
        check("history %s official" % q, hist(q, "official"))

    def cross(q):
        def f():
            r = svc.crosscheck(q, start, end)
            if not r["ok"]:
                return False, r["error"]
            d = r["data"]
            return d["overlap"] >= 30 and d["mismatchCount"] <= 1, d
        return f
    for q in ("2330", "6488"):
        check("crosscheck %s FinMind vs official" % q, cross(q))

    def chips():
        r = svc.chips("2330", (today - dt.timedelta(days=20)).isoformat())
        return r["ok"] and len(r["data"]["rows"]) >= 5, r["data"] and r["data"]["rows"][-2:] or r["error"]
    check("chips 2330 (FinMind)", chips)

    def revenue():
        r = svc.revenue("2330", (today - dt.timedelta(days=500)).isoformat())
        rows = r["data"]["rows"] if r["ok"] else []
        return len(rows) >= 12 and any(x["yoyPct"] is not None for x in rows), rows[-2:] or r["error"]
    check("revenue 2330 (FinMind)", revenue)

    def fin():
        r = svc.financials("2330", (today - dt.timedelta(days=800)).isoformat())
        rows = r["data"]["rows"] if r["ok"] else []
        types = sorted({x.get("type") for x in rows})[:12]
        return len(rows) > 20, {"rows": len(rows), "types": types, "sample": rows[:2]}
    check("financial statements 2330 (FinMind)", fin)

    def t86():
        d = today
        for _ in range(8):  # 往前找最近有資料的一天
            d -= dt.timedelta(days=1)
            if d.weekday() >= 5:
                continue
            rows = svc.twse.institutional_day(d.isoformat())
            if rows:
                return "2330" in rows, {"date": d.isoformat(), "count": len(rows), "2330": rows.get("2330")}
        return False, "近 8 天都沒有 T86 資料"
    check("TWSE T86 institutional (official chips)", t86)

    def openapi(src, path):
        def f():
            rows = (svc.twse if src == "twse" else svc.tpex).openapi(path)
            return len(rows) > 100, {"count": len(rows), "keys": list(rows[0].keys())[:30] if rows else None,
                                     "sample": rows[0] if rows else None}
        return f
    check("TWSE OpenAPI t187ap05_L (monthly revenue)", openapi("twse", "/opendata/t187ap05_L"))
    check("TPEx OpenAPI mopsfin_t187ap05_O (monthly revenue)", openapi("tpex", "/mopsfin_t187ap05_O"))

    def swagger(host, url):
        def f():
            j = svc.http.get(url, source=host).json()
            paths = sorted(j.get("paths", {}))
            return len(paths) > 10, {"count": len(paths), "paths": paths}
        return f
    check("TWSE OpenAPI endpoint list", swagger("TWSE", "https://openapi.twse.com.tw/v1/swagger.json"))
    check("TPEx OpenAPI endpoint list", swagger("TPEx", "https://www.tpex.org.tw/openapi/swagger.json"))

    def quote():
        r = svc.quote(["2330", "6488"])
        if not r["ok"]:
            return False, r["error"]
        slim = [{k: q[k] for k in ("id", "price", "prevClose", "asOf", "isRealtime", "session", "label")} for q in r["data"]]
        bad = [q for q in r["data"] if q["isRealtime"] and q["session"] not in ("open", "closing_auction")]
        return not bad and len(r["data"]) == 2, slim
    check("MIS quote (flags must never claim realtime off-session)", quote)

    os.makedirs("smoke_out", exist_ok=True)
    json.dump(R, open("smoke_out/report.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    failed = [c["name"] for c in R["checks"] if not c["ok"]]
    print("\n==== %d/%d passed ====" % (len(R["checks"]) - len(failed), len(R["checks"])))
    for n in failed:
        print("FAILED:", n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
