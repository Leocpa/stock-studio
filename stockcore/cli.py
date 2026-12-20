"""命令列：python -m stockcore.cli symbol 2330 | history 2330 --start 2026-01-01 | quote 2330,6488 ..."""
import argparse
import json
import sys

from .config import get_secret
from .service import DataService


def main(argv=None):
    ap = argparse.ArgumentParser(prog="stockcore")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("symbol", "history", "crosscheck", "chips", "revenue", "financials", "quote"):
        p = sub.add_parser(name)
        p.add_argument("q")
        p.add_argument("--start")
        p.add_argument("--end")
        p.add_argument("--source", default="auto")
        p.add_argument("--tail", type=int, default=5, help="history 只顯示最後幾筆")
    a = ap.parse_args(argv)
    svc = DataService(token=get_secret("FINMIND_TOKEN"))
    if a.cmd == "symbol":
        r = svc.symbol(a.q)
    elif a.cmd == "history":
        r = svc.history(a.q, a.start, a.end, a.source)
        if r["ok"]:
            r["data"]["bars"] = r["data"]["bars"][-a.tail:]
    elif a.cmd == "crosscheck":
        r = svc.crosscheck(a.q, a.start, a.end or svc.clock().date().isoformat())
    elif a.cmd == "quote":
        r = svc.quote(a.q.split(","))
    else:
        r = getattr(svc, a.cmd)(a.q, a.start or "2025-01-01", a.end)
        if r["ok"]:
            r["data"]["rows"] = r["data"]["rows"][-a.tail:]
    sys.stdout.reconfigure(encoding="utf-8") if hasattr(sys.stdout, "reconfigure") else None
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
