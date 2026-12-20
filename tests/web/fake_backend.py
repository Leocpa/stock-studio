"""前端測試用：用真正的 stockcore API（資料層換成固定測試資料）＋靜態頁面伺服器。"""
import datetime as dt
import functools
import os
import sys
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

from helpers import mkhttp  # noqa: E402
from test_report import fm_fetch  # noqa: E402

from stockcore.api import RateLimiter, make_handler  # noqa: E402
from stockcore.cache import Cache  # noqa: E402
from stockcore.service import DataService  # noqa: E402
from stockcore.sources.mis import MIS  # noqa: E402

KEY = "k" * 24


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def start(page_port=0, api_port=0, ai=False, v2_db=None):
    f, _ = fm_fetch()
    f.add("api.anthropic.com", {"content": [{"type": "text", "text": "收盤價 2125 元；目標價 98765.43 元（編造）"}], "usage": {}})
    now = dt.datetime(2026, 12, 21, 16, 0)
    http = mkhttp(f)
    svc = DataService(http=http, cache=Cache(), clock=lambda: now, mis=MIS(client=http, clock=lambda: now))
    srv_page = ThreadingHTTPServer(("127.0.0.1", page_port), functools.partial(Quiet, directory=ROOT))
    pp = srv_page.server_address[1]
    H = make_handler(svc, api_key=KEY if ai else None, anthropic_key="sk-ant-TEST-0123456789" if ai else None,
                     origins=["http://127.0.0.1:%d" % pp], limiter=RateLimiter(per_min=10000), v2_db=v2_db)
    srv_api = ThreadingHTTPServer(("127.0.0.1", api_port), H)
    for s in (srv_page, srv_api):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    return "http://127.0.0.1:%d" % srv_api.server_address[1], "http://127.0.0.1:%d" % pp, lambda: [s.shutdown() for s in (srv_page, srv_api)]


if __name__ == "__main__":
    a, p, _ = start(8800, 8801)
    print(a, p)
    threading.Event().wait()
