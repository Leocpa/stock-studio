"""統一股票代碼查詢入口：輸入代碼／名稱／Yahoo 風格（2330.TW、6488.TWO）→ 市場與證券類別。

判斷依據的優先序：
  1. 代碼後綴（.TW 上市、.TWO 上櫃）— 使用者明講
  2. FinMind TaiwanStockInfo（type=twse／tpex，含產業別）— 權威
  3. 代碼格式推斷（只能判斷類別，無法判斷市場；市場回 None 並標示 confidence=format）
"""
import re
import unicodedata

CATEGORIES = {
    "stock": "普通股", "preferred": "特別股", "etf": "ETF", "etn": "ETN", "warrant": "權證",
    "tdr": "台灣存託憑證", "index": "指數", "futures": "期貨", "unknown": "未知",
}
FUTURES = {"TX", "MTX", "TMF", "TE", "TF", "GTF", "XIF"}
INDEXES = {"TAIEX": "twse", "IX0001": "twse", "TPEX": "tpex", "IX0043": "tpex"}


def classify(code):
    """只看代碼格式 → 證券類別（不判斷市場）。"""
    c = code.upper()
    if c in FUTURES:
        return "futures"
    if c in INDEXES:
        return "index"
    if re.fullmatch(r"\d{4}", c):
        if c.startswith("00"):
            return "etf"
        if c.startswith("91"):
            return "tdr"
        return "stock"
    if re.fullmatch(r"\d{4}[A-Z]", c):
        return "preferred"
    if re.fullmatch(r"00\d{3,4}[A-Z]?", c):
        return "etf"
    if re.fullmatch(r"02\d{4}", c):
        return "etn"
    if re.fullmatch(r"\d{6}", c) and c[0] in "03456789":
        return "warrant"
    return "unknown"


def _norm(q):
    q = unicodedata.normalize("NFKC", str(q or "")).strip().upper()
    return re.sub(r"\s+", "", q)


class Resolver:
    """info_rows 來自 FinMind TaiwanStockInfo；沒有時退回格式推斷。"""

    def __init__(self, info_rows=None):
        self.by_id, self.by_name = {}, {}
        for r in info_rows or []:
            sid = str(r.get("stock_id") or "").upper()
            if not sid:
                continue
            ent = self.by_id.setdefault(sid, {
                "id": sid, "name": r.get("stock_name") or "", "type": r.get("type") or "",
                "industry": r.get("industry_category") or ""})
            if not ent["industry"] and r.get("industry_category"):
                ent["industry"] = r["industry_category"]
        for sid, e in self.by_id.items():
            self.by_name.setdefault(_norm(e["name"]), []).append(sid)

    @property
    def loaded(self):
        return bool(self.by_id)

    def resolve(self, q):
        """回傳 dict；找不到回 None。欄位：id, name, market(twse|tpex|emerging|None), category,
        industry, confidence(suffix|info|format), candidates（名稱模糊比對時）。"""
        s = _norm(q)
        if not s:
            return None
        suffix_market = None
        m = re.fullmatch(r"(.+?)\.(TWO|TW)", s)
        if m:
            s, suffix_market = m.group(1), ("tpex" if m.group(2) == "TWO" else "twse")
        ent = self.by_id.get(s)
        if ent is None and s in self.by_name and len(self.by_name[s]) == 1:
            ent = self.by_id[self.by_name[s][0]]
        if ent is None and not re.fullmatch(r"[0-9A-Z]{2,6}", s):
            hits = sorted({sid for n, ids in self.by_name.items() if s in n for sid in ids})
            if len(hits) == 1:
                ent = self.by_id[hits[0]]
            elif hits:
                return {"id": None, "name": q, "market": None, "category": "unknown", "industry": "",
                        "confidence": "ambiguous",
                        "candidates": [{"id": h, "name": self.by_id[h]["name"]} for h in hits[:10]]}
        if ent is not None:
            mk = {"twse": "twse", "tpex": "tpex", "emerging": "emerging"}.get(ent["type"], None)
            cat = classify(ent["id"])
            if ent["industry"] in ("ETF", "ETN", "Index", "大盤"):
                cat = {"ETF": "etf", "ETN": "etn", "Index": "index", "大盤": "index"}[ent["industry"]]
            return {"id": ent["id"], "name": ent["name"], "market": suffix_market or mk, "category": cat,
                    "industry": ent["industry"], "confidence": "suffix" if suffix_market else "info"}
        if re.fullmatch(r"[0-9A-Z]{2,8}", s):
            cat = classify(s)
            mk = INDEXES.get(s) or suffix_market
            return {"id": s, "name": "", "market": mk, "category": cat, "industry": "",
                    "confidence": "suffix" if suffix_market else "format"}
        return None
