"""設定與機密管理。

原則：金鑰只從「環境變數」或「不進版控的檔案」讀；不寫死在程式、不放進網頁、不寫進日誌。
讀取順序（先找到的先用）：
  1. 環境變數（FINMIND_TOKEN、ANTHROPIC_API_KEY、STOCK_API_KEY …）
  2. 專案目錄的 .env（已列入 .gitignore）
  3. FINMIND_TOKEN_FILE 指定的檔案；或本機資料夾裡的「Finmind api金鑰.txt」（只在使用者自己的電腦上）
"""
import os
import re

SECRET_NAMES = ("FINMIND_TOKEN", "ANTHROPIC_API_KEY", "STOCK_API_KEY")
_TOKEN_FILE_NAMES = ("Finmind api金鑰.txt", "finmind_token.txt")
_loaded = {"env": False}


def load_env(path=".env"):
    """把 .env 的 KEY=VALUE 讀進 os.environ（不覆蓋已存在的環境變數）。回傳讀到幾筆。"""
    n = 0
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
                    n += 1
    except OSError:
        pass
    return n


def _token_from_text(text):
    """從檔案內容挑出 token：優先 JWT（xxx.yyy.zzz），其次最長的 20 字元以上英數串。"""
    m = re.search(r"[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}", text)
    if m:
        return m.group(0)
    cands = re.findall(r"[A-Za-z0-9_\-]{20,}", text)
    return max(cands, key=len) if cands else None


def get_secret(name, search_dirs=(".",)):
    if not _loaded["env"]:
        load_env()
        _loaded["env"] = True
    v = (os.environ.get(name) or "").strip()
    if v:
        return v
    if name == "FINMIND_TOKEN":
        paths = []
        if os.environ.get("FINMIND_TOKEN_FILE"):
            paths.append(os.environ["FINMIND_TOKEN_FILE"])
        for d in search_dirs:
            paths.extend(os.path.join(d, n) for n in _TOKEN_FILE_NAMES)
        for p in paths:
            try:
                with open(p, encoding="utf-8-sig", errors="replace") as f:
                    t = _token_from_text(f.read())
                if t:
                    return t
            except OSError:
                continue
    return None


def redact(text, extra=()):
    """把已知機密從字串中遮掉（日誌、錯誤訊息一律先過這裡）。"""
    s = str(text)
    for name in SECRET_NAMES:
        v = os.environ.get(name)
        if v and len(v) >= 8:
            s = s.replace(v, "***")
    for v in extra:
        if v and len(v) >= 8:
            s = s.replace(v, "***")
    s = re.sub(r"(token=|api[_-]?key=)[^&\s]+", r"\1***", s, flags=re.I)
    s = re.sub(r"(Bearer\s+)[A-Za-z0-9._\-]+", r"\1***", s)
    return s


def env_list(name, default=""):
    return [x.strip() for x in (os.environ.get(name, default) or "").split(",") if x.strip()]
