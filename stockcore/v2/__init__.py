"""V2.0：策略、評分、型態、交易日曆、資料庫。全部新增，不改動 V1 模組的行為。

重要：本套件內所有數值門檻都來自 params.DEFAULTS，並標示 origin="V2_DEFAULT"（V2 初始值，
不是沿用舊系統的規則）。需要換成你原本的權重／規則時，只改 config/v2_params.json，不改程式。
"""
V2_VERSION = "2.0.0-dev"
