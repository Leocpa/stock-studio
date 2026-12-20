"""V2 參數（可調、有版本、標明來源）。

覆寫方式：環境變數 V2_PARAMS 指向 JSON 檔（或放 config/v2_params.json）；只需寫要改的鍵，會與預設深度合併。
每個策略都有 enabled 開關與 version；任何參數變更都會改變 params_hash，寫進分數與訊號紀錄以利重現。
"""
import copy
import hashlib
import json
import os

ORIGIN = "V2_DEFAULT"

DEFAULTS = {
    "origin": ORIGIN,
    "strategies": {
        "A": {"enabled": True, "version": "A-1.0.0", "name": "波動率擠壓突破",
              "bw_max_pct": 5.0,            # 布林帶寬上限（%）；你的規格「小哥布林帶寬 ≤5%」
              "bw_pctl_max": 30.0,          # 帶寬須在近 bw_pctl_lookback 根的百分位以下（收斂）
              "bw_pctl_lookback": 120,
              "mid_slope_bars": 5, "mid_slope_min_pct": 0.0,   # 中軌（SMA20）近 5 根漲幅 ≥ 0 才算走平或上升
              "box_lookback": 20, "box_near_pct": 3.0,         # 箱型＝前 20 根（不含今日）高低；收盤距上緣 3% 內
              "breakout_buffer_pct": 0.0,
              "rel_vol_min": 1.5,
              "require_chips": False,       # 小哥布林的籌碼條件：預設不強制，可在 params 開啟
              "stop_atr_mult": 1.5, "target_atr_mult": 3.0, "min_rr": 1.5},
        "B": {"enabled": True, "version": "B-1.0.0", "name": "超跌反彈",
              "drop_lookback": 60, "drop_min_pct": 20.0,
              "rsi_oversold": 30.0, "kd_oversold": 20.0, "oversold_window": 5,
              "low_window": 10, "no_new_low_bars": 2,
              "div_pivot_k": 3, "div_lookback": 40,
              "reclaim_ma": 5, "reclaim_window": 5,
              "red_body_min_pct": 1.0, "hammer_shadow_ratio": 2.0,
              "bottom_shrink_ratio": 0.7,   # 底部量縮：低點前後 5 根均量 ≤ 前 20 根均量 × 0.7
              "rebound_vol_ratio": 1.3,     # 反彈量增：今日量 ≥ 前 5 根均量 × 1.3
              "stop_buffer_pct": 0.5, "min_rr": 1.5},
        "C": {"enabled": True, "version": "C-1.0.0", "name": "A/D 多頭背離",
              "near_low_lookback": 20, "near_low_pct": 3.0, "near_low_window": 5,
              "pivot_k": 3, "div_lookback": 40, "min_gap": 5,
              "price_tol_pct": 0.0, "ad_margin_pct": 0.0,
              "rel_vol_min": 1.2, "close_pos_min": 0.5,
              "near_breakout_pct": 1.0, "stop_atr_mult": 2.0, "min_rr": 1.5},
    },
    "multi_strategy": {"priority": ["A", "C", "B"], "merge_notify": True},
    "score": {
        "model_ver": "S-1.0.0",
        "weights": {"technical": 30, "chips": 20, "fundamental": 20, "volume_price": 30},
        "risk_deduction_max": 30,
        "min_coverage": 0.7,           # 有資料的因子權重占比低於此值 → ABSTAIN
        "attack_min": 70.0, "backup_min": 60.0, "attack_n": 3, "backup_n": 3,
        "rsi_hot": 80.0, "bias_hot_pct": 12.0, "atr_pct_high": 6.0, "min_turnover_20d": 20_000_000,
    },
    "patterns": {"zigzag_pct": 0.05, "hs_head_min_pct": 3.0, "hs_shoulder_tol_pct": 5.0,
                 "box_bars": 30, "box_max_range_pct": 15.0, "box_touch_tol_pct": 1.5,
                 "flag_pole_min_pct": 10.0, "flag_pole_max_bars": 10, "flag_bars": (5, 15), "flag_max_retrace": 0.5,
                 "wedge_pivots": 3, "wedge_converge": 0.8,
                 "spring_break_pct": 0.5, "spring_recover_bars": 3, "false_break_pct": 0.5, "false_break_bars": 3,
                 "div_pivot_k": 3, "div_lookback": 40, "squeeze_bw_pct": 5.0},
    "risk": {"risk_per_trade_pct": 0.25, "max_open_plans": 2, "daily_loss_limit_pct": 0.75,
             "pause_after_losses": 2, "max_gap_pct": 5.0, "min_rel_vol": 1.0},
    "backtest": {"capital": 1000000, "commission_rate": 0.001425, "commission_discount": 1.0, "min_commission": 20,
                 "tax_rate": 0.003, "slippage_bps": 5, "lot": 1000, "max_hold_days": 20, "warmup": 120, "is_ratio": 0.7,
                 "min_trades": 30, "pause_days": 1, "risk_free_annual": 0.0, "days_per_year": 245},
    "monitor": {"max_quote_age_sec": 180, "interval_min": 10, "relvol_min_days": 5, "relvol_tolerance_min": 5,
                "relvol_lookback_days": 20, "snapshot_keep_days": 90, "min_bars": 40, "max_bar_age_days": 5},
    "notify": {"max_attempts": 3, "error_throttle_min": 30, "channel": "telegram"},
    "execution": {"entry_start": "09:15", "entry_end": "10:30", "no_chase_after": "13:00",
                  "risk_review": "13:20", "orders_enabled": False},
}


def _merge(base, over):
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def load_params(path=None):
    p = copy.deepcopy(DEFAULTS)
    path = path or os.environ.get("V2_PARAMS") or "config/v2_params.json"
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            _merge(p, json.load(f))
    p["execution"]["orders_enabled"] = False   # 下單永遠停用：設定檔也不能打開
    return p


def params_hash(p):
    return hashlib.sha256(json.dumps(p, sort_keys=True, ensure_ascii=False, default=list).encode()).hexdigest()[:12]
