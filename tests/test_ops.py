import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import healthcheck  # noqa: E402
import rotate_key  # noqa: E402
import scan_secrets  # noqa: E402
from helpers import INFO_ROWS, FakeFetch, mkhttp  # noqa: E402

from stockcore.api import RateLimiter, make_handler  # noqa: E402
from stockcore.cache import Cache  # noqa: E402
from stockcore.service import DataService  # noqa: E402

NOW = dt.datetime(2026, 12, 21, 16, 0)


def serve(api_key=None):
    f = FakeFetch().add("TaiwanStockInfo", {"status": 200, "data": INFO_ROWS})
    svc = DataService(http=mkhttp(f), cache=Cache(), clock=lambda: NOW)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(svc, api_key, None, limiter=RateLimiter(per_min=1000)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]


class Health(unittest.TestCase):
    def test_healthy_and_deep(self):
        srv, base = serve()
        try:
            ok, msg = healthcheck.check(base)
            self.assertTrue(ok, msg)
            self.assertIn("OK v", msg)
            ok, msg = healthcheck.check(base, deep=True)
            self.assertTrue(ok, msg)
            self.assertIn("代碼解析正常", msg)
            self.assertEqual(healthcheck.main(["--url", base]), 0)
            self.assertFalse(healthcheck.check(base, min_version="99.0.0")[0])
        finally:
            srv.shutdown()

    def test_health_payload_has_ops_fields_but_no_secrets(self):
        import urllib.request
        srv, base = serve(api_key="K" * 24)
        try:
            j = json.loads(urllib.request.urlopen(base + "/api/v1/health").read())
            for k in ("version", "uptimeSec", "python", "auth"):
                self.assertIn(k, j)
            self.assertNotIn("K" * 24, json.dumps(j))
        finally:
            srv.shutdown()

    def test_down_server_is_unhealthy_nonzero_exit(self):
        ok, msg = healthcheck.check("http://127.0.0.1:9", timeout=1)
        self.assertFalse(ok)
        self.assertIn("連不上", msg)
        self.assertEqual(healthcheck.main(["--url", "http://127.0.0.1:9", "--timeout", "1"]), 1)

    def test_wrong_service_is_unhealthy(self):
        from http.server import BaseHTTPRequestHandler

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"ok": true, "service": "something-else"}')

            def log_message(self, *a):
                pass
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            ok, msg = healthcheck.check("http://127.0.0.1:%d" % srv.server_address[1])
            self.assertFalse(ok)
        finally:
            srv.shutdown()


class Rotate(unittest.TestCase):
    def test_generate_replaces_only_that_line_and_backs_up(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, ".env")
            open(p, "w", encoding="utf-8").write("# 註解\nFINMIND_TOKEN=aaa\nSTOCK_API_KEY=OLDOLDOLDOLDOLDOLDOLD\nALLOWED_ORIGINS=https://x\n")
            self.assertEqual(rotate_key.main(["--generate", "STOCK_API_KEY", "--env", p]), 0)
            txt = open(p, encoding="utf-8").read()
            self.assertIn("# 註解", txt)
            self.assertIn("FINMIND_TOKEN=aaa", txt)
            self.assertIn("ALLOWED_ORIGINS=https://x", txt)
            self.assertNotIn("OLDOLDOLD", txt)
            self.assertEqual(txt.count("STOCK_API_KEY="), 1)
            self.assertIn("OLDOLDOLD", open(p + ".bak", encoding="utf-8").read())
            self.assertGreaterEqual(len(txt.split("STOCK_API_KEY=")[1].splitlines()[0]), 40)

    def test_new_key_takes_effect_after_restart_without_code_change(self):
        with tempfile.TemporaryDirectory() as d:
            env = {k: v for k, v in os.environ.items() if k not in ("STOCK_API_KEY", "FINMIND_TOKEN", "ANTHROPIC_API_KEY")}
            env["PYTHONPATH"] = ROOT
            open(os.path.join(d, ".env"), "w").write("STOCK_API_KEY=firstfirstfirstfirst1\n")
            code = "from stockcore.config import get_secret;print(get_secret('STOCK_API_KEY'))"
            run = lambda: subprocess.check_output([sys.executable, "-c", code], cwd=d, env=env).decode().strip()  # noqa: E731
            self.assertEqual(run(), "firstfirstfirstfirst1")
            rotate_key.write_env(os.path.join(d, ".env"), "STOCK_API_KEY", "secondsecondsecond22")
            self.assertEqual(run(), "secondsecondsecond22")

    def test_rejects_unknown_names_and_newlines(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, ".env")
            with self.assertRaises(ValueError):
                rotate_key.write_env(p, "PATH", "x")
            with self.assertRaises(ValueError):
                rotate_key.write_env(p, "STOCK_API_KEY", "a\nB=1")
            with self.assertRaises(ValueError):
                rotate_key.write_env(p, "STOCK_API_KEY", "")
            self.assertFalse(os.path.exists(p))

    def test_generate_refused_for_third_party_keys(self):
        with self.assertRaises(SystemExit):
            rotate_key.main(["--generate", "FINMIND_TOKEN", "--env", os.devnull])


class Startup(unittest.TestCase):
    def test_refuses_public_bind_without_key(self):
        with tempfile.TemporaryDirectory() as d:
            env = {k: v for k, v in os.environ.items() if k != "STOCK_API_KEY"}
            env["PYTHONPATH"] = ROOT
            r = subprocess.run([sys.executable, "-m", "stockcore.api", "--host", "0.0.0.0", "--port", "0"], cwd=d, env=env,
                               capture_output=True, timeout=20)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("STOCK_API_KEY", r.stderr.decode("utf-8", "ignore"))


class Secrets(unittest.TestCase):
    def test_scanner_flags_planted_keys_and_ignores_clean_files(self):
        with tempfile.TemporaryDirectory() as d:
            fake = "sk-ant-" + "api03-" + "Zq9" * 12  # 執行時才組出，原始碼本身不含完整樣式
            open(os.path.join(d, "bad.py"), "w").write('KEY = "%s"\n' % fake)
            open(os.path.join(d, "bad.env"), "w").write("STOCK_API_KEY=abcdefghijklmnop12345\n")
            open(os.path.join(d, "ok.py"), "w").write('os.environ.get("ANTHROPIC_API_KEY")\nSTOCK_API_KEY=\n')
            hits = scan_secrets.scan(d, ["bad.py", "bad.env", "ok.py"])
            self.assertEqual(sorted({h[0] for h in hits}), ["bad.env", "bad.py"])

    def test_repository_is_clean(self):
        self.assertEqual(scan_secrets.scan(ROOT), [], "版控內發現疑似金鑰")


class Deploy(unittest.TestCase):
    def test_dockerfile_and_compose_basics(self):
        df = open(os.path.join(ROOT, "Dockerfile"), encoding="utf-8").read()
        self.assertIn("USER stock", df)
        self.assertIn("HEALTHCHECK", df)
        self.assertNotIn("pip install", df)  # 無第三方相依
        ign = open(os.path.join(ROOT, ".dockerignore"), encoding="utf-8").read()
        for x in (".env", "*.sqlite", "Finmind*"):
            self.assertIn(x, ign)
        dc = open(os.path.join(ROOT, "docker-compose.yml"), encoding="utf-8").read()
        self.assertIn('"127.0.0.1:8765:8765"', dc)
        gi = open(os.path.join(ROOT, ".gitignore"), encoding="utf-8").read()
        for x in (".env", ".env.bak", "Finmind api金鑰.txt"):
            self.assertIn(x, gi)


if __name__ == "__main__":
    unittest.main()
