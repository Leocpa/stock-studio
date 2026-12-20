"""SQLite 快取（標準函式庫）：TTL＋「上游失敗時可回傳過期資料」。"""
import json
import os
import sqlite3
import threading
import time


class Cache:
    def __init__(self, path=None, clock=time.time):
        path = path or os.environ.get("STOCK_CACHE_DB") or ":memory:"
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, t REAL, v TEXT)")
        self._lock = threading.Lock()
        self._clock = clock

    def get(self, key, ttl, allow_stale=False):
        """回傳 (value, age_seconds, fresh)；沒有就 (None, None, False)。"""
        with self._lock:
            row = self._db.execute("SELECT t,v FROM kv WHERE k=?", (key,)).fetchone()
        if not row:
            return None, None, False
        age = self._clock() - row[0]
        fresh = age <= ttl
        if fresh or allow_stale:
            return json.loads(row[1]), age, fresh
        return None, age, False

    def set(self, key, value):
        with self._lock:
            self._db.execute("REPLACE INTO kv(k,t,v) VALUES(?,?,?)",
                             (key, self._clock(), json.dumps(value, ensure_ascii=False)))
            self._db.commit()

    def purge(self, older_than):
        with self._lock:
            self._db.execute("DELETE FROM kv WHERE t<?", (self._clock() - older_than,))
            self._db.commit()
