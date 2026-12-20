# StockCore API：只用 Python 標準函式庫，沒有第三方相依，映像很小。
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 STOCK_CACHE_DB=/data/stockcore.sqlite
RUN useradd --system --uid 10001 --home-dir /app stock && mkdir -p /app /data && chown stock /data
WORKDIR /app
COPY stockcore ./stockcore
COPY realtime_proxy.py ./
COPY scripts/healthcheck.py ./scripts/healthcheck.py
USER stock
VOLUME ["/data"]
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=8s --start-period=10s --retries=3 CMD ["python", "scripts/healthcheck.py", "--url", "http://127.0.0.1:8765"]
# 容器內必須綁 0.0.0.0，所以一定要設定 STOCK_API_KEY（否則程式拒絕啟動）；對外請放在 compose 的 127.0.0.1 或反向代理後面。
CMD ["python", "-m", "stockcore.api", "--host", "0.0.0.0", "--port", "8765"]
