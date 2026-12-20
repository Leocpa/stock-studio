"""V2 命令列。
  python -m stockcore.v2.cli migrate                 建立／升級 data/v2.sqlite（已存在會先備份）
  python -m stockcore.v2.cli job <名稱> [--now "YYYY-MM-DD HH:MM"]   執行一個排程工作（--now 供歷史回放與測試）
  python -m stockcore.v2.cli status                  模式、日曆、名單、最近工作狀態（不顯示任何金鑰）
  python -m stockcore.v2.cli backtest [--ids 2330,2303] [--strategies A,B,C]
  python -m stockcore.v2.cli calendar-sync [--year 2027]   由證交所 OpenAPI 更新 config/tw_calendar.json（格式待實測）
結束碼：0＝成功或依規則略過；1＝工作失敗。
"""
import argparse
import datetime as dt
import json
import sys

from ..config import get_secret
from ..service import DataService
from . import calendar as CAL
from . import db as V2DB
from . import jobs as J
from . import notify as N
from .params import load_params
from .watchlist import load_watchlist


def _tw_now():
    return dt.datetime.utcnow() + dt.timedelta(hours=8)


def build(now=None, svc=None, env=None):
    P = load_params()
    db = V2DB.connect()
    V2DB.migrate(db)
    cal = CAL.TradingCalendar.from_file()
    wl = load_watchlist()
    svc = svc or DataService(token=get_secret("FINMIND_TOKEN"))
    return J.Context(db, P, cal, wl, svc, N.Telegram(db, P, env=env))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="stockcore.v2")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate")
    sub.add_parser("status")
    j = sub.add_parser("job")
    j.add_argument("name", choices=sorted(J.JOBS))
    j.add_argument("--now")
    b = sub.add_parser("backtest", help="用資料庫內的日 K 回測（需先 job update_prices）")
    b.add_argument("--strategies", default="A,B,C")
    b.add_argument("--ids", help="股票代號，逗號分隔；省略＝追蹤名單 universe")
    b.add_argument("--capital", type=float, help="模擬本金（預設 1,000,000，僅用於回測）")
    c = sub.add_parser("calendar-sync")
    c.add_argument("--year", type=int)
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if a.cmd == "migrate":
        db = V2DB.connect()
        print(json.dumps({"applied": V2DB.migrate(db), "version": V2DB.current_version(db), "path": db.path}, ensure_ascii=False))
        return 0
    ctx = build()
    now = dt.datetime.strptime(a.now, "%Y-%m-%d %H:%M") if getattr(a, "now", None) else _tw_now()
    if a.cmd == "status":
        rows = [dict(r) for r in ctx.db.execute("SELECT job, MAX(ts) ts, ok FROM system_health GROUP BY job")]
        print(json.dumps({"telegram": ctx.notifier.mode, "ordersEnabled": ctx.P["execution"]["orders_enabled"],
                          "today": now.strftime("%Y-%m-%d"), "calendar": ctx.cal.reason(now.date()),
                          "watchlist": [s["id"] for s in ctx.wl["stocks"]], "watchlistErrors": ctx.wl["errors"], "lastJobs": rows},
                         ensure_ascii=False, indent=2))
        return 0
    if a.cmd == "backtest":
        from . import backtest as BT
        ids = [x.strip().upper() for x in a.ids.split(",")] if a.ids else ctx.wl["universe"]
        data = {i: J.bars_from_db(ctx.db, i, 2000) for i in ids}
        data = {i: b for i, b in data.items() if b}
        res = BT.run_backtest(data, ctx.P, strategies=tuple(x for x in a.strategies.split(",") if x), bt={"capital": a.capital} if a.capital else None)
        if res["ok"]:
            res["runId"] = BT.save_run(ctx.db, res)
        slim = {k: v for k, v in res.items() if k != "trades"}
        print(json.dumps(slim, ensure_ascii=False, indent=2, default=str))
        return 0 if res["ok"] else 1
    if a.cmd == "calendar-sync":
        year = a.year or now.year
        days, unsure = CAL.parse_twse_holidays(ctx.svc.twse.openapi("/holidaySchedule/holidaySchedule"))
        mine = sorted(d.isoformat() for d in days if d.year == year)
        if not mine:
            print(json.dumps({"ok": False, "error": "回應中沒有 %d 年的休市日，未寫入（格式可能與預期不同）" % year}, ensure_ascii=False))
            return 1
        cal = CAL.TradingCalendar.from_file()
        hol = sorted(set(d.isoformat() for d in cal.holidays) | set(mine))
        yrs = sorted(cal.years | {year})
        import os
        os.makedirs("config", exist_ok=True)
        with open("config/tw_calendar.json", "w", encoding="utf-8") as f:
            json.dump({"years": yrs, "holidays": hol, "note": "由 calendar-sync 產生；請對照證交所公告確認", "uncertain": unsure}, f, ensure_ascii=False, indent=1)
        print(json.dumps({"ok": True, "year": year, "holidays": len(mine), "uncertain": unsure}, ensure_ascii=False))
        return 0
    r = J.run_job(a.name, ctx, now)
    r.pop("text", None)
    print(json.dumps(r, ensure_ascii=False, indent=2, default=str))
    return 0 if r.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
