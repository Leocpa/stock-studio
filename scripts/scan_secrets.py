#!/usr/bin/env python3
"""掃描版控內檔案是否含金鑰樣式（JWT、Anthropic、Google、AWS、私鑰、含值的 *_KEY=）。CI 每次都跑；找到就失敗。"""
import os
import re
import subprocess
import sys

PATTERNS = {
    "JWT（FinMind 等）": re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),
    "Anthropic key": re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),
    "OpenAI 樣式 key": re.compile(r"sk-[A-Za-z0-9]{32,}"),
    "Google API key": re.compile(r"AIza[0-9A-Za-z_\-]{35}"),
    "AWS access key": re.compile(r"AKIA[0-9A-Z]{16}"),
    "GitHub token": re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}"),
    "私鑰": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "含值的金鑰設定": re.compile(r"(?im)^\s*(?:FINMIND_TOKEN|ANTHROPIC_API_KEY|STOCK_API_KEY)\s*=\s*[A-Za-z0-9_\-\.]{16,}\s*$"),
}
SKIP_DIRS = ("tests/",)  # 測試用假金鑰（明顯的 TEST 字樣）不在此列；測試目錄另做白名單
ALLOW = re.compile(r"TESTSECRET|sk-ant-TEST|EXAMPLE|xxxx|0123456789|eyJ1c2VyIjoidGVzdCJ9")  # 最後一項＝明顯的假 JWT（{"user":"test"}）


def tracked(root):
    try:
        out = subprocess.check_output(["git", "ls-files", "-z"], cwd=root).decode("utf-8")
        return [f for f in out.split("\0") if f]
    except Exception:  # noqa
        res = []
        for d, _, fs in os.walk(root):
            if any(x in d for x in (".git", "__pycache__", ".cache")):
                continue
            res += [os.path.relpath(os.path.join(d, f), root) for f in fs]
        return res


def scan(root, files=None):
    hits = []
    for rel in files or tracked(root):
        p = os.path.join(root, rel)
        try:
            if os.path.getsize(p) > 3_000_000:
                continue
            text = open(p, encoding="utf-8", errors="ignore").read()
        except OSError:
            continue
        for name, rx in PATTERNS.items():
            for m in rx.finditer(text):
                if ALLOW.search(m.group(0)) or ALLOW.search(text[max(0, m.start() - 40):m.end() + 40]):
                    continue
                hits.append((rel, name, text.count("\n", 0, m.start()) + 1))
    return hits


def main():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    hits = scan(root)
    for rel, name, line in hits:
        print("疑似金鑰：%s:%d（%s）" % (rel, line, name), file=sys.stderr)
    print("掃描完成：%s" % ("發現 %d 處，請移除並到發行方後台撤銷該金鑰" % len(hits) if hits else "未發現金鑰樣式"))
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
